"""WebSocket protocol between the browser and the relay (WS /ws/live).

Client -> relay: first text frame {"t":"start","client_id":str,"period":"YYYY-MM"};
binary 0x01 + PCM16LE 16 kHz mono (payload <= 3200 B); text {"t":"stop"}.
Relay -> client: binary 0x11 + PCM16LE 24 kHz; JSON text events (EVENT_TYPES).
Anything else closes the socket with 1008.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

TAG_AUDIO_IN = 0x01
TAG_AUDIO_OUT = 0x11
MAX_AUDIO_PAYLOAD = 3200
POLICY_VIOLATION = 1008
EVENT_TYPES = frozenset(
    {"ready", "status", "transcript", "interrupted", "turn", "tool", "ledger", "checklist", "error"}
)


class ProtocolError(Exception):
    code = POLICY_VIOLATION


class StartMsg(BaseModel):
    model_config = ConfigDict(extra="forbid")
    t: Literal["start"]
    client_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*$")
    period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


@dataclass(frozen=True)
class AudioIn:
    pcm: bytes


@dataclass(frozen=True)
class Stop:
    pass


def parse_start(text: str | None) -> StartMsg:
    if text is None:
        raise ProtocolError("first frame must be a text start message")
    try:
        return StartMsg.model_validate_json(text)
    except ValidationError as e:
        raise ProtocolError("bad start message") from e


def parse_client_frame(*, text: str | None = None, data: bytes | None = None) -> AudioIn | Stop:
    if data is not None:
        if not data or data[0] != TAG_AUDIO_IN:
            raise ProtocolError("unknown binary tag")
        payload = data[1:]
        if not payload or len(payload) > MAX_AUDIO_PAYLOAD or len(payload) % 2:
            raise ProtocolError("bad audio payload size")
        return AudioIn(payload)
    if text is not None:
        try:
            msg = json.loads(text)
        except ValueError as e:
            raise ProtocolError("bad json") from e
        if msg == {"t": "stop"}:
            return Stop()
        raise ProtocolError("unknown message type")
    raise ProtocolError("empty frame")


def encode_audio_out(pcm: bytes) -> bytes:
    return bytes([TAG_AUDIO_OUT]) + pcm


def event(kind: str, **fields) -> str:
    if kind not in EVENT_TYPES:
        raise ValueError(f"unknown event type {kind}")
    return json.dumps({"t": kind, **fields}, ensure_ascii=False, default=str)
