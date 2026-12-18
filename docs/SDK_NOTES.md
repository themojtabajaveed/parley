# SDK notes

Written 2026-12-01 on Linux (cloud container), offline. Where the SDK and the prompt
disagree, the SDK wins and the deviation is listed here.

## Environment facts for this run

- **Credentials.** There is still no `GEMINI_API_KEY` in this repo or `.env`. Since
  2026-12-02, with the owner's approval, live checks run through this cloud environment's
  egress proxy, which injects credentials for `generativelanguage.googleapis.com`. The SDK
  is given a placeholder string in the process environment for that one command only; the
  proxy supplies the real credential. No credential is read, printed or stored here.
- **CORRECTION (2026-12-02T04:27Z).** The SDK defaults to API **v1**; the discovery below
  ran on v1 and is wrong about Live. On **v1beta** the same key lists 65 models, 9 with
  `bidiGenerateContent` including `gemini-3.8-live`, and `gemini-3.8-flash-tts` returns
  audio. Live and TTS need `GEMINI_API_VERSION=v1beta`. Details: SPIKE_RESULTS.md.
- **Model discovery (2026-12-02, `RUN_LIVE=1 make probe`).** `models.list()` returned 28
  models. Their supported actions are only `generateContent`, `countTokens`,
  `countTextTokens`, `createCachedContent`, `batchGenerateContent`, `embedContent`,
  `asyncBatchEmbedContent`. **No model lists `bidiGenerateContent`.**
  - `gemini-3.8-live`: **not listed**. No Live/native-audio model exists in the listing to
    substitute (PLAN A1 has nothing to pick). `LIVE_MODEL` keeps the plan default and the
    spike tries to connect to it directly; see SPIKE_RESULTS.md for what happened.
  - `gemini-3.5-flash-lite`: listed (`generateContent`). `READ_MODEL` unchanged.
  - `gemini-3.8-flash`: listed (`generateContent`). `READ_ESCALATION_MODEL` unchanged.
  - Models with `generateContent`: antigravity-preview-05-2026, antigravity-preview-09-2026,
    antigravity-preview-latest, deep-research-max-preview-04-2026,
    deep-research-preview-04-2026, gemini-2.5-flash, gemini-2.5-flash-image,
    gemini-2.5-flash-lite, gemini-2.5-pro, gemini-3-pro-image, gemini-3.1-flash-image,
    gemini-3.1-flash-lite, gemini-3.1-flash-lite-image, gemini-3.5-flash,
    gemini-3.5-flash-lite, gemini-3.6-flash, gemini-3.7-flash, gemini-3.8-flash,
    gemini-4-argon, gemini-4-carbon, gemini-4-hydrogen, gemini-4-neon,
    gemini-nano-banana-2.1, gemini-omni-flash-preview, gemma-4-26b-a4b-it, gemma-4-31b-it.
- **Free-tier limits.** `models.list()` exposes no RPM/TPM or concurrent-session limits.
  Observed limits are recorded under "Observed quota" below as calls are made.
- **Keyless reachability check** (2026-12-01T20:35:40Z): one HTTPS `GET
  https://generativelanguage.googleapis.com/` with no credentials sent by the client returned
  **HTTP 404**. The host is reachable from this environment; nothing else about the network
  was tested. Caveat: this cloud environment's egress proxy is configured to inject
  credentials for that host, so "keyless" describes what the client sent, not necessarily
  what the server saw. No API path was called.
- **Platform:** Linux, not macOS. `scripts/make_fixtures.sh` keeps `say`/`afconvert` as the
  primary path on Darwin and uses `espeak-ng -v hi` + `sox` on Linux. espeak-ng 1.51 has a
  Hindi voice, so the fixtures here are real synthetic Hindi speech (16 kHz, mono, 16-bit).
  On Linux the script feeds espeak-ng **Devanagari** text (same sentences) because the
  Hindi voice reads Latin script with English rules. Fixtures are gitignored.

## Deviations and choices

1. **`custom_vocabulary` exists** on `AudioTranscriptionConfig` as `list[str]`, so `VOCAB`
   is sent on input transcription. Whether the Developer API Live endpoint accepts it is
   unverified (A2): if it is rejected, set `TRANSCRIPTION_VOCAB=false`.
2. **`AudioTranscriptionConfig` also has** `adaptation_phrases`, `language_codes`,
   `language_hints`, `language_auto`. Not used in M1 (the plan steers language through the
   system instruction). Candidates for M2 noise and vocabulary tuning.
3. **Rule 1 and SDK method names.** The google-genai `AsyncSession` methods are named
   `send_realtime_input`, `send_tool_response` and `send_client_content`. `LiveSessionLike`
   and `FakeLiveSession` must mirror them. They are Gemini wire calls, not messaging;
   `tests/test_safety.py` allows exactly these three and holds every other function name
   to the rule. The bridge's own helper is `_push_audio`.
4. **Pending-card time (A7).** The M1 protocol has no client acknowledgement, so the
   "card shown" time is when the relay emits the `ledger{PROPOSED}` event that the client
   renders on receipt. A user "yes" must still come after `proposed_at`.
5. **Barge-in.** On `interrupted` the relay flushes its queued audio, tells the client to
   flush the player, and drops any further model audio until `turn_complete` or the next
   input transcript (the user speaking means what follows is a new reply).
   `generation_complete` is not used. Whether the server sends a stray chunk after
   `interrupted` needs checking in M0.
6. **Item ids.** The model sees short keys (`bank_statement_business`); the router maps
   them to this session's client and period only (A4). Proposals are allowed only from
   `missing` in M1, so undo always restores `missing`.
7. **One Live session at a time** (A8): a second `/ws/live` gets `error{busy}` and 1008.
8. **`api_version`** (A6) is configurable with `GEMINI_API_VERSION`; unset by default.
   The v1beta flags check is spike check 10 and has not run.
9. **TaskGroup.** `LiveBridge.run` uses a TaskGroup of `_session_loop` (connect, downlink,
   reconnect) and `_uplink`; on `stop` the uplink cancels the session task, which the
   TaskGroup treats as a clean exit.
10. **Reader schema** uses `response_json_schema` (present in this SDK) with a pydantic
    model that forbids extra keys; whether the endpoint accepts `additionalProperties:
    false` is unverified until `spike_read` runs.

## Observed quota

- 2026-12-02 (later): 2 more v1 listings (03:52Z, 04:19Z), 1 v1beta listing (04:27Z) and
  7 TTS calls (6 rejected on v1, 1 returned audio on v1beta). No 429.
- 2026-12-02T04:37Z: 1 v1beta listing, 1 Live WebSocket connect (proxy 404, never reached
  Google). This container's proxy does not support WebSocket upgrades, so Live cannot be
  tested from here at all. Live limits remain unobserved.
- 2026-12-02T04:57Z-05:04Z, fallback brain `gemini-3.8-flash` (v1beta generateContent):
  8 calls, all `503 UNAVAILABLE` ("This model is currently experiencing high demand"):
  1 from the live check's first turn, 1 diagnostic, 6 spaced re-checks 60 s apart. This is
  Google-side overload, not quota (no 429). The fallback live check has not completed.
  `gemini-3.8-flash` remains the first-choice brain once healthy.
- 2026-12-02T05:08-05:14Z, `scripts/live_fallback_check.py` with other brains (no 429 seen):
  - `gemini-3.7-flash`: first turn 503 on both attempts (call + one backed-off retry). Stopped.
  - `gemini-3.5-flash`: turn 1 PASS (Devanagari "नमस्ते, नवंबर के लिए क्या बाकी है?" ->
    `get_checklist` -> "Namaste! November ke liye Purchase invoices, Business bank statement,
    aur Credit aur Debit notes baki hain.", 96 s), turn 2 503 on both attempts. Stopped.
  - Exact per-call counts were not recorded by the script; at least 4 calls to 3.5-flash and
    2 to 3.7-flash. No ledger action was proposed or executed; audit chain empty and valid.
- 2026-12-02T05:53-05:54Z retry (about 35 minutes later), one attempt per model, exact counts
  from the script's metrics: `gemini-3.8-flash` 2 calls (call + one backed-off retry), both
  503, at 05:53:47-05:53:54Z; `gemini-3.5-flash` 2 calls, both 503, at 05:54:00-05:54:08Z.
  No 429. Stopped as instructed; BRAIN_MODEL default unchanged (`gemini-3.8-flash`).
- 2026-12-02T07:27-07:32Z second retry, one attempt per model (exact counts from metrics):
  `gemini-3.8-flash` 2 calls, both 503 (07:27:22-07:27:29Z); `gemini-3.5-flash` 2 calls:
  the first 503 after about 16 s, the backed-off retry hung about 300 s and ended in an
  upstream 502 (07:27:36-07:32:42Z). No 429. Stopped; default unchanged (`gemini-3.8-flash`).
- 2026-12-02T07:45:25-07:46:13Z, **one-off stand-in brain `gemini-2.5-flash`** (evidence only;
  NOT the default, which stays `gemini-3.8-flash`). 17 calls: brain 15 (8 + 5 + 2 across
  scenarios A, B, C), reader 1, TTS 1. Results: A1-A4, B1-B2, C1, D2, T1 and the audit chain
  PASS; D1 FAIL with **429** from the reader (`gemini-3.5-flash-lite`, first call). The script
  then made one more call (TTS) instead of stopping; fixed so any 429 now stops the run.
  Brain turns took 1.0-1.7 s. TTS through the relay: 144,560-byte WAV in 2,430 ms.
  In C the model replied "...propose kar raha hoon. Confirm?" without calling propose_action:
  nothing executed, but the reply described an action it had not taken.
- 2026-12-02 4 PM retry (10:45 UTC):
  - `gemini-3.8-flash` brain, full live check: 2 calls (call + one backed-off retry), both
    503, at 10:45:16-10:45:31Z, so the run stopped on the first turn (the page got the new busy
    message). Still not live-proven; default unchanged (`gemini-3.8-flash`).
  - Photo reader retry (D1, reader step only, because the route's brain turn needs 3.8):
    `gemini-3.5-flash-lite`, 1 call at 10:45:46Z, PASS in 1,317 ms. Strict JSON matched the
    synthetic header exactly: bank statement, issuer "Deccan Commercial Bank (SYN)",
    addressed to "Rehan Traders (SYN)", period "01/11/2026 - 30/11/2026", total "1,24,530.00",
    legible, quote "Closing balance INR 1,24,530.00". No 429.
- 2026-12-02, through the proxy: 3 `models.list()` calls (all succeeded) and 2 Live WebSocket
  connects to `gemini-3.8-live` (both HTTP 404, empty body). No 429 seen, so no rate limit
  was hit or observed. RPM, TPM and concurrent-session limits are **not observed**: the API
  does not report them and no Live session opened. Record them from AI Studio or from a
  real 429 once a Live-capable credential exists.

## Probe output

Regenerate with `make probe` (offline) or `RUN_LIVE=1 make probe` (adds model discovery).

<!-- probe:start -->
SDK: `google-genai 3.6.1` (installed, introspected offline)

| Class | Field | Present |
|---|---|---|
| `LiveConnectConfig` | `response_modalities` | yes |
| `LiveConnectConfig` | `system_instruction` | yes |
| `LiveConnectConfig` | `tools` | yes |
| `LiveConnectConfig` | `input_audio_transcription` | yes |
| `LiveConnectConfig` | `output_audio_transcription` | yes |
| `LiveConnectConfig` | `realtime_input_config` | yes |
| `LiveConnectConfig` | `context_window_compression` | yes |
| `LiveConnectConfig` | `session_resumption` | yes |
| `LiveConnectConfig` | `speech_config` | yes |
| `LiveConnectConfig` | `media_resolution` | yes |
| `LiveConnectConfig` | `proactivity` | yes |
| `LiveConnectConfig` | `enable_affective_dialog` | yes |
| `LiveConnectConfig` | `thinking_config` | yes |
| `FunctionDeclaration` | `behavior` | yes |
| `FunctionResponse` | `scheduling` | yes |
| `FunctionResponse` | `id` | yes |
| `FunctionResponse` | `name` | yes |
| `FunctionResponse` | `response` | yes |
| `AutomaticActivityDetection` | `disabled` | yes |
| `AutomaticActivityDetection` | `start_of_speech_sensitivity` | yes |
| `AutomaticActivityDetection` | `end_of_speech_sensitivity` | yes |
| `AutomaticActivityDetection` | `prefix_padding_ms` | yes |
| `AutomaticActivityDetection` | `silence_duration_ms` | yes |
| `SlidingWindow` | `target_tokens` | yes |
| `AudioTranscriptionConfig` | `custom_vocabulary` | yes |
| `LiveServerMessage` | `tool_call_cancellation` | yes |
| `LiveServerMessage` | `go_away` | yes |
| `LiveServerMessage` | `session_resumption_update` | yes |
| `LiveServerMessage` | `usage_metadata` | yes |
| `LiveServerContent` | `interrupted` | yes |
| `LiveServerContent` | `turn_complete` | yes |
| `LiveServerContent` | `input_transcription` | yes |
| `LiveServerContent` | `output_transcription` | yes |
| `LiveServerContent` | `model_turn` | yes |
| `ProactivityConfig` | `proactive_audio` | yes |
| `GenerateContentConfig` | `response_mime_type` | yes |
| `GenerateContentConfig` | `response_json_schema` | yes |
| `GenerateContentConfig` | `response_schema` | yes |

| Enum | Members |
|---|---|
| `Behavior` | UNSPECIFIED, BLOCKING, NON_BLOCKING |
| `FunctionResponseScheduling` | SCHEDULING_UNSPECIFIED, SILENT, WHEN_IDLE, INTERRUPT |
| `StartSensitivity` | START_SENSITIVITY_UNSPECIFIED, START_SENSITIVITY_HIGH, START_SENSITIVITY_LOW |
| `EndSensitivity` | END_SENSITIVITY_UNSPECIFIED, END_SENSITIVITY_HIGH, END_SENSITIVITY_LOW |
| `MediaResolution` | MEDIA_RESOLUTION_UNSPECIFIED, MEDIA_RESOLUTION_LOW, MEDIA_RESOLUTION_MEDIUM, MEDIA_RESOLUTION_HIGH |

Signatures and types:

- `custom_vocabulary_type`: `typing.Optional[list[str]]`
- `AsyncSession.send_realtime_input`: `(self, *, media: Union[PIL.Image.Image, google.genai.types.Blob, google.genai.types.BlobDict, NoneType] = None, audio: Union[google.genai.types.Blob, google.genai.types.BlobDict, NoneType] = None, audio_stream_end: Optional[bool] = None, video: Union[PIL.Image.Image, google.genai.types.Blob, google.genai.types.BlobDict, NoneType] = None, text: Optional[str] = None, activity_start: Union[google.genai.types.ActivityStart, google.genai.types.ActivityStartDict, NoneType] = None, activity_end: Union[google.genai.types.ActivityEnd, google.genai.types.ActivityEndDict, NoneType] = None) -> None`
- `AsyncSession.send_tool_response`: `(self, *, function_responses: Union[google.genai.types.FunctionResponse, google.genai.types.FunctionResponseDict, Sequence[Union[google.genai.types.FunctionResponse, google.genai.types.FunctionResponseDict]]]) -> None`
- `AsyncSession.send_client_content`: `(self, *, turns: Union[google.genai.types.Content, google.genai.types.ContentDict, list[Union[google.genai.types.Content, google.genai.types.ContentDict]], NoneType] = None, turn_complete: bool = True) -> None`
- `AsyncSession.receive`: `(self) -> AsyncIterator[google.genai.types.LiveServerMessage]`

Model discovery (RUN_LIVE=1):

- `LIVE_MODEL=gemini-3.8-live`
- `READ_MODEL=gemini-3.5-flash-lite`
- `READ_ESCALATION_MODEL=gemini-3.8-flash`
<!-- probe:end -->
