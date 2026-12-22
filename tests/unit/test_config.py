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
    assert s.allowed_hosts == {"127.0.0.1", "localhost"}  # local use unchanged by default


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


def test_allowed_hosts_from_env(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", PLACEHOLDER_KEY)
    monkeypatch.setenv("ALLOWED_HOSTS", " 127.0.0.1, localhost ,Voice.Example.invalid")
    s = Settings(_env_file=None)
    assert s.allowed_hosts == {"127.0.0.1", "localhost", "voice.example.invalid"}


def test_non_loopback_host_accepted_only_when_allowlisted():
    def make(allowed):
        return Settings(gemini_api_key=PLACEHOLDER_KEY, host="voice.example.invalid",
                        allowed_hosts=allowed, _env_file=None)  # fmt: skip

    with pytest.raises(ValidationError):  # another name on the list does not admit this one
        make("127.0.0.1,localhost,other.example.invalid")
    s = make("127.0.0.1,localhost,voice.example.invalid")
    assert s.host == "voice.example.invalid"


@pytest.mark.parametrize("hosts", [
    "*", "*.example.invalid", "https://voice.example.invalid", "voice.example.invalid:443",
    "voice.example.invalid/path", "user@voice.example.invalid", "", " , ",
])  # fmt: skip
def test_allowed_hosts_refuses_wildcards_and_non_hostnames(hosts):
    with pytest.raises(ValidationError):
        Settings(gemini_api_key=PLACEHOLDER_KEY, allowed_hosts=hosts, _env_file=None)


def test_chirp_defaults_and_env_example_blank_means_no_auth(monkeypatch):
    s = Settings(gemini_api_key=PLACEHOLDER_KEY, _env_file=None)
    assert (s.chirp_username, s.chirp_password) == (None, None)
    assert (s.chirp_client_id, s.chirp_period) == ("rehan-traders", "2026-11")
    assert (s.chirp_max_sessions, s.chirp_slot_wait_s) == (4, 10.0)
    monkeypatch.setenv("CHIRP_USERNAME", "")
    monkeypatch.setenv("CHIRP_PASSWORD", "  ")
    assert Settings(gemini_api_key=PLACEHOLDER_KEY, _env_file=None).chirp_username is None


@pytest.mark.parametrize("pair", [{"chirp_username": "u"}, {"chirp_password": "p"}])
def test_chirp_auth_needs_both_or_neither(pair):
    with pytest.raises(ValidationError):
        Settings(gemini_api_key=PLACEHOLDER_KEY, _env_file=None, **pair)


def test_chirp_password_is_secret_and_username_has_no_colon():
    s = Settings(gemini_api_key=PLACEHOLDER_KEY, chirp_username="u", chirp_password="p-x-9",
                 _env_file=None)  # fmt: skip
    assert "p-x-9" not in repr(s)
    with pytest.raises(ValidationError):
        Settings(gemini_api_key=PLACEHOLDER_KEY, chirp_username="a:b", chirp_password="p",
                 _env_file=None)  # fmt: skip


@pytest.mark.parametrize("bad", [
    {"chirp_max_sessions": 0}, {"chirp_slot_wait_s": -1}, {"chirp_client_id": "Bad Id"},
    {"chirp_period": "2026-13"},
])  # fmt: skip
def test_chirp_limits_and_defaults_are_validated(bad):
    with pytest.raises(ValidationError):
        Settings(gemini_api_key=PLACEHOLDER_KEY, _env_file=None, **bad)


def test_voice_backend_defaults_to_auto_so_a_visitor_gets_live_first():
    s = Settings(gemini_api_key=PLACEHOLDER_KEY, _env_file=None)
    assert s.voice_backend == "auto"  # live first, turn-based only as the degradation
