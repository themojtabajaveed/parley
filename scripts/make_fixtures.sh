#!/usr/bin/env bash
# Make 16 kHz mono 16-bit WAV fixtures in tests/fixtures/audio/ (gitignored).
# Primary path (macOS): say + afconvert. Linux path: espeak-ng (Hindi voice) + sox.
# Synthetic speech only. Never fakes audio: if no TTS is available it exits non-zero.
set -euo pipefail
OUT="$(cd "$(dirname "$0")/.." && pwd)/tests/fixtures/audio"
mkdir -p "$OUT"

# name | romanised Hinglish (macOS voices read it) | Devanagari (espeak-ng hi reads it)
FIXTURES=(
  "hello|Namaste, main Rehan Traders se bol raha hoon. November ka GST paperwork dena hai.|नमस्ते, मैं रेहान ट्रेडर्स से बोल रहा हूँ। नवंबर का जी एस टी पेपरवर्क देना है।"
  "haan|Haan, kar do.|हाँ, कर दो।"
  "nahi|Nahi, ruko.|नहीं, रुको।"
)

if [[ "$(uname -s)" == "Darwin" ]]; then
  VOICE="Lekha"
  say -v '?' | grep -q '^Lekha ' || VOICE="Rishi"
  for f in "${FIXTURES[@]}"; do
    IFS='|' read -r name roman _ <<<"$f"
    say -v "$VOICE" -o "$OUT/$name.aiff" "$roman"
    afconvert -f WAVE -d LEI16@16000 -c 1 "$OUT/$name.aiff" "$OUT/$name.wav"
    rm -f "$OUT/$name.aiff"
    echo "made $OUT/$name.wav (say -v $VOICE)"
  done
elif command -v espeak-ng >/dev/null && command -v sox >/dev/null; then
  espeak-ng --voices=hi | grep -q ' hi ' || { echo "espeak-ng has no Hindi voice" >&2; exit 1; }
  TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
  for f in "${FIXTURES[@]}"; do
    IFS='|' read -r name _ deva <<<"$f"
    espeak-ng -v hi -s 150 -w "$TMP/$name.wav" "$deva"
    sox "$TMP/$name.wav" -r 16000 -c 1 -b 16 -e signed-integer "$OUT/$name.wav"
    echo "made $OUT/$name.wav (espeak-ng -v hi)"
  done
else
  echo "No Hindi-capable TTS found (need macOS say, or espeak-ng + sox). No fixtures made." >&2
  exit 1
fi
