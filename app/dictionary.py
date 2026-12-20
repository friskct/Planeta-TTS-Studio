from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
DICT_PATH = DATA_DIR / "dictionary.json"
_DICT_LOCK = threading.Lock()

DEFAULT_ENTRIES: list[dict[str, str]] = [
    {"src": "ㅇㅈ", "dst": "인정"},
    {"src": "ㅋㅋㅋ", "dst": "크크크"},
    {"src": "OBS", "dst": "오비에스"},
    {"src": "TTS", "dst": "티티에스"},
    {"src": "BGM", "dst": "브금"},
    {"src": "GG", "dst": "지지"},
    {"src": "FPS", "dst": "에프피에스"},
]


def validate(entries: list[dict[str, Any]]) -> list[dict[str, str]]:
    if not isinstance(entries, list):
        raise ValueError("사전 항목은 목록 형태여야 해요.")
    if len(entries) > 500:
        raise ValueError("발음 치환 사전은 최대 500개까지 저장할 수 있어요.")

    seen: set[str] = set()
    cleaned: list[dict[str, str]] = []
    for item in entries:
        if not isinstance(item, dict):
            raise ValueError("잘못된 사전 항목이 포함되어 있어요.")
        src = str(item.get("src", "")).strip()
        dst = str(item.get("dst", ""))
        if not (1 <= len(src) <= 50):
            raise ValueError("원본 단어는 1~50자로 입력해 주세요.")
        if len(dst) > 100:
            raise ValueError("치환할 발음은 100자 이하로 입력해 주세요.")
        key = src.lower()
        if key in seen:
            raise ValueError(f"중복된 단어가 있어요: {src}")
        seen.add(key)
        cleaned.append({"src": src, "dst": dst})
    return cleaned


def load(path: Path = DICT_PATH) -> list[dict[str, str]]:
    with _DICT_LOCK:
        if not path.is_file():
            return [dict(item) for item in DEFAULT_ENTRIES]
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return validate(raw)
        except (OSError, ValueError):
            return [dict(item) for item in DEFAULT_ENTRIES]


def save(entries: list[dict[str, Any]], path: Path = DICT_PATH) -> list[dict[str, str]]:
    cleaned = validate(entries)
    with _DICT_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp_path.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, path)
    return cleaned


def apply(text: str, entries: list[dict[str, str]]) -> str:
    if not text or not entries:
        return text
    mapping_lower = {item["src"].lower(): item["dst"] for item in entries if item.get("src")}
    if not mapping_lower:
        return text
    keys = sorted(mapping_lower.keys(), key=len, reverse=True)
    pattern = re.compile("|".join(re.escape(k) for k in keys), re.IGNORECASE)
    return pattern.sub(lambda m: mapping_lower[m.group(0).lower()], text)
