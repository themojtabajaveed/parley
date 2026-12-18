"""Speech out: Gemini TTS over generateContent (v1beta). The browser's own speech synthesis
is the client-side fallback when this raises."""

from __future__ import annotations

import io
import re
import wave

from google.genai import errors, types

from docsdue_voice.config import Settings
from docsdue_voice.fallback.brain import BrainError

MAX_TTS_CHARS = 600


def to_wav(data: bytes, mime: str) -> bytes:
    """The API may return a complete WAV or raw PCM16 (audio/L16;rate=N). Return a WAV."""
    if data[:4] == b"RIFF":
        return data
    m = re.search(r"rate=(\d+)", mime or "")
    rate = int(m.group(1)) if m else 24000
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)
    return buf.getvalue()


class Speech:
    def __init__(self, settings: Settings, client) -> None:
        self.settings = settings
        self.client = client

    async def synthesize(self, text: str) -> bytes:
        text = text.strip()[:MAX_TTS_CHARS]
        if not text:
            raise BrainError("empty_text")
        try:
            resp = await self.client.aio.models.generate_content(
                model=self.settings.tts_model,
                contents=text,
                config=types.GenerateContentConfig(
                    response_modalities=["AUDIO"],
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                voice_name=self.settings.voice_name
                            )
                        )
                    ),
                ),
            )
        except errors.APIError as e:
            raise BrainError("rate_limited" if e.code == 429 else "tts_error", e.code) from None
        parts = (resp.candidates[0].content.parts if resp.candidates else None) or []
        for p in parts:
            if p.inline_data and (p.inline_data.mime_type or "").startswith("audio"):
                return to_wav(p.inline_data.data, p.inline_data.mime_type)
        raise BrainError("no_audio")
