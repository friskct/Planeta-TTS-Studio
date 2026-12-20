from __future__ import annotations

import io
import threading
from typing import Any

import numpy as np
import soundfile as sf

SYSTEM_SPEECH_ASM = (
    "System.Speech, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35"
)


class EngineError(RuntimeError):
    pass


class TestVoiceEngine:
    name = "윈도우 기본 테스트 음성"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._synth: Any | None = None
        self._memory_stream_cls: Any | None = None

    def _ensure_loaded(self) -> None:
        if self._synth is not None:
            return
        try:
            import clr

            clr.AddReference(SYSTEM_SPEECH_ASM)
            from System.IO import MemoryStream
            from System.Speech.Synthesis import SpeechSynthesizer

            synth = SpeechSynthesizer()
            for voice in synth.GetInstalledVoices():
                info = voice.VoiceInfo
                if voice.Enabled and str(info.Culture.Name).lower() == "ko-kr":
                    synth.SelectVoice(info.Name)
                    break
            self._synth = synth
            self._memory_stream_cls = MemoryStream
        except Exception as exc:
            raise EngineError("윈도우 기본 음성 엔진을 찾지 못했어요.") from exc

    def synthesize(
        self,
        text: str,
        speed: float = 1.0,
        emotion_id: str | None = None,
    ) -> tuple[np.ndarray, int]:
        # emotion_id is ignored for the Windows test voice; used in Stage 3 GPT-SoVITS.
        del emotion_id
        with self._lock:
            self._ensure_loaded()
            try:
                rate = max(-10, min(10, round((float(speed) - 1.0) * 10)))
                self._synth.Rate = rate
                stream = self._memory_stream_cls()
                self._synth.SetOutputToWaveStream(stream)
                try:
                    self._synth.Speak(text)
                finally:
                    self._synth.SetOutputToNull()
                wav_bytes = bytes(stream.ToArray())
                stream.Dispose()
            except Exception as exc:
                raise EngineError("윈도우 기본 음성으로 합성하지 못했어요.") from exc

        audio, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
        if audio.ndim == 2:
            audio = audio.mean(axis=1)
        return np.asarray(audio, dtype=np.float32), int(sr)
