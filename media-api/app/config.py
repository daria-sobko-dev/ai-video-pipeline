"""Settings from environment variables. Every provider is optional: without keys the service runs in demo mode."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", "/data")))
    public_base_url: str = field(default_factory=lambda: _env("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/"))
    api_token: str = field(default_factory=lambda: _env("MEDIA_API_TOKEN"))

    # Script generation: "anthropic", "openai" or "demo". Empty = pick by available keys.
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER").lower())
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY"))
    anthropic_model: str = field(default_factory=lambda: _env("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
    anthropic_base_url: str = field(default_factory=lambda: _env("ANTHROPIC_BASE_URL", "https://api.anthropic.com"))
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"))
    openai_model: str = field(default_factory=lambda: _env("OPENAI_MODEL"))
    openai_base_url: str = field(default_factory=lambda: _env("OPENAI_BASE_URL", "https://api.openai.com"))

    # Voice-over: "silent" (default: text on screen, no voice), "elevenlabs" or "openai" (needs the key).
    tts_provider: str = field(default_factory=lambda: _env("TTS_PROVIDER").lower())
    elevenlabs_api_key: str = field(default_factory=lambda: _env("ELEVENLABS_API_KEY"))
    elevenlabs_voice_id: str = field(default_factory=lambda: _env("ELEVENLABS_VOICE_ID"))
    elevenlabs_model: str = field(default_factory=lambda: _env("ELEVENLABS_MODEL", "eleven_multilingual_v2"))
    elevenlabs_base_url: str = field(default_factory=lambda: _env("ELEVENLABS_BASE_URL", "https://api.elevenlabs.io"))
    # Silent videos: words per second used to keep each scene on screen long enough to read.
    reading_speed: float = field(default_factory=lambda: float(_env("READING_SPEED", "2.8")))
    openai_tts_model: str = field(default_factory=lambda: _env("OPENAI_TTS_MODEL", "gpt-4o-mini-tts"))
    openai_tts_voice: str = field(default_factory=lambda: _env("OPENAI_TTS_VOICE", "alloy"))

    request_timeout: float = field(default_factory=lambda: float(_env("REQUEST_TIMEOUT", "120")))

    def resolved_llm(self) -> str:
        if self.llm_provider in {"anthropic", "openai", "demo"}:
            return self.llm_provider
        if self.anthropic_api_key:
            return "anthropic"
        if self.openai_api_key and self.openai_model:
            return "openai"
        return "demo"

    def resolved_tts(self) -> str:
        # Silent by default. A voice-over is used only when it is switched on explicitly.
        if self.tts_provider in {"elevenlabs", "openai"}:
            return self.tts_provider
        return "silent"


def get_settings() -> Settings:
    return Settings()
