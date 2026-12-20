import numpy as np
import pytest

from app import gsv_engine
from app.recorder import SAMPLE_RATE, save_wav
from app.tts_engine import TestVoiceEngine


@pytest.mark.skipif(not gsv_engine.is_installed(), reason="GPT-SoVITS engine not installed")
def test_gsv_server_stream_roundtrip(tmp_path):
    engine = TestVoiceEngine()
    prompt_text = "안녕하세요 여러분, 오늘도 편안하게 쉬다가 갈 수 있는 방송이 되었으면 좋겠어요."
    audio, sr = engine.synthesize(prompt_text, 1.25, None)
    x_old = np.linspace(0.0, 1.0, len(audio), endpoint=False)
    dst_len = int(round(len(audio) * SAMPLE_RATE / sr))
    audio48 = np.interp(np.linspace(0.0, 1.0, dst_len, endpoint=False), x_old, audio).astype(np.float32)
    ref_wav = tmp_path / "emo_calm.wav"
    save_wav(ref_wav, audio48, SAMPLE_RATE)

    srv = gsv_engine.GsvServer()
    srv.start()
    try:
        assert srv.wait_ready(timeout=180.0), f"GSV server failed: {srv.error}"
        # Security checks: unauthenticated request & /control must be rejected with 403.
        import urllib.error
        import urllib.request

        with pytest.raises(urllib.error.HTTPError) as exc_no_tok:
            urllib.request.urlopen(f"{srv.base_url}/openapi.json", timeout=5)
        assert exc_no_tok.value.code == 403

        req_ctrl = urllib.request.Request(
            f"{srv.base_url}/control?command=exit",
            headers={"X-Planeta-Token": srv._token},
        )
        with pytest.raises(urllib.error.HTTPError) as exc_ctrl:
            urllib.request.urlopen(req_ctrl, timeout=5)
        assert exc_ctrl.value.code == 403

        chunks = list(srv.stream("안녕하세요, 실시간 스트리밍 테스트입니다.", 1.0, ref_wav, prompt_text))
        total_samples = sum(len(c) for c in chunks)
        duration = total_samples / gsv_engine.GSV_SR
        assert duration >= 0.3
    finally:
        srv.stop()


def test_load_voice_relative_and_traversal(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(gsv_engine, "MODELS_DIR", tmp_path)
    vdir = tmp_path / "voice_1"
    vdir.mkdir()
    (vdir / "g.ckpt").write_bytes(b"g")
    (vdir / "s.pth").write_bytes(b"s")
    (vdir / "voice.json").write_text(
        json.dumps({"id": "voice_1", "name": "테스트", "gpt_path": "g.ckpt", "sovits_path": "s.pth"}),
        encoding="utf-8",
    )

    loaded = gsv_engine.load_voice("voice_1")
    assert loaded is not None
    assert loaded["gpt_path"] == str((vdir / "g.ckpt").resolve())
    assert loaded["sovits_path"] == str((vdir / "s.pth").resolve())

    # Old relocated absolute path fallback
    (vdir / "voice.json").write_text(
        json.dumps({
            "id": "voice_1",
            "name": "이전됨",
            "gpt_path": r"Z:\OldFolder\models\voice_1\g.ckpt",
            "sovits_path": r"Z:\OldFolder\models\voice_1\s.pth",
        }),
        encoding="utf-8",
    )
    relocated = gsv_engine.load_voice("voice_1")
    assert relocated is not None
    assert relocated["gpt_path"] == str((vdir / "g.ckpt").resolve())

    # Traversal rejected
    assert gsv_engine.load_voice("../voice_1") is None
    assert gsv_engine.load_voice("a/b") is None
    assert gsv_engine.load_voice("a\\b") is None


def test_gsv_stop_during_start_terminates_proc(monkeypatch):
    import subprocess
    import sys
    import time

    srv = gsv_engine.GsvServer()
    spawned = []
    real_spawn = gsv_engine.spawn

    def spy_spawn(args, **kwargs):
        proc, lf = real_spawn(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            cwd=kwargs.get("cwd", gsv_engine.PKG_DIR),
            log_path=kwargs.get("log_path"),
        )
        spawned.append(proc)
        return proc, lf

    monkeypatch.setattr(gsv_engine, "is_installed", lambda: True)
    monkeypatch.setattr(gsv_engine, "_port_in_use", lambda h, p: False)
    monkeypatch.setattr(gsv_engine, "spawn", spy_spawn)

    srv.start()
    deadline = time.monotonic() + 3.0
    while not spawned and time.monotonic() < deadline:
        time.sleep(0.05)
    assert spawned, "spawn was not called"
    srv.stop()
    time.sleep(0.4)
    assert spawned[0].poll() is not None, "orphan process still running after stop()"
    assert srv.state == "stopped"


def test_gsv_start_double_call_spawns_once(monkeypatch):
    import sys
    import time

    srv = gsv_engine.GsvServer()
    spawn_calls = []
    real_spawn = gsv_engine.spawn

    def spy_spawn(args, **kwargs):
        time.sleep(0.15)
        proc, lf = real_spawn(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            cwd=kwargs.get("cwd", gsv_engine.PKG_DIR),
            log_path=kwargs.get("log_path"),
        )
        spawn_calls.append(proc)
        return proc, lf

    monkeypatch.setattr(gsv_engine, "is_installed", lambda: True)
    monkeypatch.setattr(gsv_engine, "_port_in_use", lambda h, p: False)
    monkeypatch.setattr(gsv_engine, "spawn", spy_spawn)

    srv.start()
    srv.start()
    time.sleep(0.4)
    try:
        assert len(spawn_calls) == 1, f"Expected 1 spawn, got {len(spawn_calls)}"
    finally:
        srv.stop()


def test_pick_free_port_avoids_busy_port(monkeypatch):
    monkeypatch.setattr(gsv_engine, "_port_in_use", lambda h, p: p == 9880)
    picked = gsv_engine._pick_free_port(9880)
    assert picked != 9880 and picked > 0


def test_rename_and_delete_voice(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(gsv_engine, "MODELS_DIR", tmp_path)
    vdir = tmp_path / "voice_2"
    vdir.mkdir()
    (vdir / "g.ckpt").write_bytes(b"g")
    (vdir / "s.pth").write_bytes(b"s")
    (vdir / "voice.json").write_text(
        json.dumps({"id": "voice_2", "name": "이전 이름", "gpt_path": "g.ckpt", "sovits_path": "s.pth"}),
        encoding="utf-8",
    )

    renamed = gsv_engine.rename_voice("voice_2", "새 이름")
    assert renamed["name"] == "새 이름"
    assert gsv_engine.load_voice("voice_2")["name"] == "새 이름"

    assert gsv_engine.delete_voice("../voice_2") is False
    assert gsv_engine.delete_voice("voice_2") is True
    assert not vdir.exists()
    assert gsv_engine.delete_voice("voice_2") is False


def test_load_voice_blocks_external_absolute_path(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(gsv_engine, "MODELS_DIR", tmp_path)
    outside = tmp_path / "outside.ckpt"
    outside.write_bytes(b"evil")
    vdir = tmp_path / "voice_ext"
    vdir.mkdir()
    (vdir / "s.pth").write_bytes(b"s")
    (vdir / "voice.json").write_text(
        json.dumps({"id": "voice_ext", "name": "외부경로", "gpt_path": str(outside.resolve()), "sovits_path": "s.pth"}),
        encoding="utf-8",
    )
    assert gsv_engine.load_voice("voice_ext") is None


def test_public_voice_meta_strips_paths():
    meta = gsv_engine.public_voice_meta({
        "id": "v1",
        "name": "내 목소리",
        "created": "2026-12-21T08:00:00",
        "gpt_path": r"C:\Users\secret\models\v1\g.ckpt",
        "sovits_path": r"C:\Users\secret\models\v1\s.pth",
    })
    assert meta == {"id": "v1", "name": "내 목소리", "created": "2026-12-21T08:00:00"}
