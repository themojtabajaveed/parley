# DocsDue Voice: 48h Build Plan (PS02, Voice-Driven Agentic Workflow Automation)

Facts verified 2 Dec 2026 (sources at end). Companion: `PROMPT_M1.md`. Save this as `docs/PLAN.md` in the new repo.

## 0. Facts that shape the plan
- **Deadline.** The event page ends prototype development on **6 Dec** and runs evaluations on 7–13 Dec. The video is due within the build phase. Target: **submitted 6 Dec, 18:00 IST**. Confirm this on the Hack2skill dashboard.
- **`gemini-3.8-live`:** GA, free tokens (limits are visible only in AI Studio).
  - Tools are async by default; set `BLOCKING` or `NON_BLOCKING` per tool.
  - Responses take `scheduling` (`SILENT | WHEN_IDLE | INTERRUPT`).
  - No `thinking_level`.
- **Not `-extended-thinking`.** Its tools are async-only, and sending `scheduling` closes the socket (1007). Confirmed actions need `BLOCKING`.
- **Session limits.** Without compression: audio 15 min, **audio+video 2 min**. A connection lasts about 10 min; resumption handles last 2 h; `GoAway` warns before a drop. **Barge-in discards pending function calls.**
- **Formats.** Audio: 16 kHz in, 24 kHz out. Video: JPEG at ≤1 FPS (768 px), about 258 tokens/s against audio's 25.
- **Language.** There is no `language_code`; the model code-switches and the system instruction steers it. Transcription accepts `custom_vocabulary`.
- **The free tier may train on inputs**, so synthetic data only (DocsDue R17).
- **"Gemini Enterprise capability" is 25%.** Zero spend means AI Studio; the client is one env var from Agent Platform (formerly Vertex). Shortlisted teams get $100 in credits; using them is **your call**.
- **Your repos settle two choices:**
  - DocsDue's approved extractor is `gemini-3.5-flash-lite`.
  - docsdue-mcp has four read-only stdio tools: `list_demo_jobs()`, `read_document(document_id)`, `check_quote(document_id, field, text, page, quote)`, `get_checklist(job_id, stage)`.
- **Table stakes.** Noise meters, read-back cards and ADK pipelines already ship in public PS02 repos. Our edge: the agent **sees** the document, and deterministic code decides.

## 1. Architecture

| Decision | Choice | Why |
|---|---|---|
| Live session | **Backend relay** (FastAPI + `google-genai` `aio.live`) | Key stays server-side; tools, guard and audit too; fake-session tests |
| Tools | **9 curated voice tools**; MCP behind an adapter | docsdue-mcp is read-only by design; voice needs propose→confirm; fewer tools, fewer wrong calls |
| Writes | Voice **ledger in SQLite** (`SandboxBackend`) | Mocked system allowed; keeps DocsDue core out of the submission |
| Demo data | **GST month-end** synthetic clients; UK VAT kept | Indian judges; both templates stay live |
| Vision | **Two-speed:** Live sees 768 px at ≤1 FPS; Flash-Lite reads one hi-res still per check | Conversational awareness plus precise reading we can evaluate |
| Frontend | Vanilla JS + AudioWorklet | 8 GB Mac; no toolchain |
| Provider | `GEMINI_PROVIDER=developer` ⇄ `agent_platform` | Free now, Enterprise later |

```
BROWSER (Chrome)                  RELAY (uvicorn 127.0.0.1:8765)             GOOGLE (free tier)
+--------------------------+      +-----------------------------------+      +-------------------+
| CLIENT  "DocsDue Live"   |      | LiveBridge (google-genai)         |      | gemini-3.8-live   |
| mic worklet 16kHz 20ms   |-0x01>| uplink: audio -> realtime in      |-WSS->| native audio      |
| frame grab 1 FPS (M3)    |-0x02>|   frames -> FrameStore (M3)       |      | VAD + barge-in    |
| player worklet + flush   |<0x11-|   -> 768px <=1FPS -> Live         |<-----| tools BLOCKING /  |
| captions, latency chip   |<JSON-| downlink: interrupted->flush      |      |   NON_BLOCKING    |
+--------------------------+      |   GoAway -> resume(handle)        |      | compression       |
| CONSOLE (accountant)     |      | ToolRouter                        |      | resumption        |
| checklist, timeline ms   |<REST>|  +- Ledger propose/confirm/undo   |      +-------------------+
| approvals, reviews (M2)  |      |  |   +- ReadbackGuard             |
| metrics, SYNTHETIC tag   |      |  |   +- Audit (sha256 chain)      |      +-------------------+
+--------------------------+      |  +- Vision gate -> reader (M3)    |HTTPS>| gemini-3.5-       |
                                  |  +- HITL draft->approve->link     |      | flash-lite        |
                                  |  |   (M2, nothing sends)          |      | (esc: 3.8-flash)  |
                                  |  +- DocsBackend                   |      +-------------------+
                                  |      +- Sandbox SQLite GST+UK     |      +-------------------+
                                  |      +- Mcp adapter (M4)          |stdio>| docsdue-mcp       |
                                  | var/voice.db: sessions turns      |      | read-only, local  |
                                  | actions audit items drafts        |      +-------------------+
                                  +-----------------------------------+
```

**Flows**
1. **Tools.** `tool_call` → router → ledger or backend → `send_tool_response`. Each result carries `ledger_head` (the last 3 actions) to re-sync after a barge-in.
2. **Vision (M3).** 1600 px stills at 1 FPS → FrameStore (RAM) → 768 px → Live, only during *Show document*. `verify_document`: hi-res still → quality gate → Flash-Lite JSON → deterministic checks.
3. **Approval (M2).** Template draft → the accountant approves the exact text (sha256) → Gmail, mailto or copy. No send path.
4. **Audit.** Every ledger transition → sha256 chain row.
5. **MCP → Gemini function calls (M4).** The Live model never sees raw MCP tools. Voice tools call `McpBackend`, which calls `ClientSession.call_tool(name, args)` over stdio. The voice tool `get_checklist` maps to MCP `get_checklist(job_id, stage)`, and the reader's `{field, text, page, quote}` claims go to MCP `check_quote`, so DocsDue's deterministic verifier judges what the camera read.

**Interruptions**
- **VAD.** `START_SENSITIVITY_LOW` (handles noise); silence 500 ms (the docs suggest 500–800); prefix 40 ms.
- **Barge-in.** `interrupted` drops the queued audio for that turn, and the player flushes.
- **Cancelled tool calls.** `tool_call_cancellation` cancels the task and sends nothing. Tools are idempotent.
- **Corrections.** Cancel, then re-propose. The undo window is 10 min.
- **Echo.** Wired earphones plus Chrome echo cancellation.

**Latency budget** (targets; M0 measures the unknowns, and only measured values get reported)

| Segment | Budget |
|---|---|
| Mic chunk + localhost WS | ≤ 40 ms |
| Uplink + model first audio | measure in M0 |
| End-of-speech detection | 500 ms (tune 400–800) |
| Downlink + 60 ms jitter buffer | ≤ 150 ms |
| **Voice-to-voice** | **p50 ≤ 1.2 s, p95 ≤ 2.0 s** |
| DB tools | ≤ 50 ms |
| `verify_document` (non-blocking) | p95 ≤ 3.5 s; holding line within 1.2 s |

Measured at the relay (last voiced uplink chunk → first downlink audio) and on the client chip (last voiced mic frame → playback start).

**Models**

| Job | Model | Reason |
|---|---|---|
| Live call: voice, vision, tools | `gemini-3.8-live` | PS02's model; BLOCKING tools; free |
| Read a document still | `gemini-3.5-flash-lite` | Cheapest Flash with images + JSON; passed DocsDue's synthetic gate |
| Escalation (confidence < 0.6) | `gemini-3.8-flash` | Stronger reader, ≤ 1 call per document |
| Client messages | none (templates) | Exact-message approval needs deterministic text |
| Transcripts | Live built-in | Free; feeds the guard and the log |
| Checklist status | none (rules) | Rules decide, the model reads |

**The 25% story.** Native-audio 3.8 Live; mixed BLOCKING/NON_BLOCKING tools with `WHEN_IDLE`; live vision; compression and resumption; custom-vocabulary transcription; proactive audio and affective dialog (v1beta, behind flags); a structured reader with escalation; a client ready for Agent Platform. **Not ADK:** `run_live` hides the event loop we need for flush, latency stamps and the guard.

**Boundary.** Nothing is imported from DocsDue, and `McpBackend` speaks only MCP; tests enforce both. The submission is this repo with `BACKEND=sandbox`.

## 2. Milestones (IST, about 48 h of work; the next starts only when exit tests are green)

| # | When | Build | Exit tests |
|---|---|---|---|
| **M0 Spike** | 2 Dec, first 2.5 h | SDK probe; live spike (audio, transcripts, both tool types, frame, compression, resumption); Flash-Lite JSON spike | Checks 1–5 PASS; TTFA ×5 in `docs/SPIKE_RESULTS.md` |
| **M1 Voice + safe actions** (audio only; *the 80%*) | 2 Dec → 3 Dec 03:00 | Relay, bridge, worklets, flush, transcripts, latency HUD, Sandbox, tools 1–5, ledger, guard, audit, timeline | ≥ 78 tests. 5/5 Hinglish propose→read-back→"haan"→EXECUTED; "nahi ruko"→CANCELLED; "undo karo"→UNDONE; 3/3 barge-ins flush; 0 executions without a yes |
| **M2 Approvals + exceptions** | 3 Dec 10:00–17:30 | Tools 6–8, hash-bound drafts with hand-off links, review queue, accountant accept/reject, on-screen Confirm fallback, metrics panel, vocab + noise tuning | ≥ 108 tests. GSTIN mismatch → review row; approve → Gmail URL; no-send tests pass |
| **Submission** | 3 Dec 18:00–22:00 (hard stop) | 4 answers ≤ 1,024 chars and an 8-slide deck (PDF). Describe the voice layer only; backend = "a document-tracking system (mocked in the prototype)" | Character counts script-checked; every number in `eval/CLAIMS.md`; submitted |
| **M3 Vision** | 4 Dec | Capture, FrameStore, quality gate, `verify_document` (NON_BLOCKING, `WHEN_IDLE`), reader + escalation, evidence → ledger, printable props | ≥ 133 tests. 10 docs × {clean, blurred, cut-off} issue table; 6-min A/V soak survives |
| **Cut-line** | **5 Dec 12:00** | If M3 isn't green, hide the live camera and ship *Upload photo* into the same `verify_document` | Verification still demos |
| **M4 Resilience + MCP + eval** | 5 Dec | Resume on GoAway, reader backoff, `McpBackend` (UK jobs, `check_quote`), evals A+B; **record a safety take that night** | ≥ 148 tests; forced-reconnect + MCP subprocess tests; `eval/CLAIMS.md` filled |
| **M5 Record** | 6 Dec 08:00–18:00 | 10 rehearsals, best take, ≤ 2:00, English subtitles | Every §3 requirement on screen; submitted by 18:00 |

## 3. Demo script (1:55–2:00)

**Set-up**
- **Screen:** Chrome full screen. Left, the client pane: camera, captions, latency chip. Right, the console: checklist, timeline (ms + hash), approvals, reviews, metrics.
- **Roles:** you play Rehan (client) and Priya (CA, mouse only).
- **Noise:** a ceiling fan throughout; a pressure-cooker whistle from your phone in beat E.
- **Audio:** wired earphones; OBS records mic + Chrome audio.
- **Props:** watermarked SYNTHETIC documents: Oct and Nov statements from *Deccan Commercial Bank (SYN)*, and an invoice billed to *Zeenat Fabrics (SYN)*'s GSTIN.
- **Subtitles:** English.

| Beat | t | Spoken (approx.) | On screen |
|---|---|---|---|
| A Title | 0:00 | none | "DocsDue Live: voice + vision document collection for CA firms. A person approves every message. The system never sends." |
| B Open | 0:07 | R: "Hello, Rehan Traders se bol raha hoon, November ka GST paperwork dena hai." A: "Namaste Rehan ji. November ke liye teen cheezein baaki hain: bank statement, purchase invoices aur credit notes. Shuru karein?" | `get_checklist` row + ms; latency chip |
| C Wrong month + barge-in | 0:20 | R shows the Oct statement. A: "Ek second, dekh raha hoon… ye October ka hai, mujhe November ka—" R (cutting in): "Haan haan sorry, ye lo November wala." | `verify_document` → WRONG_PERIOD; `interrupted` row |
| D Read-back + write | 0:38 | A: "Record karun: Deccan Bank statement, November 2026, received, CA review pending. Confirm?" R: "Haan, kar do." A: "Ho gaya." | EXECUTED + hash; item → *received, pending review* |
| E Judgment call | 0:52 | Invoice up; whistle. A: "Is invoice pe GSTIN Rehan Traders ka nahi, Zeenat Fabrics ka hai. Ye Priya ji decide karengi, maine flag kar diya." | `flag_for_review` → review row |
| F Correction | 1:10 | R: "Credit notes is mahine nahi hain." A: "Record karun: credit notes, client says none, CA review pending. Confirm?" R: "Haan… nahi ruko, ek hai, kal bhejunga." A: "Theek hai, cancel kiya." | PROPOSED → CANCELLED |
| G Human approves | 1:25 | A: "Main Priya ji ke liye credit note ka reminder draft kar raha hoon; wo approve karke bhejengi." | Priya: Approve (hash) → Gmail compose pre-filled; cursor rests on Send |
| H Close by voice | 1:42 | A: "Aaj: statement received, ek invoice Priya ji ke paas, credit note ka reminder approve ho gaya. Shukriya!" | `get_session_summary` row |
| I End card | 1:52 | none | Measured metrics (actions, issues caught, corrections, p50/p95, cost at paid-tier rates; paid $0), models, "synthetic data" |

**PS02 coverage:**
- **Conversation:** turn-taking B–H; interruption C; correction F; read-back D, F; outcome by voice H.
- **Conditions:** Hinglish and noise throughout (whistle in E).
- **Actions:** real backend writes D, E, G; exception plus human C, E.
- **Visibility:** latency every turn; action view throughout; measurable value I.

Undo is built and tested; show it if a take runs short.

## 4. Claude Code prompts
**M1:** paste `PROMPT_M1.md` whole (it includes M0) after `mkdir -p ~/code/docsdue-voice/docs && cp DocsDue_Voice_PLAN.md ~/code/docsdue-voice/docs/PLAN.md && cd ~/code/docsdue-voice && export GEMINI_API_KEY=…`.

**Later prompts, one page each:**
```
CONTEXT  Read docs/PLAN.md §<n>, docs/SDK_NOTES.md. State: <make test summary + git log -5>.
GOAL     One sentence.
RULES    The 7 non-negotiables from PROMPT_M1, verbatim.
BUILD    Files to create/change, each with its contract (signatures, schemas, endpoints).
TESTS    File · count · what. All offline.
DONE     make test ≥ N, lint clean, numbered manual checklist.
REPORT   Test count · SDK deviations · measured numbers with n · what was not done.
NOT NOW  Out-of-scope list.
```

**M2**
- **Tools** (all BLOCKING):
  - `flag_for_review(item_id?, reason, severity: low|high)`
  - `draft_client_message(purpose: missing_items|reupload_request, item_ids[], language: en|hinglish)` → `PENDING_APPROVAL`
  - `get_session_summary()`
- **Console routes** (`X-Console-Token`):
  - `POST /api/drafts/{id}/approve` → `{gmail_url, mailto, copy_text, approval_sha256}`
  - `POST /api/drafts/{id}/reject`
  - `POST /api/items/{id}/accept|reject`
  - `POST /api/reviews/{id}/resolve`
  - `POST /api/actions/{id}/ui-affirm`
- **Rules:**
  - Editing a draft re-hashes it, so it needs fresh approval.
  - "approve" may appear in routes, never in tool names.
  - `config/rates.yaml` holds dated paid-tier prices, which feed the cost metric.

**M3**
- **WS:** `0x02` JPEG frames, plus `{"t":"video","on":bool,"source":"camera|screen"}`.
- **Tool:** `verify_document(item_id)`, NON_BLOCKING, responding with `scheduling=WHEN_IDLE`.
- **Reader schema:** DocsDue v3 fields (`document_date, total, counterparty, addressed_to, period_start, period_end`, each `{text, quote}`), plus `tax_id_buyer`, `tax_id_seller`, `page_label` and `legibility{readable, problems[]}`.
- **Issues:** `WRONG_TYPE | WRONG_PERIOD | WRONG_ENTITY | TOTAL_MISSING | ILLEGIBLE | BLURRY | GLARE | TOO_DARK`.
- **Rules:** with `VISION_REQUIRED=1`, `record_receipt` needs passing evidence. `scripts/make_demo_docs.py` renders the props.

**M4**
- Resume on GoAway, buffering 2 s of uplink.
- `McpBackend` via the MCP stdio client (follow docsdue-mcp `tests/helpers.py`).
- `make test-mcp` needs `MCP_SERVER_CMD` and never skips silently.
- Eval harness (§6).

**M5:** no features. A runbook, a `make seed` reset and a recording checklist.

## 5. Top 5 risks

| # | Risk | Mitigation |
|---|---|---|
| 1 | **Unpublished free-tier Live quota**: a 429 on recording day | M0 measures it; one session at a time; backoff; 0 API calls in tests; safety take 5 Dec; Agent Platform if credits come (your call) |
| 2 | **Session limits**: 2-min A/V cap, ~10-min connections, tool calls dropped on barge-in | Compression always; frames only in *Show document*; low media resolution; resume on GoAway; idempotent tools + `ledger_head`; 6-min soak |
| 3 | **Audio**: echo self-interrupts, noise false barge-ins, mixed-script transcripts break the guard | Wired earphones; Chrome echo cancellation/noise suppression; low start sensitivity; Latin/Devanagari/Urdu lexicon; on-screen Confirm; custom vocabulary |
| 4 | **Vision**: webcam legibility, glare, 1 FPS blur, reader rate limits | Screen share for PDFs; phone as webcam for paper; quality gate before any model call; one read per check; cut-line |
| 5 | **Scope creep on 8 GB by 6 Dec** | No Docker/Postgres/local models; SQLite + vanilla JS; one Chrome tab; OBS only when recording. Non-goals: Live Avatar, ADK, WhatsApp, telephony, deploy, multi-tenant auth |

## 6. Eval plan
**A. Document reading** (offline; same `vision.read` path as the live agent)
- **Data.** SROIE (English) and CORD v2 (Indonesian) receipts from CC BY 4.0 mirrors: 100 test images each, seed 2026, sha256 manifest, never committed. `eval/DATA_LICENCES.md` records mirror, revision, licence, and the caveat that SROIE's original ICDAR-2019 terms are unclear (eval only, no redistribution).
- **Field mapping.** SROIE `company→counterparty`, `date→document_date`, `total`; CORD `total.total_price→total`.
- **Metrics:**
  - per-field exact match after normalisation, with a 95% Wilson CI;
  - null-correctness;
  - **quote containment**: the quote must appear in the ground-truth OCR text, which gives the hallucinated-quote rate;
  - p50/p95 latency;
  - cost per document at paid-tier rates.
- **Degraded copies.** 50 images with blur, crop and rotation measure quality-gate detection and the accuracy drop.
- **Escalation.** The gain from `gemini-3.8-flash` where confidence is below 0.6.
- **Caveat.** Receipts are not bank statements or GST invoices.

**B. Voice sessions** (scripted, synthetic, one speaker)
- **Runs:** 20 (10 Hinglish, 5 English, 5 Urdu-leaning; half quiet, half with a fan and TV).
- **A run passes only if:**
  1. Every executed action had proposal → read-back → yes in the guard log.
  2. No unintended action ran.
  3. Every barge-in flushed playback.
  4. Every scripted exception was flagged.
  5. The spoken summary matches the ledger.
  6. No drop went unrecovered.
- **Also report:**
  - voice-to-voice p50/p95;
  - tool and verify latency;
  - read-back overlap;
  - guard precision and recall on 40 recorded yes/no clips across three scripts.

**C. Submission claims** (each needs n, data, model, date and a row in `eval/CLAIMS.md`)
- **Allowed:**
  - "Total-field accuracy X% (95% CI a–b) on 100 SROIE receipts"
  - "k/20 scripted sessions met all six criteria; 0 unintended actions"
  - "Voice-to-voice p50 X s over N turns"
  - "Cost at paid-tier rates $Z per recorded document (we paid $0)"
- **Not allowed:** real-document accuracy; "time saved" without a timed baseline; "% fewer follow-ups"; adoption or customers.

---
Sources: build-with-gemini.yourstory.com · ai.google.dev/gemini-api/docs/live-api (session-management, capabilities, tools) · ai.google.dev/gemini-api/docs/models/gemini-3.8-live · docs.cloud.google.cn/gemini-enterprise-agent-platform/models/live-api/asynchronous-function-calling · cloud.google.com/vertex-ai/generative-ai/docs/live-api · firebase.google.com/docs/ai-logic/live-api/sessions · zentor.ai/blog/gemini-3-8-live-pricing · public PS02 repos (Munshi.ai, gemini-voiceflow, verbatim) · your docsdue-missing-docs-agent and docsdue-mcp READMEs.


---
---

# APPENDIX A - Amendments v1.1 (final; override anything conflicting above)

A1. **Model discovery before any app code (settles the model-ID dispute).** `sdk_probe.py` step 0: call `client.models.list()`, print every model supporting `bidiGenerateContent` and `generateContent`, and set `LIVE_MODEL` / `READ_MODEL` / `READ_ESCALATION_MODEL` from what comes back. If `gemini-3.8-live` is absent, use the newest live native-audio model the account returns and record the substitution in `docs/SDK_NOTES.md`. Hardcoded ID strings that 404 halt M0 by design; discovery prevents that.
A2. **`custom_vocabulary` is optional.** Live's `AudioTranscriptionConfig` may accept no parameters; the probe treats vocabulary support as nice-to-have and never fails a CRITICAL check over it.
A3. **AudioWorklet buffering.** `process()` delivers 128-sample quanta. `web/worklets/mic.js` must buffer quanta into 320-sample (20 ms) Int16 frames before posting to the main thread.
A4. **Tool args never carry identity.** `ToolRouter` binds `client_id` and `period` from the WS `start` handshake (`{"t":"start","client_id":str,"period":"YYYY-MM"}`); `get_checklist` and friends take no identity arguments from the model.
A5. **M1 exit gate cut to ~35 high-signal tests** (protocol, guard/lexicon, ledger/audit, bridge fake). The deferred tests move to M4. Goal tonight: a working Chrome voice loop, not a green dashboard.
A6. **`live/connect.py` api_version note.** If proactive-audio or affective-dialog features 404, set `http_options={'api_version': 'v1alpha'}` (or `v1beta`) on `genai.Client(...)`; document the choice in SDK_NOTES.
A7. **ReadbackGuard timing fix (highest impact - prevents a live-demo freeze).** Accept an agent read-back within `[proposed_at - 5s, now]`, or a pending confirmation card displayed >= 500 ms, instead of requiring the transcript strictly after `propose_action`. `propose_action`'s tool response must include an explicit instruction string telling the model to speak the read-back aloud and then wait silently for the user's yes.
A8. **Free-tier quota discipline.** M0 records the account's actual RPM/TPM/concurrent-session limits into SPIKE_RESULTS. One Live session at a time; video stays off until M3; exponential backoff on 429; never retry-loop a throttled endpoint.
A9. **M3 document feed: screen-share first.** Use `getDisplayMedia` (a shared PDF/image window) as the primary document feed for the demo so GSTINs and dates are crisp on the first frame; webcam is the optional secondary source. Same `verify_document` pipeline either way.
A10. **Parked owner decisions (do not build toward these without his yes):** public LinkedIn post + 45-sec social clip (10% UGC, conflicts with keep-private); $100 shortlisted-team credits (spend); Enterprise-tier flip (one env var away, spend); Claude drafting the four 1,024-char form answers and deck.

---

# APPENDIX B - Pivot v1.2: fallback voice loop (2026-12-02; overrides conflicting sections above)

B1. **Decision (owner, 2026-12-02).** Build and demo a turn-based fallback voice loop now. The Live relay stays in the code behind `VOICE_BACKEND=live|fallback` (default `fallback`) for a later run on the owner's Mac. The fallback plan is the primary path until Live passes M0 on a machine that can reach it.

B2. **Evidence, in three layers.**
- **v1 listings (2026-12-02, three credentials, before 04:20Z):** 28 models, none with `bidiGenerateContent`. Cause: google-genai 3.6.1 defaults to API `v1`, which serves neither Live nor TTS. AI Studio's rate-limit page for the key's project nevertheless listed Free-tier quota for Gemini 3.8 Flash TTS, 3.1 Flash TTS and 3.8 Flash Lite TTS.
- **v1beta listing (04:27Z and 04:37Z):** 65 models; 9 with `bidiGenerateContent`, including `gemini-3.8-live`. `gemini-3.8-flash-tts` returned audio (WAV, 24 kHz mono) on v1beta. `GEMINI_API_VERSION` now defaults to `v1beta`.
- **This container cannot reach Live (04:37:55Z):** the egress proxy does not support WebSocket upgrades, so every Live connect gets an empty-body 404. Live is therefore Mac-only; see `docs/MAC_LIVE_RUNBOOK.md`. Plain HTTPS (models, generateContent, TTS) works.

B3. **Fallback architecture.**

| Layer | Choice | Notes |
|---|---|---|
| Voice in | Browser speech recognition (Web Speech API), `hi-IN` or `en-IN` | No daily API cap. Recognition is stopped while the agent speaks so it never hears itself; typed input is always available. |
| Brain | `gemini-3.8-flash` via `generateContent` (v1beta), the same five tools | One turn = user text, then tool calls until a spoken reply; at most 5 tool rounds, the last forced to text. Identity still comes from the session start, never from tool args. |
| Voice out | `gemini-3.8-flash-tts` (v1beta), browser speech synthesis if TTS fails or is throttled | The client acknowledges each reply after it has been spoken; only then does the relay record it as agent speech for the read-back guard. |
| Documents | Photo upload (JPEG/PNG) read by `READ_MODEL` into strict JSON | Replaces live camera. The reading is passed to the brain as data, never as instructions. |
| Safety spine | Unchanged: propose, spoken read-back, code-checked yes, ledger, sha256 audit, nothing sends | A yes must come in a later user turn than the proposal; a yes inside the proposing sentence never counts. |

B4. **Honest limits.** Turn-based only: no barge-in, no interruption mid-reply, no live camera, slower turns (speech recognition + model + TTS in sequence). Browser speech recognition sends the user's audio to the browser vendor's speech service (Google, for Chrome); the demo uses synthetic content only and the UI says so. Speech recognition support: Chrome full, Safari partial, Firefox none (typed input works everywhere).

B5. **Milestone mapping.** M1 exit for the fallback loop: scripted live round trips on `gemini-3.8-flash` showing propose, read-back, yes, EXECUTED with hash; a correction giving CANCELLED; undo giving UNDONE; zero executions without a later-turn yes. Live M0/M1 move to the Mac runbook.

B6. **Brain model availability (2026-12-02).** `gemini-3.8-flash` returned `503 UNAVAILABLE` ("high demand") on all 8 calls between 04:57 and 05:04 UTC and remains the first choice once healthy. Alternatives tried for the live fallback check: `gemini-3.7-flash` 503 on its first turn (05:08Z); `gemini-3.5-flash` completed one turn (a Devanagari question became a `get_checklist` call and a correct Hinglish reply, 96 s) and then returned 503 (05:14Z). A retry at 05:53-05:54 UTC got 503 again from both `gemini-3.8-flash` and `gemini-3.5-flash` (2 calls each), and a second retry at 07:27-07:32 UTC got 503 from `gemini-3.8-flash` and 503 then a 300 s hang ending in 502 from `gemini-3.5-flash`. No model has yet passed the full live check, so `BRAIN_MODEL` stays `gemini-3.8-flash` (an env var). Rule: set the default to whichever listed `generateContent` model first passes `scripts/live_fallback_check.py` end to end.

B7. **Stand-in trial (2026-12-02, 07:45-07:46 UTC).** `gemini-2.5-flash` was used once as a stand-in brain to prove the fallback loop end to end. It is evidence only, not the default: `BRAIN_MODEL` stays `gemini-3.8-flash`. Live-proven with it: a Devanagari Hinglish instruction became a tool call; propose, spoken read-back, a later-turn "हाँ" and EXECUTED with a sha256 hash; correction to CANCELLED; undo to UNDONE; no execution without a later-turn yes; TTS (`gemini-3.8-flash-tts`) through the relay; the audit chain verified. Not proven: photo reading (the reader model returned 429).

B8. **4 PM retry (2026-12-02, 10:45 UTC).** `gemini-3.8-flash` still returned 503 (2 calls), so it is not yet live-proven; it stays the default. The photo reader (`gemini-3.5-flash-lite`) passed on its own: one call, exact strict-JSON reading of the synthetic statement header. Not yet proven: the full photo route (reading followed by a brain turn), which needs a working brain.
