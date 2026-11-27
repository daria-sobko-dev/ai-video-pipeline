import io
import json
import subprocess

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import main

ENV_KEYS = [
    "LLM_PROVIDER", "TTS_PROVIDER", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENAI_MODEL",
    "ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID", "MEDIA_API_TOKEN", "PUBLIC_BASE_URL",
    "READING_SPEED",
]


@pytest.fixture
def mp3_bytes(tmp_path_factory):
    path = tmp_path_factory.mktemp("audio") / "tone.mp3"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5", "-q:a", "5", str(path)],
        check=True,
    )
    return path.read_bytes()


@pytest.fixture
def png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), (200, 120, 40)).save(buf, "PNG")
    return buf.getvalue()


class FakeApis:
    """Records requests and answers like the real APIs."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.handlers = {}

    def on(self, host_path: str, handler):
        self.handlers[host_path] = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        key = f"{request.url.host}{request.url.path}"
        for prefix, handler in self.handlers.items():
            if key.startswith(prefix):
                return handler(request)
        return httpx.Response(404, json={"error": {"message": f"no fake for {key}"}})

    def bodies(self, prefix: str):
        return [json.loads(r.content) for r in self.calls if f"{r.url.host}{r.url.path}".startswith(prefix)]


@pytest.fixture
def fake():
    return FakeApis()


@pytest.fixture
def client(tmp_path, monkeypatch, fake):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://media.test")
    main.settings.cache_clear()
    monkeypatch.setattr(main, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(fake)))
    yield TestClient(main.app)
    main.settings.cache_clear()


def use_env(monkeypatch, **values):
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    main.settings.cache_clear()
