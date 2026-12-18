"""Offline UI demo: the real app and safety spine, with a scripted stand-in for Gemini.

No network, no key. The brain stand-in picks tools by keyword; everything after that (router,
ledger, read-back guard, audit chain) is the production code path. TTS returns short silence.
Used for screenshots (scripts/ui_screens.mjs). Binds to 127.0.0.1 only.

    uv run python scripts/ui_demo.py [port] [fallback|live]
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import uvicorn
from google.genai import errors, types

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docsdue_voice.app import create_app  # noqa: E402
from docsdue_voice.config import Settings  # noqa: E402

REPLIES = {
    "get_checklist": "November ke liye teen documents baaki hain: business bank statement, "
    "purchase invoices aur credit notes. Inmein se kya de diya hai?",
    "confirm_action": "Ho gaya. Business bank statement record kar diya, "
    "accountant review karenge.",
    "cancel_action": "Theek hai, kuch record nahi kiya.",
    "undo_action": "Undo kar diya. Bank statement wapas missing hai.",
}


def _says(*parts: types.Part) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=list(parts)))]
    )


def _call(name: str, args: dict | None = None) -> types.GenerateContentResponse:
    return _says(types.Part(function_call=types.FunctionCall(name=name, args=args or {})))


def _last_action_id(contents: list[types.Content]) -> str | None:
    for content in reversed(contents):
        for p in content.parts or []:
            r = p.function_response.response if p.function_response else None
            if r and "action_id" in r:
                return r["action_id"]
    return None


class DemoModels:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def generate_content(self, *, model, contents, config):
        if model == self.settings.tts_model:  # 0.4 s of 24 kHz PCM16 silence
            blob = types.Blob(data=b"\0\0" * 9600, mime_type="audio/L16;codec=pcm;rate=24000")
            return _says(types.Part(inline_data=blob))
        last = contents[-1]
        done = [p.function_response for p in last.parts or [] if p.function_response]
        if done:
            fr = done[0]
            if fr.name == "propose_action":
                return _says(types.Part(text=(fr.response or {}).get("readback", "Confirm?")))
            return _says(types.Part(text=REPLIES.get(fr.name, "Theek hai.")))
        said = (last.parts[0].text or "").lower()
        # screenshot triggers for the two failure looks (the real brain error path handles them)
        if "busy" in said:  # 503 twice: retried once, then reported as busy
            raise errors.ServerError(503, {"error": {"code": 503, "message": "high demand",
                                                     "status": "UNAVAILABLE"}})  # fmt: skip
        if "broken" in said:  # 500: reported as a model error
            raise errors.ServerError(500, {"error": {"code": 500, "message": "internal",
                                                     "status": "INTERNAL"}})  # fmt: skip
        if any(w in said for w in ("haan", "yes", "हाँ", "ha ")):
            return _call("confirm_action", {"action_id": _last_action_id(contents)})
        if any(w in said for w in ("undo", "अंडू")):
            return _call("undo_action", {"action_id": _last_action_id(contents)})
        if any(w in said for w in ("nahi", "no ", "नहीं")):
            aid = _last_action_id(contents)
            return _call("cancel_action", {"action_id": aid, "reason": "client"})
        if any(w in said for w in ("bank", "statement", "स्टेटमेंट")):
            return _call("propose_action", {
                "kind": "record_receipt", "item_id": "bank_statement_business",
                "summary": "Deccan Commercial Bank (SYN) business statement, November 2026",
            })  # fmt: skip
        return _call("get_checklist")


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    # "live" serves the Live-mode UI for an idle screenshot; no Live call is made
    backend = sys.argv[2] if len(sys.argv) > 2 else "fallback"
    tmp = tempfile.mkdtemp()
    settings = Settings(gemini_api_key="offline-demo", db_path=f"{tmp}/voice.db",
                        voice_backend=backend, _env_file=None)  # fmt: skip
    fake = SimpleNamespace(aio=SimpleNamespace(models=DemoModels(settings)))
    app = create_app(settings, genai_client=fake)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
