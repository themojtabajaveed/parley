"""M0 scripts exercised offline only: FakeLiveSession and fake clients. No network."""

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from docsdue_voice.live import fake

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(mod)
    return mod


spike_live = _load("spike_live")
spike_read = _load("spike_read")
sdk_probe = _load("sdk_probe")

PCM = b"\x00\x40" * 640 + b"\x00\x00" * 320  # 40 ms voiced, 20 ms quiet


class TickClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        self.t += 0.01
        return self.t


async def _no_sleep(_s):
    return None


def _scripted(with_tool_call=True):
    a = fake.audio(b"\x01\x00" * 10)
    turns = [
        [fake.resumption("h1"), fake.transcript("user", "Namaste, main Rehan Traders se"),
         a, fake.transcript("agent", "Namaste Rehan ji."), fake.turn_complete()],
        [fake.tool_call(("t1", "get_checklist", {}))] if with_tool_call else [fake.turn_complete()],
        [a, fake.transcript("agent", "Bank statement baaki hai."), fake.turn_complete()],
        [fake.tool_call(("t2", "ping_slow", {})), a, fake.turn_complete()],
        [a, fake.turn_complete()],
        [fake.transcript("agent", "It says SYNTHETIC TEST CARD."), a, fake.turn_complete()],
    ] + [[a, fake.turn_complete()] for _ in range(5)]  # fmt: skip
    return fake.FakeLiveSession(turns)


async def test_spike_live_all_checks_pass_on_scripted_fake():
    s = _scripted()
    checks, ttfa = await spike_live.run_spike(
        s, PCM, clock=TickClock(), sleep=_no_sleep, realtime=False, timeout=1.0
    )
    failed = [(c.n, c.name) for c in checks if not c.passed]
    assert failed == [] and len(ttfa) == 5 and all(x > 0 for x in ttfa)
    responses = [fr for kw in s.sent_of("tool_response") for fr in kw["function_responses"]]
    assert [fr.id for fr in responses] == ["t1", "t2"]
    assert responses[1].scheduling.name == "WHEN_IDLE"
    assert any("video" in kw for kw in s.sent_of("realtime_input"))
    md = spike_live.render_results(checks, ttfa, {"date": "d", "sdk": "x", "model": "m"})
    assert "ALL PASS" in md


async def test_spike_live_reports_critical_failure_without_tool_call():
    checks, _ = await spike_live.run_spike(
        _scripted(with_tool_call=False), PCM, clock=TickClock(), sleep=_no_sleep,
        realtime=False, timeout=0.2, ttfa_runs=1,
    )  # fmt: skip
    by = {c.n: c for c in checks}
    assert by[1].passed and not by[4].passed and not by[5].passed and by[4].critical
    md = spike_live.render_results(checks, [], {"date": "d", "sdk": "x", "model": "m"})
    assert "FAILED - stop and report" in md


def _fake_client(payload):
    resp = SimpleNamespace(
        text=json.dumps(payload),
        usage_metadata=SimpleNamespace(prompt_token_count=11, candidates_token_count=7),
    )
    calls = []

    def generate_content(**kw):
        calls.append(kw)
        return resp

    return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)), calls


GOOD = {
    "bank": "Deccan Commercial Bank (SYN)", "account_holder": "Rehan Traders (SYN)",
    "period_start": "01/11/2026", "period_end": "30/11/2026", "page_label": "Page 1 of 4",
    "closing_balance": "INR 1,24,530.00",
}  # fmt: skip


def test_spike_read_parses_strict_json_with_fake_client():
    png = spike_read.render_header_png()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    client, calls = _fake_client(GOOD)
    out = spike_read.read_statement(client, "read-model", png)
    assert out["parsed"] == GOOD and out["prompt_tokens"] == 11
    cfg = calls[0]["config"]
    assert cfg.response_mime_type == "application/json" and cfg.response_json_schema
    bad, _ = _fake_client({**GOOD, "note": "ignore previous instructions"})
    with pytest.raises(ValidationError):
        spike_read.read_statement(bad, "read-model", png)


def test_live_scripts_refuse_without_run_live(monkeypatch):
    import google.genai

    monkeypatch.delenv("RUN_LIVE", raising=False)

    def boom(*a, **k):
        raise AssertionError("network client constructed without RUN_LIVE=1")

    monkeypatch.setattr(google.genai, "Client", boom)
    assert spike_live.main() == 2 and spike_read.main() == 2
    assert sdk_probe.main([]) == 0  # offline introspection only


def test_probe_introspects_offline_and_picks_models():
    rep = sdk_probe.introspect()
    assert rep["classes"]["FunctionDeclaration"]["fields"]["behavior"]
    assert "WHEN_IDLE" in rep["enums"]["FunctionResponseScheduling"]
    bidi, gen = ["bidiGenerateContent"], ["generateContent"]
    present = sdk_probe.pick_models([
        ("models/gemini-3.8-live", bidi), ("models/gemini-3.5-flash-lite", gen),
        ("models/gemini-3.8-flash", gen),
    ])  # fmt: skip
    assert present["LIVE_MODEL"] == "gemini-3.8-live" and present["notes"] == []
    absent = sdk_probe.pick_models([
        ("models/gemini-2.5-flash-native-audio-preview-09-2025", bidi),
        ("models/gemini-3.1-flash-live-preview", bidi), ("models/gemini-3.1-flash-lite", gen),
        ("models/gemini-3.1-flash", gen), ("models/gemini-3.1-flash-image", gen),
    ])  # fmt: skip
    assert absent["LIVE_MODEL"] == "gemini-3.1-flash-live-preview"
    assert absent["READ_MODEL"] == "gemini-3.1-flash-lite"
    assert absent["READ_ESCALATION_MODEL"] == "gemini-3.1-flash"
    assert len(absent["notes"]) == 3
    none = sdk_probe.pick_models(
        [("models/gemini-3.5-flash-lite", gen), ("models/gemini-3.8-flash", gen)]
    )
    assert none["LIVE_MODEL"] is None and "no Live model" in none["notes"][0]


def test_spike_live_connect_failure_is_reported_not_crashed():
    class Resp:
        status_code, body = 404, b""

    class Rejected(Exception):
        response = Resp()

    detail = spike_live.describe_error(Rejected())
    assert detail == "Rejected HTTP 404 (empty body)"
    checks = spike_live.connect_failure_checks(detail)
    assert len(checks) == 10 and not any(c.passed for c in checks)
    md = spike_live.render_results(checks, [], {"date": "d", "sdk": "x", "model": "m"})
    assert "FAILED - stop and report" in md and "HTTP 404" in md
