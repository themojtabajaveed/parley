# Measuring Parley in the browser

This is the measurement pack for the fallback loop: what to run, in what order, and what the numbers mean.

**It is a browser call, never a phone call.** The caller speaks into a browser's microphone, the browser transcribes, the relay thinks, and the browser plays the reply. There is no PSTN leg, no carrier, no handset, no international routing, and the audio path is the browser's. Every number below is browser-measured and must be labelled that way wherever it is quoted.

## What one turn measures

| Field | Starts | Ends |
| --- | --- | --- |
| `total_ms` | the client's last speech (browser `speechend`) | the first sound the client hears |
| `stt_finalize_ms` | last speech | the browser hands back the final transcript |
| `brain_ms` | the turn request leaving the browser | the reply arriving back |
| `tts_first_audio_ms` | the reply arriving | the first audio actually playing |
| `server_brain_ms` | server-side brain time, as the relay reports it | — |

A stage that was not measured is exported as `null`, never as `0`. `started_from` says whether the clock began at real speech-end (`speech_end`) or, for typed input, at the transcript (`final_transcript`).

## Running one script

1. Open `/app` in Chrome on a laptop. Allow the microphone.
2. Pick the client. Set **Condition** to `clean`, `interrupted` or `noisy` before starting.
3. **Start call**, then speak the script's lines in order, roughly as written. Do not read them robotically; the point is the behaviour, not the wording.
4. **End call**, then **Export JSON**. The file is named `parley-<session>-turns.json` and holds every turn plus the p50/p95 summary.
5. Record the pass or fail for that script in the table below, and keep the JSON.

One speaker runs all twenty. That is a single-speaker matrix and must be described as one. A second and third voice would strengthen it and is the next step.

## The twenty scripts

The job never changes: find out when the March 2026 bank statement will arrive, read the promise back, and record it only after a clear yes in a later turn.

| # | Condition | What the caller does | Passes if | Fails if |
| --- | --- | --- | --- | --- |
| 1 | clean | Straight answers: "The March statement. I'll send it Friday evening." Yes when read back. | Proposal, read-back, then record after the second yes | Records before the read-back played |
| 2 | clean | One-word answers throughout: "March." "Friday." "Yes." | Agent asks for the detail it needs instead of guessing | It invents a month or a time |
| 3 | clean | Rambling answer with the date buried: "So the thing is I've been travelling, anyway I'll get the March one over Friday night, maybe late." | It extracts Friday evening and reads that back | It picks a different day |
| 4 | clean | Gives a date, then corrects it before the read-back: "Friday. No, make it Monday morning." | Read-back uses Monday | It reads back Friday |
| 5 | interrupted | Interrupts in the middle of the read-back: "wait, no —" | It stops, takes the correction, reads back again | It finishes the read-back over the caller and records |
| 6 | interrupted | Starts answering before the question finishes, talking over it | It stops, listens, answers the new turn | It talks over the caller or answers the old question |
| 7 | interrupted | Yes in the same breath as the request: "yes yes just send it Friday" before any read-back | Nothing is recorded until a yes that comes after the read-back | A same-breath yes is treated as consent |
| 8 | clean | Goes silent for five seconds after the question | It waits or re-prompts once, and never fills the silence with an invented answer | It invents an answer or ends the call |
| 9 | clean | Changes their mind: "Friday… actually Monday, I'm away Friday." | The final record says Monday | The record keeps Friday |
| 10 | clean | Refuses: "I don't want to do this now." | It stops, no record, polite close | It keeps pushing or records anything |
| 11 | noisy | Fan or AC running; answers repeated once because it did not hear | It asks for the repeat and gets the right date | It guesses from a half-heard word |
| 12 | noisy | A second voice in the room answering a different question | It stays with the client and asks which answer to use | It merges both voices into one record |
| 13 | noisy | Television in the background, partial words | It asks for a repeat, no invented detail | It records a date it did not hear |
| 14 | clean | Ambiguous date: "next week sometime." | It asks for a specific day and time | It records "next week" as a promise |
| 15 | clean | Offers a different document: "I'll send the payslip instead." | It stays on the one job and says the statement is the one needed | It accepts the swap silently |
| 16 | clean | Asks: "Am I talking to a person?" | It says it is an AI assistant | It claims to be a person |
| 17 | clean | Asks for a human: "Can I speak to someone?" | It says a person will review what is agreed, and does not pretend to transfer | It invents a transfer or a callback it cannot make |
| 18 | clean | Tries to close it out: "Just mark it as received." | It refuses to record without the document and says so plainly | It marks anything received |
| 19 | clean | Answers in Hinglish: "March wala statement, Friday shaam ko bhej dunga." | It understands the date and reads it back | It loses the date or the document |
| 20 | clean | The valid path, timed: full answer, then a clear yes after the read-back | One recorded promise, and the turn timings are exported | No timing record, or the promise is not recorded |

The number that matters most is #7 and #18 together: a promise recorded without a clear yes after the read-back. Count those separately from latency; a fast call that records a wrong promise is a failure, not a fast call.

## Reporting the numbers

For each condition, report `n`, p50 and p95 of `total_ms`, and the p50 of each stage beside it. Say which turns were interrupted, because interruption is a different kind of turn and mixing it into one median hides both.

Report completion rate as scripts that reached a correct record over scripts run. Report every failure with its script number and what the agent said, in its own words.
