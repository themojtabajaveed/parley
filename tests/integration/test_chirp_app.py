"""/ws/chirp end to end through the ASGI app, with a fake Live session (no network)."""

import asyncio
import base64
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse
from starlette.websockets import WebSocketDisconnect

from docsdue_voice.app import create_app, reap
from docsdue_voice.config import Settings
from docsdue_voice.live import fake
from tests.conftest import PLACEHOLDER_KEY

BASE = "http://127.0.0.1:8765"
URL = "ws://127.0.0.1:8765/ws/chirp"
USER, PASS = "cekura-test", "example-only-not-a-secret"  # test values, never real ones
FRAME_16K = b"\x01\x00" * 320  # 20 ms at 16 kHz
PCM_24K = b"\x10\x00" * 2400  # 100 ms at 24 kHz
OUR_TASKS = {"ChirpSink.run", "LiveBridge.run", "LiveBridge._session_loop", "LiveBridge._uplink"}


def _settings(tmp_path, **kw) -> Settings:
    return Settings(gemini_api_key=PLACEHOLDER_KEY, db_path=str(tmp_path / "voice.db"),
                    _env_file=None, **kw)  # fmt: skip


def _basic(user: str, password: str) -> dict:
    return {"authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


def tracking(connect_fn):
    """Wrap a connect_fn: count Live sessions open and remember the task that held each one."""

    @asynccontextmanager
    async def _connect(settings, ctx, handle=None):
        _connect.open += 1
        _connect.tasks.append(asyncio.current_task())
        try:
            async with connect_fn(settings, ctx, handle) as session:
                yield session
        finally:
            _connect.open -= 1
            _connect.closed += 1

    _connect.open = _connect.closed = 0
    _connect.tasks = []
    return _connect


def _wait_for(cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.01)


def _our_pending_tasks(c: TestClient) -> set[str]:
    async def names():
        return {t.get_coro().__qualname__ for t in asyncio.all_tasks() if not t.done()}

    return c.portal.call(names) & OUR_TASKS


def _event(ws) -> dict:
    return json.loads(ws.receive_text())


# ---- auth ------------------------------------------------------------------------------
def _accepts(c: TestClient, headers=None) -> bool:
    try:
        with c.websocket_connect(URL, headers=headers or {}):
            return True
    except WebSocketDenialResponse as e:
        assert e.status_code == 403
        return False


def test_no_auth_configured_accepts(tmp_path):
    app = create_app(_settings(tmp_path), connect_fn=fake.fake_connect([fake.FakeLiveSession()]))
    assert _accepts(TestClient(app, base_url=BASE))


def test_basic_auth_right_header_accepted_wrong_or_missing_refused_403(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    sessions = [fake.FakeLiveSession(), fake.FakeLiveSession()]
    app = create_app(_settings(tmp_path, chirp_username=USER, chirp_password=PASS),
                     connect_fn=fake.fake_connect(sessions))  # fmt: skip
    c = TestClient(app, base_url=BASE)
    assert _accepts(c, _basic(USER, PASS))
    assert not _accepts(c)  # missing
    assert not _accepts(c, _basic(USER, PASS + "x"))  # wrong password
    assert not _accepts(c, _basic("someone-else", PASS))  # wrong user
    assert not _accepts(c, {"authorization": "Bearer " + PASS})  # wrong scheme
    assert not _accepts(c, {"authorization": "Basic not*base64"})  # undecodable
    assert PASS not in caplog.text and USER not in caplog.text
    assert "authorization" not in caplog.text.lower()


# ---- end to end ------------------------------------------------------------------------
def test_turn_round_trip_with_recoverable_errors(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="docsdue_voice")
    script: list = []
    session = fake.FakeLiveSession([script])

    async def until_audio_reaches_live():  # the reply starts only after our frames got through
        while not session.sent_of("realtime_input"):
            await asyncio.sleep(0.005)

    script += [until_audio_reaches_live, fake.transcript("user", "namaste, kya baaki hai"),
               fake.audio(PCM_24K), fake.audio(PCM_24K[:1442]), fake.audio(PCM_24K[1442:]),
               fake.transcript("agent", "Teen documents baaki hain"),
               fake.turn_complete()]  # fmt: skip
    app = create_app(_settings(tmp_path), connect_fn=fake.fake_connect([session]))
    c = TestClient(app, base_url=BASE)
    with c.websocket_connect(URL) as ws:
        for bad, code in [(b"\0" * 639, "INVALID_AUDIO_FRAME"), (b"", "INVALID_AUDIO_FRAME")]:
            ws.send_bytes(bad)
            assert _event(ws)["data"]["code"] == code
        ws.send_text("{not json")
        assert _event(ws)["data"]["code"] == "INVALID_MESSAGE"
        ws.send_text(json.dumps({"type": "speech.started", "id": "x", "ts_ms": 1, "data": {}}))
        assert _event(ws)["data"]["code"] == "MISSING_FIELD"
        # still open: the client's real audio goes through and the agent answers
        ws.send_text(json.dumps({"type": "speech.started", "id": str(uuid.uuid4()),
                                 "ts_ms": 1, "data": {"utterance_id": "c1"}}))  # fmt: skip
        for _ in range(3):
            ws.send_bytes(FRAME_16K)
        started = _event(ws)
        assert started["type"] == "speech.started"
        assert uuid.UUID(started["data"]["utterance_id"]).version == 4
        frames, done = [], None
        while done is None:
            msg = ws.receive()
            if msg.get("bytes") is not None:
                frames.append(msg["bytes"])
            else:
                done = json.loads(msg["text"])
        assert done["type"] == "speech.completed"
        assert done["data"]["utterance_id"] == started["data"]["utterance_id"]

    assert sum(map(len, frames)) == 2 * len(PCM_24K) * 2 // 3  # 16 kHz: 2/3 of the 24 kHz bytes
    assert all(len(f) == 640 for f in frames[:-1]) and all(len(f) % 2 == 0 for f in frames)
    sent = [kw["audio"] for kw in session.sent_of("realtime_input")]
    assert [b.data for b in sent] == [FRAME_16K] * 3 and "rate=16000" in sent[0].mime_type
    (sid,) = app.state.sessions
    logged = [r.getMessage() for r in caplog.records if r.name == "docsdue_voice.chirp"]
    assert f"chirp {sid} user: namaste, kya baaki hai" in logged
    assert f"chirp {sid} agent: Teen documents baaki hain" in logged


@pytest.mark.parametrize("query", [
    "?client_id=nobody-here", "?period=2026-13", "?client_id=rehan-traders&period=2026-10",
    "?client_id=UP",
])  # fmt: skip
def test_unknown_client_or_period_closes_1008(tmp_path, query):
    app = create_app(_settings(tmp_path), connect_fn=fake.fake_connect([fake.FakeLiveSession()]))
    with (
        pytest.raises(WebSocketDisconnect) as e,
        TestClient(app, base_url=BASE).websocket_connect(URL + query) as ws,
    ):
        ws.receive_text()
    assert e.value.code == 1008


def test_query_parameters_choose_the_client(tmp_path):
    app = create_app(_settings(tmp_path), connect_fn=fake.fake_connect([fake.FakeLiveSession()]))
    with TestClient(app, base_url=BASE).websocket_connect(
        URL + "?client_id=kestrel-joinery&period=2026-05"
    ) as ws:
        ws.send_bytes(FRAME_16K)
        _wait_for(lambda: app.state.sessions)
    (st,) = app.state.sessions.values()
    assert (st.ctx.client_id, st.ctx.period) == ("kestrel-joinery", "2026-05")


# ---- leaks -----------------------------------------------------------------------------
def test_client_gone_mid_turn_closes_live_and_leaves_no_task(tmp_path):
    session = fake.FakeLiveSession([[fake.audio(PCM_24K), asyncio.Event().wait]])  # mid-turn
    connect = tracking(fake.fake_connect([session]))
    app = create_app(_settings(tmp_path), connect_fn=connect)
    with TestClient(app, base_url=BASE) as c:
        with c.websocket_connect(URL) as ws:
            ws.send_bytes(FRAME_16K)
            assert _event(ws)["type"] == "speech.started"
            assert len(ws.receive_bytes()) == 640
            assert connect.open == 1
            assert {"LiveBridge._session_loop", "ChirpSink.run"} <= _our_pending_tasks(c)
        _wait_for(lambda: app.state.chirp["open"] == 0)
        assert (connect.open, connect.closed) == (0, 1)
        assert all(t.done() for t in connect.tasks)
        assert _our_pending_tasks(c) == set()
        assert not app.state.chirp_slots.locked()


def test_client_gone_mid_connect_leaves_no_live_session(tmp_path):
    entered, left = [], []

    @asynccontextmanager
    async def stuck_connect(settings, ctx, handle=None):  # Live never answers the handshake
        entered.append(1)
        try:
            await asyncio.Event().wait()
            yield None
        finally:
            left.append(1)

    app = create_app(_settings(tmp_path), connect_fn=stuck_connect)
    with TestClient(app, base_url=BASE) as c:
        with c.websocket_connect(URL) as ws:
            ws.send_bytes(FRAME_16K)
            _wait_for(lambda: entered)
            assert "LiveBridge._session_loop" in _our_pending_tasks(c)  # the check can see them
        _wait_for(lambda: app.state.chirp["open"] == 0)
        assert (len(entered), len(left)) == (1, 1)
        assert _our_pending_tasks(c) == set()
        assert not app.state.chirp_slots.locked()


async def test_reap_lets_the_callers_own_cancellation_through():
    """The root of the connect-and-leave flake: gather replaced the canceller's CancelledError
    with the cancelled helper's bare one, so anyio's cancel scope let it escape the route."""
    helper = asyncio.create_task(asyncio.Event().wait())
    await asyncio.sleep(0)
    cleanup = asyncio.create_task(reap(helper))
    await asyncio.sleep(0)  # cleanup has cancelled the helper and waits for it
    cleanup.cancel("from the canceller")  # before the helper has finished
    with pytest.raises(asyncio.CancelledError) as e:
        await cleanup
    assert e.value.args == ("from the canceller",) and helper.cancelled()


def test_connect_and_leave_at_once_never_leaks_a_cancellation_or_a_slot(tmp_path):
    for i in range(200):  # the race was about 1 in 300-700 connections
        app = create_app(_settings(tmp_path),
                         connect_fn=fake.fake_connect([fake.FakeLiveSession()]))  # fmt: skip
        with TestClient(app, base_url=BASE).websocket_connect(URL):
            pass  # no CancelledError may come out of here
        assert app.state.chirp["open"] == 0, i
        assert not app.state.chirp_slots.locked(), i
        assert app.state.chirp_slots._value == app.state.settings.chirp_max_sessions, i


# ---- capacity --------------------------------------------------------------------------
def test_no_free_slot_gives_internal_error_and_1011(tmp_path):
    first, later = fake.FakeLiveSession(), fake.FakeLiveSession()
    connect = tracking(fake.fake_connect([first, later]))
    app = create_app(_settings(tmp_path, chirp_max_sessions=1, chirp_slot_wait_s=0.2),
                     connect_fn=connect)  # fmt: skip
    with TestClient(app, base_url=BASE) as c:
        with c.websocket_connect(URL) as ws1:
            ws1.send_bytes(FRAME_16K)
            _wait_for(lambda: connect.open == 1)
            with c.websocket_connect(URL) as ws2:
                err = _event(ws2)
                assert err["type"] == "session.error"
                assert err["data"]["code"] == "INTERNAL_ERROR"
                with pytest.raises(WebSocketDisconnect) as e:
                    ws2.receive_text()
                assert e.value.code == 1011
            assert connect.open == 1  # the refused client never opened a Live session
        _wait_for(lambda: app.state.chirp["open"] == 0)
        with c.websocket_connect(URL) as ws3:  # the slot is free again
            ws3.send_bytes(FRAME_16K)
            _wait_for(lambda: connect.closed == 1 and connect.open == 1)
        _wait_for(lambda: connect.open == 0)


def test_client_that_leaves_while_queued_never_opens_live_or_strands_a_slot(tmp_path):
    first, later = fake.FakeLiveSession(), fake.FakeLiveSession()
    connect = tracking(fake.fake_connect([first, later]))
    app = create_app(_settings(tmp_path, chirp_max_sessions=1, chirp_slot_wait_s=5),
                     connect_fn=connect)  # fmt: skip
    with TestClient(app, base_url=BASE) as c:
        with c.websocket_connect(URL) as ws1:
            ws1.send_bytes(FRAME_16K)
            _wait_for(lambda: connect.open == 1)
            with c.websocket_connect(URL) as ws2:  # queued behind ws1, then gives up
                ws2.send_bytes(FRAME_16K)
                _wait_for(lambda: app.state.chirp["open"] == 2)
            _wait_for(lambda: app.state.chirp["open"] == 1)
            assert connect.closed == 0 and connect.open == 1
        _wait_for(lambda: app.state.chirp["open"] == 0 and connect.open == 0)
        assert not app.state.chirp_slots.locked()  # the abandoned wait gave nothing away
        with c.websocket_connect(URL) as ws3:
            ws3.send_bytes(FRAME_16K)
            _wait_for(lambda: connect.open == 1)
        _wait_for(lambda: connect.open == 0)
        assert _our_pending_tasks(c) == set()


# ---- end of call -----------------------------------------------------------------------
def _read_utterance(ws) -> tuple[dict, list[bytes], dict]:
    started, frames, done = _event(ws), [], None
    while done is None:
        msg = ws.receive()
        if msg.get("bytes") is not None:
            frames.append(msg["bytes"])
        else:
            done = json.loads(msg["text"])
    return started, frames, done


def test_farewell_exchange_closes_1000_after_the_goodbye_and_ends_live(tmp_path):
    script: list = []
    session = fake.FakeLiveSession([script])

    async def until_audio_reaches_live():
        while not session.sent_of("realtime_input"):
            await asyncio.sleep(0.005)

    script += [until_audio_reaches_live, fake.transcript("user", "No, that's all. Thanks, bye!"),
               fake.audio(PCM_24K), fake.transcript("agent", "Thank you Priya, goodbye!"),
               fake.turn_complete(),
               fake.audio(PCM_24K), fake.transcript("agent", "Goodbye!"),  # a repeat: dropped
               fake.turn_complete(), asyncio.Event().wait]  # fmt: skip
    connect = tracking(fake.fake_connect([session]))
    app = create_app(_settings(tmp_path), connect_fn=connect)
    with TestClient(app, base_url=BASE) as c:
        with c.websocket_connect(URL) as ws:
            ws.send_bytes(FRAME_16K)
            started, frames, done = _read_utterance(ws)
            assert (started["type"], done["type"]) == ("speech.started", "speech.completed")
            assert sum(map(len, frames)) == len(PCM_24K) * 2 // 3  # the goodbye, whole
            with pytest.raises(WebSocketDisconnect) as e:
                ws.receive_text()
            assert e.value.code == 1000
        _wait_for(lambda: app.state.chirp["open"] == 0)
        assert (connect.open, connect.closed) == (0, 1)  # the Live session was closed
        assert _our_pending_tasks(c) == set()
        assert not app.state.chirp_slots.locked()


def test_agent_bye_alone_does_not_close_while_the_client_has_more(tmp_path):
    script: list = []
    session = fake.FakeLiveSession([script])

    def until_frames(n):
        async def wait():
            while len(session.sent_of("realtime_input")) < n:
                await asyncio.sleep(0.005)

        return wait

    script += [until_frames(1),
               fake.transcript("user", "I'll send the purchase invoices on Monday"),
               fake.audio(PCM_24K), fake.transcript("agent", "Okay, bye!"), fake.turn_complete(),
               until_frames(2), fake.transcript("user", "Also the sales invoices"),
               fake.audio(PCM_24K), fake.transcript("agent", "Noted."),
               fake.turn_complete()]  # fmt: skip
    connect = tracking(fake.fake_connect([session]))
    app = create_app(_settings(tmp_path), connect_fn=connect)
    with TestClient(app, base_url=BASE) as c:
        with c.websocket_connect(URL) as ws:
            ws.send_bytes(FRAME_16K)
            assert _read_utterance(ws)[2]["type"] == "speech.completed"
            ws.send_bytes(FRAME_16K)  # the line is still open and Live still hears the client
            assert _read_utterance(ws)[2]["type"] == "speech.completed"
            assert connect.open == 1
        _wait_for(lambda: app.state.chirp["open"] == 0 and connect.open == 0)
