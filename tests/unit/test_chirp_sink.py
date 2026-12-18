"""ChirpSink: bridge output becomes CHIRP frames, and nothing else reaches Cekura."""

import asyncio
import json

import pytest

from docsdue_voice.chirp import protocol as chirp
from docsdue_voice.chirp.sink import ChirpSink


class FakeWs:
    def __init__(self) -> None:
        self.out: list[tuple[str, object]] = []

    async def send_bytes(self, b: bytes) -> None:
        self.out.append(("b", b))

    async def send_text(self, t: str) -> None:
        self.out.append(("t", json.loads(t)))

    async def close(self, code: int = 1000) -> None:
        self.out.append(("close", code))


async def _settle(sink: ChirpSink, writer: asyncio.Task) -> None:
    await sink.drain(1.0)
    writer.cancel()
    await asyncio.gather(writer, return_exceptions=True)


def _texts(ws):
    return [p for k, p in ws.out if k == "t"]


async def test_turn_maps_to_started_frames_completed():
    ws, sink = FakeWs(), None
    sink = ChirpSink(ws, "sid")
    writer = asyncio.create_task(sink.run())
    await sink.event("turn", n=1, latency_ms=None)  # the bridge's turn start: not CHIRP
    await sink.audio(b"\1\0" * 2400)
    await sink.audio(b"\1\0" * 2400)
    await sink.event("turn", n=1, complete=True)
    await _settle(sink, writer)
    kinds = [k if k != "t" else p["type"] for k, p in ws.out]
    assert kinds[0] == "speech.started" and kinds[-1] == "speech.completed"
    assert set(kinds[1:-1]) == {"b"}
    assert sum(len(p) for k, p in ws.out if k == "b") == 2 * 4800 * 2 // 3
    started, completed = _texts(ws)
    assert started["data"]["utterance_id"] == completed["data"]["utterance_id"]


async def test_bridge_event_types_never_reach_cekura():
    ws = FakeWs()
    sink = ChirpSink(ws, "sid")
    writer = asyncio.create_task(sink.run())
    for kind, fields in [("ready", {"session_id": "s"}), ("status", {"state": "live"}),
                         ("transcript", {"role": "user", "text": "hi"}), ("tool", {"phase": "x"}),
                         ("ledger", {"action": {}}), ("checklist", {"items": []}),
                         ("turn", {"n": 1}), ("error", {"code": "busy"})]:  # fmt: skip
        await sink.event(kind, **fields)
    await _settle(sink, writer)
    assert ws.out == []


async def test_interrupt_drops_queued_audio_and_completes_the_utterance():
    ws = FakeWs()
    sink = ChirpSink(ws, "sid")
    await sink.audio(b"\1\0" * 4800)  # writer not running yet: everything is still queued
    assert sink.flush_audio() > 0
    await sink.event("interrupted", dropped_chunks=3)
    await sink.audio(b"\1\0" * 960)
    writer = asyncio.create_task(sink.run())
    await sink.event("turn", n=2, complete=True)
    await _settle(sink, writer)
    texts = _texts(ws)
    assert [t["type"] for t in texts] == [
        "speech.started", "speech.completed", "speech.started", "speech.completed",
    ]  # fmt: skip
    first, second = texts[0]["data"]["utterance_id"], texts[2]["data"]["utterance_id"]
    assert texts[1]["data"]["utterance_id"] == first and first != second
    assert sum(len(p) for k, p in ws.out if k == "b") == 960 * 2 * 2 // 3  # only the new reply


async def test_fatal_bridge_error_is_internal_error_then_1011():
    for code in ("live_unavailable", "protocol"):
        ws = FakeWs()
        sink = ChirpSink(ws, "sid")
        writer = asyncio.create_task(sink.run())
        await sink.audio(b"\1\0" * 2400)
        await sink.event("error", code=code, message="Could not reconnect.")
        await sink.audio(b"\1\0" * 2400)  # nothing after the failure
        await _settle(sink, writer)
        assert ws.out[-1] == ("close", chirp.INTERNAL_CLOSE)
        err = ws.out[-2][1]
        assert err["type"] == "session.error" and err["data"]["code"] == "INTERNAL_ERROR"
        assert sink.close_code == 1011


async def test_recoverable_error_keeps_the_sink_open():
    ws = FakeWs()
    sink = ChirpSink(ws, "sid")
    writer = asyncio.create_task(sink.run())
    sink.client_error(chirp.INVALID_AUDIO_FRAME, "odd")
    await sink.audio(b"\1\0" * 960)
    await _settle(sink, writer)
    assert _texts(ws)[0]["data"]["code"] == "INVALID_AUDIO_FRAME"
    assert sink.close_code is None and ("close", 1011) not in ws.out


async def test_farewell_exchange_closes_1000_after_the_goodbye_audio():
    ws = FakeWs()
    sink = ChirpSink(ws, "sid")
    ended = []
    sink.on_farewell = lambda: ended.append(list(ws.out))
    writer = asyncio.create_task(sink.run())
    await sink.event("transcript", role="user", text="No, that's all. Thanks, bye!")
    await sink.audio(b"\1\0" * 2400)
    await sink.event("transcript", role="agent", text="Thank you Priya, goodbye!")
    await sink.event("turn", n=2, complete=True)
    await sink.audio(b"\1\0" * 2400)  # a second goodbye: never sent
    await sink.event("turn", n=3, complete=True)
    await asyncio.wait_for(writer, 1.0)  # the writer stops after the close
    kinds = [k if k != "t" else p["type"] for k, p in ws.out]
    assert kinds[0] == "speech.started" and kinds[-2:] == ["speech.completed", "close"]
    assert ws.out[-1] == ("close", chirp.NORMAL_CLOSE) and kinds.count("speech.started") == 1
    assert sum(len(p) for k, p in ws.out if k == "b") == 4800 * 2 // 3  # the goodbye, whole
    assert ended == [ws.out]  # Live is ended only once the close is on the wire
    assert sink.farewell and sink.close_code == 1000


async def test_agent_bye_alone_keeps_the_line_open():
    ws = FakeWs()
    sink = ChirpSink(ws, "sid")
    sink.on_farewell = lambda: pytest.fail("closed while the client had more to say")
    writer = asyncio.create_task(sink.run())
    await sink.event("transcript", role="user", text="I'll send the purchase invoices on Monday")
    await sink.audio(b"\1\0" * 2400)
    await sink.event("transcript", role="agent", text="Okay, bye!")
    await sink.event("turn", n=2, complete=True)
    await sink.audio(b"\1\0" * 2400)  # the call carries on
    await sink.event("turn", n=3, complete=True)
    await _settle(sink, writer)
    assert all(k != "close" for k, _ in ws.out) and not sink.farewell
    assert [p["type"] for p in _texts(ws)].count("speech.started") == 2
