"""M0 live spike (RUN_LIVE=1 only). Writes docs/SPIKE_RESULTS.md from a real run.

Critical: 1 audio received; 2 input transcript; 3 output transcript; 4 BLOCKING get_checklist
tool_call after "Call get_checklist now."; 5 tool response accepted and spoken about.
Non-critical: 6 NON_BLOCKING ping_slow answered 2 s later with WHEN_IDLE; 7 one JPEG frame
described; 8 session_resumption_update with new_handle; 9 TTFA x5; 10 v1beta proactive
audio + affective dialog accepted.

run_spike() takes any LiveSessionLike, so tests drive it with FakeLiveSession, offline.
"""

from __future__ import annotations

import asyncio
import io
import os
import sys
import time
import wave
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from google.genai import types

ROOT = Path(__file__).resolve().parents[1]
HELLO = ROOT / "tests" / "fixtures" / "audio" / "hello.wav"
RESULTS = ROOT / "docs" / "SPIKE_RESULTS.md"
CHUNK = 640  # 20 ms of 16 kHz PCM16
VOICED_RMS = 500
TURN_TIMEOUT_S = 20.0


@dataclass
class Check:
    n: int
    name: str
    critical: bool
    passed: bool = False
    detail: str = ""


@dataclass
class Obs:
    audio_chunks: int = 0
    in_tx: list[str] = field(default_factory=list)
    out_tx: list[str] = field(default_factory=list)
    tool_calls: list[types.FunctionCall] = field(default_factory=list)
    handles: list[str] = field(default_factory=list)
    turn_completes: int = 0
    first_audio_ts: float | None = None


def spike_tools() -> list[types.Tool]:
    return [
        types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name="get_checklist",
                    description="Get the client's document checklist for this period.",
                    behavior=types.Behavior.BLOCKING,
                ),
                types.FunctionDeclaration(
                    name="ping_slow",
                    description="A slow background check. Call it when asked.",
                    behavior=types.Behavior.NON_BLOCKING,
                ),
            ]
        )
    ]


def spike_config(*, flags: bool = False) -> types.LiveConnectConfig:
    kw: dict = {
        "response_modalities": [types.Modality.AUDIO],
        "system_instruction": types.Content(
            parts=[types.Part(text="You are a test assistant. Reply in one short sentence.")]
        ),
        "tools": spike_tools(),
        "input_audio_transcription": types.AudioTranscriptionConfig(),
        "output_audio_transcription": types.AudioTranscriptionConfig(),
        "context_window_compression": types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow()
        ),
        "session_resumption": types.SessionResumptionConfig(),
    }
    if flags:
        kw["proactivity"] = types.ProactivityConfig(proactive_audio=True)
        kw["enable_affective_dialog"] = True
    return types.LiveConnectConfig(**kw)


def load_pcm(path: Path = HELLO) -> bytes:
    with wave.open(str(path), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2), path
        return w.readframes(w.getnframes())


def _rms(chunk: bytes) -> float:
    sys.path.insert(0, str(ROOT / "src"))
    from docsdue_voice.live.latency import rms_int16

    return rms_int16(chunk)


def _observe(obs: Obs, msg: types.LiveServerMessage, clock) -> None:
    sc = msg.server_content
    if sc:
        for part in (sc.model_turn.parts if sc.model_turn else None) or []:
            if part.inline_data and (part.inline_data.mime_type or "").startswith("audio/"):
                obs.audio_chunks += 1
                if obs.first_audio_ts is None:
                    obs.first_audio_ts = clock()
        if sc.input_transcription and sc.input_transcription.text:
            obs.in_tx.append(sc.input_transcription.text)
        if sc.output_transcription and sc.output_transcription.text:
            obs.out_tx.append(sc.output_transcription.text)
        if sc.turn_complete:
            obs.turn_completes += 1
    if msg.tool_call:
        obs.tool_calls.extend(msg.tool_call.function_calls or [])
    upd = msg.session_resumption_update
    if upd and upd.new_handle:
        obs.handles.append(upd.new_handle)


async def collect(session, obs: Obs, until, clock, timeout: float, on_msg=None) -> bool:
    """Read messages (re-entering receive() after each turn) until `until()` or timeout."""

    async def _loop() -> None:
        while True:
            async for msg in session.receive():
                _observe(obs, msg, clock)
                if on_msg is not None:
                    await on_msg(msg)
                if until():
                    return

    try:
        await asyncio.wait_for(_loop(), timeout)
        return True
    except TimeoutError:
        return False


async def stream_audio(session, pcm: bytes, clock, sleep, realtime: bool) -> float | None:
    """Send PCM in 20 ms chunks then 1.5 s of silence; return the last voiced chunk time."""
    last_voiced = None
    silence = b"\x00" * CHUNK
    chunks = [pcm[i : i + CHUNK] for i in range(0, len(pcm), CHUNK)] + [silence] * 75
    for c in chunks:
        await session.send_realtime_input(
            audio=types.Blob(data=c, mime_type="audio/pcm;rate=16000")
        )
        if _rms(c) > VOICED_RMS:
            last_voiced = clock()
        if realtime:
            await sleep(0.02)
    return last_voiced


def _text(t: str) -> types.Content:
    return types.Content(role="user", parts=[types.Part(text=t)])


def synthetic_jpeg() -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (640, 360), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([40, 40, 600, 320], outline="black", width=6)
    d.text((80, 160), "SYNTHETIC TEST CARD", fill="black")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()


async def run_spike(
    session,
    pcm: bytes,
    *,
    clock=time.monotonic,
    sleep=asyncio.sleep,
    realtime: bool = True,
    timeout: float = TURN_TIMEOUT_S,
    ttfa_runs: int = 5,
) -> tuple[list[Check], list[float]]:
    checks = {
        n: Check(n, name, n <= 5)
        for n, name in [
            (1, "Audio received"), (2, "Input transcript non-empty"),
            (3, "Output transcript non-empty"), (4, "BLOCKING get_checklist tool_call"),
            (5, "Tool response accepted and spoken about"),
            (6, "NON_BLOCKING ping_slow answered with WHEN_IDLE"), (7, "JPEG frame described"),
            (8, "session_resumption_update with new_handle"), (9, "TTFA x5"),
        ]
    }  # fmt: skip
    obs = Obs()

    # 1-3: greeting audio
    await stream_audio(session, pcm, clock, sleep, realtime)
    await collect(session, obs, lambda: obs.turn_completes >= 1, clock, timeout)
    checks[1].passed, checks[1].detail = obs.audio_chunks > 0, f"{obs.audio_chunks} chunks"
    checks[2].passed, checks[2].detail = bool("".join(obs.in_tx).strip()), "".join(obs.in_tx)[:80]
    checks[3].passed, checks[3].detail = bool("".join(obs.out_tx).strip()), "".join(obs.out_tx)[:80]

    # 4-5: BLOCKING tool
    answered: dict[str, int] = {}

    async def answer_checklist(msg) -> None:
        for fc in (msg.tool_call.function_calls if msg.tool_call else None) or []:
            if fc.name == "get_checklist" and "checklist" not in answered:
                answered["checklist"] = obs.audio_chunks
                answered["tx"] = len(obs.out_tx)
                answered["turns"] = obs.turn_completes
                items = [{"item_id": "bank_statement_business", "status": "missing"}]
                await session.send_tool_response(
                    function_responses=[
                        types.FunctionResponse(id=fc.id, name=fc.name, response={"items": items})
                    ]
                )

    await session.send_client_content(turns=_text("Call get_checklist now."), turn_complete=True)
    await collect(
        session, obs,
        lambda: "checklist" in answered and obs.turn_completes > answered["turns"]
        and obs.audio_chunks > answered["checklist"],
        clock, timeout, answer_checklist,
    )  # fmt: skip
    checks[4].passed = "checklist" in answered
    if checks[4].passed:
        spoke = obs.audio_chunks > answered["checklist"] and len(obs.out_tx) > answered["tx"]
        checks[5].passed = spoke
        checks[5].detail = "".join(obs.out_tx[answered["tx"] :])[:80]

    # 6: NON_BLOCKING + WHEN_IDLE, answered 2 s later
    slow: dict[str, object] = {}

    async def see_ping(msg) -> None:
        for fc in (msg.tool_call.function_calls if msg.tool_call else None) or []:
            if fc.name == "ping_slow":
                slow["fc"] = fc

    await session.send_client_content(turns=_text("Call ping_slow now."), turn_complete=True)
    if await collect(session, obs, lambda: "fc" in slow, clock, timeout, see_ping):
        await sleep(2.0)
        fc = slow["fc"]
        mark = obs.audio_chunks
        await session.send_tool_response(
            function_responses=[
                types.FunctionResponse(
                    id=fc.id, name=fc.name, response={"result": "pong"},
                    scheduling=types.FunctionResponseScheduling.WHEN_IDLE,
                )
            ]
        )  # fmt: skip
        checks[6].passed = await collect(
            session, obs, lambda: obs.audio_chunks > mark, clock, timeout
        )

    # 7: one JPEG frame
    tx_mark, turns_mark = len(obs.out_tx), obs.turn_completes
    await session.send_realtime_input(
        video=types.Blob(data=synthetic_jpeg(), mime_type="image/jpeg")
    )
    await session.send_client_content(
        turns=_text("In one short sentence, what is written in the image I just sent?"),
        turn_complete=True,
    )
    await collect(session, obs, lambda: obs.turn_completes > turns_mark, clock, timeout)
    said = "".join(obs.out_tx[tx_mark:])
    checks[7].passed, checks[7].detail = bool(said.strip()), said[:80]

    # 9: TTFA x5 (last voiced uplink chunk -> first model audio)
    ttfa: list[float] = []
    for _ in range(ttfa_runs):
        obs.first_audio_ts = None
        turns_mark = obs.turn_completes
        last_voiced = await stream_audio(session, pcm, clock, sleep, realtime)
        done = lambda mark=turns_mark: obs.turn_completes > mark  # noqa: E731
        await collect(session, obs, done, clock, timeout)
        if obs.first_audio_ts is not None and last_voiced is not None:
            ttfa.append(round((obs.first_audio_ts - last_voiced) * 1000, 1))
    checks[9].passed = len(ttfa) == ttfa_runs
    checks[9].detail = f"{len(ttfa)}/{ttfa_runs} samples"

    # 8: resumption handle (any time during the session)
    checks[8].passed, checks[8].detail = bool(obs.handles), f"{len(obs.handles)} updates"
    return [checks[n] for n in sorted(checks)], ttfa


CHECK_NAMES = [
    (1, "Audio received"), (2, "Input transcript non-empty"),
    (3, "Output transcript non-empty"), (4, "BLOCKING get_checklist tool_call"),
    (5, "Tool response accepted and spoken about"),
    (6, "NON_BLOCKING ping_slow answered with WHEN_IDLE"), (7, "JPEG frame described"),
    (8, "session_resumption_update with new_handle"), (9, "TTFA x5"),
    (10, "v1beta proactive_audio + affective_dialog accepted"),
]  # fmt: skip


def describe_error(e: Exception) -> str:
    """Status code and type only: never request headers or credentials."""
    response = getattr(e, "response", None)
    status = getattr(response, "status_code", None)
    body = (getattr(response, "body", b"") or b"")[:200].decode("utf-8", "replace").strip()
    parts = [type(e).__name__] + ([f"HTTP {status}"] if status else [])
    return " ".join(parts) + (f": {body}" if body else " (empty body)" if status else "")


def connect_failure_checks(detail: str) -> list[Check]:
    return [
        Check(n, name, n <= 5, False, f"not reached: connect failed ({detail})" if n > 1 else
              f"connect failed ({detail})")
        for n, name in CHECK_NAMES
    ]  # fmt: skip


def render_results(checks: list[Check], ttfa: list[float], meta: dict) -> str:
    lines = [
        "# M0 Spike results", "",
        f"- Date: {meta['date']}", f"- SDK: google-genai {meta['sdk']}",
        f"- Live model: `{meta['model']}`", "",
        "| # | Check | Critical | Result | Detail |", "|---|---|---|---|---|",
    ]  # fmt: skip
    for c in checks:
        res = "PASS" if c.passed else "FAIL"
        lines.append(f"| {c.n} | {c.name} | {'yes' if c.critical else 'no'} | {res} | {c.detail} |")
    lines += ["", f"TTFA ms (n={len(ttfa)}): {', '.join(map(str, ttfa)) or 'none'}", ""]
    ok = all(c.passed for c in checks if c.critical)
    lines.append("M0 critical checks: " + ("ALL PASS" if ok else "FAILED - stop and report"))
    return "\n".join(lines) + "\n"


async def _live_main() -> int:
    sys.path.insert(0, str(ROOT / "src"))
    import google.genai as genai

    from docsdue_voice.config import Settings
    from docsdue_voice.live.connect import make_client

    settings = Settings()
    client = make_client(settings)
    try:
        async with client.aio.live.connect(model=settings.live_model, config=spike_config()) as s:
            checks, ttfa = await run_spike(s, load_pcm())
    except Exception as e:  # record the failure instead of crashing (status only)
        checks, ttfa = connect_failure_checks(describe_error(e)), []
        meta = {
            "date": datetime.now(UTC).isoformat(timespec="seconds"),
            "sdk": genai.__version__,
            "model": settings.live_model,
        }
        RESULTS.write_text(render_results(checks, ttfa, meta), "utf-8")
        print(RESULTS.read_text("utf-8"))
        return 1

    flags = Check(10, "v1beta proactive_audio + affective_dialog accepted", False)
    try:
        beta = genai.Client(
            api_key=settings.gemini_api_key.get_secret_value(),
            http_options=types.HttpOptions(api_version="v1beta"),
        )
        async with beta.aio.live.connect(
            model=settings.live_model, config=spike_config(flags=True)
        ) as s:
            obs = Obs()
            await s.send_client_content(turns=_text("Say hello."), turn_complete=True)
            flags.passed = await collect(
                s, obs, lambda: obs.turn_completes >= 1, time.monotonic, TURN_TIMEOUT_S
            )
    except Exception as e:  # type only; never print request details
        flags.detail = type(e).__name__
    checks.append(flags)

    meta = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "sdk": genai.__version__,
        "model": settings.live_model,
    }
    RESULTS.write_text(render_results(checks, ttfa, meta), "utf-8")
    print(RESULTS.read_text("utf-8"))
    return 0 if all(c.passed for c in checks if c.critical) else 1


def main() -> int:
    if os.environ.get("RUN_LIVE") != "1":
        print("spike_live: set RUN_LIVE=1 to run against the Live API (needs GEMINI_API_KEY).")
        return 2
    return asyncio.run(_live_main())


if __name__ == "__main__":
    raise SystemExit(main())
