"""Timing and optional voice-over.

By default videos are silent: each scene stays on screen long enough to read its text,
and a silent audio track keeps the file compatible with every player and platform.
With an ElevenLabs or OpenAI key the scenes get a real voice-over instead.
"""

from __future__ import annotations

import time
import wave
from pathlib import Path

import httpx

from .config import Settings
from .media import probe_duration
from .models import SceneAudio, Script, StepInfo


class VoiceError(Exception):
    pass


SAMPLE_RATE = 44100


def reading_seconds(text: str, words_per_second: float) -> float:
    """How long a scene stays on screen when there is no voice: enough time to read it calmly."""
    words = len(text.split())
    return round(min(15.0, max(3.0, 1.5 + words / words_per_second)), 2)


def write_silence(path: Path, seconds: float) -> None:
    frames = int(SAMPLE_RATE * seconds)
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(2)
        wav_file.setsampwidth(2)
        wav_file.setframerate(SAMPLE_RATE)
        wav_file.writeframes(b"\x00" * frames * 4)


def synthesize(script: Script, language: str, settings: Settings, job_dir: Path, client: httpx.Client) -> tuple[list[SceneAudio], StepInfo]:
    provider = settings.resolved_tts()
    started = time.monotonic()
    audio: list[SceneAudio] = []
    characters = 0

    for index, scene in enumerate(script.scenes, start=1):
        if provider == "silent":
            seconds = reading_seconds(f"{scene.caption} {scene.narration}", settings.reading_speed)
            path = job_dir / f"scene_{index:02d}.wav"
            write_silence(path, seconds)
            audio.append(SceneAudio(file=path.name, duration=seconds))
            continue

        characters += len(scene.narration)
        path = job_dir / f"scene_{index:02d}.mp3"
        data = _elevenlabs(scene.narration, settings, client) if provider == "elevenlabs" else _openai(scene.narration, settings, client)
        path.write_bytes(data)
        duration = probe_duration(path)
        if duration <= 0.2:
            raise VoiceError(f"Scene {index}: the audio is empty")
        audio.append(SceneAudio(file=path.name, duration=round(duration, 2)))

    usage = {"characters": characters} if provider != "silent" else {}
    return audio, StepInfo(provider=provider, seconds=round(time.monotonic() - started, 2), usage=usage)


def _elevenlabs(text: str, s: Settings, client: httpx.Client) -> bytes:
    response = client.post(
        f"{s.elevenlabs_base_url.rstrip('/')}/v1/text-to-speech/{s.elevenlabs_voice_id}",
        params={"output_format": "mp3_44100_128"},
        headers={"xi-api-key": s.elevenlabs_api_key, "accept": "audio/mpeg"},
        json={"text": text, "model_id": s.elevenlabs_model},
    )
    return _audio_or_error(response, "ElevenLabs")


def _openai(text: str, s: Settings, client: httpx.Client) -> bytes:
    response = client.post(
        f"{s.openai_base_url.rstrip('/')}/v1/audio/speech",
        headers={"Authorization": f"Bearer {s.openai_api_key}"},
        json={"model": s.openai_tts_model, "voice": s.openai_tts_voice, "input": text, "response_format": "mp3"},
    )
    return _audio_or_error(response, "OpenAI TTS")


def _audio_or_error(response: httpx.Response, name: str) -> bytes:
    if response.status_code >= 400:
        raise VoiceError(f"{name} error {response.status_code}: {response.text[:200]}")
    if not response.content:
        raise VoiceError(f"{name} returned empty audio")
    return response.content
