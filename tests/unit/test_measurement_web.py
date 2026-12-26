"""The measurement pack's client side: a browser call is labelled as one, every turn is timed
from the client's last speech, and a stage that was not measured is exported as null."""

from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"
HTML = (WEB / "index.html").read_text("utf-8")
FALLBACK = (WEB / "fallback.js").read_text("utf-8")
UI = (WEB / "ui.js").read_text("utf-8")


def test_condition_is_chosen_before_the_call_and_has_the_three_values():
    select = HTML.split('id="condition"', 1)[1].split("</select>", 1)[0]
    for value in ("clean", "interrupted", "noisy"):
        assert f'value="{value}"' in select


def test_each_call_can_be_exported_as_json():
    assert 'id="export-json"' in HTML
    assert 'downloadJSON(payload, `parley-${fb.sid ?? "session"}-turns.json`)' in FALLBACK
    assert "export function downloadJSON(" in UI


def test_the_export_says_it_was_a_browser_call():
    assert 'kind: "browser_call"' in FALLBACK
    assert "No PSTN, no carrier, no handset, no international routing" in FALLBACK


def test_the_turn_clock_starts_at_the_clients_last_speech():
    # speechend is the moment a person would call "when I stopped talking"
    assert "rec.onspeechend = () =>" in FALLBACK
    assert "fb.speechEndAt = performance.now()" in FALLBACK
    assert "started_from:" in FALLBACK and '"speech_end"' in FALLBACK


def test_stages_are_measured_separately():
    for stage in ("stt_finalize_ms", "brain_ms", "tts_first_audio_ms"):
        assert stage in UI and stage in FALLBACK


def test_an_unmeasured_stage_is_null_never_zero():
    assert "v == null || Number.isNaN(v) ? null" in UI
    assert ".filter((v) => typeof v === \"number\")" in UI


def test_a_failed_turn_is_not_recorded_as_a_slow_turn():
    block = FALLBACK.split("if (!r.ok)", 1)[1].split("setPhase(\"listening\");", 1)[0]
    assert "fb.speechEndAt = null" in block and "fb.respAt = null" in block
