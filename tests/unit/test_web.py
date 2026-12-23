"""Static checks on the web client: hidden blocks stay hidden, the backend is named honestly,
and the synthetic-data note is a footnote, not a banner. (Runtime check: scripts/ui_screens.cjs.)"""

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"
HTML = (WEB / "index.html").read_text("utf-8")
CSS = (WEB / "styles.css").read_text("utf-8")
APP = (WEB / "app.js").read_text("utf-8")


def test_hidden_attribute_beats_component_display_rules():
    # .composer / .meter etc. set display:grid|flex, which would override the UA [hidden] rule
    assert re.search(r"\[hidden\]\s*\{\s*display:\s*none\s*!important;?\s*\}", CSS)


def test_mode_specific_blocks_start_hidden():
    tags = re.findall(r"<[^>]*\bdata-mode=\"(?:live|fallback)\"[^>]*>", HTML)
    assert tags, "expected live/fallback-only blocks"
    for tag in tags:
        assert re.search(r"\shidden(?=[\s>])", tag), f"shown before the backend is known: {tag}"


def test_backend_label_names_the_pipeline():
    assert "Gemini Live · native audio" in APP
    assert "Turn-based · browser speech + Gemini" in APP


def test_synthetic_note_is_a_footnote_not_a_banner():
    assert 'class="banner"' not in HTML
    foot = re.search(r'<footer[^>]*id="footnote"[^>]*>(.*?)</footer>', HTML, re.S)
    assert foot and "Synthetic demo data. Nothing is sent." in foot.group(1)
    assert 'href="#footnote"' in HTML  # the star marker points at it


def test_screen_readers_hear_state_and_outcome():
    assert re.search(r'id="status"[^>]*aria-live="polite"', HTML)
    assert re.search(r'id="announce"[^>]*aria-live="polite"', HTML)  # proposal and outcome
    ui = (WEB / "ui.js").read_text("utf-8")
    assert 'setAttribute("aria-expanded"' in ui  # the "Show N earlier lines" toggle


def test_motion_respects_reduced_motion():
    block = CSS.split("@media (prefers-reduced-motion: reduce)", 1)[1].split("\n}\n", 1)[0]
    assert "animation: none !important" in block and "transition: none !important" in block


def test_websocket_scheme_follows_the_page():
    # wss on https pages, ws otherwise; the host (and port) come from the page, never hard-coded
    assert 'location.protocol === "https:" ? "wss" : "ws"' in APP
    assert "new WebSocket(`${wsScheme}://${location.host}/ws/live`)" in APP
    assert not re.search(r"wss?://(?!\$\{location\.host\})", APP), "hard-coded WebSocket origin"


def test_live_is_the_default_and_the_turn_based_loop_is_the_degradation():
    # The client tries Live unless the server pins the fallback, and it degrades instead of dying.
    assert 'if (cfg.voice_backend === "fallback") return initFallback();' in APP
    assert "function degradeToFallback(" in APP
    assert APP.count("degradeToFallback(") >= 3  # defined, used by init, start and ws.onclose
    assert "function canDoLive(" in APP  # no microphone, no AudioContext: degrade before asking
    assert "navigator.mediaDevices?.getUserMedia" in APP


def test_a_failed_live_start_does_not_leave_the_page_dead():
    # start and an early close both hand over to the turn-based loop rather than a bare error state
    assert 'startLive().catch((err) => degradeToFallback(err.message))' in APP
    assert 'if (!live.sessionId) return degradeToFallback(' in APP
    assert 'id="backend-note"' in HTML  # and it says so, once, in the status row


def test_the_auto_label_does_not_overclaim():
    assert "Gemini Live · native audio, with a turn-based fallback" in APP


def test_a_slow_live_session_degrades_instead_of_hanging():
    assert "LIVE_READY_TIMEOUT_MS = 8000" in APP
    assert "the live session did not start in time" in APP
    assert "live.readyTimer = setTimeout(" in APP


def test_every_action_kind_has_its_own_executed_line():
    # The default EXECUTED line used to say "Marked received", so any kind without its own
    # line would announce a receipt it cannot back. Every kind now carries its own line.
    from docsdue_voice.tools.declarations import KINDS

    ui = (WEB / "ui.js").read_text("utf-8")
    block = re.search(r"const EXECUTED_HINT = \{(.*?)\n\};", ui, re.S)
    assert block, "EXECUTED_HINT block not found"
    hints = dict(re.findall(r'(\w+): "((?:[^"\\]|\\.)*)"', block.group(1)))
    assert set(hints) == set(KINDS), f"missing or stray kinds: {set(KINDS) ^ set(hints)}"
    assert "received" not in hints["record_promise"].lower()
    assert "received" in hints["record_receipt"].lower()
    default = re.search(r'EXECUTED: \["Recorded", "((?:[^"\\]|\\.)*)"\]', ui)
    assert default and "received" not in default.group(1).lower(), (
        "the default outcome line must not claim a receipt"
    )
