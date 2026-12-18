import asyncio
import json

import pytest
from google.genai import types

from docsdue_voice.ledger.guard import ReadbackGuard
from docsdue_voice.live import fake
from docsdue_voice.live.bridge import LiveBridge, WsSink
from docsdue_voice.live.connect import build_config
from docsdue_voice.live.protocol import AudioIn, Stop
from docsdue_voice.metrics import SessionMetrics
from docsdue_voice.tools.router import SessionContext, ToolRouter
from tests.conftest import until

LOUD = b"\x00\x40" * 320  # 20 ms at RMS 16384
QUIET = b"\x00\x00" * 320
CTX = SessionContext("s1", "rehan-traders", "2026-11", "Rehan Traders (SYN)")


class ListSink:
    def __init__(self):
        self.audio_out: list[bytes] = []
        self.events: list[dict] = []

    async def audio(self, pcm):
        self.audio_out.append(pcm)

    async def event(self, kind, **fields):
        self.events.append({"t": kind, **fields})

    def flush_audio(self):
        n = len(self.audio_out)
        self.audio_out.clear()
        return n

    def of(self, kind):
        return [e for e in self.events if e["t"] == kind]


class Harness:
    def __init__(self, settings, ledger, backend, clock, sessions, sink=None, router=None):
        async def no_sleep(_s):
            return None

        self.guard = ReadbackGuard(ttl_s=120, grace_ms=0, clock=clock, sleep=no_sleep)
        self.metrics = SessionMetrics("s1")
        self.sink = sink or ListSink()
        self.router = router or ToolRouter(
            CTX, backend, ledger, self.guard, self.metrics, emit=self.sink.event
        )
        self.connect = fake.fake_connect(sessions)
        self.bridge = LiveBridge(settings, self.router, self.sink, connect_fn=self.connect,
                                 clock=clock, sleep=no_sleep)  # fmt: skip
        self.inbound: asyncio.Queue = asyncio.Queue()
        self.task = None

    async def __aenter__(self):
        self.task = asyncio.create_task(self.bridge.run(self.inbound))
        return self

    async def __aexit__(self, *exc):
        await self.inbound.put(Stop())
        await asyncio.wait_for(self.task, 2)


def tool_responses(session):
    return [fr for kw in session.sent_of("tool_response") for fr in kw["function_responses"]]


async def test_uplink_sends_pcm_with_16k_mime(settings, ledger, backend, clock):
    s = fake.FakeLiveSession()
    async with Harness(settings, ledger, backend, clock, [s]) as h:
        await h.inbound.put(AudioIn(LOUD))
        await until(lambda: s.sent_of("realtime_input"))
    blob = s.sent_of("realtime_input")[0]["audio"]
    assert blob.mime_type == "audio/pcm;rate=16000" and blob.data == LOUD


async def test_downlink_audio_is_tagged_0x11_and_flushable():
    sent = []

    class WS:
        async def send_bytes(self, b):
            sent.append(b)

        async def send_text(self, t):
            sent.append(t)

    sink = WsSink(WS())
    await sink.audio(b"\x01\x02")
    await sink.audio(b"\x03\x04")
    await sink.event("interrupted")
    assert sink.flush_audio() == 2  # queued audio dropped, the event survives
    await sink.audio(b"\x05\x06")
    task = asyncio.create_task(sink.run())
    await until(lambda: len(sent) == 2)
    task.cancel()
    assert json.loads(sent[0]) == {"t": "interrupted"} and sent[1] == b"\x11\x05\x06"


async def test_interrupted_drops_queued_audio_and_emits(settings, ledger, backend, clock):
    turn = [fake.audio(b"\x01\x00"), fake.audio(b"\x02\x00"), fake.interrupted(),
            fake.audio(b"\x03\x00")]  # fmt: skip
    s = fake.FakeLiveSession([turn, [fake.transcript("user", "nahi"), fake.audio(b"\x04\x00")]])
    async with Harness(settings, ledger, backend, clock, [s]) as h:
        await until(s.exhausted.is_set)
    assert h.sink.of("interrupted") and h.metrics.interruptions == 1
    assert h.sink.audio_out == [b"\x04\x00"]  # stale chunk 3 dropped; the new reply plays


async def test_parallel_tool_calls_answered_with_matching_ids(settings, ledger, backend, clock):
    s = fake.FakeLiveSession([[fake.tool_call(("c1", "get_checklist", {}),
                                              ("c2", "get_checklist", {}))]])  # fmt: skip
    async with Harness(settings, ledger, backend, clock, [s]) as h:
        await until(lambda: len(tool_responses(s)) == 2)
    frs = {fr.id: fr for fr in tool_responses(s)}
    assert set(frs) == {"c1", "c2"} and all(fr.name == "get_checklist" for fr in frs.values())
    items = frs["c1"].response["items"]
    assert {i["item_id"] for i in items} >= {"bank_statement_business"}
    assert h.sink.of("checklist") and h.metrics.tool_ms["get_checklist"]


async def test_tool_exception_is_survived(settings, ledger, backend, clock):
    s = fake.FakeLiveSession([
        [fake.tool_call(("c1", "propose_action", {"kind": "record_receipt"}))],  # missing args
        [fake.tool_call(("c2", "nonexistent_tool", {}))],
        [fake.tool_call(("c3", "get_checklist", {}))],
    ])  # fmt: skip
    async with Harness(settings, ledger, backend, clock, [s]):
        await until(lambda: len(tool_responses(s)) == 3)
    by = {fr.id: fr.response for fr in tool_responses(s)}
    assert by["c1"]["status"] == "error" and "bad arguments" in by["c1"]["reason"]
    assert by["c2"]["status"] == "error" and "items" in by["c3"]


async def test_cancellation_sends_nothing(settings, ledger, backend, clock):
    gate = asyncio.Event()

    class SlowRouter(ToolRouter):
        async def dispatch(self, name, args, call_id):
            await gate.wait()
            return {"status": "ok"}

    s = fake.FakeLiveSession([[fake.tool_call(("c1", "get_checklist", {}))],
                              [fake.cancellation("c1")]])  # fmt: skip
    h = Harness(settings, ledger, backend, clock, [s])
    h.bridge.router = SlowRouter(CTX, backend, ledger, h.guard, h.metrics)
    async with h:
        await until(s.exhausted.is_set)
        gate.set()
        await asyncio.sleep(0.02)
    assert tool_responses(s) == [] and h.metrics.tool_cancellations == 1
    assert any(e.get("phase") == "cancelled" for e in h.sink.of("tool"))


async def test_go_away_resumes_with_latest_handle(settings, ledger, backend, clock):
    s1 = fake.FakeLiveSession([[fake.resumption("h1"), fake.resumption("h2"), fake.go_away()]])
    s2 = fake.FakeLiveSession()
    async with Harness(settings, ledger, backend, clock, [s1, s2]) as h:
        await until(s2.exhausted.is_set)
        await h.inbound.put(AudioIn(LOUD))
        await until(lambda: s2.sent_of("realtime_input"))
    assert h.connect.handles == [None, "h2"]
    states = [e["state"] for e in h.sink.of("status")]
    assert states == ["live", "resuming", "live"]


async def test_audio_during_reconnect_is_buffered_and_replayed(settings, ledger, backend, clock):
    gate = asyncio.Event()

    async def hold():
        await gate.wait()

    s1 = fake.FakeLiveSession([[fake.go_away()]])
    s2 = fake.FakeLiveSession()
    h = Harness(settings, ledger, backend, clock, [s1, s2])

    async def slow_sleep(_s):  # hold the reconnect until the test has sent audio
        await gate.wait()

    h.bridge.sleep = slow_sleep
    async with h:
        await until(lambda: h.sink.of("status")[-1:] == [{"t": "status", "state": "resuming"}])
        await h.inbound.put(AudioIn(LOUD))
        await h.inbound.put(AudioIn(QUIET))
        await asyncio.sleep(0.01)
        gate.set()
        await until(lambda: len(s2.sent_of("realtime_input")) == 2)
    assert [kw["audio"].data for kw in s2.sent_of("realtime_input")] == [LOUD, QUIET]


async def test_latency_from_fake_clock(settings, ledger, backend, clock):
    spoke = asyncio.Event()

    async def wait_spoke():
        await spoke.wait()

    s = fake.FakeLiveSession([[wait_spoke, fake.audio(b"\x01\x00"), fake.audio(b"\x02\x00"),
                               fake.turn_complete(), fake.usage(25, 40)]])  # fmt: skip
    async with Harness(settings, ledger, backend, clock, [s]) as h:
        await h.inbound.put(AudioIn(LOUD))
        await until(lambda: s.sent_of("realtime_input"))
        clock.advance(0.84)
        spoke.set()
        await until(s.exhausted.is_set)
    assert h.metrics.voice_to_voice_ms == [pytest.approx(840.0)]
    assert h.sink.of("turn")[0] == {"t": "turn", "n": 1, "latency_ms": pytest.approx(840.0)}
    assert h.metrics.tokens_by_modality == {"in:AUDIO": 25, "out:AUDIO": 40}


async def test_full_hinglish_flow_propose_readback_haan_executes(settings, ledger, backend, clock):
    s = fake.FakeLiveSession([
        [fake.tool_call(("p1", "propose_action", {"kind": "record_receipt",
          "item_id": "bank_statement_business", "summary": "Deccan statement, November 2026"}))],
    ])  # fmt: skip
    async with Harness(settings, ledger, backend, clock, [s]) as h:
        await until(lambda: tool_responses(s))
        action_id = tool_responses(s)[0].response["action_id"]
        assert "say this readback sentence" in tool_responses(s)[0].response["instruction"].lower()
        clock.advance(1)
        h.guard.observe("agent", "Record karun: business bank statement. Confirm?")
        clock.advance(1)
        h.guard.observe("user", "Haan, kar do.")
        res = await h.router.dispatch("confirm_action", {"action_id": action_id}, "c9")
    assert res["status"] == "executed" and res["ledger_head"][-1]["status"] == "EXECUTED"
    statuses = [e["action"]["status"] for e in h.sink.of("ledger")]
    assert statuses == ["PROPOSED", "EXECUTED"]
    assert all(len(e["action"]["hash"]) == 64 for e in h.sink.of("ledger"))
    assert backend.get_item("rehan-traders:2026-11:bank_statement_business")["status"] == (
        "received_pending_review"
    )


def test_config_has_compression_resumption_transcription_and_no_thinking(settings):
    cfg = build_config(settings, CTX, handle="h9")
    assert cfg.context_window_compression.sliding_window is not None
    assert cfg.session_resumption.handle == "h9"
    assert cfg.input_audio_transcription is not None and cfg.output_audio_transcription
    assert cfg.thinking_config is None and cfg.response_modalities == [types.Modality.AUDIO]
    aad = cfg.realtime_input_config.automatic_activity_detection
    assert aad.start_of_speech_sensitivity == types.StartSensitivity.START_SENSITIVITY_LOW
    assert (aad.silence_duration_ms, aad.prefix_padding_ms) == (500, 40)
    assert cfg.proactivity is None and cfg.enable_affective_dialog is None
    assert "Rehan Traders (SYN)" in cfg.system_instruction.parts[0].text
    assert "November 2026" in cfg.system_instruction.parts[0].text


def test_client_targets_v1beta(settings):
    from docsdue_voice.live.connect import make_client

    assert make_client(settings)._api_client._http_options.api_version == "v1beta"
