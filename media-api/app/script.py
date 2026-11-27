"""Script generation with Claude, OpenAI or a demo template.

The model output is never trusted as is: it is validated with the same Pydantic model as user input,
and an invalid answer gets one retry with the validation error in the prompt.
"""

from __future__ import annotations

import json
import time

import httpx
from pydantic import ValidationError

from .config import Settings
from .models import Script, StepInfo, VideoRequest


class ScriptError(Exception):
    pass


LANG_NAME = {"uk": "Ukrainian", "en": "English"}

SYSTEM_PROMPT = """You write scripts for short social videos (Reels, Shorts, TikTok).
Rules:
- Write in the requested language only.
- Exactly the requested number of scenes.
- Each scene: "narration" is 1 to 3 short sentences that are read aloud (about 6 to 15 seconds),
  "caption" is a short on-screen line, 60 characters at most, not a copy of the narration.
- The first scene hooks the viewer, the last one ends with a clear takeaway or call to action.
- Facts only if you are sure. No invented numbers, quotes or names.
- 3 to 5 relevant hashtags without spaces."""

SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "Video title, 70 characters at most"},
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "narration": {"type": "string"},
                    "caption": {"type": "string"},
                },
                "required": ["narration", "caption"],
                "additionalProperties": False,
            },
        },
        "hashtags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "scenes", "hashtags"],
    "additionalProperties": False,
}


def user_prompt(req: VideoRequest, feedback: str = "") -> str:
    prompt = (
        f"Topic: {req.topic.strip()}\n"
        f"Language: {LANG_NAME[req.language]}\n"
        f"Number of scenes: {req.scenes}\n"
        f"Style: {req.style}\n"
        f"Format: {'vertical 9:16' if req.format == 'vertical' else 'horizontal 16:9'} video"
    )
    if feedback:
        prompt += f"\n\nYour previous answer was rejected: {feedback}\nFix it and answer again."
    return prompt


def validate(data: object, req: VideoRequest) -> Script:
    """Checks model output against the schema and the request."""
    try:
        script = Script.model_validate(data)
    except ValidationError as error:
        raise ScriptError(_short(error)) from None
    if len(script.scenes) < req.scenes:
        raise ScriptError(f"expected {req.scenes} scenes, got {len(script.scenes)}")
    script.scenes = script.scenes[: req.scenes]
    return script


def _short(error: ValidationError) -> str:
    parts = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors()[:5]]
    return "; ".join(parts)


def generate(req: VideoRequest, settings: Settings, client: httpx.Client) -> tuple[Script, StepInfo]:
    provider = settings.resolved_llm()
    started = time.monotonic()
    usage: dict[str, int] = {}

    if provider == "demo":
        script = demo_script(req)
    else:
        call = _anthropic if provider == "anthropic" else _openai
        feedback = ""
        for attempt in range(2):
            data, step_usage = call(req, settings, client, feedback)
            for key, value in step_usage.items():
                usage[key] = usage.get(key, 0) + value
            try:
                script = validate(data, req)
                break
            except ScriptError as error:
                feedback = str(error)
                if attempt == 1:
                    raise ScriptError(f"The model returned an invalid script twice: {feedback}") from None

    return script, StepInfo(provider=provider, seconds=round(time.monotonic() - started, 2), usage=usage)


def _anthropic(req: VideoRequest, s: Settings, client: httpx.Client, feedback: str) -> tuple[object, dict[str, int]]:
    tool = {"name": "write_video_script", "description": "Return the video script.", "input_schema": SCRIPT_SCHEMA}
    response = client.post(
        f"{s.anthropic_base_url.rstrip('/')}/v1/messages",
        headers={"x-api-key": s.anthropic_api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={
            "model": s.anthropic_model,
            "max_tokens": 4000,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": user_prompt(req, feedback)}],
            "tools": [tool],
            "tool_choice": {"type": "tool", "name": tool["name"]},
        },
    )
    body = _json_or_error(response, "Anthropic")
    block = next((b for b in body.get("content", []) if b.get("type") == "tool_use"), None)
    if block is None:
        raise ScriptError("Anthropic returned no structured script")
    u = body.get("usage", {})
    return block.get("input"), {"input_tokens": int(u.get("input_tokens", 0)), "output_tokens": int(u.get("output_tokens", 0))}


def _openai(req: VideoRequest, s: Settings, client: httpx.Client, feedback: str) -> tuple[object, dict[str, int]]:
    if not s.openai_model:
        raise ScriptError("Set OPENAI_MODEL to use OpenAI for scripts")
    response = client.post(
        f"{s.openai_base_url.rstrip('/')}/v1/chat/completions",
        headers={"Authorization": f"Bearer {s.openai_api_key}"},
        json={
            "model": s.openai_model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt(req, feedback)},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "video_script", "strict": True, "schema": SCRIPT_SCHEMA},
            },
        },
    )
    body = _json_or_error(response, "OpenAI")
    try:
        content = body["choices"][0]["message"]["content"]
        data = json.loads(content)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        raise ScriptError("OpenAI returned no valid JSON") from None
    u = body.get("usage", {})
    return data, {"input_tokens": int(u.get("prompt_tokens", 0)), "output_tokens": int(u.get("completion_tokens", 0))}


def _json_or_error(response: httpx.Response, name: str) -> dict:
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code >= 400:
        message = body.get("error", {}).get("message") if isinstance(body.get("error"), dict) else None
        raise ScriptError(f"{name} API error {response.status_code}: {message or response.text[:200]}")
    return body


def demo_script(req: VideoRequest) -> Script:
    """Deterministic script for trying the pipeline without API keys."""
    topic = req.topic.strip().rstrip(".")
    if req.language == "uk":
        lines = [
            (f"Що варто знати про тему «{topic}»? Розповідаємо за хвилину.", "За хвилину про головне"),
            ("Перше: почніть із простого і зрозумійте, навіщо це вам.", "Крок 1: навіщо це вам"),
            ("Друге: спробуйте на практиці, навіть якщо вийде не ідеально.", "Крок 2: практика"),
            ("Третє: подивіться на результат і покращте те, що не спрацювало.", "Крок 3: покращення"),
            ("Четверте: поділіться досвідом з іншими, так ви зрозумієте ще краще.", "Крок 4: поділіться"),
            ("П'яте: повертайтеся до теми регулярно, щоб не втратити навичку.", "Крок 5: регулярність"),
            ("Шосте: не бійтеся помилок, вони теж частина шляху.", "Крок 6: помилки ок"),
            ("Підписуйтесь, щоб не пропустити наступне відео.", "Підписуйтесь"),
        ]
        title, tags = f"{topic}: головне за хвилину", ["#корисно", "#порада", "#відео"]
    else:
        lines = [
            (f"What should you know about {topic}? Here it is in one minute.", "The key points in a minute"),
            ("First: start simple and understand why it matters to you.", "Step 1: why it matters"),
            ("Second: try it in practice, even if it is not perfect.", "Step 2: practice"),
            ("Third: look at the result and improve what did not work.", "Step 3: improve"),
            ("Fourth: share what you learned, it helps you understand it better.", "Step 4: share"),
            ("Fifth: come back to it regularly so you keep the skill.", "Step 5: repeat"),
            ("Sixth: do not fear mistakes, they are part of the process.", "Step 6: mistakes are fine"),
            ("Follow us so you do not miss the next video.", "Follow for more"),
        ]
        title, tags = f"{topic}: the key points in a minute", ["#tips", "#howto", "#learn"]

    picked = lines[: req.scenes - 1] + [lines[-1]]
    return Script(title=title[:120], scenes=[{"narration": n, "caption": c} for n, c in picked], hashtags=tags)
