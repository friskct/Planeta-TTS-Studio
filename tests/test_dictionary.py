import pytest

from app import dictionary


def test_apply_longest_key_first():
    entries = [
        {"src": "ㅋㅋㅋ", "dst": "크크크"},
        {"src": "ㅋ", "dst": "크"},
    ]
    assert dictionary.apply("ㅋㅋㅋㅋ", entries) == "크크크크"


def test_apply_no_chained_replacement():
    entries = [
        {"src": "A", "dst": "B"},
        {"src": "B", "dst": "C"},
    ]
    assert dictionary.apply("A", entries) == "B"
    assert dictionary.apply("AB", entries) == "BC"


def test_validate_rejects_invalid():
    with pytest.raises(ValueError):
        dictionary.validate([{"src": "   ", "dst": "x"}])

    with pytest.raises(ValueError):
        dictionary.validate([{"src": "OBS", "dst": "오비에스"}, {"src": "OBS", "dst": "옵스"}])

    with pytest.raises(ValueError):
        dictionary.validate([{"src": f"k{i}", "dst": "v"} for i in range(501)])


def test_save_and_load_roundtrip(tmp_path):
    p = tmp_path / "dictionary.json"
    entries = [{"src": "ㅇㅈ", "dst": "인정"}, {"src": "OBS", "dst": "오비에스"}]
    dictionary.save(entries, p)
    assert dictionary.load(p) == entries


def test_apply_case_insensitive_and_dup_rejected():
    entries = [{"src": "OBS", "dst": "오비에스"}]
    assert dictionary.apply("오늘 obs 켜고 OBS 확인", entries) == "오늘 오비에스 켜고 오비에스 확인"
    with pytest.raises(ValueError, match="중복"):
        dictionary.validate([{"src": "OBS", "dst": "오비에스"}, {"src": "obs", "dst": "옵스"}])
