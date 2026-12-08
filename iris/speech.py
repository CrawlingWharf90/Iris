"""Speech-to-text for dictating the prompt.

Audio is captured with sounddevice (16 kHz mono) and transcribed locally
with faster-whisper. Both are optional: `iris -om` -> Dictation & audio transcription
"""
from __future__ import annotations

import threading
import time
from typing import Optional

SAMPLE_RATE = 16000
MAX_SECONDS = 120

_MODELS: dict[str, object] = {}
_lock = threading.Lock()


def available() -> bool:
    """True when the optional speech packages are installed (the 'Dictation & audio transcription' module)."""
    from importlib.util import find_spec
    return all(find_spec(name) is not None for name in ("sounddevice", "numpy", "faster_whisper"))


class SpeechUnavailable(RuntimeError):
    pass


def _missing(pkg: str) -> SpeechUnavailable:
    return SpeechUnavailable(f"Dictation needs {pkg}. Add it with:  iris -om  (Dictation & audio transcription)")


class Recorder:
    """Records from the default microphone until stop() is called."""

    def __init__(self) -> None:
        try:
            import numpy  # noqa: F401
            import sounddevice  # noqa: F401
        except ImportError:
            raise _missing("sounddevice and numpy") from None
        except OSError as exc:              # PortAudio library missing
            raise SpeechUnavailable(f"No audio system available: {exc}") from None
        self._chunks: list = []
        self.level = 0.0
        self.started = 0.0
        self._stream = None

    def start(self) -> None:
        import sounddevice as sd

        def callback(indata, frames, time_info, status):
            self._chunks.append(indata[:, 0].copy())
            self.level = float(abs(indata).mean())

        try:
            self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", callback=callback)
            self._stream.start()
        except Exception as exc:
            raise SpeechUnavailable(f"Could not open the microphone: {exc}") from None
        self.started = time.monotonic()

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started if self.started else 0.0

    def stop(self):
        """Stop and return the audio as a float32 numpy array."""
        import numpy as np
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        return np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype="float32")


def _load_model(name: str, status=None):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise _missing("faster-whisper") from None
    with _lock:
        if name not in _MODELS:
            if status:
                status(f"Loading speech model '{name}' (first use downloads it)")
            try:
                from faster_whisper.utils import _MODELS as repos
                from .config import record_model
                record_model(repos.get(name, name))
            except Exception:
                pass
            try:
                _MODELS[name] = WhisperModel(name, device="auto", compute_type="auto")
            except Exception:
                # e.g. CUDA present but cuDNN/cuBLAS DLLs missing: fall back to the CPU
                _MODELS[name] = WhisperModel(name, device="cpu", compute_type="int8")
        return _MODELS[name]


def transcribe(audio, model_name: str = "base", language: Optional[str] = "auto", status=None) -> str:
    """Turn 16 kHz mono float32 audio into text."""
    if audio is None or len(audio) < SAMPLE_RATE * 0.3:
        return ""
    model = _load_model(model_name or "base", status)
    if status:
        status("Transcribing")
    lang = None if not language or language == "auto" else language
    segments, _info = model.transcribe(audio, language=lang, vad_filter=True, beam_size=5)
    return " ".join(seg.text.strip() for seg in segments).strip()


def whisper_model(name: str, status=None):
    """Shared with auto mode so the model is only loaded once."""
    return _load_model(name, status)
