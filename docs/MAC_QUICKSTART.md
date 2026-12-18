# Mac quickstart (tonight)

**Proven (cloud, 2026-12-02):** fallback loop end to end with the `gemini-2.5-flash` stand-in; photo reader; TTS through the relay. 120 offline tests (2026-12-03).
**Reported from your Mac (2026-12-03, old UI):** a Gemini Live call with `turn N relay` rows and propose → EXECUTED.
**New UI (2026-12-03):** `make dev` now shows the redesigned page (screenshots in `docs/screens/`). Get it with a fresh bundle; the old one has the old page.
**Not proven:** fallback on `gemini-3.8-flash` (503 all day); full photo route; the new UI with a real mic or real Gemini.

## Getting the code (there is no remote)

Pick one:
- **Bundle (recommended):** ask Claude for `docsdue-voice.bundle` (the full local git history in one file), save it to `~/Downloads`, then step 1 below.
- **Private GitHub repo:** only if you approve a push; then `git clone` it instead of step 1.
- **Copy the folder** by any means you trust; skip step 1.

## Part 1: fallback live check (about 2 minutes)

1. Unpack the code:
   ```bash
   git clone ~/Downloads/docsdue-voice.bundle ~/code/docsdue-voice && cd ~/code/docsdue-voice
   ```
2. Install uv (once):
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```
   Then open a new terminal and `cd ~/code/docsdue-voice` again.
3. Install dependencies and run the offline tests (expect `117 passed, 3 skipped`; the 3 audio tests run after `make fixtures`):
   ```bash
   uv sync && uv run pytest
   ```
4. Create your private settings file (gitignored, never committed):
   ```bash
   cp .env.example .env && open -e .env
   ```
   In TextEdit set `GEMINI_API_KEY=your-key`, keep `BRAIN_MODEL=gemini-3.8-flash` and `GEMINI_API_VERSION=v1beta`, then save.
5. Run the live check (synthetic data only, stops at the first 429 or 503):
   ```bash
   RUN_LIVE=1 uv run python scripts/live_fallback_check.py
   ```
6. **Pass** = every line starts with `PASS` (A1-A4, B1-B2, C1, D1-D2, T1, Z) and there is no `STOPPED:` line. Evidence is saved to `var/live_fallback.json`.
7. If it stops with 503 (model overloaded), retry later, or run once with the stand-in:
   ```bash
   RUN_LIVE=1 BRAIN_MODEL=gemini-2.5-flash uv run python scripts/live_fallback_check.py
   ```
8. Send back `var/live_fallback.json` and the printed PASS/FAIL lines.
9. Optional, to see the new design in turn-based mode: keep `VOICE_BACKEND=fallback`, run `make dev`, open `http://127.0.0.1:8765` in Chrome. The Call card's label reads `Turn-based · browser speech + Gemini`, and a second chip says what spoke the last reply (`audio: Gemini TTS` or `audio: browser voice`).

## Part 2: Gemini Live (details in `docs/MAC_LIVE_RUNBOOK.md`)

1. In `.env` set `VOICE_BACKEND=live` (keep the key and `GEMINI_API_VERSION=v1beta`).
2. Make the test audio (macOS `say`):
   ```bash
   make fixtures
   ```
   If `make` is missing: `xcode-select --install`.
3. Check Live is listed (expect a line `models/gemini-3.8-live: bidiGenerateContent`):
   ```bash
   RUN_LIVE=1 make probe
   ```
4. Run the Live spike (writes `docs/SPIKE_RESULTS.md`; **pass** = checks 1-5 all `PASS`):
   ```bash
   make spike
   ```
5. Start the app:
   ```bash
   make dev
   ```
6. In Chrome open `http://127.0.0.1:8765` (the new design), wear wired earphones, click **Start call**, allow the microphone. The Call card's label should read `Gemini Live · native audio`, with no typing box or speech-language picker (those are turn-based only). The label only reflects `.env`; the proof that Live is really running is a `turn N` row marked `relay` in the Audit trail.
7. Expect: a Hinglish greeting gets a Hinglish reply; "November ke liye kya baaki hai?" adds a `get checklist` row to the Audit trail and fills Documents; a proposal shows the dark "Waiting for the client's yes" bar with the read-back; "haan" turns it into a green **Recorded** bar with a `sha256` hash, and the header reads "Received 3 of 5 · 2 outstanding"; a busy model shows an amber "Assistant busy" note instead of a reply; talking over the agent stops its audio.
8. Send back `docs/SPIKE_RESULTS.md` and a pass/fail note for step 7.
