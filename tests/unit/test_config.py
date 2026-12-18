import pytest
from pydantic import ValidationError

from docsdue_voice.config import Settings
from tests.conftest import PLACEHOLDER_KEY


def test_defaults():
    s = Settings(gemini_api_key=PLACEHOLDER_KEY, _env_file=None)
    assert (s.host, s.port, s.backend, s.gemini_provider) == (
        "127.0.0.1",
        8765,
        "sandbox",
        "developer",
    )
    assert (s.vad_silence_ms, s.vad_prefix_ms, s.confirm_grace_ms) == (500, 40, 400)
    assert PLACEHOLDER_KEY not in repr(s)  # SecretStr never leaks in repr
    assert s.gemini_api_version == "v1beta"  # v1 has no Live or TTS models


def test_env_override(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", PLACEHOLDER_KEY)
    monkeypatch.setenv("LIVE_MODEL", "some-live-model")
    monkeypatch.setenv("VAD_SILENCE_MS", "650")
    s = Settings(_env_file=None)
    assert s.live_model == "some-live-model" and s.vad_silence_ms == 650


def test_provider_switch_needs_project():
    with pytest.raises(ValidationError):
        Settings(gemini_api_key=PLACEHOLDER_KEY, gemini_provider="agent_platform", _env_file=None)
    s = Settings(
        gemini_api_key=PLACEHOLDER_KEY, gemini_provider="agent_platform",
        gcp_project="demo-project", gcp_location="us-central1", _env_file=None,
    )  # fmt: skip
    assert s.gemini_provider == "agent_platform"


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "example.invalid"])
def test_non_loopback_host_refused(host):
    with pytest.raises(ValidationError):
        Settings(gemini_api_key=PLACEHOLDER_KEY, host=host, _env_file=None)
