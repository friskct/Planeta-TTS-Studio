from app import gpu


def test_parse_nvidia_smi():
    sample = "NVIDIA GeForce RTX 3080, 10240, 621.40, 8.6\n"
    info = gpu.parse(sample)
    assert info == {
        "name": "NVIDIA GeForce RTX 3080",
        "vram_mb": 10240,
        "driver": "621.40",
        "compute_cap": "8.6",
    }


def test_evaluate_no_gpu():
    checks = gpu.evaluate(None, {"cuda_available": False, "arch_list": []})
    assert checks[0]["level"] == "error"
    assert "NVIDIA" in checks[0]["message"]


def test_evaluate_old_driver():
    info = {"name": "RTX 4070", "vram_mb": 12288, "driver": "560.94", "compute_cap": "8.9"}
    tinfo_ok = {"installed": True, "cuda_available": True, "arch_list": ["sm_89"]}
    checks_ok = gpu.evaluate(info, tinfo_ok)
    assert any(c["level"] == "warn" and "560.94" in c["message"] for c in checks_ok)
    assert not any(c["level"] == "error" for c in checks_ok)

    tinfo_bad = {"installed": True, "cuda_available": False, "arch_list": []}
    checks_bad = gpu.evaluate(info, tinfo_bad)
    assert any(c["level"] == "error" and "560.94" in c["message"] for c in checks_bad)

    rtx50 = {"name": "RTX 5080", "vram_mb": 16384, "driver": "560.94", "compute_cap": "12.0"}
    checks_50 = gpu.evaluate(rtx50, {"installed": True, "cuda_available": True, "arch_list": ["sm_120"]})
    assert any(c["level"] == "error" and "560.94" in c["message"] for c in checks_50)


def test_evaluate_vram_thresholds():
    tinfo = {"cuda_available": True, "arch_list": ["sm_86", "sm_120"]}
    low = gpu.evaluate({"name": "GPU", "vram_mb": 4096, "driver": "580.00", "compute_cap": "8.6"}, tinfo)
    assert any(c["level"] == "error" and "6GB" in c["message"] for c in low)

    mid = gpu.evaluate({"name": "GPU", "vram_mb": 6144, "driver": "580.00", "compute_cap": "8.6"}, tinfo)
    assert any(c["level"] == "warn" for c in mid)
    assert any(c["level"] == "ok" for c in mid)

    high = gpu.evaluate({"name": "RTX 3080", "vram_mb": 10240, "driver": "580.00", "compute_cap": "8.6"}, tinfo)
    assert len(high) == 1 and high[0]["level"] == "ok"


def test_evaluate_missing_sm120():
    info = {"name": "RTX 5080", "vram_mb": 16384, "driver": "580.00", "compute_cap": "12.0"}
    tinfo = {"cuda_available": True, "arch_list": ["sm_80", "sm_86", "sm_90"]}
    checks = gpu.evaluate(info, tinfo)
    assert any(c["level"] == "error" and "지원" in c["message"] for c in checks)


def test_evaluate_engine_not_installed():
    info = {"name": "RTX 3080", "vram_mb": 10240, "driver": "621.40", "compute_cap": "8.6"}
    tinfo = {"installed": False, "cuda_available": False, "arch_list": []}
    checks = gpu.evaluate(info, tinfo)
    assert any(c["level"] == "ok" for c in checks)
    assert any(c["level"] == "warn" and "설치" in c["message"] for c in checks)
    assert not any(c["level"] == "error" for c in checks)


def test_real_diagnose():
    result = gpu.diagnose(force=True)
    assert result["gpu"] is not None
    assert result["torch"]["cuda_available"] is True
    assert "sm_120" in result["torch"]["arch_list"]
    assert any(c["level"] == "ok" for c in result["checks"])
