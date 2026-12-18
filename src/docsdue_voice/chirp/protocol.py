"""CHIRP wire format (https://docs.cekura.ai/documentation/integrations/websocket-chirp).

Binary frames: raw pcm_s16le, 16 kHz mono, no header or tag, both directions.
Text frames: UTF-8 JSON {"type", "id" (uuid), "ts_ms" (epoch ms), "data"}.
Inbound types: speech.started, speech.completed {utterance_id}; session.error {code, message}.
Malformed input raises ProtocolError with the CHIRP code to answer with. INVALID_MESSAGE,
MISSING_FIELD and INVALID_AUDIO_FRAME are recoverable (drop the frame, keep the connection);
INTERNAL_ERROR is the only code we close on (1011).
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass

# The bridge's uplink consumes these two types; CHIRP reuses them so LiveBridge stays as is.
from docsdue_voice.live.protocol import AudioIn, Stop

INVALID_MESSAGE = "INVALID_MESSAGE"
MISSING_FIELD = "MISSING_FIELD"
INVALID_AUDIO_FRAME = "INVALID_AUDIO_FRAME"
INTERNAL_ERROR = "INTERNAL_ERROR"

SPEECH_STARTED = "speech.started"
SPEECH_COMPLETED = "speech.completed"
SESSION_ERROR = "session.error"
EVENT_TYPES = frozenset({SPEECH_STARTED, SPEECH_COMPLETED, SESSION_ERROR})

NORMAL_CLOSE = 1000
POLICY_VIOLATION = 1008
INTERNAL_CLOSE = 1011

SAMPLE_RATE = 16000
FRAME_BYTES = 640  # 20 ms of 16 kHz pcm_s16le mono

__all__ = [
    "AudioIn", "ClientError", "ProtocolError", "SpeechCompleted", "SpeechStarted", "Stop",
    "event", "parse_frame",
]  # fmt: skip


class ProtocolError(Exception):
    """A frame we cannot use. `code` is the CHIRP error code to answer with."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class SpeechStarted:
    utterance_id: str


@dataclass(frozen=True)
class SpeechCompleted:
    utterance_id: str


@dataclass(frozen=True)
class ClientError:
    code: str
    message: str


Inbound = AudioIn | SpeechStarted | SpeechCompleted | ClientError


def _field(data: dict, name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value:
        raise ProtocolError(MISSING_FIELD, f"data.{name} is required")
    return value


def parse_frame(*, text: str | None = None, data: bytes | None = None) -> Inbound:
    if data is not None:
        if not data or len(data) % 2:
            raise ProtocolError(INVALID_AUDIO_FRAME, "audio frames must be non-empty and even")
        return AudioIn(bytes(data))
    if text is None:
        raise ProtocolError(INVALID_MESSAGE, "empty frame")
    try:
        msg = json.loads(text)
    except ValueError as e:
        raise ProtocolError(INVALID_MESSAGE, "malformed JSON") from e
    if not isinstance(msg, dict) or msg.get("type") not in EVENT_TYPES:
        raise ProtocolError(INVALID_MESSAGE, "unknown message type")
    body = msg.get("data")
    if not isinstance(body, dict):
        raise ProtocolError(MISSING_FIELD, "data is required")
    kind = msg["type"]
    if kind == SPEECH_STARTED:
        return SpeechStarted(_field(body, "utterance_id"))
    if kind == SPEECH_COMPLETED:
        return SpeechCompleted(_field(body, "utterance_id"))
    message = body.get("message")
    return ClientError(_field(body, "code"), message if isinstance(message, str) else "")


def event(kind: str, **data) -> str:
    """One outbound CHIRP text frame with a fresh uuid4 id and the current epoch ms."""
    if kind not in EVENT_TYPES:
        raise ValueError(f"not a CHIRP event: {kind}")
    return json.dumps(
        {"type": kind, "id": str(uuid.uuid4()), "ts_ms": int(time.time() * 1000), "data": data},
        ensure_ascii=False,
    )
