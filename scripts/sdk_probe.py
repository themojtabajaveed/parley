"""SDK probe -> docs/SDK_NOTES.md.

Offline (default): introspects the installed google-genai for every field M1 relies on.
RUN_LIVE=1: also step 0 of PLAN A1, client.models.list(), printing models that support
bidiGenerateContent / generateContent and choosing LIVE_MODEL, READ_MODEL and
READ_ESCALATION_MODEL from what the account returns.

    uv run python scripts/sdk_probe.py            # offline report to stdout
    uv run python scripts/sdk_probe.py --write    # refresh the probe block in SDK_NOTES.md
    RUN_LIVE=1 uv run python scripts/sdk_probe.py # adds model discovery (needs GEMINI_API_KEY)
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

NOTES = Path(__file__).resolve().parents[1] / "docs" / "SDK_NOTES.md"
START, END = "<!-- probe:start -->", "<!-- probe:end -->"

WANTED = {
    "LiveConnectConfig": [
        "response_modalities", "system_instruction", "tools", "input_audio_transcription",
        "output_audio_transcription", "realtime_input_config", "context_window_compression",
        "session_resumption", "speech_config", "media_resolution", "proactivity",
        "enable_affective_dialog", "thinking_config",
    ],
    "FunctionDeclaration": ["behavior"],
    "FunctionResponse": ["scheduling", "id", "name", "response"],
    "AutomaticActivityDetection": [
        "disabled", "start_of_speech_sensitivity", "end_of_speech_sensitivity",
        "prefix_padding_ms", "silence_duration_ms",
    ],
    "SlidingWindow": ["target_tokens"],
    "AudioTranscriptionConfig": ["custom_vocabulary"],
    "LiveServerMessage": [
        "tool_call_cancellation", "go_away", "session_resumption_update", "usage_metadata",
    ],
    "LiveServerContent": ["interrupted", "turn_complete", "input_transcription",
                          "output_transcription", "model_turn"],
    "ProactivityConfig": ["proactive_audio"],
    "GenerateContentConfig": ["response_mime_type", "response_json_schema", "response_schema"],
}  # fmt: skip
ENUMS = ["Behavior", "FunctionResponseScheduling", "StartSensitivity", "EndSensitivity",
         "MediaResolution"]  # fmt: skip


def introspect() -> dict:
    import google.genai as genai
    from google.genai import live, types

    report: dict = {"version": genai.__version__, "classes": {}, "enums": {}, "extra": {}}
    for cls_name, fields in WANTED.items():
        cls = getattr(types, cls_name, None)
        have = set(cls.model_fields) if cls is not None else set()
        report["classes"][cls_name] = {
            "exists": cls is not None,
            "fields": {f: f in have for f in fields},
            "all_fields": sorted(have),
        }
    for enum_name in ENUMS:
        enum = getattr(types, enum_name, None)
        report["enums"][enum_name] = [m.name for m in enum] if enum is not None else None
    atc = getattr(types, "AudioTranscriptionConfig", None)
    if atc is not None and "custom_vocabulary" in atc.model_fields:
        report["extra"]["custom_vocabulary_type"] = str(
            atc.model_fields["custom_vocabulary"].annotation
        )
    import inspect

    for meth in ("send_realtime_input", "send_tool_response", "send_client_content", "receive"):
        fn = getattr(live.AsyncSession, meth, None)
        report["extra"][f"AsyncSession.{meth}"] = str(inspect.signature(fn)) if fn else None
    return report


def render(report: dict) -> str:
    out = [f"SDK: `google-genai {report['version']}` (installed, introspected offline)", ""]
    out += ["| Class | Field | Present |", "|---|---|---|"]
    for cls_name, info in report["classes"].items():
        if not info["exists"]:
            out.append(f"| `{cls_name}` | (class) | **MISSING** |")
            continue
        for f, ok in info["fields"].items():
            out.append(f"| `{cls_name}` | `{f}` | {'yes' if ok else '**no**'} |")
    out += ["", "| Enum | Members |", "|---|---|"]
    for name, members in report["enums"].items():
        out.append(f"| `{name}` | {', '.join(members) if members else '**MISSING**'} |")
    out += ["", "Signatures and types:", ""]
    for k, v in report["extra"].items():
        out.append(f"- `{k}`: `{v}`")
    return "\n".join(out)


# ---- model discovery (PLAN A1) ---------------------------------------------------------
def _version_key(name: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", name))


def pick_models(models: list[tuple[str, list[str]]]) -> dict:
    """Choose model ids from (name, supported_actions). Pure, so it is testable offline."""
    norm = [(n.removeprefix("models/"), set(a or [])) for n, a in models]
    live = [n for n, a in norm if "bidiGenerateContent" in a]
    gen = [n for n, a in norm if "generateContent" in a]
    notes = []

    def newest(cands: list[str]) -> str | None:
        return max(cands, key=_version_key) if cands else None

    if "gemini-3.8-live" in live:
        live_model = "gemini-3.8-live"
    else:
        native = [n for n in live if "native-audio" in n or "live" in n]
        live_model = newest(native) or newest(live)
        if live_model:
            notes.append(f"gemini-3.8-live not listed; substituted {live_model}")
        else:
            notes.append(
                "no model lists bidiGenerateContent: no Live model available to substitute"
            )
    if "gemini-3.5-flash-lite" in gen:
        read_model = "gemini-3.5-flash-lite"
    else:
        read_model = newest([n for n in gen if "flash-lite" in n])
        notes.append(f"gemini-3.5-flash-lite not listed; substituted {read_model}")
    excluded = ("lite", "live", "audio", "image", "tts", "embedding")
    if "gemini-3.8-flash" in gen:
        esc_model = "gemini-3.8-flash"
    else:
        esc_model = newest([n for n in gen if "flash" in n and not any(x in n for x in excluded)])
        notes.append(f"gemini-3.8-flash not listed; substituted {esc_model}")
    return {
        "LIVE_MODEL": live_model,
        "READ_MODEL": read_model,
        "READ_ESCALATION_MODEL": esc_model,
        "live_candidates": sorted(live),
        "notes": notes,
    }


def discover() -> dict:
    """Network call: only ever reached with RUN_LIVE=1."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from docsdue_voice.config import Settings
    from docsdue_voice.live.connect import make_client

    client = make_client(Settings())
    models = [(m.name, list(m.supported_actions or [])) for m in client.models.list()]
    for name, actions in sorted(models):
        wanted = [a for a in actions if a in ("bidiGenerateContent", "generateContent")]
        if wanted:
            print(f"{name}: {', '.join(wanted)}")
    return pick_models(models)


def write_block(text: str, path: Path = NOTES) -> None:
    body = path.read_text("utf-8")
    pre, rest = body.split(START, 1)
    _, post = rest.split(END, 1)
    path.write_text(f"{pre}{START}\n{text}\n{END}{post}", "utf-8")


def main(argv: list[str]) -> int:
    report = render(introspect())
    if os.environ.get("RUN_LIVE") == "1":
        picked = discover()
        report += "\n\nModel discovery (RUN_LIVE=1):\n\n" + "\n".join(
            f"- `{k}={picked[k]}`" for k in ("LIVE_MODEL", "READ_MODEL", "READ_ESCALATION_MODEL")
        )
        report += "".join(f"\n- substitution: {n}" for n in picked["notes"])
    else:
        report += "\n\nModel discovery: NOT RUN (needs RUN_LIVE=1 and GEMINI_API_KEY)."
    print(report)
    if "--write" in argv:
        write_block(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
