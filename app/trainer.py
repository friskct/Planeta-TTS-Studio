from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import soundfile as sf
import yaml

from app import gpu, gsv_engine
from app.recorder import DATA_DIR as REC_DATA_DIR, is_valid_ref_wav, load_progress, recorder, write_metadata

ROOT_DIR = Path(__file__).resolve().parent.parent
PKG_DIR = gsv_engine.PKG_DIR
ENGINE_PYTHON = gsv_engine.ENGINE_PYTHON
MODELS_DIR = gsv_engine.MODELS_DIR
LOGS_DIR = gsv_engine.LOGS_DIR
TMP_DIR = ROOT_DIR / "data" / "train_tmp"

VERSION = "v2Pro"
MIN_REQUIRED = 30
DEFAULT_SOVITS_EPOCHS = 8
DEFAULT_GPT_EPOCHS = 15
PREVIEW_TEXT = "안녕하세요, 이 목소리는 제 컴퓨터에서 직접 학습한 목소리예요."

SOVITS_WEIGHT_DIR = PKG_DIR / "SoVITS_weights_v2Pro"
GPT_WEIGHT_DIR = PKG_DIR / "GPT_weights_v2Pro"
S2_CONFIG_TEMPLATE = PKG_DIR / "GPT_SoVITS" / "configs" / "s2v2Pro.json"
S1_CONFIG_TEMPLATE = PKG_DIR / "GPT_SoVITS" / "configs" / "s1longer-v2.yaml"


_SOVITS_EPOCH_RE = re.compile(r"(?:====>\s*Epoch:|Train Epoch:)\s*(\d+)")
_GPT_EPOCH_RE = re.compile(r"\bEpoch\s+(\d+)\s*:")


def parse_train_progress(line: str, phase: str, total_epochs: int) -> tuple[int, int] | None:
    if total_epochs <= 0:
        return None
    if phase == "sovits":
        m = _SOVITS_EPOCH_RE.search(line)
        if m:
            ep = max(1, min(int(m.group(1)), total_epochs))
            return ep, total_epochs
    elif phase == "gpt":
        m = _GPT_EPOCH_RE.search(line)
        if m:
            ep = max(1, min(int(m.group(1)) + 1, total_epochs))
            return ep, total_epochs
    return None


def _default_steps() -> list[dict[str, str]]:
    return [
        {"key": "clean", "label": "음성 정리", "state": "pending"},
        {"key": "align", "label": "발음 정렬", "state": "pending"},
        {"key": "train", "label": "음색·억양 학습", "state": "pending"},
        {"key": "done", "label": "완료", "state": "pending"},
    ]


def validate_voice_name(name: str) -> str:
    cleaned = str(name or "").strip()
    if not (1 <= len(cleaned) <= 30):
        raise ValueError("목소리 이름은 1~30자로 입력해 주세요.")
    return cleaned


def default_batch_size() -> int:
    diag = gpu.diagnose()
    vram_mb = (diag.get("gpu") or {}).get("vram_mb", 8192)
    vram_gb = max(1, int(vram_mb) // 1024)
    return max(1, min(8, vram_gb // 2))


_summary_cache: tuple[Any, dict[str, Any]] | None = None


def _file_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def data_summary(data_dir: Path | None = None) -> dict[str, Any]:
    global _summary_cache
    if data_dir is None:
        data_dir = REC_DATA_DIR
    prog_path = data_dir / "progress.json"
    wavs_dir = data_dir / "wavs"
    meta_path = data_dir / "metadata.list"
    emo_calm_path = wavs_dir / "emo_calm.wav"

    cache_key = (
        str(data_dir.resolve()),
        _file_sig(meta_path),
        _file_sig(prog_path),
        _file_sig(emo_calm_path),
        gsv_engine.is_installed(),
    )
    if _summary_cache is not None and _summary_cache[0] == cache_key:
        return dict(_summary_cache[1])

    prog = load_progress(data_dir)
    done_ids = list(prog.get("done", []))

    if done_ids and not meta_path.is_file():
        write_metadata(done_ids, recorder.script, data_dir)
        cache_key = (
            str(data_dir.resolve()),
            _file_sig(meta_path),
            _file_sig(prog_path),
            _file_sig(emo_calm_path),
            gsv_engine.is_installed(),
        )

    trainable_lines: list[str] = []
    if meta_path.is_file():
        trainable_lines = [l for l in meta_path.read_text(encoding="utf-8").splitlines() if l.strip()]

    total_sec = 0.0
    for line in trainable_lines:
        wav_str = line.split("|", 1)[0]
        try:
            info = sf.info(wav_str)
            total_sec += float(info.duration)
        except Exception:
            continue

    minutes = total_sec / 60.0
    # shortcut: rough estimate, calibrate from real runs
    estimate_min = round(5 + minutes * 1.5)
    emo_calm_ok = is_valid_ref_wav(emo_calm_path)

    result = {
        "done_count": len(done_ids),
        "trainable_count": len(trainable_lines),
        "total_minutes": round(minutes, 1),
        "estimate_min": estimate_min,
        "min_required": MIN_REQUIRED,
        "emo_calm_recorded": emo_calm_ok,
        "engine_installed": gsv_engine.is_installed(),
        "defaults": {
            "sovits_epochs": DEFAULT_SOVITS_EPOCHS,
            "gpt_epochs": DEFAULT_GPT_EPOCHS,
            "batch_size": default_batch_size(),
        },
    }
    _summary_cache = (cache_key, result)
    return dict(result)


def _newest_matching(directory: Path, pattern: str, since_ts: float) -> Path | None:
    if not directory.is_dir():
        return None
    candidates = [
        p for p in directory.glob(pattern) if p.is_file() and p.stat().st_mtime >= since_ts - 2.0
    ]
    if not candidates:
        candidates = [p for p in directory.glob(pattern) if p.is_file()]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


class Trainer:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = False
        self._stop_requested = False
        self._shutting_down = False
        self._proc: subprocess.Popen[str] | None = None
        self._steps = _default_steps()
        self._detail = ""
        self._log_tail = ""
        self._progress: dict[str, Any] | None = None
        self._started_at: float | None = None
        self._elapsed = 0.0
        self._error: str | None = None
        self._result: dict[str, Any] | None = None
        self._thread: threading.Thread | None = None

    def _set_step(self, key: str, state: str, detail: str = "") -> None:
        with self._lock:
            for st in self._steps:
                if st["key"] == key:
                    st["state"] = state
            if detail:
                self._detail = detail

    def _run_cmd(
        self,
        args: list[str],
        env: dict[str, str],
        log_path: Path,
        step_label: str,
        epoch_phase: str | None = None,
        total_epochs: int = 0,
    ) -> None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        proc, _ = gsv_engine.spawn(
            args,
            cwd=PKG_DIR,
            env=env,
            pipe_stdout=True,
        )
        with self._lock:
            self._proc = proc

        try:
            with log_path.open("a", encoding="utf-8", errors="replace") as lf:
                lf.write(f"\n=== [{step_label}] {' '.join(args)} ===\n")
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    line = raw_line.rstrip()
                    if line:
                        lf.write(line + "\n")
                        lf.flush()
                        parsed = (
                            parse_train_progress(line, epoch_phase, total_epochs)
                            if epoch_phase and total_epochs > 0
                            else None
                        )
                        with self._lock:
                            self._log_tail = line[-180:]
                            if parsed is not None:
                                ep, tot = parsed
                                pct = int(round(ep * 100 / tot))
                                self._progress = {
                                    "phase": epoch_phase,
                                    "label": step_label,
                                    "epoch": ep,
                                    "total_epochs": tot,
                                    "pct": pct,
                                }
                                self._detail = f"{step_label} · {ep} / {tot} epoch ({pct}%)"
            rc = proc.wait()
        finally:
            with self._lock:
                self._proc = None

        if self._stop_requested:
            raise InterruptedError("중지됨")
        if rc != 0:
            raise RuntimeError(f"학습 중 문제가 생겼어요: {step_label}. 로그: {gsv_engine._rel_log_path(log_path)}")

    def start(
        self,
        name: str,
        sovits_epochs: int | None = None,
        gpt_epochs: int | None = None,
        batch_size: int | None = None,
    ) -> dict[str, Any]:
        display_name = validate_voice_name(name)
        if not gsv_engine.is_installed():
            raise ValueError("음성 엔진이 설치되지 않았어요. 시작하기.bat을 다시 실행해 주세요.")

        diag = gpu.diagnose()
        gpu_err = next((c["message"] for c in diag.get("checks", []) if c.get("level") == "error"), None)
        if gpu_err:
            raise ValueError(gpu_err)

        summary = data_summary()
        if summary["trainable_count"] < MIN_REQUIRED:
            raise ValueError(
                f"학습에 사용할 수 있는 문장이 부족해요({summary['trainable_count']} / 최소 {MIN_REQUIRED}문장)."
            )

        s_ep = int(sovits_epochs if sovits_epochs is not None else DEFAULT_SOVITS_EPOCHS)
        g_ep = int(gpt_epochs if gpt_epochs is not None else DEFAULT_GPT_EPOCHS)
        bs = int(batch_size if batch_size is not None else default_batch_size())
        if not (1 <= s_ep <= 25):
            raise ValueError("SoVITS epoch은 1~25 사이여야 해요.")
        if not (1 <= g_ep <= 50):
            raise ValueError("GPT epoch은 1~50 사이여야 해요.")
        if not (1 <= bs <= 16):
            raise ValueError("batch 크기는 1~16 사이여야 해요.")

        with self._lock:
            if self._running:
                raise RuntimeError("이미 학습이 진행 중이에요.")
            self._running = True
            self._stop_requested = False
            self._steps = _default_steps()
            self._detail = "학습 준비 중..."
            self._log_tail = ""
            self._progress = None
            self._started_at = time.monotonic()
            self._elapsed = 0.0
            self._error = None
            self._result = None
            t = threading.Thread(
                target=self._worker,
                args=(display_name, s_ep, g_ep, bs),
                daemon=True,
                name="gsv-trainer",
            )
            self._thread = t
            t.start()
        return self.status()

    def stop(self, shutdown: bool = False) -> dict[str, Any]:
        with self._lock:
            if shutdown:
                self._shutting_down = True
            if not self._running:
                return self.status()
            self._stop_requested = True
            proc = self._proc
            self._detail = "학습 중지 중..."
        if proc is not None:
            gsv_engine.terminate_tree(proc)
        return self.status()

    def _run_script(
        self,
        script_rel: str,
        script_args: list[str],
        env: dict[str, str],
        log_path: Path,
        step_label: str,
        epoch_phase: str | None = None,
        total_epochs: int = 0,
    ) -> None:
        # Embedded runtime ._pth ignores PYTHONPATH, so inject PKG_DIR paths explicitly.
        runner = (
            "import sys, runpy; "
            f"sys.path[:0] = [{str(PKG_DIR)!r}, {str(PKG_DIR / 'GPT_SoVITS')!r}]; "
            f"sys.argv = [{script_rel!r}, *{script_args!r}]; "
            f"runpy.run_path({script_rel!r}, run_name='__main__')"
        )
        self._run_cmd(
            [str(ENGINE_PYTHON), "-s", "-c", runner],
            env,
            log_path,
            step_label,
            epoch_phase=epoch_phase,
            total_epochs=total_epochs,
        )

    def _worker(self, display_name: str, sovits_epochs: int, gpt_epochs: int, batch_size: int) -> None:
        exp_name = "voice_" + datetime.now().strftime("%Y%m%d_%H%M%S")
        opt_dir = PKG_DIR / "logs" / exp_name
        opt_dir.mkdir(parents=True, exist_ok=True)
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        log_path = LOGS_DIR / f"train_{exp_name}.log"
        started_ts = time.time()
        current_step = "clean"
        s2_cfg_path: Path | None = None
        s1_cfg_path: Path | None = None

        try:
            # 1) Stop inference server to free VRAM.
            gsv_engine.server.stop()

            # Refresh metadata right before training.
            prog = load_progress(REC_DATA_DIR)
            meta_path = write_metadata(prog.get("done", []), recorder.script, REC_DATA_DIR)
            inp_wav_dir = str((REC_DATA_DIR / "wavs").resolve())
            inp_text = str(meta_path.resolve())

            base_env = {
                "inp_text": inp_text,
                "inp_wav_dir": inp_wav_dir,
                "exp_name": exp_name,
                "opt_dir": str(opt_dir),
                "i_part": "0",
                "all_parts": "1",
                "_CUDA_VISIBLE_DEVICES": "0",
                "version": VERSION,
            }

            # Match user-facing order: 음성 정리 (hubert+sv) → 발음 정렬 (text+semantic) → 학습 → 완료.
            current_step = "clean"
            self._set_step("clean", "running", "음성 파일 정리 및 특징 추출 중...")
            env_1b = {
                **base_env,
                "cnhubert_base_dir": gsv_engine.BASE_HUBERT,
                "sv_path": gsv_engine.BASE_SV,
                "is_half": "True",
            }
            self._run_script("GPT_SoVITS/prepare_datasets/2-get-hubert-wav32k.py", [], env_1b, log_path, "음성 정리 (HuBERT)")
            self._run_script("GPT_SoVITS/prepare_datasets/2-get-sv.py", [], env_1b, log_path, "음성 정리 (화자 특징)")
            self._set_step("clean", "done", "음성 정리 완료")

            current_step = "align"
            self._set_step("align", "running", "한국어 발음 정렬 및 의미 토큰 추출 중...")
            env_1a = {
                **base_env,
                "bert_pretrained_dir": gsv_engine.BASE_BERT,
                "is_half": "True",
            }
            self._run_script("GPT_SoVITS/prepare_datasets/1-get-text.py", [], env_1a, log_path, "발음 정렬 (텍스트)")

            part_text = opt_dir / "2-name2text-0.txt"
            out_text = opt_dir / "2-name2text.txt"
            lines_1a = part_text.read_text(encoding="utf-8").strip("\n").split("\n") if part_text.is_file() else []
            if part_text.is_file():
                part_text.unlink()
            if not lines_1a or not "".join(lines_1a).strip():
                raise RuntimeError(f"학습 중 문제가 생겼어요: 발음 정렬 결과가 비어 있어요. 로그: {gsv_engine._rel_log_path(log_path)}")
            out_text.write_text("\n".join(lines_1a) + "\n", encoding="utf-8")

            env_1c = {
                **base_env,
                "pretrained_s2G": gsv_engine.BASE_S2G,
                "s2config_path": "GPT_SoVITS/configs/s2v2Pro.json",
                "is_half": "True",
            }
            self._run_script("GPT_SoVITS/prepare_datasets/3-get-semantic.py", [], env_1c, log_path, "발음 정렬 (시맨틱)")

            part_sem = opt_dir / "6-name2semantic-0.tsv"
            out_sem = opt_dir / "6-name2semantic.tsv"
            sem_lines = ["item_name\tsemantic_audio"]
            if part_sem.is_file():
                sem_lines += part_sem.read_text(encoding="utf-8").strip("\n").split("\n")
                part_sem.unlink()
            if len(sem_lines) < 2:
                raise RuntimeError(f"학습 중 문제가 생겼어요: 시맨틱 토큰 결과가 비어 있어요. 로그: {gsv_engine._rel_log_path(log_path)}")
            out_sem.write_text("\n".join(sem_lines) + "\n", encoding="utf-8")
            self._set_step("align", "done", "발음 정렬 완료")

            # --- Step: train (SoVITS v2Pro + GPT v2Pro) ---
            current_step = "train"
            self._set_step("train", "running", f"음색 학습 중 (SoVITS {sovits_epochs} epoch)...")
            (opt_dir / f"logs_s2_{VERSION}").mkdir(parents=True, exist_ok=True)
            s2_cfg = json.loads(S2_CONFIG_TEMPLATE.read_text(encoding="utf-8"))
            s2_cfg["train"]["batch_size"] = batch_size
            s2_cfg["train"]["epochs"] = sovits_epochs
            s2_cfg["train"]["text_low_lr_rate"] = 0.4
            s2_cfg["train"]["pretrained_s2G"] = gsv_engine.BASE_S2G
            s2_cfg["train"]["pretrained_s2D"] = gsv_engine.BASE_S2D
            s2_cfg["train"]["if_save_latest"] = True
            s2_cfg["train"]["if_save_every_weights"] = True
            s2_cfg["train"]["save_every_epoch"] = max(1, sovits_epochs)
            s2_cfg["train"]["gpu_numbers"] = "0"
            s2_cfg["train"]["grad_ckpt"] = False
            s2_cfg["train"]["lora_rank"] = "32"
            s2_cfg["model"]["version"] = VERSION
            s2_cfg["data"]["exp_dir"] = str(opt_dir)
            s2_cfg["s2_ckpt_dir"] = str(opt_dir)
            s2_cfg["save_weight_dir"] = "SoVITS_weights_v2Pro"
            s2_cfg["name"] = exp_name
            s2_cfg["version"] = VERSION
            s2_cfg_path = TMP_DIR / f"{exp_name}_s2.json"
            s2_cfg_path.write_text(json.dumps(s2_cfg, ensure_ascii=False), encoding="utf-8")
            self._run_script(
                "GPT_SoVITS/s2_train.py",
                ["--config", str(s2_cfg_path)],
                {"_CUDA_VISIBLE_DEVICES": "0", "version": VERSION},
                log_path,
                "음색 학습 (SoVITS)",
                epoch_phase="sovits",
                total_epochs=sovits_epochs,
            )

            self._set_step("train", "running", f"억양 학습 중 (GPT {gpt_epochs} epoch)...")
            (opt_dir / f"logs_s1_{VERSION}").mkdir(parents=True, exist_ok=True)
            s1_cfg = yaml.safe_load(S1_CONFIG_TEMPLATE.read_text(encoding="utf-8"))
            s1_cfg["train"]["batch_size"] = batch_size
            s1_cfg["train"]["epochs"] = gpt_epochs
            s1_cfg["pretrained_s1"] = gsv_engine.BASE_S1
            s1_cfg["train"]["save_every_n_epoch"] = max(1, gpt_epochs)
            s1_cfg["train"]["if_save_every_weights"] = True
            s1_cfg["train"]["if_save_latest"] = True
            s1_cfg["train"]["if_dpo"] = False
            s1_cfg["train"]["half_weights_save_dir"] = "GPT_weights_v2Pro"
            s1_cfg["train"]["exp_name"] = exp_name
            s1_cfg["train_semantic_path"] = str(out_sem)
            s1_cfg["train_phoneme_path"] = str(out_text)
            s1_cfg["output_dir"] = str(opt_dir / f"logs_s1_{VERSION}")
            s1_cfg_path = TMP_DIR / f"{exp_name}_s1.yaml"
            s1_cfg_path.write_text(yaml.dump(s1_cfg, default_flow_style=False, allow_unicode=True), encoding="utf-8")
            self._run_script(
                "GPT_SoVITS/s1_train.py",
                ["--config_file", str(s1_cfg_path)],
                {"_CUDA_VISIBLE_DEVICES": "0", "hz": "25hz", "version": VERSION},
                log_path,
                "억양 학습 (GPT)",
                epoch_phase="gpt",
                total_epochs=gpt_epochs,
            )
            self._set_step("train", "done", "음색·억양 학습 완료")

            # --- Step: done (copy weights + voice.json) ---
            current_step = "done"
            self._set_step("done", "running", "모델 파일 정리 중...")
            sovits_src = _newest_matching(SOVITS_WEIGHT_DIR, f"{exp_name}*.pth", started_ts)
            gpt_src = _newest_matching(GPT_WEIGHT_DIR, f"{exp_name}*.ckpt", started_ts)
            if not sovits_src or not gpt_src:
                raise RuntimeError(f"생성된 모델 가중치 파일을 찾지 못했어요. 로그: {gsv_engine._rel_log_path(log_path)}")

            voice_dir = MODELS_DIR / exp_name
            voice_dir.mkdir(parents=True, exist_ok=True)
            sovits_dst = voice_dir / sovits_src.name
            gpt_dst = voice_dir / gpt_src.name
            shutil.copy2(sovits_src, sovits_dst)
            shutil.copy2(gpt_src, gpt_dst)

            voice_meta = {
                "id": exp_name,
                "name": display_name,
                "gpt_path": gpt_dst.name,
                "sovits_path": sovits_dst.name,
                "created": datetime.now().isoformat(timespec="seconds"),
            }
            (voice_dir / "voice.json").write_text(
                json.dumps(voice_meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            resolved_meta = gsv_engine.load_voice(exp_name) or voice_meta
            self._set_step("done", "done", "학습이 완료되었어요!")
            with self._lock:
                self._result = resolved_meta
        except InterruptedError:
            self._set_step(current_step, "failed", "중지됨")
            with self._lock:
                self._error = "학습을 중지했어요."
        except Exception as exc:
            self._set_step(current_step, "failed", "학습 실패")
            with self._lock:
                self._error = str(exc)
        finally:
            # Always clean up bulky intermediate training artifacts (keep train log).
            shutil.rmtree(opt_dir, ignore_errors=True)
            for p in (s2_cfg_path, s1_cfg_path):
                if p is not None:
                    try:
                        p.unlink(missing_ok=True)
                    except OSError:
                        pass
            for wdir in (SOVITS_WEIGHT_DIR, GPT_WEIGHT_DIR):
                if wdir.is_dir():
                    for wf in wdir.glob(f"{exp_name}*"):
                        try:
                            wf.unlink(missing_ok=True)
                        except OSError:
                            pass
            with self._lock:
                if self._started_at is not None:
                    self._elapsed = time.monotonic() - self._started_at
                self._running = False
                self._proc = None
                self._progress = None
                shutting_down = self._shutting_down
            if not shutting_down:
                gsv_engine.server.start()

    def status(self) -> dict[str, Any]:
        with self._lock:
            elapsed = (
                time.monotonic() - self._started_at
                if self._running and self._started_at is not None
                else self._elapsed
            )
            return {
                "running": self._running,
                "steps": [dict(s) for s in self._steps],
                "detail": self._detail,
                "log_tail": self._log_tail,
                "progress": dict(self._progress) if self._progress else None,
                "elapsed": round(elapsed, 1),
                "error": self._error,
                "result": gsv_engine.public_voice_meta(self._result),
            }

    def preview(self, voice_id: str, active_voice_id: str | None) -> bytes:
        voice = gsv_engine.load_voice(voice_id)
        if voice is None:
            raise ValueError("미리듣기할 목소리 모델을 찾을 수 없어요.")
        ref_path = recorder.get_wav_path("emo_calm")
        if ref_path is None:
            raise ValueError("미리듣기에는 '차분' 감정 대표 클립 녹음이 필요해요.")
        if not is_valid_ref_wav(ref_path):
            raise ValueError("미리듣기에 쓰는 '차분' 감정 클립이 3~10초 범위를 벗어났어요. 다시 녹음해 주세요.")
        if not gsv_engine.server.wait_ready(timeout=180.0):
            raise RuntimeError("음성 엔진 서버가 준비되지 않았어요.")

        import io
        import numpy as np

        prompt_text = str(recorder.sentences_by_id.get("emo_calm", {}).get("text", ""))
        orig_voice = gsv_engine.load_voice(active_voice_id) if active_voice_id else None
        chunks = gsv_engine.server.preview_stream(
            voice, orig_voice, PREVIEW_TEXT, 1.0, ref_path, prompt_text
        )

        if not chunks:
            raise RuntimeError("미리듣기 음성을 생성하지 못했어요.")
        audio = np.concatenate(chunks).astype(np.float32)
        buf = io.BytesIO()
        sf.write(buf, np.clip(audio, -1.0, 1.0), gsv_engine.GSV_SR, subtype="PCM_16", format="WAV")
        return buf.getvalue()


trainer = Trainer()
