import json

import pytest

from docsdue_voice.live import protocol as p


def test_start_parsing():
    m = p.parse_start('{"t":"start","client_id":"rehan-traders","period":"2026-11"}')
    assert (m.client_id, m.period) == ("rehan-traders", "2026-11")


@pytest.mark.parametrize(
    "first",
    [None, '{"t":"stop"}', '{"t":"start","client_id":"x","period":"2026-13"}',
     '{"t":"start","client_id":"x","period":"2026-11","extra":1}', "not json"],
)  # fmt: skip
def test_bad_first_frame(first):
    with pytest.raises(p.ProtocolError) as e:
        p.parse_start(first)
    assert e.value.code == 1008


def test_unknown_types_rejected():
    for kw in ({"text": '{"t":"video","on":true}'}, {"data": b"\x02jpeg"}, {"text": "{"}):
        with pytest.raises(p.ProtocolError):
            p.parse_client_frame(**kw)


def test_tag_routing_and_stop():
    frame = p.parse_client_frame(data=bytes([p.TAG_AUDIO_IN]) + b"\x01\x00" * 320)
    assert isinstance(frame, p.AudioIn) and len(frame.pcm) == 640
    assert isinstance(p.parse_client_frame(text='{"t":"stop"}'), p.Stop)
    assert p.encode_audio_out(b"\x00\x01")[0] == p.TAG_AUDIO_OUT == 0x11


def test_oversize_or_odd_audio_rejected():
    for payload in (b"\x00" * (p.MAX_AUDIO_PAYLOAD + 2), b"\x00" * 3, b""):
        with pytest.raises(p.ProtocolError):
            p.parse_client_frame(data=bytes([p.TAG_AUDIO_IN]) + payload)
    assert p.parse_client_frame(data=bytes([p.TAG_AUDIO_IN]) + b"\x00" * p.MAX_AUDIO_PAYLOAD)


def test_event_serialisation():
    assert json.loads(p.event("transcript", role="user", text="हाँ")) == {
        "t": "transcript", "role": "user", "text": "हाँ",
    }  # fmt: skip
    with pytest.raises(ValueError):
        p.event("send_mail")
