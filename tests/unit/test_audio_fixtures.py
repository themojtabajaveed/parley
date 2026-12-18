"""Real synthetic speech from scripts/make_fixtures.sh (gitignored). Skips only if not made."""

import wave
from pathlib import Path

import pytest

from docsdue_voice.config import Settings
from docsdue_voice.live.latency import rms_int16

AUDIO = Path(__file__).resolve().parents[1] / "fixtures" / "audio"
NAMES = ("hello", "haan", "nahi")
pytestmark = pytest.mark.skipif(
    not all((AUDIO / f"{n}.wav").exists() for n in NAMES),
    reason="audio fixtures not generated: run `make fixtures` (needs a Hindi-capable TTS)",
)


@pytest.mark.parametrize("name", NAMES)
def test_fixture_is_16k_mono_pcm16_and_voiced_at_default_threshold(name):
    with wave.open(str(AUDIO / f"{name}.wav"), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
        pcm = w.readframes(w.getnframes())
    chunks = [pcm[i : i + 640] for i in range(0, len(pcm) - 639, 640)]
    voiced = sum(rms_int16(c) > Settings.model_fields["voiced_rms"].default for c in chunks)
    assert len(chunks) > 25 and voiced > 0.2 * len(chunks)  # speech, not silence
    assert voiced < len(chunks)  # and the threshold still sees the pauses
