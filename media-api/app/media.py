"""Small wrappers around ffmpeg and ffprobe."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path


class MediaError(Exception):
    pass


def run_ffmpeg(args: list[str], timeout: int = 300) -> None:
    try:
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True, capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise MediaError("ffmpeg is not installed") from None
    except subprocess.CalledProcessError as error:
        raise MediaError(f"ffmpeg failed: {error.stderr.decode(errors='ignore')[-400:]}") from None
    except subprocess.TimeoutExpired:
        raise MediaError("ffmpeg took too long") from None


def probe_duration(path: Path) -> float:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            check=True,
            capture_output=True,
            timeout=30,
        ).stdout
        return float(json.loads(out)["format"]["duration"])
    except (subprocess.CalledProcessError, KeyError, ValueError, FileNotFoundError):
        raise MediaError(f"Cannot read the duration of {path.name}") from None


def has_ffmpeg() -> bool:
    try:
        subprocess.run(["ffmpeg", "-version"], check=True, capture_output=True, timeout=10)
        return True
    except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return False
