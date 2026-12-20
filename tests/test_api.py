from fastapi.testclient import TestClient

from app.broadcast import broadcaster
from app.server import app

client = TestClient(app)


def test_index_served():
    res = client.get("/")
    assert res.status_code == 200
    assert "Planeta TTS Studio" in res.text


def test_script_endpoint():
    res = client.get("/api/script")
    assert res.status_code == 200
    assert len(res.json()["sentences"]) == 200


def test_audio_rejects_invalid_and_traversal():
    assert client.get("/api/record/audio/nonexistent_id").status_code == 404
    res = client.get("/api/record/audio/..%5Cpyproject.toml")
    assert res.status_code in (404, 422)


def test_progress_validation():
    assert client.post("/api/progress", json={"current_index": -1}).status_code == 422
    assert client.post("/api/progress", json={"current_index": 200}).status_code == 422


def test_overlay_served():
    res = client.get("/overlay")
    assert res.status_code == 200
    assert "ws/overlay" in res.text


def test_speak_rejects_empty():
    assert client.post("/api/broadcast/speak", json={"text": "   "}).status_code == 422


def test_dict_rejects_duplicate(tmp_path, monkeypatch):
    monkeypatch.setattr(broadcaster, "dict_path", tmp_path / "dictionary.json")
    res = client.put(
        "/api/dict",
        json={"entries": [{"src": "OBS", "dst": "오비에스"}, {"src": "OBS", "dst": "옵스"}]},
    )
    assert res.status_code == 422


def test_output_devices_endpoint():
    res = client.get("/api/devices/output")
    assert res.status_code == 200
    assert "devices" in res.json()


def test_engine_setup_size_mismatch_raises(tmp_path, monkeypatch):
    import io
    from app import engine_setup

    class FakeResp(io.BytesIO):
        status = 200
        headers = {"Content-Length": "10"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(engine_setup.urllib.request, "urlopen", lambda req, timeout=60: FakeResp(b"12345"))
    import pytest

    with pytest.raises(OSError, match="크기 불일치"):
        engine_setup._download_resumable("http://example.invalid/file", tmp_path / "f.part", 10)


def test_engine_restart_rejects_while_training(monkeypatch):
    from app.trainer import trainer

    monkeypatch.setattr(trainer, "status", lambda: {"running": True})
    res = client.post("/api/engine/restart")
    assert res.status_code == 409


def test_validate_install_path():
    from pathlib import Path
    from app.engine_setup import validate_install_path

    assert validate_install_path(Path(r"C:\Planeta-TTS-Studio")) is None
    assert validate_install_path(Path(r"C:\Users\홍길동\Planeta")) is not None
    assert validate_install_path(Path(r"C:\Program Files\Planeta")) is not None
    assert validate_install_path(Path(r"C:\Planeta&Test")) is not None
    assert validate_install_path(Path(r"C:\Planeta'Test")) is not None


def test_required_free_bytes(tmp_path, monkeypatch):
    from pathlib import Path
    from app import engine_setup

    assert engine_setup.required_free_bytes(tmp_path) == engine_setup.MIN_FREE_BYTES

    part = tmp_path / f"{engine_setup.ARCHIVE}.part"
    part.write_bytes(b"x")
    real_stat = Path.stat

    def fake_stat_part(self, *args, **kwargs):
        st = real_stat(self, *args, **kwargs)
        if self == part:
            return type("S", (), {"st_size": 5 * 1024**3, "st_mode": st.st_mode})()
        return st

    monkeypatch.setattr(Path, "stat", fake_stat_part)
    assert engine_setup.required_free_bytes(tmp_path) == 20 * 1024**3
    part.unlink()

    archive = tmp_path / engine_setup.ARCHIVE
    archive.write_bytes(b"x")

    def fake_stat_arch(self, *args, **kwargs):
        st = real_stat(self, *args, **kwargs)
        if self == archive:
            return type("S", (), {"st_size": 10 * 1024**3, "st_mode": st.st_mode})()
        return st

    monkeypatch.setattr(Path, "stat", fake_stat_arch)
    assert engine_setup.required_free_bytes(tmp_path) == engine_setup.MIN_EXTRACT_FREE_BYTES


def test_engine_setup_rechecks_corrupt_archive_and_deletes_on_extract_fail(tmp_path, monkeypatch):
    from app import engine_setup

    root = tmp_path / "Planeta"
    engine_dir = root / "engine"
    dl_dir = engine_dir / "download"
    pkg_dir = engine_dir / "GPT-SoVITS"
    dl_dir.mkdir(parents=True)
    archive = dl_dir / engine_setup.ARCHIVE
    archive.write_bytes(b"corrupt")

    monkeypatch.setattr(engine_setup, "ROOT_DIR", root)
    monkeypatch.setattr(engine_setup, "ENGINE_DIR", engine_dir)
    monkeypatch.setattr(engine_setup, "DOWNLOAD_DIR", dl_dir)
    monkeypatch.setattr(engine_setup, "PKG_DIR", pkg_dir)
    monkeypatch.setattr(engine_setup, "MARKER", pkg_dir / ".planeta_ok")
    monkeypatch.setattr(engine_setup, "EXTRACT_DIR", engine_dir / "_extract")
    monkeypatch.setattr(engine_setup, "is_installed", lambda: False)
    monkeypatch.setattr(engine_setup.shutil, "disk_usage", lambda _: type("U", (), {"free": 50 * 1024**3})())

    good_bytes = b"good-archive"
    import hashlib
    good_sha = hashlib.sha256(good_bytes).hexdigest()
    monkeypatch.setattr(engine_setup, "ARCHIVE_SIZE", len(good_bytes))
    monkeypatch.setattr(engine_setup, "ARCHIVE_SHA256", good_sha)
    monkeypatch.setattr(engine_setup, "_fetch_meta", lambda: (len(good_bytes), good_sha))

    redownloaded = []

    def fake_download(url, dest, expected_size):
        redownloaded.append(True)
        dest.write_bytes(good_bytes)
        return len(good_bytes)

    monkeypatch.setattr(engine_setup, "_download_resumable", fake_download)
    monkeypatch.setattr(engine_setup, "_ensure_7zr", lambda: root / "7zr.exe")

    def fake_extract(arch, sevenzr):
        raise RuntimeError("7zr 실패")

    monkeypatch.setattr(engine_setup, "_extract", fake_extract)

    rc = engine_setup.main()
    assert rc == 1
    assert redownloaded == [True]
    assert not archive.exists()


def test_device_refresh_skipped_while_playing(monkeypatch):
    import app.recorder as rec_mod

    called = []
    monkeypatch.setattr(rec_mod.sd, "_terminate", lambda: called.append("terminate"))
    monkeypatch.setattr(rec_mod.sd, "_initialize", lambda: called.append("init"))
    monkeypatch.setattr(broadcaster, "is_playing", lambda: True)

    res_get_in = client.get("/api/devices/input?refresh=1")
    res_get_out = client.get("/api/devices/output?refresh=1")
    res_post = client.post("/api/devices/refresh")
    assert res_get_in.status_code == 200
    assert res_get_out.status_code == 200
    assert res_post.status_code == 200
    assert called == []


def test_get_api_blocks_cross_origin_and_sets_corp():
    r_ok = client.get("/api/devices/input", headers={"host": "127.0.0.1:8780"})
    assert r_ok.status_code == 200
    assert r_ok.headers.get("cross-origin-resource-policy") == "same-origin"

    r_site = client.get(
        "/api/record/audio/emo_calm",
        headers={"host": "127.0.0.1:8780", "sec-fetch-site": "cross-site"},
    )
    assert r_site.status_code == 403

    r_origin = client.get(
        "/api/devices/input",
        headers={"host": "127.0.0.1:8780", "origin": "https://evil.example"},
    )
    assert r_origin.status_code == 403


def test_api_does_not_expose_voice_absolute_paths(tmp_path, monkeypatch):
    import json
    from app import gsv_engine

    monkeypatch.setattr(gsv_engine, "MODELS_DIR", tmp_path)
    vdir = tmp_path / "v_pub"
    vdir.mkdir()
    (vdir / "g.ckpt").write_bytes(b"g")
    (vdir / "s.pth").write_bytes(b"s")
    (vdir / "voice.json").write_text(
        json.dumps({"id": "v_pub", "name": "공개확인", "gpt_path": "g.ckpt", "sovits_path": "s.pth"}),
        encoding="utf-8",
    )
    res = client.get("/api/train/status")
    assert res.status_code == 200
    voices = res.json()["voices"]
    assert voices == [{"id": "v_pub", "name": "공개확인", "created": None}]


def test_purge_training_wavs_endpoint(tmp_path, monkeypatch):
    import numpy as np
    from app.recorder import SAMPLE_RATE, recorder, save_progress, save_wav
    from app.trainer import trainer

    monkeypatch.setattr(recorder, "data_dir", tmp_path)
    monkeypatch.setattr(trainer, "status", lambda: {"running": False})
    wavs = tmp_path / "wavs"
    save_wav(wavs / "emo_calm.wav", np.zeros(SAMPLE_RATE * 4, dtype=np.float32), SAMPLE_RATE)
    save_wav(wavs / "ko_001.wav", np.zeros(SAMPLE_RATE * 2, dtype=np.float32), SAMPLE_RATE)
    save_progress({"current_index": 0, "done": ["emo_calm", "ko_001"], "device_name": None}, tmp_path)

    res = client.post("/api/record/purge-training-wavs")
    assert res.status_code == 200
    body = res.json()
    assert body["deleted_count"] == 1
    assert body["kept_count"] == 1
    assert body["done"] == ["emo_calm"]
    assert (wavs / "emo_calm.wav").is_file()
    assert not (wavs / "ko_001.wav").exists()


def test_es_module_js_served_with_javascript_mime():
    res = client.get("/js/main.js")
    assert res.status_code == 200
    assert "javascript" in res.headers.get("content-type", "").lower()


def test_voice_rename_delete_and_record_delete_endpoints(tmp_path, monkeypatch):
    import json
    from app import gsv_engine
    from app.trainer import trainer

    monkeypatch.setattr(gsv_engine, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(trainer, "status", lambda: {"running": False})
    vdir = tmp_path / "v_api"
    vdir.mkdir()
    (vdir / "g.ckpt").write_bytes(b"g")
    (vdir / "s.pth").write_bytes(b"s")
    (vdir / "voice.json").write_text(
        json.dumps({"id": "v_api", "name": "원래", "gpt_path": "g.ckpt", "sovits_path": "s.pth"}),
        encoding="utf-8",
    )

    r_ren = client.patch("/api/voices/v_api", json={"name": "변경됨"})
    assert r_ren.status_code == 200
    assert r_ren.json()["voice"]["name"] == "변경됨"

    r_del = client.delete("/api/voices/v_api")
    assert r_del.status_code == 200
    assert not vdir.exists()

    assert client.delete("/api/record/audio/nonexistent_id").status_code == 404


def test_ws_broadcast_sends_initial_state():
    with client.websocket_connect("/ws/broadcast") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "state"
        assert "settings" in msg["data"]
        assert "overlay_clients" in msg["data"]


def test_parse_hotkey_and_confirm_close():
    from app import desktop, main as main_mod

    assert desktop.parse_hotkey("Ctrl+Alt+S") is not None
    assert desktop.parse_hotkey("Ctrl+Shift+F5") is not None
    assert desktop.parse_hotkey("S") is None
    assert desktop.parse_hotkey("Ctrl+INVALID") is None

    asked = []
    assert main_mod._confirm_close(False, False, False, ask_fn=lambda m, t: asked.append(m) or False) is True
    assert asked == []
    assert main_mod._confirm_close(True, False, False, ask_fn=lambda m, t: asked.append(m) or False) is False
    assert len(asked) == 1 and "학습" in asked[0]


def test_ws_overlay_sends_initial_style(tmp_path, monkeypatch):
    orig_path = broadcaster.settings_path
    orig_settings = dict(broadcaster._settings)
    monkeypatch.setattr(broadcaster, "settings_path", tmp_path / "settings.json")
    try:
        res = client.post("/api/broadcast/settings", json={"overlay_style": {"show_caption": False}})
        assert res.status_code == 200
        with client.websocket_connect("/ws/overlay") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "style"
            assert msg["initial"] is True
            assert msg["style"]["show_caption"] is False
    finally:
        broadcaster._settings = orig_settings
        broadcaster.settings_path = orig_path


def test_security_blocks_evil_host_and_cross_origin_post():
    r_ok = client.get("/", headers={"host": "127.0.0.1:8780"})
    assert r_ok.status_code == 200
    assert r_ok.headers.get("x-content-type-options") == "nosniff"
    assert "script-src 'self'" in r_ok.headers.get("content-security-policy", "")

    r_host = client.get("/", headers={"host": "evil.example:8780"})
    assert r_host.status_code == 403

    r_origin = client.post(
        "/api/broadcast/stop",
        headers={"host": "127.0.0.1:8780", "origin": "https://evil.example"},
    )
    assert r_origin.status_code == 403

    r_site = client.post(
        "/api/broadcast/stop",
        headers={"host": "127.0.0.1:8780", "sec-fetch-site": "cross-site"},
    )
    assert r_site.status_code == 403

    r_same = client.post(
        "/api/broadcast/stop",
        headers={"host": "127.0.0.1:8780", "origin": "http://127.0.0.1:8780"},
    )
    assert r_same.status_code == 200


def test_security_blocks_cross_origin_websocket():
    import pytest
    from starlette.websockets import WebSocketDisconnect

    for path in ("/ws/overlay", "/ws/broadcast", "/ws/level"):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(path, headers={"origin": "https://evil.example"}) as ws:
                ws.receive_text()


def test_ensure_7zr_rejects_bad_sha256(tmp_path, monkeypatch):
    import io
    import pytest
    from app import engine_setup

    class FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    tools = tmp_path / "tools"
    target = tools / "7zr.exe"
    monkeypatch.setattr(engine_setup, "TOOLS_DIR", tools)
    monkeypatch.setattr(engine_setup, "SEVENZR_PATH", target)
    monkeypatch.setattr(engine_setup.urllib.request, "urlopen", lambda req, timeout=30: FakeResp(b"tampered"))

    with pytest.raises(RuntimeError, match="무결성 검증 실패"):
        engine_setup._ensure_7zr()
    assert not target.exists()
