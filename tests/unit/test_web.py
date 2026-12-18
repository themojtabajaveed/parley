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
