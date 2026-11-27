"""Builds the video: one slide per scene (Pillow), one clip per scene (ffmpeg), then concat, subtitles and a thumbnail."""

from __future__ import annotations

import io
import time
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from .media import MediaError, probe_duration, run_ffmpeg
from .models import SceneAudio, Script, StepInfo

SIZES = {"vertical": (1080, 1920), "horizontal": (1920, 1080)}
PALETTE = [((20, 30, 70), (90, 40, 140)), ((10, 60, 80), (20, 140, 130)), ((70, 20, 40), (170, 70, 60)), ((30, 30, 30), (80, 80, 110))]
FONT_CANDIDATES = {
    True: ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf", "/Library/Fonts/Arial Bold.ttf"],
    False: ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf", "/Library/Fonts/Arial.ttf"],
}
PAUSE = 0.4  # seconds of silence after each scene
MAX_IMAGE_BYTES = 15 * 1024 * 1024


def font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in FONT_CANDIDATES[bold]:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if draw.textlength(candidate, font=fnt) <= max_width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def gradient(size: tuple[int, int], top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    w, h = size
    column = Image.new("RGB", (1, h))
    for y in range(h):
        t = y / max(1, h - 1)
        column.putpixel((0, y), tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    return column.resize(size)


def make_slide(caption: str, text: str, index: int, total: int, size: tuple[int, int], background: Image.Image | None) -> Image.Image:
    """Caption in large bold letters, the scene text below it, a progress bar at the bottom."""
    w, h = size
    vertical = w < h
    if background is not None:
        img = ImageOps.fit(background.convert("RGB"), size)
        img = Image.blend(img, Image.new("RGB", size, (0, 0, 0)), 0.55)  # darken so the text stays readable
    else:
        img = gradient(size, *PALETTE[(index - 1) % len(PALETTE)])
    draw = ImageDraw.Draw(img)
    max_width = int(w * (0.84 if vertical else 0.74))

    title_font = font(int(w * (0.075 if vertical else 0.038)))
    body_size = int(w * (0.046 if vertical else 0.024))
    title_lines = wrap(draw, caption, title_font, max_width)
    # Shrink the scene text until everything fits into 78% of the height.
    while True:
        body_font = font(body_size, bold=False)
        body_lines = wrap(draw, text, body_font, max_width) if text else []
        title_h = int(title_font.size * 1.22) * len(title_lines)
        body_h = int(body_font.size * 1.45) * len(body_lines)
        gap = int(title_font.size * 0.9) if body_lines else 0
        if title_h + gap + body_h <= h * 0.78 or body_size <= 22:
            break
        body_size -= 2

    y = (h - (title_h + gap + body_h)) // 2
    for line in title_lines:
        x = (w - draw.textlength(line, font=title_font)) // 2
        draw.text((x + 3, y + 3), line, font=title_font, fill=(0, 0, 0))
        draw.text((x, y), line, font=title_font, fill=(255, 255, 255))
        y += int(title_font.size * 1.22)
    if body_lines:
        y += gap
        accent_w = int(w * 0.12)
        draw.rounded_rectangle([(w - accent_w) // 2, y - gap // 2 - 4, (w + accent_w) // 2, y - gap // 2 + 4], radius=4, fill=(255, 255, 255))
        for line in body_lines:
            x = (w - draw.textlength(line, font=body_font)) // 2
            draw.text((x + 2, y + 2), line, font=body_font, fill=(0, 0, 0))
            draw.text((x, y), line, font=body_font, fill=(235, 235, 240))
            y += int(body_font.size * 1.45)

    bar_y, margin = h - int(h * 0.06), int(w * 0.08)
    track = tuple(int(c * 0.55 + 255 * 0.15) for c in img.getpixel((w // 2, bar_y)))  # dim track over the background
    draw.rounded_rectangle([margin, bar_y, w - margin, bar_y + 10], radius=5, fill=track)
    draw.rounded_rectangle([margin, bar_y, margin + int((w - 2 * margin) * index / total), bar_y + 10], radius=5, fill=(255, 255, 255))
    small = font(int(title_font.size * 0.45))
    draw.text((margin, bar_y - small.size - 16), f"{index}/{total}", font=small, fill=(230, 230, 230))
    return img


def download_image(url: str, client: httpx.Client) -> Image.Image:
    with client.stream("GET", url, follow_redirects=True) as response:
        if response.status_code >= 400:
            raise MediaError(f"Image {url} returned HTTP {response.status_code}")
        if not response.headers.get("content-type", "").startswith("image/"):
            raise MediaError(f"{url} is not an image")
        data = bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data) > MAX_IMAGE_BYTES:
                raise MediaError(f"Image {url} is larger than 15 MB")
    try:
        img = Image.open(io.BytesIO(bytes(data)))
        img.load()
        return img
    except (UnidentifiedImageError, OSError):
        raise MediaError(f"Cannot open the image from {url}") from None


def srt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def render(script: Script, audio: list[SceneAudio], video_format: str, job_dir: Path, client: httpx.Client) -> tuple[dict[str, str], float, StepInfo]:
    if len(audio) != len(script.scenes):
        raise MediaError("Audio and scenes do not match. Run the voice step again.")
    started = time.monotonic()
    size = SIZES[video_format]
    total = len(script.scenes)
    clips: list[Path] = []
    subtitles: list[str] = []
    cursor = 0.0

    for index, (scene, track) in enumerate(zip(script.scenes, audio), start=1):
        background = download_image(str(scene.image_url), client) if scene.image_url else None
        slide = make_slide(scene.caption, scene.narration, index, total, size, background)
        slide_path = job_dir / f"slide_{index:02d}.png"
        slide.save(slide_path)
        if index == 1:
            slide.convert("RGB").resize((size[0] // 2, size[1] // 2)).save(job_dir / "thumbnail.jpg", quality=85)

        length = track.duration + PAUSE
        clip = job_dir / f"clip_{index:02d}.mp4"
        run_ffmpeg([
            "-loop", "1", "-framerate", "30", "-i", str(slide_path),
            "-i", str(job_dir / track.file),
            "-t", f"{length:.2f}",
            "-vf", "fade=t=in:st=0:d=0.25,format=yuv420p",
            "-af", f"apad=pad_dur={PAUSE}",
            "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "23", "-r", "30",
            "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2",
            str(clip),
        ])
        clips.append(clip)
        subtitles.append(f"{index}\n{srt_time(cursor)} --> {srt_time(cursor + track.duration)}\n{scene.narration}\n")
        cursor += probe_duration(clip)

    concat_list = job_dir / "clips.txt"
    concat_list.write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    video = job_dir / "video.mp4"
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", "-movflags", "+faststart", str(video)])
    (job_dir / "subtitles.srt").write_text("\n".join(subtitles), encoding="utf-8")

    duration = round(probe_duration(video), 2)
    for temp in [*clips, concat_list]:
        temp.unlink(missing_ok=True)

    files = {"video": "video.mp4", "subtitles": "subtitles.srt", "thumbnail": "thumbnail.jpg", "script": "script.json"}
    return files, duration, StepInfo(provider="ffmpeg", seconds=round(time.monotonic() - started, 2))
