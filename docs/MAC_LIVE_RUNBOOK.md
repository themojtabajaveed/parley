# Mac runbook: Gemini Live (M0 + M1)

Live needs a direct WebSocket to `generativelanguage.googleapis.com`. The cloud container
used so far cannot do that (its proxy does not support WebSocket upgrades), so run this on
your Mac. Synthetic data only. Nothing here spends money on the free tier.

## Once
1. `cp .env.example .env`, then put your key in `.env` as `GEMINI_API_KEY=...`. `.env` is
   gitignored; never commit it. Keep `GEMINI_API_VERSION=v1beta`.
2. Set `VOICE_BACKEND=live` in `.env` (the default is `fallback`).
3. `make setup`
4. `make fixtures` (macOS `say`, voice Lekha or Rishi, then `afconvert` to 16 kHz WAV).

## M0
5. `RUN_LIVE=1 make probe`: the output must list `models/gemini-3.8-live: bidiGenerateContent`.
6. `make spike`: writes `docs/SPIKE_RESULTS.md`. Checks 1-5 must all PASS; if spike_live
   passes, the reader spike runs next. If anything fails, stop and send the file.

## M1 (Chrome, wired earphones)
7. `make dev`, open `http://127.0.0.1:8765`, allow the microphone.
8. Check, in order:
   1. A Hinglish greeting gets a Hinglish reply.
   2. "November ke liye kya baaki hai?" adds a `get_checklist` row with ms.
   3. Propose, hear the read-back, say "haan": EXECUTED with a hash.
   4. "nahi ruko" during a read-back: CANCELLED.
   5. "undo karo": UNDONE.
   6. Talking over the agent stops its audio and logs `interrupted`.
   7. The latency chip shows each turn and session p50/p95.
   8. `http://127.0.0.1:8765/api/audit/verify` returns `"ok": true`.
9. Send back `docs/SPIKE_RESULTS.md` and a note per check (pass/fail, what you heard).
