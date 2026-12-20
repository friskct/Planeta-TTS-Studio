from __future__ import annotations

import ctypes
import json
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np
import sounddevice as sd
import soundfile as sf

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPT_PATH = ROOT_DIR / "app" / "assets" / "script_guide.json"
DATA_DIR = ROOT_DIR / "data" / "recordings"
SAMPLE_RATE = 48000
SPEAKER = "planeta"
MIN_DURATION_SEC = 1.0
EMO_MIN_SEC = 3.0
EMO_MAX_SEC = 10.0
_FILE_LOCK = threading.Lock()
PORTAUDIO_LOCK = threading.RLock()
_REF_VALID_CACHE: dict[str, tuple[int, int, bool]] = {}


def _atomic_write_text(path: Path, text: str, newline: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with tmp_path.open("w", encoding="utf-8", newline=newline) as f:
        f.write(text)
    os.replace(tmp_path, path)


def is_valid_ref_wav(path: Path | None) -> bool:
    if path is None:
        return False
    try:
        st = path.stat()
    except OSError:
        return False
    key = str(path.resolve())
    sig = (st.st_mtime_ns, st.st_size)
    cached = _REF_VALID_CACHE.get(key)
    if cached is not None and cached[0] == sig[0] and cached[1] == sig[1]:
        return cached[2]
    try:
        dur = float(sf.info(str(path)).duration)
        valid = EMO_MIN_SEC <= dur <= EMO_MAX_SEC
    except Exception:
        valid = False
    _REF_VALID_CACHE[key] = (sig[0], sig[1], valid)
    return valid


def load_script(path: Path = SCRIPT_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _select_hostapi_index() -> int | None:
    apis = sd.query_hostapis()
    for idx, api in enumerate(apis):
        if "WASAPI" in str(api.get("name", "")).upper():
            return idx
    return sd.default.hostapi


def _is_wasapi(hostapi_idx: int | None) -> bool:
    if hostapi_idx is None:
        return False
    apis = sd.query_hostapis()
    return 0 <= hostapi_idx < len(apis) and "WASAPI" in str(apis[hostapi_idx].get("name", "")).upper()


def list_input_devices() -> list[dict[str, Any]]:
    devices = sd.query_devices()
    apis = sd.query_hostapis()
    target_api = _select_hostapi_index()
    default_idx = -1
    if target_api is not None and 0 <= target_api < len(apis):
        default_idx = int(apis[target_api].get("default_input_device", -1))

    result: list[dict[str, Any]] = []
    for idx, dev in enumerate(devices):
        if target_api is not None and int(dev.get("hostapi", -1)) != target_api:
            continue
        if int(dev.get("max_input_channels", 0)) <= 0:
            continue
        result.append({
            "id": idx,
            "name": str(dev.get("name", f"Device {idx}")),
            "default": idx == default_idx,
        })
    return result


def save_wav(path: Path, audio: np.ndarray, sr: int = SAMPLE_RATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr.mean(axis=1)
    arr = np.clip(arr, -1.0, 1.0)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp.wav")
    sf.write(str(tmp_path), arr, sr, subtype="PCM_16", format="WAV")
    os.replace(tmp_path, path)


def write_metadata(
    done_ids: set[str] | list[str],
    script: dict[str, Any],
    data_dir: Path = DATA_DIR,
    speaker: str = SPEAKER,
) -> Path:
    with _FILE_LOCK:
        data_dir.mkdir(parents=True, exist_ok=True)
        done_set = set(done_ids)
        wavs_dir = data_dir / "wavs"
        lines: list[str] = []
        for item in script.get("sentences", []):
            sid = item["id"]
            if sid not in done_set:
                continue
            # shortcut: ko-ja and ko-en mixed lines excluded from training (single-language cleaner produces wrong phonemes), revisit if GPT-SoVITS dataset prep supports auto
            if item.get("category") in ("한·일 혼용", "한·영 혼용"):
                continue
            wav_path = (wavs_dir / f"{sid}.wav").resolve()
            if not wav_path.is_file():
                continue
            lang = str(item.get("lang", "ko")).lower()
            text = str(item["text"]).replace("|", " ").replace("\n", " ").strip()
            lines.append(f"{wav_path}|{speaker}|{lang}|{text}")
        meta_path = data_dir / "metadata.list"
        content = ("\n".join(lines) + "\n") if lines else ""
        _atomic_write_text(meta_path, content, newline="\n")
        return meta_path


def _load_progress_unlocked(data_dir: Path) -> dict[str, Any]:
    path = data_dir / "progress.json"
    default = {"current_index": 0, "done": [], "device_name": None}
    if not path.is_file():
        return default
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {
            "current_index": int(raw.get("current_index", 0)),
            "done": list(dict.fromkeys(raw.get("done", []))),
            "device_name": raw.get("device_name"),
        }
    except (ValueError, OSError):
        return default


def _save_progress_unlocked(progress: dict[str, Any], data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "progress.json"
    payload = {
        "current_index": int(progress.get("current_index", 0)),
        "done": list(dict.fromkeys(progress.get("done", []))),
        "device_name": progress.get("device_name"),
    }
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2))
    return path


def load_progress(data_dir: Path = DATA_DIR) -> dict[str, Any]:
    with _FILE_LOCK:
        return _load_progress_unlocked(data_dir)


def save_progress(progress: dict[str, Any], data_dir: Path = DATA_DIR) -> Path:
    with _FILE_LOCK:
        return _save_progress_unlocked(progress, data_dir)


def update_progress(updater: Callable[[dict[str, Any]], Any], data_dir: Path = DATA_DIR) -> dict[str, Any]:
    with _FILE_LOCK:
        prog = _load_progress_unlocked(data_dir)
        updater(prog)
        _save_progress_unlocked(prog, data_dir)
        return _load_progress_unlocked(data_dir)


class RecorderError(RuntimeError):
    pass


class RecorderConflict(RuntimeError):
    pass


class Recorder:
    def __init__(self, data_dir: Path = DATA_DIR, script_path: Path = SCRIPT_PATH) -> None:
        self.data_dir = data_dir
        self.script = load_script(script_path)
        self.sentences_by_id = {s["id"]: s for s in self.script["sentences"]}
        self._lock = threading.Lock()
        self._stream: sd.InputStream | None = None
        self._selected_id: int | None = None
        self._peak: float = 0.0
        self._recording: bool = False
        self._rec_sentence_id: str | None = None
        self._rec_started: float = 0.0
        self._chunks: list[np.ndarray] = []
        self._downmix: bool = False
        self.last_error: str | None = None

    @property
    def selected_id(self) -> int | None:
        return self._selected_id

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    def refresh_devices(self, is_busy: Callable[[], bool] | None = None) -> list[dict[str, Any]]:
        with PORTAUDIO_LOCK:
            if self.is_recording or (is_busy is not None and is_busy()):
                return list_input_devices()
            self.close()
            if os.name == "nt":
                try:
                    ctypes.windll.ole32.CoInitialize(None)
                except Exception:
                    pass
            try:
                sd._terminate()
                sd._initialize()
            except Exception as exc:
                self.last_error = f"오디오 장치 목록을 다시 불러오지 못했어요: {exc}"
                return []
            self.open_initial()
            return list_input_devices()

    def _callback(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        mono = indata.mean(axis=1) if self._downmix and indata.ndim == 2 else indata[:, 0] if indata.ndim == 2 else indata
        block_peak = float(np.max(np.abs(mono))) if mono.size else 0.0
        with self._lock:
            if block_peak > self._peak:
                self._peak = block_peak
            if self._recording:
                self._chunks.append(mono.copy())

    def open_initial(self) -> None:
        devices = list_input_devices()
        if not devices:
            self.last_error = "연결된 마이크를 찾지 못했어요. 마이크를 연결한 뒤 다시 실행해 주세요."
            return
        prog = load_progress(self.data_dir)
        saved_name = prog.get("device_name")
        target = next((d for d in devices if saved_name and d["name"] == saved_name), None)
        if target is None:
            target = next((d for d in devices if d["default"]), devices[0])
        try:
            self.open(target["id"])
        except RecorderError as exc:
            self.last_error = str(exc)

    def open(self, device_id: int) -> None:
        with PORTAUDIO_LOCK:
            # Changing device discards any active recording.
            self.close()
            if os.name == "nt":
                # WASAPI InputStream.start() requires COM on non-main threads (uvicorn thread / threadpool).
                try:
                    ctypes.windll.ole32.CoInitialize(None)
                except Exception:
                    pass
            try:
                info = sd.query_devices(device_id)
            except Exception as exc:
                raise RecorderError("선택한 마이크 장치를 찾을 수 없어요.") from exc

            hostapi_idx = int(info.get("hostapi", -1))
            max_ch = int(info.get("max_input_channels", 0))
            if max_ch <= 0:
                raise RecorderError("선택한 장치는 마이크 입력을 지원하지 않아요.")

            extra = None
            if _is_wasapi(hostapi_idx):
                extra = sd.WasapiSettings(auto_convert=True)

            attempts = [1]
            fallback_ch = min(2, max_ch)
            if fallback_ch != 1:
                attempts.append(fallback_ch)

            last_exc: Exception | None = None
            for ch in attempts:
                stream: sd.InputStream | None = None
                try:
                    self._downmix = ch > 1
                    stream = sd.InputStream(
                        device=device_id,
                        samplerate=SAMPLE_RATE,
                        channels=ch,
                        dtype="float32",
                        blocksize=1024,
                        callback=self._callback,
                        extra_settings=extra,
                    )
                    stream.start()
                    self._stream = stream
                    self._selected_id = device_id
                    self.last_error = None
                    dev_name = str(info.get("name", ""))
                    update_progress(lambda p: p.__setitem__("device_name", dev_name), self.data_dir)
                    return
                except sd.PortAudioError as exc:
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
                    last_exc = exc

            self.last_error = "마이크를 열지 못했어요. 다른 앱이 마이크를 독점 중인지 확인해 주세요."
            raise RecorderError(self.last_error) from last_exc

    def close(self) -> None:
        with PORTAUDIO_LOCK:
            with self._lock:
                self._recording = False
                self._rec_sentence_id = None
                self._chunks.clear()
                self._peak = 0.0
            stream = self._stream
            self._stream = None
            self._selected_id = None
            if stream is not None:
                try:
                    stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass

    def read_level(self) -> dict[str, Any]:
        with self._lock:
            peak = self._peak
            self._peak = 0.0
            recording = self._recording
            elapsed = (time.monotonic() - self._rec_started) if recording else 0.0
        db = 20.0 * math.log10(max(peak, 1e-6))
        return {
            "db": round(db, 1),
            "recording": recording,
            "elapsed": round(elapsed, 2),
        }

    def start(self, sentence_id: str) -> None:
        if sentence_id not in self.sentences_by_id:
            raise ValueError("존재하지 않는 문장 ID예요.")
        if self._stream is None:
            raise RecorderConflict("마이크가 준비되지 않았어요. 마이크 장치를 선택해 주세요.")
        with self._lock:
            if self._recording:
                raise RecorderConflict("이미 녹음 중이에요.")
            self._chunks.clear()
            self._rec_sentence_id = sentence_id
            self._rec_started = time.monotonic()
            self._recording = True

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if not self._recording:
                raise RecorderConflict("진행 중인 녹음이 없어요.")
            sentence_id = self._rec_sentence_id
            chunks = list(self._chunks)
            self._chunks.clear()
            self._recording = False
            self._rec_sentence_id = None

        if not chunks or sentence_id is None:
            return {"ok": False, "message": "너무 짧아요. 다시 녹음해 주세요."}

        audio = np.concatenate(chunks).astype(np.float32)
        duration = float(audio.size) / SAMPLE_RATE
        if duration < MIN_DURATION_SEC:
            return {"ok": False, "message": "너무 짧아요. 다시 녹음해 주세요."}

        item_meta = self.sentences_by_id.get(sentence_id, {})
        if item_meta.get("category") == "감정 대표" and (duration < EMO_MIN_SEC or duration > EMO_MAX_SEC):
            return {
                "ok": False,
                "message": f"감정 대표 클립은 3~10초여야 해요(현재 {duration:.1f}초). 다시 녹음해 주세요.",
            }

        peak = float(np.max(np.abs(audio))) if audio.size else 0.0
        peak_db = round(20.0 * math.log10(max(peak, 1e-6)), 1)
        rms = float(np.sqrt(np.mean(audio * audio))) if audio.size else 0.0
        rms_db = round(20.0 * math.log10(max(rms, 1e-6)), 1)

        wav_path = self.data_dir / "wavs" / f"{sentence_id}.wav"
        save_wav(wav_path, audio, SAMPLE_RATE)

        def _mark_done(prog: dict[str, Any]) -> None:
            done_list = prog["done"]
            if sentence_id not in done_list:
                done_list.append(sentence_id)

        prog = update_progress(_mark_done, self.data_dir)
        done = prog["done"]
        write_metadata(done, self.script, self.data_dir)

        warning: str | None = None
        if peak_db > -0.5:
            warning = "소리가 찢어졌을 수 있어요. 마이크 볼륨을 조금 줄이고 다시 녹음해 보세요."
        elif rms_db < -35.0 or peak_db < -20.0:
            warning = "소리가 너무 작아요. 마이크에 조금 더 가까이에서 말씀해 주세요."

        return {
            "ok": True,
            "sentence_id": sentence_id,
            "duration": round(duration, 2),
            "peak_db": peak_db,
            "rms_db": rms_db,
            "warning": warning,
            "done": done,
        }

    def delete_recording(self, sentence_id: str) -> dict[str, Any]:
        if sentence_id not in self.sentences_by_id:
            raise ValueError("존재하지 않는 문장 ID예요.")
        if self.is_recording:
            raise RecorderConflict("녹음 중에는 삭제할 수 없어요.")
        wav_path = self.data_dir / "wavs" / f"{sentence_id}.wav"
        wav_path.unlink(missing_ok=True)
        _REF_VALID_CACHE.pop(str(wav_path.resolve()), None)

        def _unmark_done(prog: dict[str, Any]) -> None:
            prog["done"] = [sid for sid in prog["done"] if sid != sentence_id]

        prog = update_progress(_unmark_done, self.data_dir)
        done = prog["done"]
        write_metadata(done, self.script, self.data_dir)
        return {"ok": True, "sentence_id": sentence_id, "done": done}

    def purge_training_wavs(self) -> dict[str, Any]:
        if self.is_recording:
            raise RecorderConflict("녹음 중에는 원본 녹음을 정리할 수 없어요.")
        wavs_dir = self.data_dir / "wavs"
        kept_ids: set[str] = set()
        deleted_count = 0
        kept_count = 0

        for sid, meta in self.sentences_by_id.items():
            wav_path = wavs_dir / f"{sid}.wav"
            if meta.get("category") == "감정 대표":
                if wav_path.is_file():
                    kept_ids.add(sid)
                    kept_count += 1
                continue
            if wav_path.is_file():
                wav_path.unlink(missing_ok=True)
                _REF_VALID_CACHE.pop(str(wav_path.resolve()), None)
                deleted_count += 1

        def _keep_emo_only(prog: dict[str, Any]) -> None:
            prog["done"] = [sid for sid in prog["done"] if sid in kept_ids]

        prog = update_progress(_keep_emo_only, self.data_dir)
        done = prog["done"]
        write_metadata(done, self.script, self.data_dir)
        return {
            "ok": True,
            "deleted_count": deleted_count,
            "kept_count": kept_count,
            "done": done,
        }

    def get_wav_path(self, sentence_id: str) -> Path | None:
        if sentence_id not in self.sentences_by_id:
            return None
        path = self.data_dir / "wavs" / f"{sentence_id}.wav"
        return path if path.is_file() else None


recorder = Recorder()
