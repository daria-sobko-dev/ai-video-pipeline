import json
import subprocess
from pathlib import Path

import httpx

from app import main
from app.voice import reading_seconds
from tests.conftest import use_env


def duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        check=True, capture_output=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def video_size(path: Path) -> tuple[int, int]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", str(path)],
        check=True, capture_output=True,
    ).stdout
    stream = json.loads(out)["streams"][0]
    return stream["width"], stream["height"]


def has_audio_stream(path: Path) -> bool:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout
    return out.strip() == "aac"


def test_reading_time():
    assert reading_seconds("Коротко", 2.8) == 3.0
    assert reading_seconds(" ".join(["слово"] * 14), 2.8) == 6.5
    assert reading_seconds(" ".join(["слово"] * 200), 2.8) == 15.0


def test_health_demo_mode(client):
    data = client.get("/health").json()
    assert data == {"status": "ok", "llm": "demo", "tts": "silent", "ffmpeg": True}


def test_demo_pipeline_makes_a_real_video(client, tmp_path):
    response = client.post("/pipeline", json={"topic": "Як автоматизувати публікацію відео", "scenes": 4})
    assert response.status_code == 200, response.text
    job = response.json()
    assert job["status"] == "done"
    assert job["urls"]["video"] == f"http://media.test/files/{job['id']}/video.mp4"

    folder = tmp_path / "jobs" / job["id"]
    video = folder / "video.mp4"
    assert video_size(video) == (1080, 1920)
    assert abs(duration(video) - job["duration"]) < 0.1
    assert abs(job["duration"] - sum(a["duration"] + 0.4 for a in job["audio"])) < 0.5
    srt = (folder / "subtitles.srt").read_text(encoding="utf-8")
    assert srt.count("-->") == 4 and "Як автоматизувати" in srt
    assert not list(folder.glob("clip_*.mp4")), "temporary clips are removed"
    assert job["steps"]["voice"]["provider"] == "silent"
    for scene, track in zip(job["script"]["scenes"], job["audio"]):
        assert track["duration"] == reading_seconds(f"{scene['caption']} {scene['narration']}", 2.8)
    assert has_audio_stream(video), "a silent track keeps the file compatible with all players"

    for name in ("video.mp4", "subtitles.srt", "thumbnail.jpg", "script.json"):
        assert client.get(f"/files/{job['id']}/{name}").status_code == 200


def test_own_script_with_background_image_horizontal(client, fake, png_bytes, tmp_path):
    fake.on("images.test/", lambda r: httpx.Response(200, content=png_bytes, headers={"content-type": "image/png"}))
    script = {
        "title": "Own script",
        "scenes": [
            {"narration": "This scene uses an image made in Magnific.", "caption": "Scene with an image", "image_url": "https://images.test/a.png"},
            {"narration": "This scene uses the default background.", "caption": "Default background"},
        ],
        "hashtags": ["#ai", "news update", "##ai"],
    }
    job = client.post("/pipeline", json={"language": "en", "format": "horizontal", "script": script}).json()
    assert job["status"] == "done", job
    assert "script" not in job["steps"], "no LLM call for your own script"
    assert job["script"]["hashtags"] == ["#ai", "#newsupdate"]
    assert video_size(tmp_path / "jobs" / job["id"] / "video.mp4") == (1920, 1080)
    assert len(fake.calls) == 1


def test_steps_can_run_one_by_one(client):
    job = client.post("/jobs", json={"topic": "Docker basics", "language": "en", "scenes": 2}).json()
    assert job["status"] == "script_ready" and len(job["script"]["scenes"]) == 2
    assert client.post(f"/jobs/{job['id']}/render").status_code == 409
    assert client.post(f"/jobs/{job['id']}/voice").json()["status"] == "voice_ready"
    done = client.post(f"/jobs/{job['id']}/render").json()
    assert done["status"] == "done"
    assert client.get(f"/jobs/{job['id']}").json()["duration"] == done["duration"]


def claude_reply(scenes: int):
    def handler(request):
        return httpx.Response(200, json={
            "content": [{"type": "tool_use", "id": "t", "name": "write_video_script", "input": {
                "title": "Як працює AI-монтаж",
                "scenes": [{"narration": f"Речення номер {i}.", "caption": f"Кадр {i}"} for i in range(1, scenes + 1)],
                "hashtags": ["ai", "відео"],
            }}],
            "usage": {"input_tokens": 300, "output_tokens": 120},
        })
    return handler


def test_claude_script_with_retry_on_invalid_output(client, fake, monkeypatch):
    use_env(monkeypatch, ANTHROPIC_API_KEY="sk-ant-test")
    answers = iter([claude_reply(2), claude_reply(3)])
    fake.on("api.anthropic.com/v1/messages", lambda r: next(answers)(r))

    job = client.post("/jobs", json={"topic": "AI у монтажі новин", "scenes": 3}).json()
    assert job["status"] == "script_ready", job
    assert job["steps"]["script"] == {"provider": "anthropic", "seconds": job["steps"]["script"]["seconds"], "usage": {"input_tokens": 600, "output_tokens": 240}}
    assert job["script"]["hashtags"] == ["#ai", "#відео"]

    first, second = fake.bodies("api.anthropic.com")
    assert first["tool_choice"] == {"type": "tool", "name": "write_video_script"}
    assert first["model"] == "claude-sonnet-5-5"
    assert "Number of scenes: 3" in first["messages"][0]["content"]
    assert "expected 3 scenes, got 2" in second["messages"][0]["content"]
    assert fake.calls[0].headers["x-api-key"] == "sk-ant-test"
    assert fake.calls[0].headers["anthropic-version"] == "2023-06-01"


def test_claude_invalid_twice_fails_the_job(client, fake, monkeypatch, tmp_path):
    use_env(monkeypatch, ANTHROPIC_API_KEY="sk-ant-test")
    fake.on("api.anthropic.com/v1/messages", claude_reply(1))
    response = client.post("/jobs", json={"topic": "Тема", "scenes": 4})
    assert response.status_code == 502
    detail = response.json()["detail"]
    assert "invalid script twice" in detail["error"]
    saved = json.loads((tmp_path / "jobs" / detail["job_id"] / "job.json").read_text())
    assert saved["status"] == "failed"


def test_api_error_is_reported(client, fake, monkeypatch):
    use_env(monkeypatch, ANTHROPIC_API_KEY="bad")
    fake.on("api.anthropic.com/", lambda r: httpx.Response(401, json={"type": "error", "error": {"message": "invalid x-api-key"}}))
    response = client.post("/jobs", json={"topic": "Тема", "scenes": 2})
    assert response.status_code == 502
    assert "Anthropic API error 401: invalid x-api-key" in response.json()["detail"]["error"]


def test_openai_key_alone_keeps_video_silent(client, fake, monkeypatch):
    use_env(monkeypatch, OPENAI_API_KEY="sk-openai", OPENAI_MODEL="test-model")
    assert client.get("/health").json() == {"status": "ok", "llm": "openai", "tts": "silent", "ffmpeg": True}


def test_openai_script_and_openai_voice(client, fake, monkeypatch, mp3_bytes):
    use_env(monkeypatch, OPENAI_API_KEY="sk-openai", OPENAI_MODEL="test-model", TTS_PROVIDER="openai")
    content = json.dumps({"title": "News", "scenes": [{"narration": "One.", "caption": "1"}, {"narration": "Two.", "caption": "2"}], "hashtags": []})
    fake.on("api.openai.com/v1/chat/completions", lambda r: httpx.Response(200, json={
        "choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 50, "completion_tokens": 20}}))
    fake.on("api.openai.com/v1/audio/speech", lambda r: httpx.Response(200, content=mp3_bytes, headers={"content-type": "audio/mpeg"}))

    assert client.get("/health").json()["llm"] == "openai"
    job = client.post("/pipeline", json={"topic": "News", "language": "en", "scenes": 2}).json()
    assert job["status"] == "done", job
    assert job["steps"]["voice"]["provider"] == "openai"
    chat = fake.bodies("api.openai.com/v1/chat/completions")[0]
    assert chat["response_format"]["json_schema"]["strict"] is True
    speech = fake.bodies("api.openai.com/v1/audio/speech")
    assert [s["input"] for s in speech] == ["One.", "Two."]


def test_elevenlabs_voice(client, fake, monkeypatch, mp3_bytes):
    use_env(monkeypatch, ELEVENLABS_API_KEY="el-key", ELEVENLABS_VOICE_ID="voice123", TTS_PROVIDER="elevenlabs")
    fake.on("api.elevenlabs.io/v1/text-to-speech/voice123", lambda r: httpx.Response(200, content=mp3_bytes))
    job = client.post("/pipeline", json={"topic": "Тест", "scenes": 2}).json()
    assert job["status"] == "done", job
    assert job["steps"]["voice"]["provider"] == "elevenlabs"
    assert all(c.headers["xi-api-key"] == "el-key" for c in fake.calls)
    assert fake.bodies("api.elevenlabs.io")[0]["model_id"] == "eleven_multilingual_v2"


def test_bad_image_url_fails_render_with_clear_error(client, fake):
    fake.on("images.test/", lambda r: httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"}))
    script = {"title": "T", "scenes": [{"narration": "Text.", "caption": "Cap", "image_url": "https://images.test/page"}]}
    response = client.post("/pipeline", json={"script": script})
    assert response.status_code == 502
    assert "is not an image" in response.json()["detail"]["error"]


def test_token_protects_the_api(client, monkeypatch):
    use_env(monkeypatch, MEDIA_API_TOKEN="secret")
    assert client.post("/jobs", json={"topic": "Тема"}).status_code == 401
    assert client.post("/jobs", json={"topic": "Тема"}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    ok = client.post("/jobs", json={"topic": "Тема", "scenes": 2}, headers={"Authorization": "Bearer secret"})
    assert ok.status_code == 200
    assert client.get("/health").status_code == 200


def test_input_validation_and_safe_file_access(client):
    assert client.post("/jobs", json={}).status_code == 422
    assert client.post("/jobs", json={"topic": "ok topic", "scenes": 9}).status_code == 422
    assert client.post("/jobs", json={"topic": "ok topic", "language": "de"}).status_code == 422
    assert client.get("/jobs/../../etc").status_code == 404
    assert client.get("/jobs/abcdef123456").status_code == 404
    job = client.post("/jobs", json={"topic": "Тема", "scenes": 2}).json()
    assert client.get(f"/files/{job['id']}/job.json").status_code == 404
    assert client.get(f"/files/{job['id']}/video.mp4").status_code == 404
    assert client.get("/files/..%2F..%2Fetc/passwd").status_code == 404

