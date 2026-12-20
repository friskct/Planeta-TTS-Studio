from __future__ import annotations

import asyncio
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import broadcast, dictionary, gpu, gsv_engine, trainer as trainer_mod
from app.broadcast import broadcaster, list_output_devices
from app.trainer import trainer
from app.recorder import (
    RecorderConflict,
    RecorderError,
    list_input_devices,
    load_progress,
    recorder,
    update_progress as update_rec_progress,
)

mimetypes.add_type("application/javascript", ".js")

STATIC_DIR = Path(__file__).resolve().parent / "static"


class DeviceSelectRequest(BaseModel):
    id: int


class ProgressUpdateRequest(BaseModel):
    current_index: int = Field(ge=0)


class RecordStartRequest(BaseModel):
    sentence_id: str


class SpeakRequest(BaseModel):
    text: str


class BroadcastSettingsRequest(BaseModel):
    output_device_id: Optional[int] = None
    monitor_enabled: Optional[bool] = None
    monitor_volume: Optional[float] = None
    overlay_audio: Optional[bool] = None
    speed: Optional[float] = None
    emotion: Optional[int] = None
    always_on_top: Optional[bool] = None
    quick_phrases: Optional[list[str]] = None
    overlay_style: Optional[dict[str, Any]] = None
    hotkeys: Optional[dict[str, str]] = None


class DictSaveRequest(BaseModel):
    entries: list[dict[str, Any]]


class DictPreviewRequest(BaseModel):
    text: str


class TrainStartRequest(BaseModel):
    name: str
    sovits_epochs: Optional[int] = None
    gpt_epochs: Optional[int] = None
    batch_size: Optional[int] = None


class VoiceIdRequest(BaseModel):
    voice_id: Optional[str] = None


class VoiceRenameRequest(BaseModel):
    name: str


@asynccontextmanager
async def lifespan(app: FastAPI):
    loop = asyncio.get_running_loop()
    broadcast.hub.attach_loop(loop)
    broadcast.state_hub.attach_loop(loop)
    broadcaster.start()
    recorder.open_initial()
    if gsv_engine.is_installed():
        gsv_engine.server.start()
    try:
        yield
    finally:
        trainer.stop(shutdown=True)
        broadcaster.stop()
        gsv_engine.server.stop()
        recorder.close()


app = FastAPI(title="Planeta TTS Studio", lifespan=lifespan)

_ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
_STATE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_CSP_APP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "media-src 'self' blob:; "
    "connect-src 'self' ws: wss:; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)
_CSP_OVERLAY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "media-src 'self' blob:; "
    "connect-src 'self' ws: wss:; "
    "base-uri 'self'"
)


def _strip_port(host: str) -> str:
    h = host.strip().lower()
    if h.startswith("["):
        end = h.find("]")
        return h[1:end] if end > 0 else h
    return h.split(":", 1)[0]


def _is_allowed_host(host: str | None, client_host: str | None) -> bool:
    if not host:
        return False
    bare = _strip_port(host)
    if bare in _ALLOWED_HOSTS:
        return True
    # Allow Starlette TestClient default host in automated tests only.
    if client_host == "testclient" and bare == "testserver":
        return True
    return False


def _is_allowed_origin(origin: str | None, sec_fetch_site: str | None) -> bool:
    if (sec_fetch_site or "").strip().lower() == "cross-site":
        return False
    if not origin:
        return True
    parsed = urlparse(origin)
    return parsed.scheme in ("http", "https") and (parsed.hostname or "").lower() in _ALLOWED_HOSTS


async def _authorize_ws(websocket: WebSocket) -> bool:
    host = websocket.headers.get("host")
    origin = websocket.headers.get("origin")
    fetch_site = websocket.headers.get("sec-fetch-site")
    client_host = websocket.client.host if websocket.client else None
    if not _is_allowed_host(host, client_host) or not _is_allowed_origin(origin, fetch_site):
        await websocket.close(code=1008)
        return False
    return True


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    host = request.headers.get("host")
    client_host = request.client.host if request.client else None
    if not _is_allowed_host(host, client_host):
        return JSONResponse(status_code=403, content={"detail": "허용되지 않은 Host 요청이에요."})

    if request.method in _STATE_METHODS or request.url.path.startswith("/api/"):
        origin = request.headers.get("origin")
        fetch_site = request.headers.get("sec-fetch-site")
        if not _is_allowed_origin(origin, fetch_site):
            return JSONResponse(status_code=403, content={"detail": "외부 출처 요청은 차단됐어요."})

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    csp = _CSP_OVERLAY if request.url.path == "/overlay" else _CSP_APP
    response.headers.setdefault("Content-Security-Policy", csp)
    return response


@app.get("/api/diagnostics")
async def get_diagnostics() -> dict[str, Any]:
    return await run_in_threadpool(gpu.diagnose)


@app.get("/api/script")
async def get_script() -> dict[str, Any]:
    return recorder.script


@app.get("/api/devices/input")
async def get_input_devices() -> dict[str, Any]:
    return {
        "devices": list_input_devices(),
        "selected_id": recorder.selected_id,
        "error": recorder.last_error,
    }


@app.post("/api/devices/refresh")
async def refresh_audio_devices() -> dict[str, Any]:
    await run_in_threadpool(recorder.refresh_devices, broadcaster.is_playing)
    settings = broadcaster.state()["settings"]
    return {
        "ok": True,
        "input_devices": list_input_devices(),
        "selected_input_id": recorder.selected_id,
        "input_error": recorder.last_error,
        "output_devices": list_output_devices(),
        "selected_output_name": settings.get("output_device_name"),
    }


@app.post("/api/devices/input")
async def select_input_device(req: DeviceSelectRequest) -> dict[str, Any]:
    try:
        await run_in_threadpool(recorder.open, req.id)
    except RecorderError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "ok": True,
        "selected_id": recorder.selected_id,
        "devices": list_input_devices(),
    }


@app.get("/api/progress")
async def get_progress() -> dict[str, Any]:
    prog = load_progress(recorder.data_dir)
    max_idx = max(len(recorder.script["sentences"]) - 1, 0)
    prog["current_index"] = min(max(int(prog.get("current_index", 0)), 0), max_idx)
    return prog


@app.post("/api/progress")
async def update_progress(req: ProgressUpdateRequest) -> dict[str, Any]:
    max_idx = len(recorder.script["sentences"]) - 1
    if req.current_index > max_idx:
        raise HTTPException(status_code=422, detail=f"current_index must be between 0 and {max_idx}")
    return update_rec_progress(lambda p: p.__setitem__("current_index", req.current_index), recorder.data_dir)


@app.post("/api/record/start")
async def start_recording(req: RecordStartRequest) -> dict[str, Any]:
    try:
        recorder.start(req.sentence_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RecorderConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "sentence_id": req.sentence_id}


@app.post("/api/record/stop")
async def stop_recording() -> dict[str, Any]:
    try:
        return await run_in_threadpool(recorder.stop)
    except RecorderConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/record/audio/{sentence_id}")
async def get_recorded_audio(sentence_id: str) -> FileResponse:
    if sentence_id not in recorder.sentences_by_id:
        raise HTTPException(status_code=404, detail="존재하지 않는 문장 ID예요.")
    wav_path = recorder.get_wav_path(sentence_id)
    if wav_path is None:
        raise HTTPException(status_code=404, detail="녹음 파일이 없어요.")
    return FileResponse(path=str(wav_path), media_type="audio/wav", filename=f"{sentence_id}.wav")


@app.delete("/api/record/audio/{sentence_id}")
async def delete_recorded_audio(sentence_id: str) -> dict[str, Any]:
    try:
        return await run_in_threadpool(recorder.delete_recording, sentence_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RecorderConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/record/purge-training-wavs")
async def purge_training_wavs_endpoint() -> dict[str, Any]:
    if trainer.status()["running"]:
        raise HTTPException(status_code=409, detail="학습 중에는 원본 녹음을 정리할 수 없어요.")
    try:
        return await run_in_threadpool(recorder.purge_training_wavs)
    except RecorderConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.websocket("/ws/level")
async def ws_level(websocket: WebSocket) -> None:
    if not await _authorize_ws(websocket):
        return
    await websocket.accept()
    try:
        while True:
            await websocket.send_json(recorder.read_level())
            await asyncio.sleep(1 / 15)
    except (WebSocketDisconnect, RuntimeError):
        return


@app.get("/overlay")
async def get_overlay() -> FileResponse:
    return FileResponse(path=str(STATIC_DIR / "overlay.html"), media_type="text/html")


@app.websocket("/ws/overlay")
async def ws_overlay(websocket: WebSocket) -> None:
    if not await _authorize_ws(websocket):
        return
    await websocket.accept()
    broadcast.hub.add(websocket)
    broadcaster.notify_state()
    try:
        style = broadcaster.state()["settings"]["overlay_style"]
        await websocket.send_json({"type": "style", "style": style, "initial": True})
        while True:
            await websocket.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        return
    finally:
        broadcast.hub.remove(websocket)
        broadcaster.notify_state()


@app.websocket("/ws/broadcast")
async def ws_broadcast(websocket: WebSocket) -> None:
    if not await _authorize_ws(websocket):
        return
    await websocket.accept()
    broadcast.state_hub.add(websocket)
    try:
        await websocket.send_json({"type": "state", "data": broadcaster.state()})
        while True:
            await websocket.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        return
    finally:
        broadcast.state_hub.remove(websocket)


@app.get("/api/broadcast/state")
async def get_broadcast_state() -> dict[str, Any]:
    return broadcaster.state()


@app.post("/api/broadcast/speak")
async def speak_text(req: SpeakRequest) -> dict[str, Any]:
    try:
        item = broadcaster.speak(req.text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ok": True, "item": item}


@app.post("/api/broadcast/stop")
async def stop_speaking() -> dict[str, Any]:
    broadcaster.stop()
    return {"ok": True}


@app.post("/api/broadcast/settings")
async def update_broadcast_settings(req: BroadcastSettingsRequest) -> dict[str, Any]:
    partial = req.model_dump(exclude_unset=True)
    try:
        saved = broadcaster.update_settings(partial)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ok": True, "settings": saved}


@app.get("/api/devices/output")
async def get_output_devices() -> dict[str, Any]:
    devices = list_output_devices()
    settings = broadcaster.state()["settings"]
    return {
        "devices": devices,
        "selected_name": settings.get("output_device_name"),
    }


@app.get("/api/dict")
async def get_dictionary() -> dict[str, Any]:
    return {"entries": dictionary.load(broadcaster.dict_path)}


@app.put("/api/dict")
async def put_dictionary(req: DictSaveRequest) -> dict[str, Any]:
    try:
        saved = dictionary.save(req.entries, broadcaster.dict_path)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ok": True, "entries": saved}


@app.post("/api/dict/preview")
async def preview_dictionary(req: DictPreviewRequest) -> dict[str, Any]:
    entries = dictionary.load(broadcaster.dict_path)
    return {"converted": dictionary.apply(req.text, entries)}


@app.get("/api/train/status")
async def get_train_status() -> dict[str, Any]:
    summary = await run_in_threadpool(trainer_mod.data_summary)
    diag = await run_in_threadpool(gpu.diagnose)
    gpu_error = next((c["message"] for c in diag.get("checks", []) if c.get("level") == "error"), None)
    st = trainer.status()
    bc_settings = broadcaster.state()["settings"]
    active_voice = gsv_engine.public_voice_meta(gsv_engine.load_voice(bc_settings.get("active_voice")))
    voices = [v for v in (gsv_engine.public_voice_meta(raw) for raw in gsv_engine.list_voices()) if v is not None]
    return {
        **st,
        "data": summary,
        "gpu_error": gpu_error,
        "engine": {
            "installed": gsv_engine.is_installed(),
            "state": gsv_engine.server.state,
            "error": gsv_engine.server.error,
        },
        "active_voice": active_voice,
        "voices": voices,
    }


@app.post("/api/train/start")
async def start_training(req: TrainStartRequest) -> dict[str, Any]:
    try:
        return trainer.start(
            name=req.name,
            sovits_epochs=req.sovits_epochs,
            gpt_epochs=req.gpt_epochs,
            batch_size=req.batch_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/train/stop")
async def stop_training() -> dict[str, Any]:
    return await run_in_threadpool(trainer.stop)


@app.post("/api/train/preview")
async def preview_trained_voice(req: VoiceIdRequest) -> Response:
    if not req.voice_id:
        raise HTTPException(status_code=422, detail="voice_id가 필요해요.")
    active_id = broadcaster.state()["settings"].get("active_voice")
    try:
        wav_bytes = await run_in_threadpool(trainer.preview, req.voice_id, active_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return Response(content=wav_bytes, media_type="audio/wav")


def _restart_gsv() -> None:
    gsv_engine.server.stop()
    gsv_engine.server.start()


@app.post("/api/engine/restart")
async def restart_engine() -> dict[str, Any]:
    if trainer.status()["running"]:
        raise HTTPException(status_code=409, detail="학습 중에는 엔진을 재시작할 수 없어요.")
    await run_in_threadpool(_restart_gsv)
    return {"ok": True, "state": gsv_engine.server.state}


@app.post("/api/voices/activate")
async def activate_voice(req: VoiceIdRequest) -> dict[str, Any]:
    try:
        saved = await run_in_threadpool(broadcaster.activate_voice, req.voice_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except gsv_engine.GsvError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "ok": True,
        "settings": saved,
        "active_voice": gsv_engine.public_voice_meta(gsv_engine.load_voice(saved.get("active_voice"))),
    }


@app.patch("/api/voices/{voice_id}")
async def rename_voice_endpoint(voice_id: str, req: VoiceRenameRequest) -> dict[str, Any]:
    try:
        voice = await run_in_threadpool(gsv_engine.rename_voice, voice_id, req.name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    broadcaster.notify_state()
    return {"ok": True, "voice": gsv_engine.public_voice_meta(voice)}


@app.delete("/api/voices/{voice_id}")
async def delete_voice_endpoint(voice_id: str) -> dict[str, Any]:
    if trainer.status()["running"]:
        raise HTTPException(status_code=409, detail="학습 중에는 목소리 모델을 삭제할 수 없어요.")
    try:
        deleted = await run_in_threadpool(broadcaster.delete_voice, voice_id)
    except gsv_engine.GsvError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="선택한 목소리 모델을 찾을 수 없어요.")
    return {"ok": True, "deleted_id": voice_id}


# Must be mounted last so API routes take precedence.
app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
