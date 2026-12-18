"""Settings from env or .env. The API key is a SecretStr and is never logged."""

from __future__ import annotations

from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})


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
    tts_model: str = "gemini-3.8-flash-tts"
    voice_backend: Literal["live", "fallback"] = "fallback"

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

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, v: str) -> str:
        if v not in LOOPBACK_HOSTS:
            raise ValueError(f"HOST must be 127.0.0.1 or localhost, got {v!r}")
        return v

    @model_validator(mode="after")
    def _provider_needs_project(self) -> Settings:
        if self.gemini_provider == "agent_platform" and not (
            self.gcp_project and self.gcp_location
        ):
            raise ValueError("GEMINI_PROVIDER=agent_platform needs GCP_PROJECT and GCP_LOCATION")
        return self
