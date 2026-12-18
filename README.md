# DocsDue Voice

The voice layer of DocsDue for the Build with Google Gemini hackathon (PS02): a local relay
between Chrome and the Gemini Live API, with five curated tools, a read-back guard, an
action ledger and a sha256 audit chain. **Synthetic data only. Nothing is sent.** Private,
local, loopback only.

Two voice backends (`VOICE_BACKEND`, default `fallback`; PLAN Appendix B):

- **fallback**: turn-based. Browser speech recognition in, `gemini-3.8-flash` with the five
  tools over plain HTTPS, `gemini-3.8-flash-tts` out (browser speech synthesis if TTS fails).
  Works anywhere HTTPS reaches Google. No barge-in; documents come in as photo uploads.
- **live**: Gemini Live over WebSocket with barge-in. Needs a direct connection; see
  [`docs/MAC_LIVE_RUNBOOK.md`](docs/MAC_LIVE_RUNBOOK.md).

Plan: [`docs/PLAN.md`](docs/PLAN.md) · SDK findings: [`docs/SDK_NOTES.md`](docs/SDK_NOTES.md) ·
M0 status: [`docs/SPIKE_RESULTS.md`](docs/SPIKE_RESULTS.md) (**not passed yet**: no live run).

## Run

```bash
make setup                 # uv sync
cp .env.example .env       # then add GEMINI_API_KEY locally (never commit it)
make fixtures              # macOS say, or Linux espeak-ng + sox
make test && make lint     # offline; no API calls
RUN_LIVE=1 make probe      # model discovery, then pick LIVE_MODEL etc.
make spike                 # M0 live checks -> docs/SPIKE_RESULTS.md
make dev                   # http://127.0.0.1:8765 in Chrome, wired earphones
```

`make seed` resets the sandbox database (`var/voice.db`).
`RUN_LIVE=1 uv run python scripts/live_fallback_check.py` runs the scripted live check of the
fallback loop (synthetic data, one call at a time).

## Fallback endpoints (all on 127.0.0.1)

| Route | Purpose |
|---|---|
| `GET /api/config` | Which backend the page should run |
| `POST /api/fallback/sessions` | Start: `{client_id, period}` binds identity for the session |
| `POST /api/fallback/sessions/{id}/turn` | `{text, lang}`: one turn; returns reply, utterance id, tool/ledger events |
| `POST /api/fallback/sessions/{id}/spoken` | `{utterance_id}`: the reply was played; only now does it count as read-back |
| `POST /api/fallback/sessions/{id}/photo` | Raw JPEG/PNG body: read into strict JSON, then one turn (never counts as a yes) |
| `POST /api/fallback/tts` | `{text}`: WAV from Gemini TTS, or 429/502 telling the page to use browser speech |

## How a write happens

1. The model calls `propose_action`; the ledger records `PROPOSED` and returns a read-back
   plus an instruction to speak it and wait.
2. The client hears the read-back (or sees the pending card) and says "haan".
3. The model calls `confirm_action`. The `ReadbackGuard` checks: still proposed and fresh,
   a read-back was spoken (or the card was up for 500 ms), and after a 400 ms grace the
   client's words since the proposal hold a yes and no "nahi/ruko/wait". Negation wins.
4. Only then does the backend move the item to `received_pending_review`. Every transition
   is an audit row chained by sha256 (`GET /api/audit/verify`).

## Layout

```
src/docsdue_voice/  app.py config.py db.py metrics.py
  live/     connect bridge protocol prompts fake latency
  tools/    declarations (5 tools, all BLOCKING) router
  ledger/   models service guard lexicon audit
  backends/ base sandbox seed/*.yaml
web/        index.html app.js styles.css worklets/{mic,player}.js
scripts/    sdk_probe make_fixtures.sh spike_live spike_read
tests/      unit/ integration/ test_safety.py
```

## Rules this repo holds itself to

Nothing sends (no mail or messaging code; tests enforce it). Synthetic names end
` (SYN)`, emails use `@example.invalid`, tax ids contain `SYNTH`. No invented numbers:
metrics and p50/p95 are computed from the session. Zero spend, no remotes, bound to
127.0.0.1. Nothing is imported from DocsDue core. The key comes from env or `.env` only.
Tests never touch the network; live checks sit behind `RUN_LIVE=1`.
