import threading

import numpy as np
import pytest
import soundfile as sf

from app.recorder import (
    SAMPLE_RATE,
    Recorder,
    list_input_devices,
    load_progress,
    save_progress,
    save_wav,
    write_metadata,
)


def test_save_wav_format(tmp_path):
    wav_path = tmp_path / "wavs" / "test.wav"
    t = np.linspace(0, 1.0, SAMPLE_RATE, endpoint=False, dtype=np.float32)
    audio = np.sin(2 * np.pi * 440 * t).astype(np.float32) * 1.5  # intentionally > 1.0 to verify clipping
    save_wav(wav_path, audio, SAMPLE_RATE)

    info = sf.info(str(wav_path))
    assert info.channels == 1
    assert info.samplerate == SAMPLE_RATE
    assert info.subtype == "PCM_16"


def test_write_metadata_order_dedup_and_missing(tmp_path):
    script = {
        "sentences": [
            {"id": "a", "lang": "ko", "text": "첫 번째 문장"},
            {"id": "b", "lang": "ko", "text": "두 번째 문장"},
            {"id": "c", "lang": "ko", "text": "세 번째 문장"},
        ]
    }
    wavs = tmp_path / "wavs"
    save_wav(wavs / "c.wav", np.zeros(4800, dtype=np.float32), SAMPLE_RATE)
    save_wav(wavs / "a.wav", np.zeros(4800, dtype=np.float32), SAMPLE_RATE)

    # b is in done_ids but has no wav file; a appears twice
    meta_path = write_metadata(["c", "a", "b", "a"], script, tmp_path)
    lines = meta_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[0] == f"{(wavs / 'a.wav').resolve()}|planeta|ko|첫 번째 문장"
    assert lines[1] == f"{(wavs / 'c.wav').resolve()}|planeta|ko|세 번째 문장"


def test_progress_roundtrip(tmp_path):
    data = {"current_index": 7, "done": ["emo_calm", "ko_001", "emo_calm"], "device_name": "Mic A"}
    save_progress(data, tmp_path)
    loaded = load_progress(tmp_path)
    assert loaded == {"current_index": 7, "done": ["emo_calm", "ko_001"], "device_name": "Mic A"}


def test_open_initial_in_worker_thread(tmp_path):
    devices = list_input_devices()
    if not devices:
        pytest.skip("No WASAPI input devices available")
    rec = Recorder(data_dir=tmp_path)
    errors: list[Exception] = []

    def worker():
        try:
            rec.open_initial()
        except Exception as exc:
            errors.append(exc)
        finally:
            rec.close()

    t = threading.Thread(target=worker)
    t.start()
    t.join(timeout=10.0)
    assert not errors
    assert rec.last_error is None


def test_emotion_clip_length_rejected(tmp_path):
    rec = Recorder(data_dir=tmp_path)
    # Short (2.0s)
    rec._recording = True
    rec._rec_sentence_id = "emo_calm"
    rec._chunks = [np.zeros(SAMPLE_RATE * 2, dtype=np.float32)]
    res_short = rec.stop()
    assert res_short["ok"] is False
    assert "3~10초" in res_short["message"]
    assert rec.get_wav_path("emo_calm") is None
    assert "emo_calm" not in load_progress(tmp_path)["done"]

    # Long (11.0s)
    rec._recording = True
    rec._rec_sentence_id = "emo_calm"
    rec._chunks = [np.zeros(SAMPLE_RATE * 11, dtype=np.float32)]
    res_long = rec.stop()
    assert res_long["ok"] is False
    assert "3~10초" in res_long["message"]
    assert rec.get_wav_path("emo_calm") is None


def test_concurrent_update_progress(tmp_path):
    from app.recorder import update_progress

    def worker(i):
        def _upd(p):
            if f"s_{i}" not in p["done"]:
                p["done"].append(f"s_{i}")
        update_progress(_upd, tmp_path)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(25)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    loaded = load_progress(tmp_path)
    assert len(loaded["done"]) == 25


def test_is_valid_ref_wav_cached_and_invalidates_on_mtime(tmp_path, monkeypatch):
    import os
    import soundfile as sf
    from app import recorder as rec_mod

    wav = tmp_path / "emo_calm.wav"
    save_wav(wav, np.zeros(SAMPLE_RATE * 4, dtype=np.float32), SAMPLE_RATE)
    monkeypatch.setattr(rec_mod, "_REF_VALID_CACHE", {})

    calls = 0
    real_info = sf.info

    def counting_info(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_info(*args, **kwargs)

    monkeypatch.setattr(rec_mod.sf, "info", counting_info)
    assert rec_mod.is_valid_ref_wav(wav) is True
    assert rec_mod.is_valid_ref_wav(wav) is True
    assert calls == 1

    st = wav.stat()
    os.utime(wav, (st.st_atime, st.st_mtime + 5))
    assert rec_mod.is_valid_ref_wav(wav) is True
    assert calls == 2


def test_refresh_devices_handles_terminate_error(tmp_path, monkeypatch):
    from app import recorder as rec_mod

    rec = Recorder(data_dir=tmp_path)

    def boom():
        raise RuntimeError("PortAudio boom")

    monkeypatch.setattr(rec_mod.sd, "_terminate", boom)
    devices = rec.refresh_devices()
    assert devices == []
    assert rec.last_error is not None
    assert "PortAudio boom" in rec.last_error


def test_delete_recording_and_rms_warning(tmp_path):
    rec = Recorder(data_dir=tmp_path)
    rec._recording = True
    rec._rec_sentence_id = "ko_001"
    # Quiet audio (amplitude 0.01 -> ~ -40 dB)
    rec._chunks = [np.full(SAMPLE_RATE * 2, 0.01, dtype=np.float32)]
    res = rec.stop()
    assert res["ok"] is True
    assert "rms_db" in res
    assert res["warning"] is not None
    assert rec.get_wav_path("ko_001") is not None
    assert "ko_001" in load_progress(tmp_path)["done"]

    del_res = rec.delete_recording("ko_001")
    assert del_res["ok"] is True
    assert rec.get_wav_path("ko_001") is None
    assert "ko_001" not in load_progress(tmp_path)["done"]
    assert not (tmp_path / "metadata.list").read_text(encoding="utf-8").strip()


def test_purge_training_wavs_keeps_emotions(tmp_path):
    rec = Recorder(data_dir=tmp_path)
    wavs = tmp_path / "wavs"
    save_wav(wavs / "emo_calm.wav", np.zeros(SAMPLE_RATE * 4, dtype=np.float32), SAMPLE_RATE)
    save_wav(wavs / "emo_hype.wav", np.zeros(SAMPLE_RATE * 4, dtype=np.float32), SAMPLE_RATE)
    save_wav(wavs / "ko_001.wav", np.zeros(SAMPLE_RATE * 2, dtype=np.float32), SAMPLE_RATE)
    save_wav(wavs / "ko_002.wav", np.zeros(SAMPLE_RATE * 2, dtype=np.float32), SAMPLE_RATE)
    save_progress({"current_index": 0, "done": ["emo_calm", "emo_hype", "ko_001", "ko_002"], "device_name": None}, tmp_path)

    res = rec.purge_training_wavs()
    assert res["ok"] is True
    assert res["deleted_count"] == 2
    assert res["kept_count"] == 2
    assert set(res["done"]) == {"emo_calm", "emo_hype"}
    assert (wavs / "emo_calm.wav").is_file()
    assert (wavs / "emo_hype.wav").is_file()
    assert not (wavs / "ko_001.wav").exists()
    assert not (wavs / "ko_002.wav").exists()
