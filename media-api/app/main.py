"""HTTP API used by n8n (or curl). Each step can run on its own, so a workflow can retry or replace one step."""

from __future__ import annotations

import logging
import secrets
from functools import lru_cache

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse

from . import render as render_step
from . import script as script_step
from . import voice as voice_step
from .config import Settings, get_settings
from .jobs import JobNotFound, JobStore
from .media import MediaError, has_ffmpeg
from .models import Job, VideoRequest

log = logging.getLogger("media-api")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

app = FastAPI(
    title="AI Video Pipeline media API",
    description="Script (Claude, OpenAI or demo) → timing or voice-over (silent text video, ElevenLabs or OpenAI TTS) → video (ffmpeg).",
    version="1.0.0",
)


@lru_cache
def settings() -> Settings:
    return get_settings()


def store() -> JobStore:
    return JobStore(settings().data_dir)


def http_client() -> httpx.Client:
    return httpx.Client(timeout=settings().request_timeout)


def check_token(authorization: str | None = Header(default=None)) -> None:
    token = settings().api_token
    if not token:
        return
    if not authorization or not secrets.compare_digest(authorization, f"Bearer {token}"):
        raise HTTPException(status_code=401, detail="Missing or wrong bearer token (MEDIA_API_TOKEN)")


def file_urls(job: Job) -> dict[str, str]:
    base = settings().public_base_url
    return {key: f"{base}/files/{job.id}/{name}" for key, name in job.files.items()}


def present(job: Job) -> dict:
    data = job.model_dump(mode="json")
    data["urls"] = file_urls(job)
    return data


def load(job_id: str) -> Job:
    try:
        return store().load(job_id)
    except JobNotFound:
        raise HTTPException(status_code=404, detail="Job not found") from None


def fail(job: Job, error: Exception, status: int) -> HTTPException:
    job.status = "failed"
    job.error = str(error)
    store().save(job)
    log.warning("job %s failed: %s", job.id, error)
    return HTTPException(status_code=status, detail={"job_id": job.id, "error": str(error)})


@app.get("/health")
def health() -> dict:
    s = settings()
    return {"status": "ok", "llm": s.resolved_llm(), "tts": s.resolved_tts(), "ffmpeg": has_ffmpeg()}


@app.post("/jobs", dependencies=[Depends(check_token)])
def create_job(request: VideoRequest) -> dict:
    """Step 1: write the script with an LLM, or take the script you sent."""
    if request.needs_topic():
        raise HTTPException(status_code=422, detail="Send a topic (3+ characters) or your own script")
    job = store().create(request)
    try:
        if request.script is not None:
            job.script = request.script
        else:
            with http_client() as client:
                job.script, job.steps["script"] = script_step.generate(request, settings(), client)
    except (script_step.ScriptError, httpx.HTTPError) as error:
        raise fail(job, error, 502) from None
    job.status = "script_ready"
    store().save(job)
    log.info("job %s: script ready (%s scenes)", job.id, len(job.script.scenes))
    return present(job)


@app.post("/jobs/{job_id}/voice", dependencies=[Depends(check_token)])
def voice(job_id: str) -> dict:
    """Step 2: scene timing. Silent by default (time to read the text), or a voice-over with an ElevenLabs or OpenAI key."""
    job = load(job_id)
    if job.script is None:
        raise HTTPException(status_code=409, detail="The job has no script")
    try:
        with http_client() as client:
            job.audio, job.steps["voice"] = voice_step.synthesize(
                job.script, job.request.language, settings(), store().dir(job.id), client
            )
    except (voice_step.VoiceError, MediaError, httpx.HTTPError) as error:
        raise fail(job, error, 502) from None
    job.status, job.error = "voice_ready", None
    store().save(job)
    return present(job)


@app.post("/jobs/{job_id}/render", dependencies=[Depends(check_token)])
def render(job_id: str) -> dict:
    """Step 3: slides, clips, final video, subtitles and thumbnail."""
    job = load(job_id)
    if job.script is None or not job.audio:
        raise HTTPException(status_code=409, detail="Run the voice step first")
    try:
        with http_client() as client:
            job.files, job.duration, job.steps["render"] = render_step.render(
                job.script, job.audio, job.request.format, store().dir(job.id), client
            )
    except (MediaError, httpx.HTTPError) as error:
        raise fail(job, error, 502) from None
    job.status, job.error = "done", None
    store().save(job)
    log.info("job %s: video ready, %.1fs", job.id, job.duration or 0)
    return present(job)


@app.post("/pipeline", dependencies=[Depends(check_token)])
def pipeline(request: VideoRequest) -> dict:
    """All three steps in one call."""
    job_id = create_job(request)["id"]
    voice(job_id)
    return render(job_id)


@app.get("/jobs/{job_id}", dependencies=[Depends(check_token)])
def get_job(job_id: str) -> dict:
    return present(load(job_id))


@app.get("/files/{job_id}/{name}")
def get_file(job_id: str, name: str) -> FileResponse:
    """Finished files. Job IDs are random, so links work like unlisted links."""
    try:
        path = store().public_file(job_id, name)
    except JobNotFound:
        raise HTTPException(status_code=404, detail="File not found") from None
    return FileResponse(path)
