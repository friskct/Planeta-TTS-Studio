from __future__ import annotations

import asyncio
import base64
import ctypes
import json
import os
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
import sounddevice as sd
from fastapi import WebSocket

from app import desktop, dictionary, gsv_engine
from app.recorder import PORTAUDIO_LOCK, _atomic_write_text, _is_wasapi, _select_hostapi_index, is_valid_ref_wav, recorder
from app.tts_engine import EngineError, TestVoiceEngine

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
SETTINGS_PATH = DATA_DIR / "settings.json"

EMOTIONS: list[dict[str, Any]] = [
    {"key": 1, "id": "emo_calm", "name": "차분"},
    {"key": 2, "id": "emo_hype", "name": "하이텐션"},
    {"key": 3, "id": "emo_flustered", "name": "당황"},
    {"key": 4, "id": "emo_playful", "name": "장난"},
    {"key": 5, "id": "emo_whisper", "name": "속삭임"},
]
EMOTION_BY_KEY = {e["key"]: e for e in EMOTIONS}

DEFAULT_QUICK_PHRASES: list[str] = [
    "안녕하세요! 어서 오세요!",
    "구독 감사합니다!",
    "잠시 자리 비웁니다, 금방 올게요!",
]
DEFAULT_OVERLAY_STYLE: dict[str, Any] = {
    "pos": "bottom",
    "size": "md",
    "bg": 0.78,
    "show_caption": True,
    "hide_ms": 1500,
}
DEFAULT_SETTINGS: dict[str, Any] = {
    "output_device_name": None,
    "monitor_enabled": False,
    "monitor_volume": 0.8,
    "overlay_audio": True,
    "speed": 1.0,
    "emotion": 1,
    "always_on_top": False,
    "active_voice": None,
    "quick_phrases": list(DEFAULT_QUICK_PHRASES),
    "overlay_style": dict(DEFAULT_OVERLAY_STYLE),
    "hotkeys": {},
}


def _clean_overlay_style(raw: Any, base: dict[str, Any] | None = None) -> dict[str, Any]:
    style = dict(DEFAULT_OVERLAY_STYLE if base is None else base)
    if not isinstance(raw, dict):
        return style
    if "pos" in raw:
        pos = str(raw["pos"])
        if pos not in ("top", "center", "bottom"):
            raise ValueError("자막 위치는 top, center, bottom 중 하나여야 해요.")
        style["pos"] = pos
    if "size" in raw:
        size = str(raw["size"])
        if size not in ("sm", "md", "lg"):
            raise ValueError("자막 크기는 sm, md, lg 중 하나여야 해요.")
        style["size"] = size
    if "bg" in raw:
        bg = float(raw["bg"])
        if not (0.0 <= bg <= 1.0):
            raise ValueError("배경 투명도는 0.0~1.0 사이여야 해요.")
        style["bg"] = round(bg, 2)
    if "show_caption" in raw:
        style["show_caption"] = bool(raw["show_caption"])
    if "hide_ms" in raw:
        hide_ms = int(raw["hide_ms"])
        if not (500 <= hide_ms <= 10000):
            raise ValueError("자막 유지 시간은 500~10000ms 사이여야 해요.")
        style["hide_ms"] = hide_ms
    return style


def _clean_quick_phrases(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        raise ValueError("자주 쓰는 멘트는 목록 형태여야 해요.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        text = str(item or "").strip()
        if not text:
            continue
        if len(text) > 150:
            raise ValueError("자주 쓰는 멘트는 한 개당 150자 이하로 입력해 주세요.")
        if text not in seen:
            seen.add(text)
            cleaned.append(text)
    if len(cleaned) > 20:
        raise ValueError("자주 쓰는 멘트는 최대 20개까지 저장할 수 있어요.")
    return cleaned


def load_settings(path: Path = SETTINGS_PATH) -> dict[str, Any]:
    data = {
        **DEFAULT_SETTINGS,
        "quick_phrases": list(DEFAULT_QUICK_PHRASES),
        "overlay_style": dict(DEFAULT_OVERLAY_STYLE),
        "hotkeys": {},
    }
    if not path.is_file():
        return data
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key in DEFAULT_SETTINGS:
                if key not in raw:
                    continue
                if key == "overlay_style":
                    try:
                        data[key] = _clean_overlay_style(raw[key])
                    except (ValueError, TypeError):
                        pass
                elif key == "quick_phrases":
                    try:
                        data[key] = _clean_quick_phrases(raw[key])
                    except ValueError:
                        pass
                elif key == "hotkeys" and isinstance(raw[key], dict):
                    data[key] = {str(k): str(v) for k, v in raw[key].items() if isinstance(v, str)}
                else:
                    data[key] = raw[key]
    except (OSError, ValueError):
        pass
    return data


def _load_history(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            items: list[dict[str, Any]] = []
            for entry in raw[:30]:
                if isinstance(entry, dict) and isinstance(entry.get("text"), str) and entry["text"].strip():
                    items.append({"text": entry["text"], "ts": float(entry.get("ts", 0.0))})
            return items
    except (OSError, ValueError, TypeError):
        pass
    return []


def _save_history(items: list[dict[str, Any]], path: Path) -> None:
    try:
        _atomic_write_text(path, json.dumps(items[:30], ensure_ascii=False, indent=2))
    except OSError:
        pass


def save_settings(settings: dict[str, Any], path: Path = SETTINGS_PATH) -> dict[str, Any]:
    payload = {key: settings.get(key, default) for key, default in DEFAULT_SETTINGS.items()}
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2))
    return payload


def list_output_devices() -> list[dict[str, Any]]:
    devices = sd.query_devices()
    apis = sd.query_hostapis()
    target_api = _select_hostapi_index()
    default_idx = -1
    if target_api is not None and 0 <= target_api < len(apis):
        default_idx = int(apis[target_api].get("default_output_device", -1))

    result: list[dict[str, Any]] = []
    for idx, dev in enumerate(devices):
        if target_api is not None and int(dev.get("hostapi", -1)) != target_api:
            continue
        if int(dev.get("max_output_channels", 0)) <= 0:
            continue
        name = str(dev.get("name", f"Device {idx}"))
        upper = name.upper()
        result.append({
            "id": idx,
            "name": name,
            "default": idx == default_idx,
            "virtual": ("CABLE" in upper) or ("VOICEMEETER" in upper),
        })
    return result


def _pcm16_b64(chunk: np.ndarray) -> str:
    clipped = np.clip(chunk, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype("<i2")
    return base64.b64encode(pcm16.tobytes()).decode("ascii")


class StreamPlayer:
    """Thread-safe streaming OutputStream player backed by a chunk deque."""

    def __init__(self, device_id: int, sr: int, gain: float = 1.0) -> None:
        self._lock = threading.Lock()
        self._chunks: deque[np.ndarray] = deque()
        self._head: np.ndarray | None = None
        self._head_pos = 0
        self._finished = False
        self._gain = float(gain)
        self.done = threading.Event()

        try:
            hostapi = int(sd.query_devices(device_id).get("hostapi", -1))
            extra = sd.WasapiSettings(auto_convert=True) if _is_wasapi(hostapi) else None
        except Exception:
            extra = None

        with PORTAUDIO_LOCK:
            self._stream = sd.OutputStream(
                device=device_id,
                samplerate=sr,
                channels=1,
                dtype="float32",
                callback=self._callback,
                finished_callback=self.done.set,
                extra_settings=extra,
            )
            try:
                self._stream.start()
            except Exception:
                try:
                    self._stream.close()
                except Exception:
                    pass
                raise

    def push(self, chunk: np.ndarray) -> None:
        arr = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return
        with self._lock:
            self._chunks.append(arr)

    def finish(self) -> None:
        with self._lock:
            self._finished = True

    def abort(self) -> None:
        self.done.set()
        try:
            self._stream.abort()
        except Exception:
            pass

    def close(self) -> None:
        self.done.set()
        try:
            self._stream.abort()
        except Exception:
            pass
        try:
            self._stream.close()
        except Exception:
            pass

    def _callback(self, outdata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        written = 0
        finished_now = False
        with self._lock:
            while written < frames:
                if self._head is None:
                    if not self._chunks:
                        finished_now = self._finished
                        break
                    self._head = self._chunks.popleft()
                    self._head_pos = 0
                avail = self._head.size - self._head_pos
                take = min(avail, frames - written)
                outdata[written : written + take, 0] = (
                    self._head[self._head_pos : self._head_pos + take] * self._gain
                )
                written += take
                self._head_pos += take
                if self._head_pos >= self._head.size:
                    self._head = None
                    self._head_pos = 0

        if written < frames:
            outdata[written:, 0] = 0.0
            if finished_now:
                raise sd.CallbackStop()


class OverlayHub:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._clients: set[WebSocket] = set()
        self._lock = threading.Lock()

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def add(self, ws: WebSocket) -> None:
        with self._lock:
            self._clients.add(ws)

    def remove(self, ws: WebSocket) -> None:
        with self._lock:
            self._clients.discard(ws)

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._clients)

    async def _broadcast(self, msg: dict[str, Any]) -> None:
        with self._lock:
            clients = list(self._clients)
        dead: list[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_json(msg)
            except Exception:
                dead.append(ws)
        if dead:
            with self._lock:
                for ws in dead:
                    self._clients.discard(ws)

    def send_threadsafe(self, msg: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        asyncio.run_coroutine_threadsafe(self._broadcast(msg), loop)


hub = OverlayHub()
state_hub = OverlayHub()


class Broadcaster:
    def __init__(
        self,
        settings_path: Path = SETTINGS_PATH,
        dict_path: Path = dictionary.DICT_PATH,
        engine: TestVoiceEngine | None = None,
        overlay_hub: OverlayHub | None = None,
        gsv_server: gsv_engine.GsvServer | None = None,
        bc_state_hub: OverlayHub | None = None,
    ) -> None:
        self.settings_path = settings_path
        self.history_path = settings_path.parent / "history.json"
        self.dict_path = dict_path
        self.engine = engine or TestVoiceEngine()
        self.hub = overlay_hub if overlay_hub is not None else hub
        self.state_hub = bc_state_hub if bc_state_hub is not None else state_hub
        self.gsv = gsv_server if gsv_server is not None else gsv_engine.server

        self._lock = threading.Lock()
        self._settings_lock = threading.Lock()
        self._settings = load_settings(self.settings_path)
        self._queue: deque[dict[str, str]] = deque()
        self._current: dict[str, Any] | None = None
        self._history: deque[dict[str, Any]] = deque(_load_history(self.history_path), maxlen=30)
        self._has_item = threading.Event()
        self._stop_event = threading.Event()
        self._active_players: list[StreamPlayer] = []
        self._worker: threading.Thread | None = None
        self._engine_error: str | None = None
        self._last_output_error: str | None = None

        self.gsv.set_voice_provider(lambda: self.state()["settings"].get("active_voice"))
        self.gsv.set_warmup_ref_provider(
            lambda: (
                (recorder.get_wav_path("emo_calm"), str(recorder.sentences_by_id.get("emo_calm", {}).get("text", "")))
                if is_valid_ref_wav(recorder.get_wav_path("emo_calm"))
                else None
            )
        )

    def start(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(target=self._loop, daemon=True, name="tts-broadcaster")
            self._worker.start()

    def speak(self, text: str) -> dict[str, str]:
        raw = str(text or "").strip()
        if not raw:
            raise ValueError("송출할 문장을 입력해 주세요.")
        if len(raw) > 300:
            raise ValueError("한 번에 최대 300자까지 송출할 수 있어요.")
        spoken = dictionary.apply(raw, dictionary.load(self.dict_path))
        if not spoken.strip():
            raise ValueError("발음 치환 결과가 비어 있어 송출할 수 없어요.")
        item = {"id": uuid.uuid4().hex[:10], "text": raw, "spoken": spoken}
        with self._lock:
            self._queue.append(item)
            self._history.appendleft({"text": raw, "ts": time.time()})
            history_snapshot = list(self._history)
            self._has_item.set()
        _save_history(history_snapshot, self.history_path)
        self.notify_state()
        return {"id": item["id"], "text": raw}

    def stop(self) -> None:
        with self._lock:
            self._queue.clear()
            self._stop_event.set()
            players = list(self._active_players)
            self._current = None
        self.gsv.close_stream()
        for pl in players:
            pl.abort()
        self.hub.send_threadsafe({"type": "stop"})
        self.notify_state()

    def notify_state(self) -> None:
        if self.state_hub.count <= 0:
            return
        self.state_hub.send_threadsafe({"type": "state", "data": self.state()})

    def set_emotion(self, key: int) -> dict[str, Any]:
        return self.update_settings({"emotion": key})

    def is_playing(self) -> bool:
        with self._lock:
            return self._current is not None or bool(self._active_players) or bool(self._queue)

    def activate_voice(self, voice_id: str | None) -> dict[str, Any]:
        prev_voice = self.state()["settings"].get("active_voice")
        if voice_id is None:
            saved = self.update_settings({"active_voice": None})
            if self.gsv.state == "ready":
                try:
                    self.gsv.set_voice(None)
                except Exception:
                    self.update_settings({"active_voice": prev_voice})
                    raise
            self.notify_state()
            return saved
        voice = gsv_engine.load_voice(voice_id)
        if voice is None:
            raise ValueError("선택한 목소리 모델을 찾을 수 없어요.")
        saved = self.update_settings({"active_voice": voice_id})
        if self.gsv.state == "ready":
            try:
                self.gsv.set_voice(voice)
            except Exception:
                self.update_settings({"active_voice": prev_voice})
                raise
        self.notify_state()
        return saved

    def delete_voice(self, voice_id: str) -> bool:
        if self.state()["settings"].get("active_voice") == voice_id:
            self.activate_voice(None)
        deleted = gsv_engine.delete_voice(voice_id)
        if deleted:
            self.notify_state()
        return deleted

    def update_settings(self, partial: dict[str, Any]) -> dict[str, Any]:
        style_pushed = False
        hotkeys_changed = False
        with self._settings_lock:
            with self._lock:
                updated = dict(self._settings)

            if "speed" in partial:
                val = float(partial["speed"])
                if not (0.85 <= val <= 1.25):
                    raise ValueError("말하기 속도는 0.85배에서 1.25배 사이여야 해요.")
                updated["speed"] = round(val, 2)

            if "emotion" in partial:
                val = int(partial["emotion"])
                if val not in EMOTION_BY_KEY:
                    raise ValueError("감정 프리셋은 1~5 중에서 선택해 주세요.")
                updated["emotion"] = val

            if "monitor_volume" in partial:
                val = float(partial["monitor_volume"])
                if not (0.0 <= val <= 1.0):
                    raise ValueError("모니터링 볼륨은 0~100% 사이여야 해요.")
                updated["monitor_volume"] = round(val, 2)

            if "monitor_enabled" in partial:
                updated["monitor_enabled"] = bool(partial["monitor_enabled"])

            if "overlay_audio" in partial:
                updated["overlay_audio"] = bool(partial["overlay_audio"])

            if "active_voice" in partial:
                updated["active_voice"] = partial["active_voice"]

            if "output_device_id" in partial:
                dev_id = partial["output_device_id"]
                if dev_id is None:
                    updated["output_device_name"] = None
                else:
                    devices = list_output_devices()
                    found = next((d for d in devices if d["id"] == int(dev_id)), None)
                    if found is None:
                        raise ValueError("선택한 출력 장치를 찾을 수 없어요.")
                    updated["output_device_name"] = found["name"]

            if "always_on_top" in partial:
                flag = bool(partial["always_on_top"])
                updated["always_on_top"] = flag
                desktop.set_on_top(flag)

            if "quick_phrases" in partial:
                updated["quick_phrases"] = _clean_quick_phrases(partial["quick_phrases"])

            if "overlay_style" in partial:
                updated["overlay_style"] = _clean_overlay_style(
                    partial["overlay_style"], base=updated.get("overlay_style")
                )
                style_pushed = True

            if "hotkeys" in partial:
                raw_hk = partial["hotkeys"]
                if not isinstance(raw_hk, dict):
                    raise ValueError("단축키 설정 형식이 올바르지 않아요.")
                hk_map = dict(updated.get("hotkeys") or {})
                seen_combos: dict[str, str] = {}
                for key, val in raw_hk.items():
                    if key not in desktop.DEFAULT_HOTKEYS:
                        raise ValueError(f"알 수 없는 단축키 항목이에요: {key}")
                    combo = str(val or "").strip()
                    if not combo:
                        hk_map.pop(key, None)
                    else:
                        if desktop.parse_hotkey(combo) is None:
                            raise ValueError(f"올바르지 않은 단축키 형식이에요: {combo} (예: Ctrl+Alt+S)")
                        hk_map[key] = combo
                norm = desktop.normalize_hotkeys(hk_map)
                for k, c in norm.items():
                    ck = c.upper().replace(" ", "")
                    if ck in seen_combos:
                        raise ValueError(f"중복된 단축키가 있어요: {c}")
                    seen_combos[ck] = k
                updated["hotkeys"] = hk_map
                hotkeys_changed = True

            saved = save_settings(updated, self.settings_path)
            with self._lock:
                self._settings = saved
        if style_pushed:
            self.hub.send_threadsafe({"type": "style", "style": saved["overlay_style"]})
        if hotkeys_changed:
            desktop.reload_hotkeys(saved.get("hotkeys"))
        self.notify_state()
        return saved

    def _resolve_ref(self, emo: dict[str, Any]) -> tuple[Path | None, bool]:
        ref_path = recorder.get_wav_path(emo["id"])
        if is_valid_ref_wav(ref_path):
            return ref_path, False
        if emo["id"] != "emo_calm":
            calm_path = recorder.get_wav_path("emo_calm")
            if is_valid_ref_wav(calm_path):
                return calm_path, True
        return None, False

    def _describe_engine(self, settings: dict[str, Any]) -> tuple[str, str | None]:
        emo = EMOTION_BY_KEY.get(int(settings.get("emotion", 1)), EMOTIONS[0])
        resolved_ref, fell_back_to_calm = self._resolve_ref(emo)
        gsv_state = self.gsv.state

        if gsv_state == "ready" and resolved_ref is not None:
            voice = gsv_engine.load_voice(settings.get("active_voice"))
            base_name = f"GPT-SoVITS (내 목소리: {voice['name']})" if voice else "GPT-SoVITS 기본 모델"
            note = f"'{emo['name']}' 클립이 없어 '차분' 클립으로 대체 중이에요." if fell_back_to_calm else None
            return base_name, note

        ref_path = recorder.get_wav_path(emo["id"])
        if not gsv_engine.is_installed():
            reason = "음성 엔진이 설치되지 않아 윈도우 테스트 음성을 사용 중이에요."
        elif gsv_state == "starting":
            reason = "음성 엔진이 시작 중이라 잠시 윈도우 테스트 음성을 사용 중이에요."
        elif gsv_state == "stopped":
            reason = "음성 엔진이 잠시 내려가 있어 윈도우 테스트 음성을 사용 중이에요(학습 중 등)."
        elif gsv_state == "error":
            reason = f"음성 엔진 오류로 윈도우 테스트 음성을 사용 중이에요: {self.gsv.error or ''}".strip()
        elif ref_path is None:
            reason = f"'{emo['name']}' 감정 참조 클립이 아직 녹음되지 않아 윈도우 테스트 음성을 사용 중이에요."
        elif not is_valid_ref_wav(ref_path):
            reason = f"'{emo['name']}' 감정 참조 클립이 3~10초 범위를 벗어나 윈도우 테스트 음성을 사용 중이에요."
        else:
            reason = None
        return "윈도우 테스트 음성", reason

    def _open_players(self, settings: dict[str, Any], sr: int) -> tuple[list[StreamPlayer], list[str]]:
        players: list[StreamPlayer] = []
        errors: list[str] = []
        opened_ids: set[int] = set()
        devices = list_output_devices()

        out_name = settings.get("output_device_name")
        if out_name:
            target = next((d for d in devices if d["name"] == out_name), None)
            if target is None:
                errors.append(f"출력 장치를 찾지 못했어요: {out_name}")
            else:
                try:
                    players.append(StreamPlayer(target["id"], sr, gain=1.0))
                    opened_ids.add(target["id"])
                except Exception as exc:
                    print(f"[안내] 출력 장치 열기 실패 ({out_name}): {exc}")
                    errors.append(f"출력 장치를 열지 못했어요: {out_name}")

        if settings.get("monitor_enabled"):
            default_out = next((d for d in devices if d["default"]), None)
            if default_out is None:
                errors.append("모니터링용 기본 출력 장치를 찾지 못했어요.")
            elif default_out["id"] not in opened_ids:
                vol = float(settings.get("monitor_volume", 0.8))
                try:
                    players.append(StreamPlayer(default_out["id"], sr, gain=vol))
                    opened_ids.add(default_out["id"])
                except Exception as exc:
                    print(f"[안내] 모니터링 장치 열기 실패: {exc}")
                    errors.append("모니터링 출력 장치를 열지 못했어요.")
        return players, errors

    def _chunk_iter(
        self,
        spoken: str,
        speed: float,
        emo: dict[str, Any],
        use_gsv: bool,
        ref_path: Path | None,
    ) -> tuple[int, Any]:
        if use_gsv and ref_path is not None:
            ref_id = ref_path.stem if ref_path.stem in recorder.sentences_by_id else emo["id"]
            prompt_text = str(recorder.sentences_by_id.get(ref_id, {}).get("text", ""))
            return gsv_engine.GSV_SR, self.gsv.stream(spoken, speed, ref_path, prompt_text)
        audio, sr = self.engine.synthesize(spoken, speed, emo["id"])
        return sr, iter([audio])

    def _loop(self) -> None:
        if os.name == "nt":
            # WASAPI OutputStream requires COM on worker threads (previously masked when pythonnet initialized COM).
            try:
                ctypes.windll.ole32.CoInitialize(None)
            except Exception:
                pass
        while True:
            self._has_item.wait()
            with self._lock:
                if not self._queue:
                    self._has_item.clear()
                    continue
                item = self._queue.popleft()
                self._stop_event.clear()
                self._current = {"id": item["id"], "text": item["text"]}
                settings = dict(self._settings)

            self.notify_state()
            emo = EMOTION_BY_KEY.get(int(settings["emotion"]), EMOTIONS[0])
            ref_path, _fell_back = self._resolve_ref(emo)
            use_gsv = (self.gsv.state == "ready") and (ref_path is not None)
            players: list[StreamPlayer] = []

            try:
                sr, chunks = self._chunk_iter(
                    item["spoken"], float(settings["speed"]), emo, use_gsv, ref_path
                )
                with self._lock:
                    self._engine_error = None
            except (EngineError, gsv_engine.GsvError) as exc:
                with self._lock:
                    self._engine_error = str(exc)
                    self._current = None
                self.notify_state()
                continue

            if self._stop_event.is_set():
                self.gsv.close_stream()
                with self._lock:
                    self._current = None
                    self._stop_event.clear()
                self.notify_state()
                continue

            total_samples = 0
            first_chunk_ts: float | None = None
            send_audio = bool(settings.get("overlay_audio", True))
            stream_err: str | None = None
            try:
                for chunk in chunks:
                    if self._stop_event.is_set():
                        break
                    if len(chunk) == 0:
                        continue
                    if first_chunk_ts is None:
                        first_chunk_ts = time.monotonic()
                        players, output_errors = self._open_players(settings, sr)
                        with self._lock:
                            if self._stop_event.is_set():
                                break
                            self._active_players = list(players)
                            self._last_output_error = " / ".join(output_errors) if output_errors else None
                        self.hub.send_threadsafe({"type": "speak", "id": item["id"], "text": item["text"]})
                    total_samples += len(chunk)
                    for pl in players:
                        pl.push(chunk)
                    if send_audio:
                        self.hub.send_threadsafe({
                            "type": "chunk",
                            "id": item["id"],
                            "pcm_b64": _pcm16_b64(chunk),
                            "sr": sr,
                        })
            except (EngineError, gsv_engine.GsvError) as exc:
                stream_err = str(exc)

            if stream_err:
                with self._lock:
                    self._engine_error = stream_err

            duration = float(total_samples) / sr if sr > 0 else 0.0
            if total_samples > 0 and not self._stop_event.is_set():
                self.hub.send_threadsafe({
                    "type": "end",
                    "id": item["id"],
                    "duration": round(duration, 3),
                })
                if players:
                    for pl in players:
                        pl.finish()
                    deadline = time.monotonic() + max(duration + 10.0, 10.0)
                    while not self._stop_event.is_set() and time.monotonic() < deadline:
                        if all(pl.done.is_set() for pl in players):
                            break
                        self._stop_event.wait(0.05)
                else:
                    elapsed = (time.monotonic() - first_chunk_ts) if first_chunk_ts is not None else 0.0
                    remaining = max(0.0, duration - elapsed)
                    self._stop_event.wait(remaining + 0.15)

            for pl in players:
                pl.close()

            with self._lock:
                self._active_players = []
                self._current = None
                self._stop_event.clear()
            self.notify_state()

    def state(self) -> dict[str, Any]:
        with self._lock:
            queue = [{"id": q["id"], "text": q["text"]} for q in self._queue]
            current = dict(self._current) if self._current else None
            history = list(self._history)
            settings = dict(self._settings)
            engine_err = self._engine_error
            output_err = self._last_output_error

        engine_name, fallback_reason = self._describe_engine(settings)
        emotions = []
        for e in EMOTIONS:
            rp = recorder.get_wav_path(e["id"])
            emotions.append({
                "key": e["key"],
                "id": e["id"],
                "name": e["name"],
                "recorded": rp is not None,
                "valid": is_valid_ref_wav(rp),
            })
        active_voice = gsv_engine.public_voice_meta(gsv_engine.load_voice(settings.get("active_voice")))
        return {
            "queue": queue,
            "current": current,
            "history": history,
            "settings": settings,
            "emotions": emotions,
            "active_voice": active_voice,
            "engine": {
                "name": engine_name,
                "server_state": self.gsv.state,
                "error": engine_err,
                "fallback_reason": fallback_reason,
            },
            "overlay_clients": self.hub.count,
            "output_error": output_err,
            "desktop": desktop.available(),
            "hotkeys": desktop.hotkey_status(),
        }


broadcaster = Broadcaster()
