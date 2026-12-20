from __future__ import annotations

import ctypes
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from ctypes import wintypes
from pathlib import Path
from typing import Any, Iterator

import numpy as np

ROOT_DIR = Path(__file__).resolve().parent.parent
PKG_DIR = ROOT_DIR / "engine" / "GPT-SoVITS"
ENGINE_PYTHON = PKG_DIR / "runtime" / "python.exe"
MARKER = PKG_DIR / ".planeta_ok"
MODELS_DIR = ROOT_DIR / "models"
ENGINE_DATA_DIR = ROOT_DIR / "data" / "engine"
LOGS_DIR = ROOT_DIR / "data" / "logs"

GSV_HOST = "127.0.0.1"
GSV_PORT = 9880
GSV_BASE_URL = f"http://{GSV_HOST}:{GSV_PORT}"
GSV_SR = 32000

BASE_BERT = "GPT_SoVITS/pretrained_models/chinese-roberta-wwm-ext-large"
BASE_HUBERT = "GPT_SoVITS/pretrained_models/chinese-hubert-base"
BASE_SV = "GPT_SoVITS/pretrained_models/sv/pretrained_eres2netv2w24s4ep4.ckpt"
BASE_S1 = "GPT_SoVITS/pretrained_models/s1v3.ckpt"
BASE_S2G = "GPT_SoVITS/pretrained_models/v2Pro/s2Gv2Pro.pth"
BASE_S2D = "GPT_SoVITS/pretrained_models/v2Pro/s2Dv2Pro.pth"

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_JA_ZH_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


class GsvError(RuntimeError):
    pass


# --- Windows Job Object (KILL_ON_JOB_CLOSE) ---
class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class JobObject:
    def __init__(self) -> None:
        self._handle: int | None = None
        if os.name != "nt":
            return
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.CreateJobObjectW.restype = wintypes.HANDLE
            h = kernel32.CreateJobObjectW(None, None)
            if not h:
                return
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = kernel32.SetInformationJobObject(
                h, 9, ctypes.byref(info), ctypes.sizeof(info)
            )
            if ok:
                self._handle = h
        except Exception:
            self._handle = None

    def assign(self, proc: subprocess.Popen[Any]) -> None:
        if not self._handle or os.name != "nt":
            return
        try:
            kernel32 = ctypes.windll.kernel32
            handle = int(proc._handle)  # type: ignore[attr-defined]
            kernel32.AssignProcessToJobObject(self._handle, wintypes.HANDLE(handle))
        except Exception:
            pass


_job = JobObject()


def is_installed() -> bool:
    return MARKER.is_file() and ENGINE_PYTHON.is_file() and (PKG_DIR / "api_v2.py").is_file()


def terminate_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=10,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception:
            pass
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=3.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def _pick_free_port(preferred: int = GSV_PORT) -> int:
    if not _port_in_use(GSV_HOST, preferred):
        return preferred
    return _pick_ephemeral_port()


def _pick_ephemeral_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((GSV_HOST, 0))
        return int(sock.getsockname()[1])


def _rel_log_path(log_path: Path) -> str:
    try:
        return str(log_path.resolve().relative_to(ROOT_DIR.resolve()))
    except ValueError:
        return log_path.name


def public_voice_meta(voice: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(voice, dict):
        return None
    return {
        "id": voice.get("id"),
        "name": voice.get("name"),
        "created": voice.get("created"),
    }


def spawn(
    args: list[str],
    cwd: Path = PKG_DIR,
    log_path: Path | None = None,
    env: dict[str, str] | None = None,
    pipe_stdout: bool = False,
) -> tuple[subprocess.Popen[str], Any | None]:
    log_file = None
    if pipe_stdout:
        stdout_target: Any = subprocess.PIPE
    elif log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_file = log_path.open("a", encoding="utf-8", errors="replace")
        stdout_target = log_file
    else:
        stdout_target = subprocess.DEVNULL

    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    runtime_dir = str(PKG_DIR / "runtime")
    existing_path = full_env.get("PATH", "")
    full_env["PATH"] = f"{runtime_dir}{os.pathsep}{existing_path}" if existing_path else runtime_dir
    full_env.setdefault("PYTHONUTF8", "1")
    full_env.setdefault("PYTHONIOENCODING", "utf-8")

    proc = subprocess.Popen(
        args,
        cwd=str(cwd),
        stdout=stdout_target,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=full_env,
        creationflags=CREATE_NO_WINDOW,
    )
    _job.assign(proc)
    return proc, log_file


def _resolve_voice_meta(voice_dir: Path, raw: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    root_dir = voice_dir.resolve()
    meta = dict(raw)
    for key in ("gpt_path", "sovits_path"):
        stored = meta.get(key)
        if not stored:
            return None
        p = Path(str(stored))
        if not p.is_absolute():
            resolved = (root_dir / p).resolve()
        else:
            cand = p.resolve()
            resolved = cand if cand.is_relative_to(root_dir) and cand.is_file() else (root_dir / p.name).resolve()
        if not resolved.is_relative_to(root_dir) or not resolved.is_file():
            return None
        meta[key] = str(resolved)
    return meta


def load_voice(voice_id: str | None) -> dict[str, Any] | None:
    if not voice_id:
        return None
    vid = str(voice_id)
    if "/" in vid or "\\" in vid or ".." in vid:
        return None
    models_root = MODELS_DIR.resolve()
    voice_dir = (MODELS_DIR / vid).resolve()
    if voice_dir.parent != models_root:
        return None
    meta_path = voice_dir / "voice.json"
    if not meta_path.is_file():
        return None
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
        return _resolve_voice_meta(voice_dir, raw)
    except (OSError, ValueError):
        return None


def list_voices() -> list[dict[str, Any]]:
    if not MODELS_DIR.is_dir():
        return []
    voices: list[dict[str, Any]] = []
    for meta_path in sorted(MODELS_DIR.glob("*/voice.json"), reverse=True):
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
            resolved = _resolve_voice_meta(meta_path.parent.resolve(), raw)
            if resolved is not None:
                voices.append(resolved)
        except (OSError, ValueError):
            continue
    return voices


def _safe_voice_dir(voice_id: str | None) -> Path | None:
    if not voice_id:
        return None
    vid = str(voice_id)
    if "/" in vid or "\\" in vid or ".." in vid:
        return None
    models_root = MODELS_DIR.resolve()
    voice_dir = (MODELS_DIR / vid).resolve()
    if voice_dir.parent != models_root:
        return None
    return voice_dir


def rename_voice(voice_id: str, new_name: str) -> dict[str, Any]:
    cleaned = str(new_name or "").strip()
    if not (1 <= len(cleaned) <= 30):
        raise ValueError("목소리 이름은 1~30자로 입력해 주세요.")
    voice_dir = _safe_voice_dir(voice_id)
    if voice_dir is None:
        raise ValueError("선택한 목소리 모델을 찾을 수 없어요.")
    meta_path = voice_dir / "voice.json"
    if not meta_path.is_file():
        raise ValueError("선택한 목소리 모델을 찾을 수 없어요.")
    raw = json.loads(meta_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("목소리 메타데이터가 손상됐어요.")
    raw["name"] = cleaned
    tmp_path = voice_dir / f".voice.json.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, meta_path)
    resolved = load_voice(voice_id)
    if resolved is None:
        raise ValueError("목소리 파일을 찾을 수 없어요.")
    return resolved


def delete_voice(voice_id: str) -> bool:
    voice_dir = _safe_voice_dir(voice_id)
    if voice_dir is None or not voice_dir.is_dir():
        return False
    shutil.rmtree(voice_dir)
    return True


def detect_text_lang(text: str) -> str:
    return "auto" if _JA_ZH_RE.search(text) else "ko"


def _write_infer_yaml(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        "custom:\n"
        f"  bert_base_path: {BASE_BERT}\n"
        f"  cnhuhbert_base_path: {BASE_HUBERT}\n"
        "  device: cuda\n"
        "  is_half: true\n"
        f"  t2s_weights_path: {BASE_S1}\n"
        "  version: v2Pro\n"
        f"  vits_weights_path: {BASE_S2G}\n"
    )
    path.write_text(content, encoding="utf-8")
    return path


class GsvServer:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = "stopped"
        self._error: str | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._log_file: Any | None = None
        self._start_thread: threading.Thread | None = None
        self._gen = 0
        self._active_voice_provider: Any | None = None
        self._warmup_ref_provider: Any | None = None
        self._applied_voice_id: str | None = None
        self._infer_lock = threading.Lock()
        self._resp_lock = threading.Lock()
        self._active_resp: Any | None = None
        self._stream_aborted = False
        self._last_ref: tuple[str, int] | None = None
        self._port: int = GSV_PORT
        self._token: str = ""

    @property
    def base_url(self) -> str:
        return f"http://{GSV_HOST}:{self._port}"

    def _auth_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"X-Planeta-Token": self._token} if self._token else {}
        if extra:
            headers.update(extra)
        return headers

    def set_voice_provider(self, fn: Any) -> None:
        self._active_voice_provider = fn

    def set_warmup_ref_provider(self, fn: Any) -> None:
        self._warmup_ref_provider = fn

    @property
    def state(self) -> str:
        with self._lock:
            if self._state == "ready" and self._proc is not None and self._proc.poll() is not None:
                self._state = "error"
                self._error = f"음성 엔진 서버가 종료됐어요(코드 {self._proc.returncode})."
            return self._state

    @property
    def error(self) -> str | None:
        with self._lock:
            return self._error

    def start(self) -> None:
        if not is_installed():
            with self._lock:
                self._state = "stopped"
                self._error = None
            return
        with self._lock:
            if self._state == "starting":
                return
            if self._state == "ready" and self._proc is not None and self._proc.poll() is None:
                return
            self._port = _pick_ephemeral_port()
            self._token = secrets.token_urlsafe(32)
            self._gen += 1
            gen = self._gen
            self._state = "starting"
            self._error = None
            self._last_ref = None
            t = threading.Thread(target=self._run_start, args=(gen,), daemon=True, name="gsv-server-start")
            self._start_thread = t
            t.start()

    def _run_start(self, gen: int) -> None:
        proc: subprocess.Popen[str] | None = None
        log_file: Any | None = None
        try:
            yaml_path = _write_infer_yaml(ENGINE_DATA_DIR / "tts_infer.yaml")
            log_path = LOGS_DIR / "engine.log"
            worker_path = Path(__file__).resolve().parent / "gsv_worker.py"
            proc, log_file = spawn(
                [
                    str(ENGINE_PYTHON),
                    "-s",
                    str(worker_path),
                    "-a",
                    GSV_HOST,
                    "-p",
                    str(self._port),
                    "-c",
                    str(yaml_path),
                ],
                cwd=PKG_DIR,
                log_path=log_path,
                env={"PLANETA_GSV_TOKEN": self._token},
            )
            with self._lock:
                if self._gen != gen:
                    stale = True
                else:
                    self._proc = proc
                    self._log_file = log_file
                    stale = False
            if stale:
                terminate_tree(proc)
                if log_file is not None:
                    try:
                        log_file.close()
                    except Exception:
                        pass
                return

            deadline = time.monotonic() + 180.0
            while time.monotonic() < deadline:
                with self._lock:
                    if self._gen != gen:
                        return
                if proc.poll() is not None:
                    raise GsvError(
                        f"음성 엔진 서버가 종료됐어요(코드 {proc.returncode}). 로그: {_rel_log_path(log_path)}"
                    )
                if self._ping():
                    break
                time.sleep(0.6)
            else:
                raise GsvError(f"음성 엔진 서버 응답 시간이 초과됐어요. 로그: {_rel_log_path(log_path)}")

            with self._lock:
                if self._gen != gen:
                    return
                self._applied_voice_id = None

            # Apply saved voice and warmup while still in "starting" state so callers don't race.
            if self._active_voice_provider is not None:
                vid = self._active_voice_provider()
                if vid:
                    voice = load_voice(vid)
                    if voice:
                        try:
                            with self._infer_lock:
                                self._set_voice_http(voice)
                        except GsvError as exc:
                            print(f"[안내] 저장된 목소리 적용 실패(기본 모델 사용): {exc}")

            with self._lock:
                if self._gen != gen:
                    return
            if self._warmup_ref_provider is not None:
                try:
                    ref_info = self._warmup_ref_provider()
                    if ref_info:
                        ref_path, prompt_text = ref_info
                        if ref_path is not None:
                            with self._infer_lock:
                                for _ in self._stream_http("안녕하세요.", 1.0, ref_path, prompt_text):
                                    pass
                except Exception as exc:
                    print(f"[안내] 엔진 워밍업 건너뜀: {exc}")

            with self._lock:
                if self._gen != gen:
                    return
                if proc.poll() is not None:
                    raise GsvError(f"음성 엔진 서버가 종료됐어요(코드 {proc.returncode}). 로그: {_rel_log_path(log_path)}")
                self._state = "ready"
        except Exception as exc:
            is_current = False
            with self._lock:
                if self._gen == gen:
                    self._state = "error"
                    self._error = str(exc)
                    is_current = True
            if is_current:
                self._terminate_proc()
            elif proc is not None:
                terminate_tree(proc)
                if log_file is not None:
                    try:
                        log_file.close()
                    except Exception:
                        pass

    def _ping(self) -> bool:
        try:
            req = urllib.request.Request(f"{self.base_url}/openapi.json", headers=self._auth_headers())
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _terminate_proc(self) -> None:
        with self._lock:
            proc = self._proc
            log_file = self._log_file
            self._proc = None
            self._log_file = None
        if proc is not None:
            terminate_tree(proc)
        if log_file is not None:
            try:
                log_file.close()
            except Exception:
                pass

    def stop(self) -> None:
        self.close_stream()
        with self._lock:
            self._gen += 1
            self._state = "stopped"
            self._applied_voice_id = None
            self._last_ref = None
        self._terminate_proc()

    def wait_ready(self, timeout: float = 180.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            st = self.state
            if st == "ready":
                return True
            if st == "error":
                return False
            time.sleep(0.3)
        return False

    def _set_voice_http(self, voice: dict[str, Any] | None) -> None:
        if voice is None:
            gpt_path = BASE_S1
            sovits_path = BASE_S2G
            vid = None
        else:
            gpt_path = str(voice["gpt_path"])
            sovits_path = str(voice["sovits_path"])
            vid = str(voice["id"])

        for endpoint, path in (
            ("/set_gpt_weights", gpt_path),
            ("/set_sovits_weights", sovits_path),
        ):
            qs = urllib.parse.urlencode({"weights_path": path})
            try:
                req = urllib.request.Request(
                    f"{self.base_url}{endpoint}?{qs}",
                    headers=self._auth_headers(),
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    if resp.status != 200:
                        raise GsvError(f"모델 전환 실패 ({endpoint}): HTTP {resp.status}")
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")
                raise GsvError(f"모델 전환 실패 ({endpoint}): {body}") from exc
            except Exception as exc:
                raise GsvError(f"모델 전환 중 오류가 발생했어요: {exc}") from exc

        with self._lock:
            self._applied_voice_id = vid

    def set_voice(self, voice: dict[str, Any] | None) -> None:
        if self.state != "ready":
            raise GsvError("음성 엔진 서버가 준비되지 않았어요.")
        with self._infer_lock:
            self._set_voice_http(voice)

    def close_stream(self) -> None:
        with self._resp_lock:
            self._stream_aborted = True
            resp = self._active_resp
            self._active_resp = None
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass

    def _ensure_ref_fresh(self, ref_path: Path) -> None:
        resolved = str(ref_path.resolve())
        try:
            mtime_ns = ref_path.stat().st_mtime_ns
        except OSError:
            return
        if self._last_ref is not None and self._last_ref[0] == resolved and self._last_ref[1] != mtime_ns:
            qs = urllib.parse.urlencode({"refer_audio_path": resolved})
            try:
                req = urllib.request.Request(
                    f"{self.base_url}/set_refer_audio?{qs}",
                    headers=self._auth_headers(),
                )
                with urllib.request.urlopen(req, timeout=30) as resp:
                    if resp.status != 200:
                        raise GsvError(f"참조 오디오 갱신 실패: HTTP {resp.status}")
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")
                raise GsvError(f"참조 오디오 갱신 실패: {body}") from exc
            except GsvError:
                raise
            except Exception as exc:
                raise GsvError(f"참조 오디오 갱신 중 오류가 발생했어요: {exc}") from exc
        self._last_ref = (resolved, mtime_ns)

    def _stream_http(
        self,
        text: str,
        speed: float,
        ref_path: Path,
        prompt_text: str,
    ) -> Iterator[np.ndarray]:
        self._ensure_ref_fresh(ref_path)

        payload = {
            "text": text,
            "text_lang": detect_text_lang(text),
            "ref_audio_path": str(ref_path.resolve()),
            "prompt_text": prompt_text,
            "prompt_lang": "ko",
            "speed_factor": float(speed),
            "text_split_method": "cut5",
            "streaming_mode": 2,
            "media_type": "raw",
            "parallel_infer": False,
        }
        req = urllib.request.Request(
            f"{self.base_url}/tts",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=self._auth_headers({"Content-Type": "application/json"}),
            method="POST",
        )
        with self._resp_lock:
            self._stream_aborted = False
        try:
            resp = urllib.request.urlopen(req, timeout=90)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise GsvError(f"음성 생성 실패: {body}") from exc
        except Exception as exc:
            raise GsvError(f"음성 엔진에 연결하지 못했어요: {exc}") from exc

        with self._resp_lock:
            if self._stream_aborted:
                try:
                    resp.close()
                except Exception:
                    pass
                return
            self._active_resp = resp

        carry = b""
        yielded = False
        try:
            while True:
                chunk = resp.read(8192)
                if not chunk:
                    break
                data = carry + chunk
                even = len(data) - (len(data) % 2)
                carry = data[even:]
                if even > 0:
                    pcm = np.frombuffer(data[:even], dtype="<i2").astype(np.float32) / 32768.0
                    yielded = True
                    yield pcm
        except Exception as exc:
            with self._resp_lock:
                aborted = self._stream_aborted
            if aborted:
                return
            raise GsvError(f"음성 스트리밍 오류: {exc}") from exc
        finally:
            with self._resp_lock:
                if self._active_resp is resp:
                    self._active_resp = None
            try:
                resp.close()
            except Exception:
                pass

        with self._resp_lock:
            aborted = self._stream_aborted
        if not yielded and not aborted:
            raise GsvError("음성 엔진이 오디오를 생성하지 못했어요. 참조 클립(3~10초)이나 로그를 확인해 주세요.")

    def stream(
        self,
        text: str,
        speed: float,
        ref_path: Path,
        prompt_text: str,
    ) -> Iterator[np.ndarray]:
        if self.state != "ready":
            raise GsvError("음성 엔진 서버가 준비되지 않았어요.")
        with self._infer_lock:
            yield from self._stream_http(text, speed, ref_path, prompt_text)

    def preview_stream(
        self,
        voice: dict[str, Any],
        orig_voice: dict[str, Any] | None,
        text: str,
        speed: float,
        ref_path: Path,
        prompt_text: str,
    ) -> list[np.ndarray]:
        if self.state != "ready":
            raise GsvError("음성 엔진 서버가 준비되지 않았어요.")
        with self._infer_lock:
            self._set_voice_http(voice)
            try:
                return list(self._stream_http(text, speed, ref_path, prompt_text))
            finally:
                try:
                    self._set_voice_http(orig_voice)
                except Exception:
                    pass


server = GsvServer()
