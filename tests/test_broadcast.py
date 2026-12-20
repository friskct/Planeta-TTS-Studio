import time

import numpy as np
import pytest

from app.broadcast import Broadcaster, OverlayHub
from app.tts_engine import TestVoiceEngine


def test_engine_synthesize_and_speed():
    engine = TestVoiceEngine()
    audio_norm, sr = engine.synthesize("안녕하세요 테스트입니다", 1.0, None)
    assert sr > 0
    assert audio_norm.dtype == np.float32
    assert len(audio_norm) / sr >= 0.3

    audio_fast, sr_fast = engine.synthesize("안녕하세요 테스트입니다", 1.25, None)
    assert sr_fast > 0
    assert len(audio_fast) / sr_fast < len(audio_norm) / sr


def test_broadcaster_stop_interrupts_quickly(tmp_path):
    settings_path = tmp_path / "settings.json"
    dict_path = tmp_path / "dictionary.json"
    bc = Broadcaster(
        settings_path=settings_path,
        dict_path=dict_path,
        engine=TestVoiceEngine(),
        overlay_hub=OverlayHub(),
    )
    bc.start()

    bc.speak("안녕하세요 반갑습니다 오늘은 아주 긴 테스트 문장을 천천히 읽어 보겠습니다")
    bc.speak("두 번째 대기 문장입니다")

    deadline = time.monotonic() + 5.0
    while bc.state()["current"] is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert bc.state()["current"] is not None

    t0 = time.monotonic()
    bc.stop()
    while (bc.state()["current"] is not None or bc.state()["queue"]) and time.monotonic() - t0 < 0.5:
        time.sleep(0.02)
    elapsed = time.monotonic() - t0

    st = bc.state()
    assert elapsed < 0.5
    assert st["current"] is None
    assert st["queue"] == []
    assert len(st["history"]) == 2


def test_update_settings_rejects_bad_speed(tmp_path):
    bc = Broadcaster(
        settings_path=tmp_path / "settings.json",
        dict_path=tmp_path / "dictionary.json",
        overlay_hub=OverlayHub(),
    )
    with pytest.raises(ValueError):
        bc.update_settings({"speed": 2.0})


def test_speak_rejects_empty_after_dict(tmp_path):
    from app import dictionary

    dict_path = tmp_path / "dictionary.json"
    dictionary.save([{"src": "ㅋㅋㅋ", "dst": ""}], dict_path)
    bc = Broadcaster(
        settings_path=tmp_path / "settings.json",
        dict_path=dict_path,
        overlay_hub=OverlayHub(),
    )
    with pytest.raises(ValueError, match="비어"):
        bc.speak("ㅋㅋㅋ")


def test_open_players_skips_duplicate_monitor(tmp_path, monkeypatch):
    import app.broadcast as bc_mod

    created = []

    class DummyPlayer:
        def __init__(self, device_id, sr, gain=1.0):
            created.append((device_id, sr, gain))

    monkeypatch.setattr(bc_mod, "StreamPlayer", DummyPlayer)
    monkeypatch.setattr(
        bc_mod,
        "list_output_devices",
        lambda: [{"id": 7, "name": "SameDevice", "default": True, "virtual": False}],
    )
    bc = Broadcaster(
        settings_path=tmp_path / "settings.json",
        dict_path=tmp_path / "dictionary.json",
        overlay_hub=OverlayHub(),
    )
    players, errs = bc._open_players(
        {"output_device_name": "SameDevice", "monitor_enabled": True, "monitor_volume": 0.5},
        32000,
    )
    assert errs == []
    assert len(players) == 1
    assert len(created) == 1


def test_obs_only_mode_does_not_double_wait(tmp_path):
    class SlowStreamEngine:
        def synthesize(self, text, speed=1.0, emotion_id=None):
            return np.zeros(32000, dtype=np.float32), 32000

    class DummyHub(OverlayHub):
        def __init__(self):
            super().__init__()
            self.events = []

        def send_threadsafe(self, msg):
            self.events.append((time.monotonic(), msg))

    def fake_chunk_iter(spoken, speed, emo, use_gsv, ref_path):
        def gen():
            # Yield 1.0s audio over ~0.6s wall time.
            yield np.zeros(16000, dtype=np.float32)
            time.sleep(0.6)
            yield np.zeros(16000, dtype=np.float32)
        return 32000, gen()

    hub = DummyHub()
    bc = Broadcaster(
        settings_path=tmp_path / "settings.json",
        dict_path=tmp_path / "dictionary.json",
        engine=SlowStreamEngine(),
        overlay_hub=hub,
    )
    bc._chunk_iter = fake_chunk_iter
    bc.start()
    bc.speak("지연 테스트")

    t0 = time.monotonic()
    deadline = t0 + 4.0
    while (bc.state()["current"] is not None or bc.state()["queue"]) and time.monotonic() < deadline:
        time.sleep(0.02)
    elapsed = time.monotonic() - t0
    bc.stop()
    # Should finish around ~1.15s (not 0.6 + 1.15 = 1.75s double wait).
    assert elapsed < 1.55, f"Double-wait suspected: {elapsed:.2f}s"


def test_activate_voice_rolls_back_on_set_voice_failure(tmp_path, monkeypatch):
    from app import gsv_engine

    class FailingGsv:
        state = "ready"

        def set_voice_provider(self, fn):
            pass

        def set_warmup_ref_provider(self, fn):
            pass

        def set_voice(self, voice):
            raise gsv_engine.GsvError("switch failed")

    monkeypatch.setattr(gsv_engine, "load_voice", lambda vid: {"id": vid, "name": vid, "gpt_path": "g", "sovits_path": "s"} if vid else None)
    bc = Broadcaster(
        settings_path=tmp_path / "settings.json",
        dict_path=tmp_path / "dictionary.json",
        overlay_hub=OverlayHub(),
        gsv_server=FailingGsv(),
    )
    bc.update_settings({"active_voice": "old_voice"})
    with pytest.raises(gsv_engine.GsvError, match="switch failed"):
        bc.activate_voice("new_voice")
    assert bc.state()["settings"]["active_voice"] == "old_voice"


def test_stop_during_open_players_skips_speak_event(tmp_path):
    class DummyHub(OverlayHub):
        def __init__(self):
            super().__init__()
            self.events = []

        def send_threadsafe(self, msg):
            self.events.append(msg)

    hub = DummyHub()
    bc = Broadcaster(
        settings_path=tmp_path / "settings.json",
        dict_path=tmp_path / "dictionary.json",
        overlay_hub=hub,
    )
    bc._chunk_iter = lambda spoken, speed, emo, use_gsv, ref_path: (32000, iter([np.zeros(1600, dtype=np.float32)]))

    def slow_open(settings, sr):
        bc.stop()
        return [], []

    bc._open_players = slow_open
    bc.start()
    bc.speak("취소될 문장")

    deadline = time.monotonic() + 3.0
    while (bc.state()["current"] is not None or bc.state()["queue"]) and time.monotonic() < deadline:
        time.sleep(0.02)
    bc.stop()

    assert not any(ev.get("type") == "speak" for ev in hub.events), f"Unexpected speak event: {hub.events}"


def test_unrecorded_emotion_falls_back_to_calm(tmp_path, monkeypatch):
    from app import broadcast as bc_mod
    from app.recorder import SAMPLE_RATE, save_wav

    calm_wav = tmp_path / "emo_calm.wav"
    save_wav(calm_wav, np.zeros(SAMPLE_RATE * 4, dtype=np.float32), SAMPLE_RATE)

    monkeypatch.setattr(bc_mod.recorder, "get_wav_path", lambda sid: calm_wav if sid == "emo_calm" else None)
    bc = Broadcaster(
        settings_path=tmp_path / "settings.json",
        dict_path=tmp_path / "dictionary.json",
        overlay_hub=OverlayHub(),
        bc_state_hub=OverlayHub(),
    )
    resolved, fell_back = bc._resolve_ref(bc_mod.EMOTION_BY_KEY[2])
    assert resolved == calm_wav
    assert fell_back is True


def test_history_persists_and_quick_phrases_and_style(tmp_path):
    settings_path = tmp_path / "settings.json"
    dict_path = tmp_path / "dictionary.json"
    bc = Broadcaster(
        settings_path=settings_path,
        dict_path=dict_path,
        overlay_hub=OverlayHub(),
        bc_state_hub=OverlayHub(),
    )
    bc.update_settings({
        "quick_phrases": ["안녕!", "안녕!", "감사합니다!"],
        "overlay_style": {"pos": "top", "size": "lg", "bg": 0.5, "show_caption": False},
    })
    st = bc.state()["settings"]
    assert st["quick_phrases"] == ["안녕!", "감사합니다!"]
    assert st["overlay_style"]["pos"] == "top"
    assert st["overlay_style"]["size"] == "lg"
    assert st["overlay_style"]["show_caption"] is False

    bc.speak("저장 테스트 문장")
    bc.stop()

    bc2 = Broadcaster(
        settings_path=settings_path,
        dict_path=dict_path,
        overlay_hub=OverlayHub(),
        bc_state_hub=OverlayHub(),
    )
    assert bc2.state()["history"][0]["text"] == "저장 테스트 문장"


def test_delete_voice_resets_active_voice(tmp_path, monkeypatch):
    import json
    from app import gsv_engine

    monkeypatch.setattr(gsv_engine, "MODELS_DIR", tmp_path)
    vdir = tmp_path / "v_del"
    vdir.mkdir()
    (vdir / "g.ckpt").write_bytes(b"g")
    (vdir / "s.pth").write_bytes(b"s")
    (vdir / "voice.json").write_text(
        json.dumps({"id": "v_del", "name": "삭제용", "gpt_path": "g.ckpt", "sovits_path": "s.pth"}),
        encoding="utf-8",
    )

    bc = Broadcaster(
        settings_path=tmp_path / "settings.json",
        dict_path=tmp_path / "dictionary.json",
        overlay_hub=OverlayHub(),
        bc_state_hub=OverlayHub(),
    )
    bc.update_settings({"active_voice": "v_del"})
    assert bc.delete_voice("v_del") is True
    assert bc.state()["settings"]["active_voice"] is None
    assert not vdir.exists()
