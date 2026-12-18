# M0 Spike results

## Run 2026-12-02T04:37:55Z on v1beta: M0 FAILED (blocked by this environment)

- SDK google-genai 3.6.1, `GEMINI_API_VERSION=v1beta`, model `gemini-3.8-live` (listed on
  v1beta with `bidiGenerateContent` at 2026-12-02T04:37:47Z; no substitution).
- Endpoint: `wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent`
- Result: WebSocket handshake rejected, `InvalidStatus: HTTP 404`, empty body. One attempt;
  the script stopped there, so check 10 (v1beta flags) was not attempted either.

| # | Check | Critical | Result |
|---|---|---|---|
| 1 | Audio received | yes | FAIL: connect rejected, HTTP 404 (empty body) |
| 2 | Input transcript non-empty | yes | FAIL: not reached |
| 3 | Output transcript non-empty | yes | FAIL: not reached |
| 4 | BLOCKING `get_checklist` tool_call | yes | FAIL: not reached |
| 5 | Tool response accepted and spoken about | yes | FAIL: not reached |
| 6-10 | non-critical | no | not reached |

TTFA ms: none.

**Cause: this cloud environment, not the key or the model.** The container's egress proxy
documents that it does not support WebSocket upgrades (`/root/.ccr/README.md`, "Not supported
through the proxy: ... WebSocket upgrades"). The Live API is WebSocket-only, so every Live
connect from here gets the proxy's empty-body 404, whatever the API version. The same proxy
serves plain HTTPS fine: `models.list()` and the TTS `generateContent` call both worked.
The earlier statement in the correction below that the morning 404 "is explained by v1" was
wrong: v1 explains the missing models in the listing, not the 404.

**M0 can only pass where WebSockets reach Google directly**, e.g. on the owner's Mac with the
key in `.env` and no proxy: `make fixtures && RUN_LIVE=1 make probe && make spike`.

## CORRECTION 2026-12-02T04:27Z: the "no Live model" finding below was wrong

google-genai 3.6.1 defaults to API version **v1**. Every probe and the Live connect
recorded below ran on v1 because `GEMINI_API_VERSION` was unset. Live and TTS are served
on **v1beta**. Re-listed on v1beta through the same proxy-injected key:

- `models.list()` (v1beta, 2026-12-02T04:27:50Z): **65 models**. Methods include
  `bidiGenerateContent`.
- `bidiGenerateContent` (9): gemini-2.5-flash-native-audio-latest,
  gemini-2.5-flash-native-audio-preview-09-2025, gemini-2.5-flash-native-audio-preview-12-2025,
  gemini-3.1-flash-live-preview, gemini-3.5-live-translate-preview, gemini-3.5-transcribe-live,
  **gemini-3.8-live**, gemini-3.8-live-extended-thinking, gemini-robotics-er-2-streaming-preview.
- TTS listed: gemini-2.5-flash-preview-tts, gemini-2.5-pro-preview-tts,
  gemini-3.1-flash-tts-preview, gemini-3.8-flash-lite-tts, gemini-3.8-flash-tts.
- TTS call (2026-12-02T04:27:36Z, v1beta, `response_modalities=["AUDIO"]`, voice Kore,
  synthetic line): **gemini-3.8-flash-tts returned audio**, `audio/wav` (a complete WAV, 24 kHz
  mono), 6.28 s, 3128 ms, 17 prompt / 153 response tokens. On v1 the same call failed:
  400 `Unknown name "speechConfig"`, then 404 `not found for API version v1`.

The M0 live spike has **not** been re-run on v1beta, so M0 is still not passed. (Superseded: the 404
is the proxy refusing WebSocket upgrades, see the run above.)

**Status: M0 FAILED. Critical checks 1-5 did not pass: the Live connection was refused.**

- Date: 2026-12-02T03:36:34Z (`RUN_LIVE=1 make spike`)
- SDK: google-genai 3.6.1
- Live model: `gemini-3.8-live` (plan default; not listed by `models.list()`)
- Auth: this environment's egress proxy injected credentials for
  `generativelanguage.googleapis.com`; the SDK got a placeholder in its process environment.
  `models.list()` succeeded through the same proxy, so authentication worked.

## Live spike (`scripts/spike_live.py`)

The WebSocket handshake to the Live endpoint for `gemini-3.8-live` was rejected:
`websockets.exceptions.InvalidStatus: server rejected WebSocket connection: HTTP 404`
(status `404 Not Found`, empty response body, no proxy diagnostic). Reproduced once more
with a direct connect: same 404, empty body. No session was opened, so no check could run.

| # | Check | Critical | Result | Detail |
|---|---|---|---|---|
| 1 | Audio received | yes | FAIL | connect failed: HTTP 404 (empty body) |
| 2 | Input transcript non-empty | yes | FAIL | not reached: connect failed |
| 3 | Output transcript non-empty | yes | FAIL | not reached: connect failed |
| 4 | BLOCKING `get_checklist` tool_call | yes | FAIL | not reached: connect failed |
| 5 | Tool response accepted and spoken about | yes | FAIL | not reached: connect failed |
| 6 | NON_BLOCKING `ping_slow` answered with `WHEN_IDLE` | no | FAIL | not reached: connect failed |
| 7 | One JPEG frame described | no | FAIL | not reached (and not sent: no video before M3) |
| 8 | `session_resumption_update` with `new_handle` | no | FAIL | not reached: connect failed |
| 9 | TTFA x5 | no | FAIL | not reached: connect failed |
| 10 | v1beta proactive audio + affective dialog | no | FAIL | not attempted: run stopped at check 1 |

TTFA ms: none measured (0 of 5).

M0 critical checks: FAILED - stop and report.

## Why (evidence, not a guess)

`models.list()` on the same credentials returned 28 models and **none supports
`bidiGenerateContent`** (the Live API action). The listed actions are only
`generateContent`, `countTokens`, `countTextTokens`, `createCachedContent`,
`batchGenerateContent`, `embedContent`, `asyncBatchEmbedContent`. So the credential the
proxy injects has no Live model available, and there is no listed model to substitute
(PLAN A1). An empty-body 404 alone cannot distinguish "model unknown" from "Live endpoint
not enabled for this credential"; both point to the same fix.

## Reader spike (`scripts/spike_read.py`)

NOT RUN: M0 failed, and the step is gated on M0 passing.

## To unblock

A credential whose `models.list()` shows a model with `bidiGenerateContent` (for example
an AI Studio key on the owner's account), then `RUN_LIVE=1 make probe` and `make spike`.
