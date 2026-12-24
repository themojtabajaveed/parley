# Parley

A voice prototype for document follow-up. Parley asks a client what documents are still due, proposes a record for review, and reads it back. A clear yes only counts after that read-back has played.

Live prototype: <https://parley-kjxm.onrender.com>. The landing page is at `/`, the demo at `/app`.

Synthetic data only. Nothing is sent, and no document is filed.

The code is MIT licensed ([LICENSE](LICENSE)).

## What it is

A FastAPI app that relays a Gemini Live voice session to a browser, with a deterministic fallback loop (browser speech plus a text model) for when the live session is unavailable. Every fact the agent speaks about the checklist comes from a tool call, and every proposal is recorded with a hash in an audit trail.

It was built from the early-December 2026 Gemini hackathon prototype of the DocsDue voice layer, and renamed Parley. The Python package is still called `docsdue_voice`; the DocsDue product itself is a different repository and a different product.

## Run it

Requires Python 3.12.

```
uv sync --locked
uv run uvicorn docsdue_voice.app:create_app_from_env --factory --host 127.0.0.1 --port 8765
```

Then open <http://127.0.0.1:8765/>. `GEMINI_API_KEY` is required by the settings model; without it the app will not start. The `Makefile` has `make setup`, `make dev`, `make test` and `make lint`.

## Tests

On 23 December 2026, on `main`, with Python 3.12 and dependencies installed from `pyproject.toml`: **355 passed, 3 skipped**, and `ruff check .` clean. The 3 skipped tests need recorded audio fixtures. Every test runs offline, with fake Gemini sessions. CI runs `make test` and `ruff check .` on every push and pull request.

## CHIRP endpoint for Cekura

`/ws/chirp` lets Cekura's testing platform call the Gemini Live agent with raw 16 kHz PCM over a WebSocket, using Cekura's CHIRP protocol. It sits next to the browser route `/ws/live`. Basic auth, session limits and settings are in [docs/CHIRP.md](docs/CHIRP.md).

External test rounds so far have each found failures, and the latest fix is deployed but has not been re-tested.

## Not verified

This repository does not verify a live voice session. A real microphone and live Gemini or Gemini Live calls have not been tested since early December 2026, and current API availability is unverified.

## Built with

AI coding assistance, including Claude Code, under human review and direction. Built by Mojtaba Javeed Siddiqui.
