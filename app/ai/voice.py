"""Transcribes owner voice notes for free with faster-whisper (runs on the server's CPU).
Install it with: pip install faster-whisper   (not needed for the demo)."""
import logging

from app.config import get_settings

log = logging.getLogger(__name__)
_model = None


class VoiceUnavailable(Exception):
    pass


def transcribe(path: str) -> str:
    global _model
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise VoiceUnavailable("Voice notes need faster-whisper: pip install faster-whisper") from e
    if _model is None:
        _model = WhisperModel(get_settings().whisper_model, device="cpu", compute_type="int8")
    segments, info = _model.transcribe(path, vad_filter=True)
    text = " ".join(s.text.strip() for s in segments).strip()
    log.info("Transcribed voice note (%s, %.0f%%): %s", info.language, 100 * info.language_probability, text[:80])
    return text
