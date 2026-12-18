import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from docsdue_voice.app import create_app
from docsdue_voice.config import Settings
from docsdue_voice.live import fake
from tests.conftest import PLACEHOLDER_KEY

WS_URL = "ws://127.0.0.1:8765/ws/live"  # TestClient defaults WS to ws://testserver
START = {"t": "start", "client_id": "rehan-traders", "period": "2026-11"}


@pytest.fixture
def make_client(settings):
    def _make(sessions=None):
        sessions = sessions if sessions is not None else [fake.FakeLiveSession()]
        app = create_app(settings, connect_fn=fake.fake_connect(sessions))
        return TestClient(app, base_url="http://127.0.0.1:8765")

    return _make


def _next(ws, kind):
    for _ in range(20):
        msg = json.loads(ws.receive_text())
        if msg["t"] == kind:
            return msg
    raise AssertionError(f"no {kind} event")


def test_healthz_and_clients(make_client):
    c = make_client()
    assert c.get("/healthz").json() == {"ok": True}
    assert [x["client_id"] for x in c.get("/api/clients").json()] == [
        "rehan-traders", "kestrel-joinery",
    ]  # fmt: skip


def test_start_gives_ready_then_live_and_state(make_client):
    c = make_client()
    with c.websocket_connect(WS_URL) as ws:
        ws.send_text(json.dumps(START))
        sid = _next(ws, "ready")["session_id"]
        assert _next(ws, "status")["state"] == "live"
        ws.send_bytes(b"\x01" + b"\x00\x10" * 320)
        state = c.get(f"/api/sessions/{sid}/state").json()
        ws.send_text('{"t":"stop"}')
    assert state["client"] == "Rehan Traders (SYN)" and state["period"] == "2026-11"
    assert {i["item_id"]: i["status"] for i in state["checklist"]}["bank_statement_business"] == (
        "missing"
    )
    m = state["metrics"]["voice_to_voice_ms"]
    assert m == {"n": 0, "p50": None, "p95": None}  # computed, never invented
    assert c.get("/api/sessions/nope/state").status_code == 404


@pytest.mark.parametrize(
    "first",
    ['{"t":"stop"}', '{"t":"start","client_id":"rehan-traders","period":"2026-12"}', b"\x01\x00"],
)
def test_bad_start_closed_1008(make_client, first):
    c = make_client()
    with c.websocket_connect(WS_URL) as ws:
        ws.send_bytes(first) if isinstance(first, bytes) else ws.send_text(first)
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
    assert e.value.code == 1008


def test_bad_frame_mid_session_closes_1008(make_client):
    c = make_client()
    with c.websocket_connect(WS_URL) as ws:
        ws.send_text(json.dumps(START))
        _next(ws, "ready")
        ws.send_bytes(b"\x02jpeg-not-yet")
        assert _next(ws, "error")["code"] == "protocol"
        with pytest.raises(WebSocketDisconnect) as e:
            for _ in range(20):
                ws.receive_text()
    assert e.value.code == 1008


def test_audit_verify_after_a_tool_flow(make_client):
    s = fake.FakeLiveSession([[fake.tool_call(("p1", "propose_action", {
        "kind": "record_client_says_none", "item_id": "credit_debit_notes",
        "summary": "client says none this month"}))]])  # fmt: skip
    c = make_client([s])
    with c.websocket_connect(WS_URL) as ws:
        ws.send_text(json.dumps(START))
        led = _next(ws, "ledger")
        ws.send_text('{"t":"stop"}')
    assert led["action"]["status"] == "PROPOSED" and len(led["action"]["hash"]) == 64
    v = c.get("/api/audit/verify").json()
    assert v["ok"] is True and v["length"] == 1


def test_foreign_host_rejected(make_client):
    c = make_client()
    assert c.get("/healthz", headers={"host": "evil.example.invalid"}).status_code == 400
    assert c.get("/healthz", headers={"host": "localhost:8765"}).status_code == 200
    with (
        pytest.raises(WebSocketDisconnect) as e,
        c.websocket_connect("ws://evil.example.invalid/ws/live"),
    ):
        pass
    assert e.value.code == 1008


PUBLIC = "voice.example.invalid"  # reserved TLD (RFC 2606): never a real host


def _expect_rejected(c, host):
    assert c.get("/healthz", headers={"host": host}).status_code == 400
    with pytest.raises(WebSocketDisconnect) as e, c.websocket_connect(f"ws://{host}/ws/live"):
        pass
    assert e.value.code == 1008


def test_public_host_rejected_by_default(make_client):
    c = make_client()
    _expect_rejected(c, PUBLIC)
    _expect_rejected(c, f"{PUBLIC}:443")


def test_public_host_accepted_once_configured(tmp_path):
    settings = Settings(gemini_api_key=PLACEHOLDER_KEY, db_path=str(tmp_path / "voice.db"),
                        allowed_hosts=f"127.0.0.1,localhost,{PUBLIC}", _env_file=None)  # fmt: skip
    app = create_app(settings, connect_fn=fake.fake_connect([fake.FakeLiveSession()]))
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    assert c.get("/healthz", headers={"host": PUBLIC}).status_code == 200
    assert c.get("/healthz", headers={"host": f"{PUBLIC}:443"}).status_code == 200
    with c.websocket_connect(f"ws://{PUBLIC}/ws/live") as ws:
        ws.send_text(json.dumps(START))
        assert _next(ws, "ready")["session_id"]
        ws.send_text('{"t":"stop"}')
    assert c.get("/healthz", headers={"host": "localhost:8765"}).status_code == 200
    _expect_rejected(c, "evil.example.invalid")  # the list is still exact: others stay out
