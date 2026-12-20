import numpy as np
import pytest

from app import trainer as trainer_mod
from app.recorder import SAMPLE_RATE, save_wav, write_metadata


def test_validate_voice_name():
    assert trainer_mod.validate_voice_name("  플래네타  ") == "플래네타"
    with pytest.raises(ValueError):
        trainer_mod.validate_voice_name("   ")
    with pytest.raises(ValueError):
        trainer_mod.validate_voice_name("a" * 31)


def test_metadata_excludes_ko_ja_and_ko_en(tmp_path):
    script = {
        "sentences": [
            {"id": "ko_001", "category": "한국어 발음", "lang": "ko", "text": "안녕하세요"},
            {"id": "mx_016", "category": "한·일 혼용", "lang": "ko", "text": "みなさんこんにちは!"},
            {"id": "mx_001", "category": "한·영 혼용", "lang": "ko", "text": "오늘 patch notes 봐요"},
        ]
    }
    wavs = tmp_path / "wavs"
    for item in script["sentences"]:
        save_wav(wavs / f"{item['id']}.wav", np.zeros(4800, dtype=np.float32), SAMPLE_RATE)

    meta = write_metadata(["ko_001", "mx_016", "mx_001"], script, tmp_path)
    lines = meta.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert "ko_001.wav" in lines[0]


def test_trainer_rejects_under_min_sentences(tmp_path, monkeypatch):
    monkeypatch.setattr(trainer_mod, "REC_DATA_DIR", tmp_path)
    tr = trainer_mod.Trainer()
    with pytest.raises(ValueError):
        tr.start("테스트 목소리")


def test_trainer_rejects_gpu_error(tmp_path, monkeypatch):
    monkeypatch.setattr(trainer_mod, "REC_DATA_DIR", tmp_path)
    monkeypatch.setattr(
        trainer_mod.gpu,
        "diagnose",
        lambda force=False: {"checks": [{"level": "error", "message": "GPU 가속 불가"}]},
    )
    tr = trainer_mod.Trainer()
    with pytest.raises(ValueError, match="GPU 가속 불가"):
        tr.start("테스트 목소리")


def test_data_summary_cache(tmp_path, monkeypatch):
    import soundfile as sf
    from app.recorder import save_progress

    wavs = tmp_path / "wavs"
    script = {"sentences": [{"id": "ko_001", "category": "한국어 발음", "lang": "ko", "text": "안녕"}]}
    save_wav(wavs / "ko_001.wav", np.zeros(4800, dtype=np.float32), SAMPLE_RATE)
    save_progress({"current_index": 0, "done": ["ko_001"], "device_name": None}, tmp_path)
    write_metadata(["ko_001"], script, tmp_path)
    monkeypatch.setattr(trainer_mod, "_summary_cache", None)

    calls = 0
    real_info = sf.info

    def counting_info(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_info(*args, **kwargs)

    monkeypatch.setattr(trainer_mod.sf, "info", counting_info)
    trainer_mod.data_summary(tmp_path)
    assert calls == 1
    trainer_mod.data_summary(tmp_path)
    assert calls == 1


def test_parse_train_progress():
    assert trainer_mod.parse_train_progress("INFO:voice:====> Epoch: 3", "sovits", 8) == (3, 8)
    assert trainer_mod.parse_train_progress("INFO:voice:Train Epoch: 1 [0%]", "sovits", 8) == (1, 8)
    assert trainer_mod.parse_train_progress("Epoch 0:  17%|█| 4/23 [00:00<00:04]", "gpt", 15) == (1, 15)
    assert trainer_mod.parse_train_progress("Epoch 14: 100%|█| 23/23", "gpt", 15) == (15, 15)
    assert trainer_mod.parse_train_progress("random log line", "gpt", 15) is None
