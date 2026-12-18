# DocsDue Voice

A voice-agent prototype for the DocsDue workflow from the early-December 2026 Gemini hackathon build. Built with AI coding assistance.

## Build-session checks

On the `deploy-prep` branch of this Parley repository (Dec 18, 2026), `uv sync --locked` then `uv run pytest` gave 177 passed, 3 skipped (the 3 need recorded audio fixtures), and Ruff was clean. All of these tests run offline, with fake Gemini sessions.

## CHIRP endpoint for Cekura

`/ws/chirp` lets Cekura's testing platform call the Gemini Live agent with raw 16 kHz PCM over a WebSocket, using Cekura's CHIRP protocol. It sits next to the browser route `/ws/live`, which is unchanged. Basic auth, session limits and settings are in [docs/CHIRP.md](docs/CHIRP.md). It has been tested offline only; Cekura has not connected to it yet.

## Not verified

This does not verify a live voice session. A real microphone and live Gemini or Gemini Live calls have not been tested since early December; current API availability is unverified. The CHIRP endpoint has not been exercised by Cekura or with a live Gemini session.
