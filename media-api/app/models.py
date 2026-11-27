"""Request and response models. The same Script model validates both user input and LLM output."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator

Language = Literal["uk", "en"]
VideoFormat = Literal["vertical", "horizontal"]


class Scene(BaseModel):
    narration: str = Field(min_length=1, max_length=600, description="Text that is read aloud")
    caption: str = Field(min_length=1, max_length=90, description="Short text shown on screen")
    image_url: HttpUrl | None = Field(default=None, description="Optional background image (for example from Magnific or Higgsfield)")

    @field_validator("narration", "caption")
    @classmethod
    def strip(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("must not be empty")
        return value


class Script(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    scenes: list[Scene] = Field(min_length=1, max_length=12)
    hashtags: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("hashtags")
    @classmethod
    def clean_tags(cls, tags: list[str]) -> list[str]:
        cleaned = []
        for tag in tags:
            tag = "#" + "".join(ch for ch in tag.lstrip("#") if ch.isalnum() or ch == "_")
            if len(tag) > 1 and tag not in cleaned:
                cleaned.append(tag[:40])
        return cleaned


class VideoRequest(BaseModel):
    topic: str = Field(default="", max_length=500)
    language: Language = "uk"
    scenes: int = Field(default=4, ge=2, le=8)
    style: str = Field(default="informative and friendly", max_length=100)
    format: VideoFormat = "vertical"
    script: Script | None = Field(default=None, description="Your own script. If set, no LLM call is made.")

    def needs_topic(self) -> bool:
        return self.script is None and len(self.topic.strip()) < 3


class StepInfo(BaseModel):
    provider: str
    seconds: float
    usage: dict[str, int] = Field(default_factory=dict)


class SceneAudio(BaseModel):
    file: str
    duration: float


class Job(BaseModel):
    id: str
    status: Literal["script_ready", "voice_ready", "done", "failed"]
    created_at: str
    request: VideoRequest
    script: Script | None = None
    audio: list[SceneAudio] = Field(default_factory=list)
    steps: dict[str, StepInfo] = Field(default_factory=dict)
    files: dict[str, str] = Field(default_factory=dict)
    duration: float | None = None
    error: str | None = None
