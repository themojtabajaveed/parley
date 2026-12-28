"""FastAPI relay on 127.0.0.1. Serves the web client, state APIs, WS /ws/live and WS /ws/chirp."""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hmac
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from docsdue_voice import db
from docsdue_voice.backends.base import UnknownClient
from docsdue_voice.backends.sandbox import SandboxBackend
from docsdue_voice.chirp import protocol as chirp
from docsdue_voice.chirp.sink import ChirpSink
from docsdue_voice.config import LOOPBACK_HOSTS, Settings
from docsdue_voice.fallback.brain import BUSY_MESSAGE, Brain, BrainError, FallbackSession
from docsdue_voice.fallback.reader import MAX_PHOTO_BYTES, Reader
from docsdue_voice.fallback.speech import Speech
from docsdue_voice.ledger.audit import AuditLog
from docsdue_voice.ledger.guard import ReadbackGuard
from docsdue_voice.ledger.service import Ledger
from docsdue_voice.live import protocol
from docsdue_voice.live.bridge import LiveBridge, WsSink
from docsdue_voice.live.connect import connect as live_connect
from docsdue_voice.live.connect import make_client
from docsdue_voice.metrics import SessionMetrics
from docsdue_voice.tools.router import SessionContext, ToolRouter, item_key

log = logging.getLogger("docsdue_voice.app")
WEB_DIR = Path(__file__).resolve().parents[2] / "web"


class LoopbackHostMiddleware:
    """Reject any Host header not on the allowlist (DNS-rebinding guard).

    The allowlist is Settings.allowed_hosts: 127.0.0.1 and localhost unless ALLOWED_HOSTS
    names others explicitly. Anything else gets 400 (HTTP) or a policy-violation close (WS).
    """

    def __init__(self, app, allowed_hosts: frozenset[str] = LOOPBACK_HOSTS) -> None:
        self.app = app
        self.allowed_hosts = frozenset(allowed_hosts)

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            host = ""
            for k, v in scope.get("headers", []):
                if k == b"host":
                    host = v.decode("latin-1")
                    break
            hostname = host.rsplit(":", 1)[0] if not host.startswith("[") else host
            if hostname.lower() not in self.allowed_hosts:
                if scope["type"] == "http":
                    resp = PlainTextResponse("host not allowed", status_code=400)
                    await resp(scope, receive, send)
                else:
                    await send({"type": "websocket.close", "code": protocol.POLICY_VIOLATION})
                return
        await self.app(scope, receive, send)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FallbackStart(_Body):
    client_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*$")
    period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class FallbackTurn(_Body):
    text: str = Field(min_length=1, max_length=500)
    lang: str | None = Field(default=None, pattern=r"^(hi-IN|en-IN|typed)$")


class FallbackSpoken(_Body):
    utterance_id: str = Field(min_length=1, max_length=32)


class TtsBody(_Body):
    text: str = Field(min_length=1, max_length=600)


def _brain_error(e: BrainError) -> JSONResponse:
    status = {"rate_limited": 429, "model_busy": 503}.get(e.code, 502)
    body: dict[str, object] = {"error": e.code, "upstream_status": e.status}
    if e.detail:
        # Status, message, quota id and retry delay as the provider gave them. Named
        # fields only, so no prompt and no credential is ever echoed back.
        body["upstream"] = e.detail
    if e.code in ("model_busy", "rate_limited"):
        body["message"] = BUSY_MESSAGE
    return JSONResponse(body, status_code=status)


@dataclass
class LiveSessionState:
    ctx: SessionContext
    metrics: SessionMetrics


def create_app(settings: Settings, connect_fn=None, genai_client=None) -> FastAPI:
    conn = db.connect(settings.db_path)
    backend = SandboxBackend(conn)
    backend.seed_if_empty()
    audit = AuditLog(conn)
    ledger = Ledger(
        conn, backend, audit, ttl_s=settings.action_ttl_s, undo_window_s=settings.undo_window_s
    )
    sessions: dict[str, LiveSessionState] = {}
    connect_fn = connect_fn or live_connect
    genai_client = genai_client or make_client(settings)  # no network until a call is made
    brain = Brain(settings, genai_client)
    speech = Speech(settings, genai_client)
    reader = Reader(settings, genai_client)
    fallback: dict[str, FallbackSession] = {}
    live_lock = asyncio.Lock()  # one Live session at a time (quota discipline, PLAN A8)
    chirp_slots = asyncio.Semaphore(settings.chirp_max_sessions)  # Live sessions for /ws/chirp
    chirp_state = {"open": 0}  # CHIRP connections whose handler has not finished (tests read it)
    if settings.chirp_username is None and settings.allowed_hosts - LOOPBACK_HOSTS:
        log.warning("/ws/chirp has no basic auth while ALLOWED_HOSTS names a non-loopback host")

    app = FastAPI(title="DocsDue Voice (SYNTHETIC)", docs_url=None, redoc_url=None)
    app.add_middleware(LoopbackHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.state.settings = settings
    app.state.backend = backend
    app.state.ledger = ledger
    app.state.brain = brain
    app.state.audit = audit
    app.state.sessions = sessions
    app.state.chirp = chirp_state
    app.state.chirp_slots = chirp_slots

    if WEB_DIR.is_dir():
        app.mount("/web", StaticFiles(directory=WEB_DIR), name="web")

    @app.get("/")
    async def landing():
        return FileResponse(WEB_DIR / "landing.html")

    @app.get("/app")
    async def index():
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.get("/api/clients")
    async def clients():
        return backend.list_clients()

    @app.get("/api/sessions/{session_id}/state")
    async def session_state(session_id: str):
        st = sessions.get(session_id)
        if st is None:
            raise HTTPException(404, "unknown session")
        cl = backend.get_checklist(st.ctx.client_id, st.ctx.period)
        actions = []
        for a in ledger.list(session_id):
            view = a.model_dump()
            view["item_id"] = item_key(a.item_id)
            actions.append(view)
        return {
            "session_id": session_id,
            "client": cl["client"],
            "period": cl["period"],
            "notice": cl["notice"],
            "checklist": [
                {
                    "item_id": i["key"],
                    "label": i["label"],
                    "status": i["status"],
                    "promised_for": i.get("promised_for"),
                }
                for i in cl["items"]
            ],
            "ledger": actions,
            "metrics": st.metrics.snapshot(),
        }

    @app.get("/api/audit/verify")
    async def audit_verify():
        return audit.verify()

    @app.get("/api/config")
    async def config():
        return {"voice_backend": settings.voice_backend, "stt_langs": ["hi-IN", "en-IN"]}

    # ---- fallback voice loop (PLAN Appendix B): turn-based over plain HTTPS ----------
    def _fb(session_id: str) -> FallbackSession:
        sess = fallback.get(session_id)
        if sess is None:
            raise HTTPException(404, "unknown session")
        return sess

    @app.post("/api/fallback/sessions")
    async def fallback_start(body: FallbackStart):
        try:
            cl = backend.get_checklist(body.client_id, body.period)
        except UnknownClient:
            raise HTTPException(404, "unknown client or period") from None
        session_id = uuid.uuid4().hex[:12]
        ctx = SessionContext(session_id, body.client_id, body.period, cl["client"])
        metrics = SessionMetrics(session_id)
        guard = ReadbackGuard(ttl_s=settings.action_ttl_s, grace_ms=settings.confirm_grace_ms)
        sess = FallbackSession(ctx=ctx, router=None, guard=guard, metrics=metrics)  # type: ignore[arg-type]
        sess.router = ToolRouter(ctx, backend, ledger, guard, metrics, emit=sess.emit)
        fallback[session_id] = sess
        sessions[session_id] = LiveSessionState(ctx, metrics)
        return {"session_id": session_id, "client": cl["client"], "period": cl["period"]}

    @app.post("/api/fallback/sessions/{session_id}/turn")
    async def fallback_turn(session_id: str, body: FallbackTurn):
        sess = _fb(session_id)
        try:
            return await brain.turn(sess, body.text.strip())
        except BrainError as e:
            return _brain_error(e)

    @app.post("/api/fallback/sessions/{session_id}/spoken")
    async def fallback_spoken(session_id: str, body: FallbackSpoken):
        return {"recorded": _fb(session_id).mark_spoken(body.utterance_id)}

    @app.post("/api/fallback/sessions/{session_id}/photo")
    async def fallback_photo(session_id: str, request: Request):
        sess = _fb(session_id)
        if int(request.headers.get("content-length") or 0) > MAX_PHOTO_BYTES:
            raise HTTPException(413, "photo too large")
        mime = (request.headers.get("content-type") or "").split(";")[0].strip()
        try:
            reading = await reader.read(await request.body(), mime)
            text = "[Photo reading] " + reading.model_dump_json()
            result = await brain.turn(sess, text, observe=False)
        except BrainError as e:
            return _brain_error(e)
        return {**result, "reading": reading.model_dump()}

    @app.post("/api/fallback/tts")
    async def fallback_tts(body: TtsBody):
        try:
            audio = await speech.synthesize(body.text)
        except BrainError as e:
            return _brain_error(e)  # the client falls back to browser speech synthesis
        return Response(content=audio, media_type="audio/wav")

    @app.websocket("/ws/live")
    async def ws_live(ws: WebSocket):
        await ws.accept()
        try:
            first = await ws.receive()
            start = protocol.parse_start(first.get("text"))
            cl = backend.get_checklist(start.client_id, start.period)
        except (protocol.ProtocolError, UnknownClient):
            await ws.close(code=protocol.POLICY_VIOLATION)
            return
        except WebSocketDisconnect:
            return

        if live_lock.locked():
            await ws.send_text(protocol.event("error", code="busy", message="A call is live."))
            await ws.close(code=protocol.POLICY_VIOLATION)
            return

        async with live_lock:
            session_id = uuid.uuid4().hex[:12]
            ctx = SessionContext(session_id, start.client_id, start.period, cl["client"])
            metrics = SessionMetrics(session_id)
            sessions[session_id] = LiveSessionState(ctx, metrics)
            sink = WsSink(ws)
            guard = ReadbackGuard(ttl_s=settings.action_ttl_s, grace_ms=settings.confirm_grace_ms)
            router = ToolRouter(ctx, backend, ledger, guard, metrics, emit=sink.event)
            bridge = LiveBridge(settings, router, sink, connect_fn=connect_fn)
            inbound: asyncio.Queue = asyncio.Queue(maxsize=500)
            writer = asyncio.create_task(sink.run())
            await sink.event("ready", session_id=session_id)

            async def reader() -> None:
                try:
                    while True:
                        msg = await ws.receive()
                        if msg["type"] == "websocket.disconnect":
                            break
                        frame = protocol.parse_client_frame(
                            text=msg.get("text"), data=msg.get("bytes")
                        )
                        await inbound.put(frame)
                        if isinstance(frame, protocol.Stop):
                            break
                except protocol.ProtocolError:
                    await sink.event("error", code="protocol", message="bad frame")
                    await sink.drain()  # the client should learn why before the close
                    with contextlib.suppress(Exception):
                        await ws.close(code=protocol.POLICY_VIOLATION)
                except (WebSocketDisconnect, RuntimeError):
                    pass
                finally:
                    await inbound.put(protocol.Stop())

            read_task = asyncio.create_task(reader())
            try:
                await bridge.run(inbound)
            except Exception as e:
                log.warning("bridge ended with %s", type(e).__name__)
            finally:
                read_task.cancel()
                await sink.drain()
                writer.cancel()
                with contextlib.suppress(Exception):
                    await ws.close()

    # ---- CHIRP (Cekura) ----------------------------------------------------------------
    def chirp_authorized(ws: WebSocket) -> bool:
        if settings.chirp_username is None or settings.chirp_password is None:
            return True
        scheme, _, token = ws.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "basic" or not token.strip():
            return False
        try:
            given = base64.b64decode(token.strip(), validate=True)
        except (binascii.Error, ValueError):
            return False
        expected = (
            f"{settings.chirp_username.get_secret_value()}:"
            f"{settings.chirp_password.get_secret_value()}"
        ).encode()
        return hmac.compare_digest(given, expected)

    async def refuse_upgrade(ws: WebSocket) -> None:
        if "websocket.http.response" in ws.scope.get("extensions", {}):
            await ws.send_denial_response(PlainTextResponse("forbidden", status_code=403))
        else:  # closing before accept makes the server answer the upgrade with HTTP 403
            await ws.close(code=chirp.POLICY_VIOLATION)

    async def chirp_reader(ws: WebSocket, sink: ChirpSink, inbound: asyncio.Queue) -> None:
        sid = sink.session_id
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                try:
                    frame = chirp.parse_frame(text=msg.get("text"), data=msg.get("bytes"))
                except chirp.ProtocolError as e:  # recoverable: drop the frame, keep the line
                    sink.client_error(e.code, e.message)
                    continue
                if isinstance(frame, chirp.AudioIn):
                    if not sink.farewell:  # the call has ended: nothing more reaches Live
                        await inbound.put(frame)
                elif isinstance(frame, chirp.ClientError):
                    log.warning("chirp %s peer error %s: %s", sid, frame.code, frame.message)
                else:  # Live has its own VAD; Cekura's speech events are informational
                    log.info("chirp %s peer %s %s", sid, type(frame).__name__, frame.utterance_id)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            await inbound.put(chirp.Stop())

    def abandon_acquire(acquire: asyncio.Future) -> None:
        """Drop a pending slot acquire; if it wins the race anyway, hand the slot back."""

        def give_back(t: asyncio.Future) -> None:
            if not t.cancelled() and t.exception() is None:
                chirp_slots.release()

        acquire.add_done_callback(give_back)
        acquire.cancel()

    async def take_chirp_slot(read_task: asyncio.Task) -> bool:
        """Wait for a Live slot; give up when the client leaves or the wait runs out."""
        acquire = asyncio.ensure_future(chirp_slots.acquire())
        try:
            await asyncio.wait(
                {acquire, read_task},
                timeout=settings.chirp_slot_wait_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
        except BaseException:  # the handler itself was cancelled: never strand a slot
            abandon_acquire(acquire)
            raise
        if acquire.done() and not acquire.cancelled():
            return True
        abandon_acquire(acquire)
        return False

    async def run_chirp_bridge(sink: ChirpSink, inbound: asyncio.Queue, client_id, period, cl):
        session_id = sink.session_id
        ctx = SessionContext(session_id, client_id, period, cl["client"])
        metrics = SessionMetrics(session_id)
        sessions[session_id] = LiveSessionState(ctx, metrics)
        guard = ReadbackGuard(ttl_s=settings.action_ttl_s, grace_ms=settings.confirm_grace_ms)
        router = ToolRouter(ctx, backend, ledger, guard, metrics, emit=sink.event)
        bridge = LiveBridge(settings, router, sink, connect_fn=connect_fn)
        try:
            await bridge.run(inbound)
        except Exception as e:
            log.warning("chirp %s bridge ended with %s", session_id, type(e).__name__)
            sink.fail("The voice agent stopped.")

    @app.websocket("/ws/chirp")
    async def ws_chirp(ws: WebSocket):
        if not chirp_authorized(ws):
            await refuse_upgrade(ws)
            return
        await ws.accept()
        try:  # Cekura fills these URL placeholders per run; Settings gives the defaults
            start = FallbackStart(
                client_id=ws.query_params.get("client_id") or settings.chirp_client_id,
                period=ws.query_params.get("period") or settings.chirp_period,
            )
            cl = backend.get_checklist(start.client_id, start.period)
        except (ValidationError, UnknownClient):
            await ws.close(code=chirp.POLICY_VIOLATION)
            return

        chirp_state["open"] += 1
        sink = ChirpSink(ws, uuid.uuid4().hex[:12])
        inbound: asyncio.Queue = asyncio.Queue(maxsize=500)
        writer = asyncio.create_task(sink.run())
        read_task = asyncio.create_task(chirp_reader(ws, sink, inbound))
        # After a goodbye the writer closes 1000; ending the reader puts Stop on inbound,
        # which ends the Live session.
        sink.on_farewell = read_task.cancel
        log.info("chirp %s open: %s %s", sink.session_id, start.client_id, start.period)
        try:
            if await take_chirp_slot(read_task):
                try:
                    await run_chirp_bridge(sink, inbound, start.client_id, start.period, cl)
                finally:
                    chirp_slots.release()
            elif not read_task.done():
                log.warning("chirp %s refused: all CHIRP slots busy", sink.session_id)
                sink.fail("All voice sessions are busy. Try again shortly.")
        finally:
            try:
                await reap(read_task)
                await sink.drain()  # let the client hear why, if we are closing on an error
                await reap(writer)
                if sink.close_code is None:
                    with contextlib.suppress(Exception):
                        await ws.close(code=chirp.NORMAL_CLOSE)
            finally:  # also when the server cancels this handler mid-cleanup (shutdown)
                read_task.cancel()
                writer.cancel()
                chirp_state["open"] -= 1
                log.info("chirp %s closed: %d frames out", sink.session_id, sink.frames_out)

    return app


async def reap(*tasks: asyncio.Task) -> None:
    """Cancel helper tasks and wait until they have finished.

    asyncio.wait, not gather: if this handler is itself cancelled while it waits (the server
    or the ASGI test portal cancelling the connection), gather would raise the helper's own
    bare CancelledError in place of the one delivered to us. The canceller (anyio's cancel
    scope) then does not recognise it as its own cancellation and lets it escape the route.
    asyncio.wait never raises a child's result, so our own cancellation is what propagates.
    """
    for t in tasks:
        t.cancel()
    await asyncio.wait(tasks)


def create_app_from_env() -> FastAPI:
    logging.basicConfig(level=logging.INFO)
    return create_app(Settings())
