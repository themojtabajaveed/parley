"""CHIRP frame parsing and outbound event shape."""

import json
import time
import uuid

import pytest

from docsdue_voice.chirp import protocol as chirp


def _text(kind, **data):
    return json.dumps({"type": kind, "id": str(uuid.uuid4()), "ts_ms": 1, "data": data})


def test_even_binary_is_audio():
    frame = chirp.parse_frame(data=b"\1\0" * 320)
    assert isinstance(frame, chirp.AudioIn) and len(frame.pcm) == 640


@pytest.mark.parametrize("data", [b"", b"\0", b"\0" * 639])
def test_empty_or_odd_binary_is_an_invalid_audio_frame(data):
    with pytest.raises(chirp.ProtocolError) as e:
        chirp.parse_frame(data=data)
    assert e.value.code == chirp.INVALID_AUDIO_FRAME


def test_speech_events_and_session_error():
    assert chirp.parse_frame(text=_text("speech.started", utterance_id="u1")) == (
        chirp.SpeechStarted("u1")
    )
    assert chirp.parse_frame(text=_text("speech.completed", utterance_id="u1")) == (
        chirp.SpeechCompleted("u1")
    )
    got = chirp.parse_frame(text=_text("session.error", code="X", message="m"))
    assert got == chirp.ClientError("X", "m")


@pytest.mark.parametrize("text", ["{not json", "[1, 2]", '"x"', _text("speech.paused"),
                                  json.dumps({"data": {}})])  # fmt: skip
def test_malformed_or_unknown_is_an_invalid_message(text):
    with pytest.raises(chirp.ProtocolError) as e:
        chirp.parse_frame(text=text)
    assert e.value.code == chirp.INVALID_MESSAGE


@pytest.mark.parametrize("text", [
    _text("speech.started"), _text("speech.completed", utterance_id=""),
    _text("speech.started", utterance_id=7), json.dumps({"type": "speech.started"}),
])  # fmt: skip
def test_missing_utterance_id_is_a_missing_field(text):
    with pytest.raises(chirp.ProtocolError) as e:
        chirp.parse_frame(text=text)
    assert e.value.code == chirp.MISSING_FIELD


def test_outbound_event_shape():
    before = int(time.time() * 1000)
    msg = json.loads(chirp.event("speech.started", utterance_id="u9"))
    assert set(msg) == {"type", "id", "ts_ms", "data"}
    assert msg["type"] == "speech.started" and msg["data"] == {"utterance_id": "u9"}
    assert uuid.UUID(msg["id"]).version == 4
    assert isinstance(msg["ts_ms"], int) and before <= msg["ts_ms"] <= before + 5000
    assert json.loads(chirp.event("speech.started", utterance_id="u9"))["id"] != msg["id"]
    with pytest.raises(ValueError):
        chirp.event("status", state="live")  # a bridge event is never a CHIRP event
