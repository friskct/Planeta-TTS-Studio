from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT_DIR / "engine"
PKG_DIR = ENGINE_DIR / "GPT-SoVITS"
DOWNLOAD_DIR = ENGINE_DIR / "download"
EXTRACT_DIR = ENGINE_DIR / "_extract"
TOOLS_DIR = ROOT_DIR / "tools"

REPO_ID = "lj1995/GPT-SoVITS-windows-package"
ARCHIVE = "GPT-SoVITS-v2pro-20250604-nvidia50.7z"
ARCHIVE_SIZE = 8835144925
ARCHIVE_SHA256 = "97b4edcd451c42357db7e26e6c1c877ca5d85144fe97beaff6d7005d35bee008"
ARCHIVE_URL = f"https://huggingface.co/{REPO_ID}/resolve/main/{ARCHIVE}"
TREE_URL = f"https://huggingface.co/api/models/{REPO_ID}/tree/main"
SEVENZR_URL = "https://github.com/ip7z/7zip/releases/download/24.09/7zr.exe"
SEVENZR_SHA256 = "d2c0045523cf053a6b43f9315e9672fc2535f06aeadd4ffa53c729cd8b2b6dfe"
SEVENZR_PATH = TOOLS_DIR / "7zr.exe"
MARKER = PKG_DIR / ".planeta_ok"

MIN_FREE_BYTES = 25 * 1024**3
MIN_EXTRACT_FREE_BYTES = 16 * 1024**3
CHUNK_SIZE = 1024 * 1024


def validate_install_path(root: Path = ROOT_DIR) -> str | None:
    path_str = str(root)
    if any(ord(ch) < 33 or ord(ch) > 126 or ch in "\"'&^!%" for ch in path_str):
        return (
            f"설치 경로에 한글, 공백 또는 특수문자가 포함되어 있어요 ({path_str}). "
            "C:\\Planeta-TTS-Studio 처럼 영문·숫자만 있는 폴더로 옮긴 뒤 다시 실행해 주세요."
        )
    return None


def required_free_bytes(download_dir: Path = DOWNLOAD_DIR) -> int:
    part_path = download_dir / f"{ARCHIVE}.part"
    archive_path = download_dir / ARCHIVE
    existing = 0
    if part_path.is_file():
        existing += part_path.stat().st_size
    if archive_path.is_file():
        existing += archive_path.stat().st_size
    return max(MIN_FREE_BYTES - existing, MIN_EXTRACT_FREE_BYTES)


def is_installed() -> bool:
    return MARKER.is_file() and (PKG_DIR / "runtime" / "python.exe").is_file()


def _fetch_meta() -> tuple[int | None, str | None]:
    try:
        req = urllib.request.Request(TREE_URL, headers={"User-Agent": "PlanetaTTSStudio/1.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            items = json.loads(resp.read().decode("utf-8"))
        for item in items:
            if item.get("path") == ARCHIVE:
                size = item.get("size")
                oid = (item.get("lfs") or {}).get("oid")
                return (int(size) if size else None, str(oid).lower() if oid else None)
    except Exception as exc:
        print(f"[안내] 파일 정보(sha256)를 미리 확인하지 못했어요: {exc}", flush=True)
    return None, None


def _download_resumable(url: str, dest: Path, expected_size: int | None) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    existing = dest.stat().st_size if dest.is_file() else 0
    if expected_size and existing == expected_size:
        print(f"[엔진] 이미 다운로드 완료됨: {existing / 1024**3:.2f}GB", flush=True)
        return existing
    if expected_size and existing > expected_size:
        dest.unlink()
        existing = 0

    headers = {"User-Agent": "PlanetaTTSStudio/1.0"}
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"
        print(f"[엔진] 이전 다운로드를 이어받아요 ({existing / 1024**3:.2f}GB 지점부터)...", flush=True)

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        status = getattr(resp, "status", 200)
        if existing > 0 and status == 200:
            # Server ignored Range; restart cleanly.
            existing = 0
            mode = "wb"
        elif existing > 0 and status == 206:
            mode = "ab"
        else:
            mode = "wb"

        total = expected_size
        if not total:
            cl = resp.headers.get("Content-Length")
            if cl and cl.isdigit():
                total = existing + int(cl)

        downloaded = existing
        last_pct = -1
        started = time.monotonic()
        start_bytes = downloaded

        with dest.open(mode) as f:
            while True:
                buf = resp.read(CHUNK_SIZE)
                if not buf:
                    break
                f.write(buf)
                downloaded += len(buf)
                if total:
                    pct = int(downloaded * 100 // total)
                    if pct > last_pct:
                        last_pct = pct
                        elapsed = max(time.monotonic() - started, 0.1)
                        speed_mb = ((downloaded - start_bytes) / 1024**2) / elapsed
                        print(
                            f"[엔진] {downloaded / 1024**3:.1f}GB / {total / 1024**3:.1f}GB "
                            f"({pct}%) · {speed_mb:.1f}MB/s",
                            flush=True,
                        )
    if expected_size and downloaded != expected_size:
        raise OSError(f"다운로드 크기 불일치 ({downloaded}/{expected_size})")
    return downloaded


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _ensure_7zr() -> Path:
    if SEVENZR_PATH.is_file():
        if _sha256_file(SEVENZR_PATH) == SEVENZR_SHA256:
            return SEVENZR_PATH
        print("[안내] 기존 7zr.exe 해시가 일치하지 않아 다시 내려받을게요.", flush=True)
        SEVENZR_PATH.unlink(missing_ok=True)
    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SEVENZR_PATH.with_suffix(".tmp")
    print("[엔진] 압축 해제 도구(7zr.exe)를 내려받는 중...", flush=True)
    req = urllib.request.Request(SEVENZR_URL, headers={"User-Agent": "PlanetaTTSStudio/1.1.1"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        tmp.write_bytes(resp.read())
    actual_sha = _sha256_file(tmp)
    if actual_sha != SEVENZR_SHA256:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(
            f"압축 해제 도구(7zr.exe) 무결성 검증 실패 ({actual_sha[:12]} != {SEVENZR_SHA256[:12]})."
        )
    os.replace(tmp, SEVENZR_PATH)
    return SEVENZR_PATH


def _extract(archive: Path, sevenzr: Path) -> None:
    if EXTRACT_DIR.exists():
        shutil.rmtree(EXTRACT_DIR)
    EXTRACT_DIR.mkdir(parents=True, exist_ok=True)
    print("[엔진] 음성 엔진 압축을 푸는 중입니다(수 분 걸릴 수 있어요)...", flush=True)
    res = subprocess.run(
        [str(sevenzr), "x", str(archive), f"-o{EXTRACT_DIR}", "-y"],
        capture_output=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"7zr 압축 해제 실패 (코드 {res.returncode})")

    entries = list(EXTRACT_DIR.iterdir())
    if not entries:
        raise RuntimeError("압축을 풀었지만 파일이 비어 있어요.")

    if len(entries) == 1 and entries[0].is_dir():
        top = entries[0]
    else:
        top = EXTRACT_DIR

    if PKG_DIR.exists():
        shutil.rmtree(PKG_DIR)
    PKG_DIR.parent.mkdir(parents=True, exist_ok=True)
    os.replace(top, PKG_DIR)


def main() -> int:
    path_err = validate_install_path(ROOT_DIR)
    if path_err:
        print(f"[오류] {path_err}", flush=True)
        return 1

    if is_installed():
        print("[엔진] 음성 엔진 준비 완료", flush=True)
        return 0

    ENGINE_DIR.mkdir(parents=True, exist_ok=True)
    required = required_free_bytes(DOWNLOAD_DIR)
    free = shutil.disk_usage(ENGINE_DIR).free
    if free < required:
        print(
            f"[오류] 디스크 여유 공간이 부족해요(현재 {free / 1024**3:.1f}GB, 최소 {required / 1024**3:.1f}GB 필요).",
            flush=True,
        )
        return 1

    expected_size = ARCHIVE_SIZE
    expected_sha = ARCHIVE_SHA256
    remote_size, remote_sha = _fetch_meta()
    if remote_sha and remote_sha != ARCHIVE_SHA256:
        print(
            f"[경고] 원격 엔진 파일 해시가 고정값과 달라요({remote_sha[:12]} != {ARCHIVE_SHA256[:12]}). "
            "보안을 위해 고정된 SHA-256 기준으로만 검증합니다.",
            flush=True,
        )
    elif remote_size and remote_size != ARCHIVE_SIZE:
        print(
            f"[경고] 원격 엔진 파일 크기가 고정값과 달라요({remote_size} != {ARCHIVE_SIZE}).",
            flush=True,
        )
    part_path = DOWNLOAD_DIR / f"{ARCHIVE}.part"
    archive_path = DOWNLOAD_DIR / ARCHIVE

    try:
        if archive_path.is_file():
            if expected_sha:
                print("[엔진] 기존 내려받은 파일의 무결성(SHA-256) 확인 중...", flush=True)
                actual_sha = _sha256_file(archive_path)
                if actual_sha != expected_sha:
                    print(
                        f"[안내] 기존 파일이 손상되어 삭제 후 다시 내려받을게요 ({actual_sha[:12]} != {expected_sha[:12]}).",
                        flush=True,
                    )
                    archive_path.unlink(missing_ok=True)
            elif expected_size and archive_path.stat().st_size != expected_size:
                print(
                    f"[안내] 기존 파일 크기가 올바르지 않아 삭제 후 다시 내려받을게요 ({archive_path.stat().st_size} != {expected_size}).",
                    flush=True,
                )
                archive_path.unlink(missing_ok=True)

        if not archive_path.is_file():
            for attempt in range(1, 4):
                try:
                    _download_resumable(ARCHIVE_URL, part_path, expected_size)
                    break
                except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
                    if attempt == 3:
                        raise RuntimeError(f"다운로드에 실패했어요: {exc}") from exc
                    print(f"[안내] 연결이 잠시 끊어졌어요. 다시 이어받기 시도 ({attempt}/3)...", flush=True)
                    time.sleep(3)

            if expected_sha:
                print("[엔진] 파일 무결성(SHA-256) 확인 중...", flush=True)
                actual_sha = _sha256_file(part_path)
                if actual_sha != expected_sha:
                    part_path.unlink(missing_ok=True)
                    raise RuntimeError(
                        f"내려받은 파일이 손상됐어요(SHA-256 불일치: {actual_sha[:12]} != {expected_sha[:12]}). "
                        "다시 실행해 주세요."
                    )
                print(f"[엔진] SHA-256 검증 통과: {actual_sha}", flush=True)
            else:
                if expected_size and part_path.stat().st_size != expected_size:
                    raise RuntimeError(
                        f"내려받은 파일 크기가 올바르지 않아요({part_path.stat().st_size} != {expected_size}). "
                        "다시 실행해 주세요."
                    )
                print("[안내] SHA-256 정보가 없어 크기만 확인하고 진행합니다.", flush=True)

            os.replace(part_path, archive_path)

        sevenzr = _ensure_7zr()
        try:
            _extract(archive_path, sevenzr)
        except RuntimeError as exc:
            archive_path.unlink(missing_ok=True)
            raise RuntimeError(f"{exc} (손상된 압축 파일을 삭제했어요. 다시 실행하면 새로 내려받아요.)") from exc

        MARKER.write_text(f"ok {ARCHIVE}\n", encoding="utf-8")
        print("[엔진] 음성 엔진 설치 완료!", flush=True)

        # Clean up archive and temp extract folder after success.
        shutil.rmtree(DOWNLOAD_DIR, ignore_errors=True)
        shutil.rmtree(EXTRACT_DIR, ignore_errors=True)
        return 0
    except Exception as exc:
        print(f"[오류] {exc}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
