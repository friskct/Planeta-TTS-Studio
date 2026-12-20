from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
ENGINE_PYTHON = ROOT_DIR / "engine" / "GPT-SoVITS" / "runtime" / "python.exe"

MIN_DRIVER = (570, 65)
MIN_VRAM_MB = 6144
WARN_VRAM_MB = 8192
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_cache: dict[str, Any] | None = None


def parse(csv_text: str) -> dict[str, Any]:
    """Parse first line of nvidia-smi CSV output."""
    line = next((l.strip() for l in csv_text.splitlines() if l.strip()), "")
    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 4:
        raise ValueError(f"Unexpected nvidia-smi output: {csv_text!r}")
    name, vram_raw, driver, compute_cap = parts[0], parts[1], parts[2], parts[3]
    return {
        "name": name,
        "vram_mb": int(float(vram_raw)),
        "driver": driver,
        "compute_cap": compute_cap,
    }


def query_nvidia_smi() -> dict[str, Any] | None:
    try:
        res = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,driver_version,compute_cap",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
            creationflags=CREATE_NO_WINDOW,
        )
        return parse(res.stdout)
    except (FileNotFoundError, subprocess.SubprocessError, ValueError):
        return None


def _version_tuple(version: str) -> tuple[int, ...]:
    nums: list[int] = []
    for part in version.strip().split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if not digits:
            break
        nums.append(int(digits))
    return tuple(nums)


def _cap_to_arch(compute_cap: str) -> str | None:
    parts = compute_cap.strip().split(".")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        return None
    return f"sm_{parts[0]}{parts[1]}"


def torch_info(engine_python: Path = ENGINE_PYTHON) -> dict[str, Any]:
    if not engine_python.is_file():
        return {
            "installed": False,
            "version": None,
            "cuda": None,
            "cuda_available": False,
            "arch_list": [],
        }

    code = (
        "import json, torch; "
        "print(json.dumps({"
        "'version': torch.__version__, "
        "'cuda': torch.version.cuda, "
        "'cuda_available': bool(torch.cuda.is_available()), "
        "'arch_list': list(torch.cuda.get_arch_list())"
        "}))"
    )
    try:
        res = subprocess.run(
            [str(engine_python), "-c", code],
            capture_output=True,
            text=True,
            timeout=90,
            check=True,
            creationflags=CREATE_NO_WINDOW,
        )
        line = next((l.strip() for l in reversed(res.stdout.splitlines()) if l.strip()), "")
        data = json.loads(line)
        data["installed"] = True
        return data
    except Exception:
        return {
            "installed": True,
            "version": None,
            "cuda": None,
            "cuda_available": False,
            "arch_list": [],
        }


def evaluate(
    info: dict[str, Any] | None,
    tinfo: dict[str, Any],
) -> list[dict[str, str]]:
    checks: list[dict[str, str]] = []
    if info is None:
        checks.append({
            "level": "error",
            "message": (
                "NVIDIA 그래픽카드나 드라이버를 찾지 못했어요. "
                "NVIDIA 홈페이지(또는 NVIDIA App)에서 최신 Game Ready 드라이버를 설치한 뒤 다시 실행해 주세요."
            ),
        })
        return checks

    driver = str(info.get("driver", ""))
    vram_mb = int(info.get("vram_mb", 0))
    name = str(info.get("name", "NVIDIA GPU"))
    compute_cap = str(info.get("compute_cap", ""))

    if _version_tuple(driver) < MIN_DRIVER:
        is_blackwell = _version_tuple(compute_cap) >= (12, 0)
        cuda_broken = (tinfo.get("installed") is not False) and (not tinfo.get("cuda_available"))
        level = "error" if (is_blackwell or cuda_broken) else "warn"
        msg = (
            f"그래픽 드라이버가 오래됐어요(현재 {driver}). 최신 드라이버로 업데이트해 주세요."
            if level == "error"
            else f"그래픽 드라이버가 구버전이에요(현재 {driver}). 현재 GPU 가속은 가능하지만 최신 드라이버 업데이트를 권장해요."
        )
        checks.append({"level": level, "message": msg})

    if vram_mb < MIN_VRAM_MB:
        checks.append({
            "level": "error",
            "message": f"학습에 필요한 그래픽 메모리(6GB 이상)가 부족해요(현재 {vram_mb / 1024:.1f}GB).",
        })
    elif vram_mb < WARN_VRAM_MB:
        checks.append({
            "level": "warn",
            "message": f"학습은 가능하지만 느릴 수 있어요(현재 {vram_mb / 1024:.1f}GB).",
        })

    if tinfo.get("installed") is False:
        checks.append({
            "level": "warn",
            "message": "음성 엔진이 아직 설치되지 않았어요. 시작하기.bat을 다시 실행해 주세요.",
        })
    else:
        if not tinfo.get("cuda_available"):
            checks.append({
                "level": "error",
                "message": (
                    "GPU 가속(CUDA)을 사용할 수 없어요. "
                    "폴더의 engine 폴더를 지우고 시작하기.bat을 다시 실행해 주세요."
                ),
            })
        else:
            arch = _cap_to_arch(compute_cap)
            arch_list = tinfo.get("arch_list") or []
            if arch and arch not in arch_list:
                checks.append({
                    "level": "error",
                    "message": (
                        "이 그래픽카드를 아직 지원하지 않는 버전이 설치됐어요. "
                        "폴더의 engine 폴더를 지우고 시작하기.bat을 다시 실행해 주세요."
                    ),
                })

    if not any(c["level"] == "error" for c in checks):
        vram_gb = f"{vram_mb / 1024:.1f}GB"
        checks.insert(0, {
            "level": "ok",
            "message": f"{name} · {vram_gb} · 드라이버 {driver} — 준비 완료",
        })

    return checks


def diagnose(force: bool = False) -> dict[str, Any]:
    global _cache
    if _cache is None or force:
        info = query_nvidia_smi()
        tinfo = torch_info()
        _cache = {
            "gpu": info,
            "torch": tinfo,
            "checks": evaluate(info, tinfo),
        }
    return _cache
