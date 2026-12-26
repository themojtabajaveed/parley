"""Settings from env or .env. The API key is a SecretStr and is never logged."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
# A bare DNS name or IPv4 address: no wildcard, scheme, port, path or userinfo.
_HOSTNAME = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    gemini_api_key: SecretStr
    gemini_provider: Literal["developer", "agent_platform"] = "developer"
    # The SDK defaults to v1, where Live and TTS do not exist (SDK_NOTES, 2026-12-02).
    gemini_api_version: str | None = "v1beta"
    gcp_project: str | None = None
    gcp_location: str | None = None

    live_model: str = "gemini-3.8-live"
    read_model: str = "gemini-3.5-flash-lite"
    read_escalation_model: str = "gemini-3.8-flash"
    brain_model: str = "gemini-3.8-flash"  # fallback loop (PLAN Appendix B)
    # Tried in order when the primary does not answer at all (a stall or an upstream
    # 503 after its one retry). Empty means the primary is the only model.
    brain_fallback_models: str = "gemini-3.5-flash"
    tts_model: str = "gemini-3.8-flash-tts"
    voice_backend: Literal["auto", "live", "fallback"] = "auto"

    voice_name: str = "Kore"
    vad_silence_ms: int = 500
    vad_prefix_ms: int = 40
    vad_start_sensitivity: Literal["LOW", "HIGH"] = "LOW"
    voiced_rms: int = 500

    transcription_vocab: bool = True  # custom_vocabulary is optional (PLAN A2)
    proactive_audio: bool = False
    affective_dialog: bool = False

    backend: Literal["sandbox"] = "sandbox"
    db_path: str = "var/voice.db"

    action_ttl_s: int = 120
    undo_window_s: int = 600
    confirm_grace_ms: int = 400

    host: str = "127.0.0.1"
    port: int = 8765
    # Host headers the relay answers (DNS-rebinding guard). Comma-separated in the env, e.g.
    # ALLOWED_HOSTS=127.0.0.1,localhost,voice.example.invalid. A configured list replaces the
    # default; exact names only, no wildcards.
    allowed_hosts: Annotated[frozenset[str], NoDecode] = LOOPBACK_HOSTS

    # CHIRP endpoint (/ws/chirp) for Cekura. Basic auth is on when both are set; blank is off.
    chirp_username: SecretStr | None = None
    chirp_password: SecretStr | None = None
    chirp_client_id: str = Field("rehan-traders", pattern=r"^[a-z0-9][a-z0-9-]*$", max_length=64)
    chirp_period: str = Field("2026-11", pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    chirp_max_sessions: int = Field(4, ge=1)  # free tier: 5 Live sessions, 1 kept for /ws/live
    chirp_slot_wait_s: float = Field(10.0, ge=0)

    @field_validator("chirp_username", "chirp_password", mode="before")
    @classmethod
    def _blank_is_unset(cls, v: object) -> object:
        raw = v.get_secret_value() if isinstance(v, SecretStr) else v
        return None if raw is None or (isinstance(raw, str) and not raw.strip()) else v

    @field_validator("chirp_username")
    @classmethod
    def _no_colon_in_username(cls, v: SecretStr | None) -> SecretStr | None:
        if v is not None and ":" in v.get_secret_value():
            raise ValueError("CHIRP_USERNAME cannot contain ':' (basic auth splits on it)")
        return v

    @model_validator(mode="after")
    def _chirp_auth_pair(self) -> Settings:
        if (self.chirp_username is None) != (self.chirp_password is None):
            raise ValueError("set both CHIRP_USERNAME and CHIRP_PASSWORD, or neither")
        return self

    @field_validator("allowed_hosts", mode="before")
    @classmethod
    def _parse_allowed_hosts(cls, v: object) -> frozenset[str]:
        items = v.split(",") if isinstance(v, str) else list(v)  # type: ignore[call-overload]
        hosts = frozenset(str(h).strip().lower() for h in items if str(h).strip())
        if not hosts:
            raise ValueError("ALLOWED_HOSTS must name at least one host")
        bad = sorted(h for h in hosts if not _HOSTNAME.fullmatch(h))
        if bad:
            raise ValueError(
                "ALLOWED_HOSTS takes exact hostnames or IPv4 addresses "
                f"(no wildcard, scheme, port or path), got {bad!r}"
            )
        return hosts

    @model_validator(mode="after")
    def _host_allowed(self) -> Settings:
        # Bind to loopback, or to a host the operator listed explicitly in ALLOWED_HOSTS.
        if self.host not in LOOPBACK_HOSTS and self.host.lower() not in self.allowed_hosts:
            raise ValueError(
                f"HOST must be 127.0.0.1, localhost or listed in ALLOWED_HOSTS, got {self.host!r}"
            )
        return self

    @model_validator(mode="after")
    def _provider_needs_project(self) -> Settings:
        if self.gemini_provider == "agent_platform" and not (
            self.gcp_project and self.gcp_location
        ):
            raise ValueError("GEMINI_PROVIDER=agent_platform needs GCP_PROJECT and GCP_LOCATION")
        return self
