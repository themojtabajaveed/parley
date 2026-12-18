"""Build the LiveConnectConfig and open a Live session (google-genai aio.live)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Protocol

from google import genai
from google.genai import types

from docsdue_voice.config import Settings
from docsdue_voice.live import prompts
from docsdue_voice.tools import declarations

AUDIO_IN_MIME = "audio/pcm;rate=16000"


class LiveSessionLike(Protocol):
    async def send_realtime_input(self, **kwargs) -> None: ...

    async def send_tool_response(self, **kwargs) -> None: ...

    async def send_client_content(self, **kwargs) -> None: ...

    def receive(self) -> AsyncIterator[types.LiveServerMessage]: ...


def vocab_supported() -> bool:
    return "custom_vocabulary" in types.AudioTranscriptionConfig.model_fields


def build_config(settings: Settings, ctx, handle: str | None = None) -> types.LiveConnectConfig:
    sensitivity = {
        "LOW": types.StartSensitivity.START_SENSITIVITY_LOW,
        "HIGH": types.StartSensitivity.START_SENSITIVITY_HIGH,
    }[settings.vad_start_sensitivity]
    input_tx = (
        types.AudioTranscriptionConfig(custom_vocabulary=list(prompts.VOCAB))
        if settings.transcription_vocab and vocab_supported()
        else types.AudioTranscriptionConfig()
    )
    kwargs: dict = {
        "response_modalities": [types.Modality.AUDIO],
        "system_instruction": types.Content(parts=[types.Part(text=prompts.system(ctx))]),
        "tools": declarations.tools(),
        "input_audio_transcription": input_tx,
        "output_audio_transcription": types.AudioTranscriptionConfig(),
        "realtime_input_config": types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                disabled=False,
                start_of_speech_sensitivity=sensitivity,
                prefix_padding_ms=settings.vad_prefix_ms,
                silence_duration_ms=settings.vad_silence_ms,
            )
        ),
        "context_window_compression": types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow()
        ),
        "session_resumption": types.SessionResumptionConfig(handle=handle),
        "speech_config": types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=settings.voice_name)
            )
        ),
        "media_resolution": types.MediaResolution.MEDIA_RESOLUTION_LOW,
        # No thinking config: the Live model has no thinking_level (PLAN §0).
    }
    if settings.proactive_audio:
        kwargs["proactivity"] = types.ProactivityConfig(proactive_audio=True)
    if settings.affective_dialog:
        kwargs["enable_affective_dialog"] = True
    return types.LiveConnectConfig(**kwargs)


def make_client(settings: Settings) -> genai.Client:
    http_options = (
        types.HttpOptions(api_version=settings.gemini_api_version)
        if settings.gemini_api_version
        else None
    )
    if settings.gemini_provider == "agent_platform":
        return genai.Client(
            vertexai=True,
            project=settings.gcp_project,
            location=settings.gcp_location,
            http_options=http_options,
        )
    return genai.Client(
        api_key=settings.gemini_api_key.get_secret_value(), http_options=http_options
    )


@asynccontextmanager
async def connect(
    settings: Settings, ctx, handle: str | None = None
) -> AsyncIterator[LiveSessionLike]:
    client = make_client(settings)
    config = build_config(settings, ctx, handle)
    async with client.aio.live.connect(model=settings.live_model, config=config) as session:
        yield session
