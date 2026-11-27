# Instructions for AI coding assistants

AI Video Pipeline: n8n workflow + a FastAPI media service (script → voice-over → video).

## Commands

- `cd media-api && python -m pytest -q`: tests (needs ffmpeg locally), or
- `docker build --target test media-api`: the same tests inside the real image.
- `docker compose up -d --build`: run everything.

## Structure

- `media-api/app/main.py`: routes. One route per step, plus `/pipeline`.
- `script.py`, `voice.py`, `render.py`: one file per step. Providers live inside each step file.
- `models.py`: Pydantic models. `Script` validates both user input and LLM output.
- `n8n/workflows/video-pipeline.json`: the importable workflow.

## Rules

- LLM output is untrusted: it must pass `Script` validation. Keep the one-retry-with-feedback logic.
- Every new provider needs a fake in the tests (`tests/conftest.py`, `FakeApis`), including an error case.
- No SDKs for the AI APIs: plain `httpx`, so requests are easy to read and to fake.
- Keys come only from environment variables. Never log them, never put them in job.json.
- Files are served only from the allow-list in `jobs.py`. Job IDs are validated by regex.
- ffmpeg: H.264 with `-preset veryfast`, AAC audio, yuv420p, so the video plays everywhere.
- Ukrainian text must render: keep a font with Cyrillic (DejaVu in the Docker image).
- Videos are silent by default (text on screen). Do not add free robotic TTS (espeak, low-quality Piper voices): the owner rejected them after listening. A voice-over only with ElevenLabs or OpenAI, switched on explicitly with TTS_PROVIDER.

## Before you say it is done

- Tests pass in Docker (`docker build --target test media-api`).
- If the n8n workflow changed: import it into n8n and run it once.
