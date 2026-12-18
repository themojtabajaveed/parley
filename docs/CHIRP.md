# CHIRP endpoint for Cekura

`/ws/chirp` lets Cekura's testing platform call the Gemini Live agent over a WebSocket, using
Cekura's CHIRP protocol: <https://docs.cekura.ai/documentation/integrations/websocket-chirp>.
It sits next to the browser route `/ws/live`, which is unchanged. The two speak different
protocols: the browser's frames carry a one-byte tag, CHIRP frames carry none.

## How a call flows

```
Cekura ──16 kHz pcm_s16le──▶ /ws/chirp ──▶ LiveBridge ──▶ Gemini Live (tools run here)
Cekura ◀─16 kHz, 640-byte frames── ChirpSink ◀─24 kHz PCM── LiveBridge ◀── Gemini Live
```

- The route runs the same `LiveBridge`, `ToolRouter`, `ReadbackGuard`, `SessionContext` and
  `SessionMetrics` as `/ws/live`. Only the sink differs: `ChirpSink` (`src/docsdue_voice/chirp/`).
- CHIRP has no tool calls. Tool calls, proposals, read-backs and the yes-in-a-later-turn guard
  all stay inside our Live loop, exactly as in the browser.

## Endpoint

`wss://<your-host>/ws/chirp?client_id=<id>&period=<YYYY-MM>`

- **Query parameters (optional):** `client_id` and `period` pick the synthetic client and
  month, and Cekura can fill them per run from URL placeholders. When absent, they default to
  `CHIRP_CLIENT_ID` and `CHIRP_PERIOD`. A malformed or unknown pair is accepted, then closed
  with 1008.
- **Host:** the relay still answers only Host headers listed in `ALLOWED_HOSTS`, so the public
  hostname must be listed there.
- **TLS:** the relay speaks plain HTTP. `wss://` needs a TLS-terminating proxy in front that
  passes the original Host header through.

## Authentication

Set both `CHIRP_USERNAME` and `CHIRP_PASSWORD` to require HTTP Basic auth, and enter the same
pair in Cekura's agent settings.
- **When it's checked:** before the WebSocket upgrade. A missing or wrong `Authorization: Basic`
  header gets HTTP 403 and no WebSocket.
- **How it's compared:** the decoded `user:pass` is compared with `hmac.compare_digest`.
- **Rules:** set both or neither; a blank value counts as unset. The username cannot contain `:`.
- **Without auth:** anyone who can reach the URL can start a Live session on your quota. The
  relay logs a warning at startup when `ALLOWED_HOSTS` names a public host and auth is off.
- **Secrets:** never put real values in `.env.example` or the repo. Use your own `.env` or the
  host's secret store.
- **Logging:** the Authorization header, username, password and API key are never logged.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `CHIRP_USERNAME` | blank (no auth) | Basic auth user; needs `CHIRP_PASSWORD` |
| `CHIRP_PASSWORD` | blank (no auth) | Basic auth password; needs `CHIRP_USERNAME` |
| `CHIRP_CLIENT_ID` | `rehan-traders` | Client when the URL has no `client_id` |
| `CHIRP_PERIOD` | `2026-11` | Period when the URL has no `period` |
| `CHIRP_MAX_SESSIONS` | `4` | Concurrent CHIRP Live sessions |
| `CHIRP_SLOT_WAIT_S` | `10` | Seconds to wait for a free session before refusing |
| `ALLOWED_HOSTS` | `127.0.0.1,localhost` | Must include the public hostname Cekura dials |

## Protocol, as implemented

**Audio**
- Both directions are binary frames of raw pcm_s16le, 16 kHz mono, with no header.
- **Inbound:** every non-empty, even-length frame goes to Live unchanged. Frames that arrive
  before `speech.started` or after `speech.completed` are still forwarded: Live's own voice
  activity detection decides turns, not Cekura's markers.
- **Outbound:** Live's 24 kHz audio is resampled to 16 kHz by a stateful 3:2 polyphase
  low-pass (16 taps). It's cut into 640-byte (20 ms) frames, and the shorter tail is sent at the
  end of each turn.

**Events we send**
- `speech.started {utterance_id}` before the first audio of each reply. The id is a fresh
  uuid4, kept for the whole reply.
- `speech.completed {utterance_id}` with the same id when the reply ends.
- If the client talks over the agent (Live reports an interruption), queued audio is dropped
  and `speech.completed` is sent at once. The next reply starts with a new `speech.started`,
  which is CHIRP's barge-in signal.
- **Format:** every outbound text frame is `{type, id (uuid4), ts_ms (epoch ms), data}`. No
  other event type is ever sent. The bridge's own events (status, tool, ledger, transcript) are
  translated or dropped.

**Events we receive**
- `speech.started`, `speech.completed` and `session.error` are logged. `utterance_id` is
  required on the speech events.

**Errors**

| Problem | Our reply | Connection |
|---|---|---|
| Empty or odd-length binary frame | `session.error INVALID_AUDIO_FRAME` | stays open, frame dropped |
| Malformed JSON, or an unknown `type` | `session.error INVALID_MESSAGE` | stays open |
| Missing `data.utterance_id` | `session.error MISSING_FIELD` | stays open |
| Live unavailable after retries, no free session slot, or bridge failure | `session.error INTERNAL_ERROR` | closed with 1011 |
| Missing or wrong auth | HTTP 403 | no WebSocket |
| Unknown client or period | close 1008 | closed |

A connection that ends normally closes with 1000.

## Limits and leaks

- **Session cap:** Gemini's free tier allows five concurrent Live sessions. `/ws/live` takes at
  most one (its own lock), and CHIRP takes at most `CHIRP_MAX_SESSIONS` (4) via a semaphore.
- **When full:** a CHIRP connection waits up to `CHIRP_SLOT_WAIT_S`, then gets `INTERNAL_ERROR`
  and 1011 instead of hanging. A client that leaves while waiting never opens a Live session.
- **Disconnects:** when the client disconnects (mid-turn, mid-connect, or while queued), the
  bridge's TaskGroup is cancelled and the Live connect context exits.
- **Server-side cancellation:** if the server cancels the handler (for example on shutdown),
  cleanup still releases the slot, cancels the writer and reader, and frees the connection.
- **Logging:** Live's input and output transcriptions go to the log at INFO as
  `chirp <session_id> user: …` and `chirp <session_id> agent: …`, because Cekura transcribes
  the audio itself and returns nothing to us.

## Tested here (offline, no Gemini, no network)

- `tests/unit/test_chirp_audio.py`: the resampler's 2/3 length; identical output for any chunk
  sizes, down to single bytes; the odd trailing byte; silence; a 1 kHz tone; bounded state; the
  reframer's frames and tail.
- `tests/unit/test_chirp_protocol.py`: frame rules for all three error codes; inbound events;
  outbound shape.
- `tests/unit/test_chirp_sink.py`:
  - turn → started, frames, completed;
  - no bridge event reaches the peer;
  - interruption;
  - fatal errors → INTERNAL_ERROR and 1011.
- `tests/integration/test_chirp_app.py`, through the ASGI app with a fake Live session:
  - auth: 403 when missing or wrong;
  - a full turn after four recoverable errors;
  - 16 kHz output at 2/3 of the input bytes;
  - the matching utterance id;
  - transcripts in the log;
  - query parameters, and 1008 for an unknown client or period;
  - no Live session, task or slot left behind after a disconnect mid-turn, mid-connect or while
    queued;
  - capacity → INTERNAL_ERROR and 1011.
- **Once by hand, not in the suite:** the same route on a real uvicorn server (127.0.0.1) with a
  real WebSocket client and a fake Live session. Missing or wrong auth got HTTP 403, and one
  turn round-tripped.

## Not verified

- **Cekura has never connected to this endpoint.** The behaviour follows Cekura's published
  spec only. Their real client has not checked any of it: the exact upgrade headers, how they
  treat a 403, how they parse our events, whether a 1011 is reported usefully.
- **No live Gemini session has run through `/ws/chirp`.** The fake Live session yields 24 kHz
  PCM because Live is documented to. Real chunk sizes, timing and interruption behaviour are
  untested here.
- **Audio quality is unchecked by ear.** The resampler is only checked numerically (a tone,
  silence, lengths).
- **Pacing:** we send frames as fast as Live produces them, with no real-time pacing. Whether
  Cekura buffers bursts well is unverified.
- **Barge-in end to end** depends on Live detecting the interruption in Cekura's audio.
  Untested.
- **Free-tier concurrency** (five Live sessions) is the documented figure, not measured. The
  default of 4 CHIRP sessions plus 1 browser session assumes it.
- **No size cap on inbound frames.** Only empty and odd-length frames are rejected, and the
  inbound queue (500 frames) applies backpressure.
- **Sessions stay registered.** Each CHIRP session stays in the in-memory session table (as
  `/ws/live` sessions do) until the process restarts, so the state API can read it.
