"""Jobs are folders under DATA_DIR/jobs/<id> with a job.json file. Simple, inspectable, no database."""

from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

from .models import Job, VideoRequest

JOB_ID = re.compile(r"^[a-f0-9]{12}$")
PUBLIC_FILES = {"video.mp4", "subtitles.srt", "script.json", "thumbnail.jpg"}


class JobNotFound(Exception):
    pass


class JobStore:
    def __init__(self, data_dir: Path):
        self.root = data_dir / "jobs"
        self.root.mkdir(parents=True, exist_ok=True)

    def dir(self, job_id: str) -> Path:
        if not JOB_ID.match(job_id):
            raise JobNotFound(job_id)
        return self.root / job_id

    def create(self, request: VideoRequest) -> Job:
        job_id = secrets.token_hex(6)
        self.dir(job_id).mkdir(parents=True)
        job = Job(
            id=job_id,
            status="script_ready",
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            request=request,
        )
        return job

    def save(self, job: Job) -> Job:
        path = self.dir(job.id) / "job.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(job.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp, path)  # atomic, so readers never see half a file
        if job.script:
            (self.dir(job.id) / "script.json").write_text(
                json.dumps(job.script.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return job

    def load(self, job_id: str) -> Job:
        path = self.dir(job_id) / "job.json"
        if not path.is_file():
            raise JobNotFound(job_id)
        return Job.model_validate_json(path.read_text(encoding="utf-8"))

    def public_file(self, job_id: str, name: str) -> Path:
        if name not in PUBLIC_FILES:
            raise JobNotFound(name)
        path = self.dir(job_id) / name
        if not path.is_file():
            raise JobNotFound(name)
        return path
