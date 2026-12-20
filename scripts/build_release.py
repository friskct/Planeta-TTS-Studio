from __future__ import annotations

import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT_DIR / "dist"
ZIP_NAME = "Planeta-TTS-Studio-v1.1.1.zip"
ZIP_ROOT = "Planeta-TTS-Studio"

REQUIRED_FILES = [
    "시작하기.bat",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "README.md",
    "LICENSE",
    "THIRD_PARTY_LICENSES.md",
    "tools/uv.exe",
]

EXCLUDED_DIRS = {"__pycache__", ".venv", ".runtime", "data", "models", "engine", "tests", "dist", ".git", ".pytest_cache", ".playwright-mcp"}
EXCLUDED_EXTS = {".wav", ".ckpt", ".pth", ".pyc", ".log"}
EXCLUDED_FILES = {"7zr.exe", "uvw.exe"}


def collect_files() -> list[tuple[Path, str]]:
    items: list[tuple[Path, str]] = []

    for rel in REQUIRED_FILES:
        src = ROOT_DIR / rel
        if not src.is_file():
            raise FileNotFoundError(f"필수 배포 파일이 없어요: {src}")
        items.append((src, f"{ZIP_ROOT}/{rel}"))

    app_dir = ROOT_DIR / "app"
    for src in sorted(app_dir.rglob("*")):
        if not src.is_file():
            continue
        rel_parts = src.relative_to(ROOT_DIR).parts
        if any(part in EXCLUDED_DIRS for part in rel_parts):
            continue
        if src.suffix.lower() in EXCLUDED_EXTS or src.name in EXCLUDED_FILES:
            continue
        arcname = f"{ZIP_ROOT}/" + src.relative_to(ROOT_DIR).as_posix()
        items.append((src, arcname))

    return items


def build() -> Path:
    items = collect_files()
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    out_path = DIST_DIR / ZIP_NAME

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for src, arcname in items:
            zf.write(src, arcname)

    # Self-check archive integrity and invariants.
    with zipfile.ZipFile(out_path, "r") as zf:
        names = set(zf.namelist())
        for req in REQUIRED_FILES:
            expected = f"{ZIP_ROOT}/{req}"
            assert expected in names, f"ZIP에 필수 파일 누락: {expected}"
        for name in names:
            parts = name.split("/")
            for bad in (".venv", ".runtime", "data", "models", "engine", "tests", "dist", "__pycache__"):
                assert bad not in parts, f"ZIP에 금지 경로 포함: {name}"
            for ext in (".wav", ".ckpt", ".pth"):
                assert not name.lower().endswith(ext), f"ZIP에 금지 파일 확장자 포함: {name}"
            assert not name.endswith("7zr.exe"), f"ZIP에 7zr.exe 포함: {name}"

    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"배포 ZIP 생성 완료: {out_path} ({size_mb:.2f} MB)")
    print(f"포함 파일 수: {len(items)}개")
    for _src, arcname in items:
        print(f"  - {arcname}")
    return out_path


if __name__ == "__main__":
    build()
