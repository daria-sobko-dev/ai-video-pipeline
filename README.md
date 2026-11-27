# AI Video Pipeline

Topic in, short video out. An **n8n** workflow calls a small **Python (FastAPI)** service that writes the script with an LLM and builds a vertical or horizontal text video with **ffmpeg**: a slide per scene with a headline and the scene text, subtitles and a thumbnail. Everything runs with **Docker Compose**.

```
Topic ─▶ n8n ─▶ media-api ─▶ Script (Claude / OpenAI / demo)
                          ─▶ Timing (time to read each scene) or optional voice-over (ElevenLabs / OpenAI TTS)
                          ─▶ Video (Pillow slides + ffmpeg) ─▶ video.mp4, subtitles.srt, thumbnail.jpg
              ─▶ optional: send to Telegram
```

![Four slides from a demo video](docs/slides.jpg)

Videos are **silent by default**: most people watch short videos with the sound off, so the text is on screen and each scene stays long enough to read it calmly. A voice-over is optional (ElevenLabs or OpenAI TTS).

It works **without any API keys**: a template script is enough to see the whole pipeline. Add a Claude or OpenAI key to get real scripts.

## Quick start

```bash
git clone https://github.com/daria-sobko-dev/ai-video-pipeline.git
cd ai-video-pipeline
cp .env.example .env          # add keys later, or leave empty for demo mode
docker compose up -d --build
```

Then either:

**A. Call the API directly**

```bash
curl -X POST http://localhost:8000/pipeline \
  -H "Content-Type: application/json" \
  -d '{"topic": "Як AI змінює телебачення", "language": "uk", "scenes": 4}'
```

The answer has links to `video.mp4`, `subtitles.srt` and `thumbnail.jpg`. API docs: http://localhost:8000/docs

**B. Use n8n**

1. Open http://localhost:5678 and create the owner account.
2. Import the workflow: **Workflows → Import from file → `n8n/workflows/video-pipeline.json`**, or from the terminal:
   `docker compose exec n8n n8n import:workflow --input=/workflows/video-pipeline.json`
3. Activate the workflow, then open the **Form** trigger URL or call the webhook:

```bash
curl -X POST http://localhost:5678/webhook/make-video \
  -H "Content-Type: application/json" \
  -d '{"topic": "5 порад для монтажу коротких відео", "language": "uk", "scenes": 5}'
```

## Providers

| Step | With keys | Without keys |
|---|---|---|
| Script | Claude (`ANTHROPIC_API_KEY`) or OpenAI (`OPENAI_API_KEY` + `OPENAI_MODEL`) | Template script |
| Timing / voice | Voice-over with ElevenLabs or OpenAI TTS, if `TTS_PROVIDER` is set | Silent: time to read each scene (`READING_SPEED`, words per second) |
| Video | ffmpeg | ffmpeg |

Force the script provider with `LLM_PROVIDER`. A voice-over is never switched on by accident: set `TTS_PROVIDER=elevenlabs` (best Ukrainian voice, `eleven_multilingual_v2`) or `TTS_PROVIDER=openai`. `/health` shows what is active.

**Your own visuals:** send your own script with an `image_url` per scene (for example images made in Magnific or Higgsfield) and the service uses them as backgrounds, with a dark overlay so captions stay readable.

```json
{
  "language": "en",
  "format": "horizontal",
  "script": {
    "title": "Behind the scenes",
    "scenes": [
      {"narration": "This is how the studio looks before the show.", "caption": "Before the show", "image_url": "https://example.com/studio.jpg"},
      {"narration": "And this is what the viewers see.", "caption": "On air"}
    ]
  }
}
```

## API

| Method | Path | What it does |
|---|---|---|
| `GET` | `/health` | Status and active providers |
| `POST` | `/jobs` | Step 1: script from a topic (or your own script) |
| `POST` | `/jobs/{id}/voice` | Step 2: scene timing (silent) or voice-over |
| `POST` | `/jobs/{id}/render` | Step 3: video, subtitles, thumbnail |
| `POST` | `/pipeline` | All three steps in one call |
| `GET` | `/jobs/{id}` | Job status, timings, token and character usage |
| `GET` | `/files/{id}/{name}` | `video.mp4`, `subtitles.srt`, `thumbnail.jpg`, `script.json` |

Steps are separate on purpose: n8n can retry or replace one step (for example, add a voice-over later) without paying for the script again.

## Reliability and cost

- **LLM output is validated, not trusted.** The script comes back through structured output (Claude forced tool use, OpenAI JSON schema) and is checked with the same Pydantic model as user input: scene count, text lengths, empty fields. An invalid answer gets **one retry** with the error in the prompt; a second failure stops the job with a clear message.
- **Usage tracking.** Every job records which provider ran each step, how long it took, tokens used for the script and characters sent to a voice API, so the cost per video is visible.
- **Safe defaults.** Ports are bound to `127.0.0.1`. Set `MEDIA_API_TOKEN` to require a bearer token (n8n sends it automatically). Job IDs are random, file names are allow-listed, image downloads are limited to 15 MB and must be images. The container runs as a non-root user.
- **Failed steps are saved** in `job.json` with the error, so you can see what went wrong.

## Project structure

```
docker-compose.yml          n8n + media-api
media-api/
├── Dockerfile              multi-stage: base → test (runs pytest) → runtime
├── app/
│   ├── main.py             FastAPI routes
│   ├── script.py           Claude / OpenAI / demo + validation and retry
│   ├── voice.py            silent timing (default) / ElevenLabs / OpenAI TTS
│   ├── render.py           slides, ffmpeg clips, concat, subtitles, thumbnail
│   ├── jobs.py             job folders and job.json
│   └── models.py           Pydantic models
└── tests/                  pytest with fake APIs, real ffmpeg
n8n/workflows/              importable n8n workflow
.github/workflows/ci.yml    tests in Docker, builds the image, makes a demo video
```

## Tests

```bash
docker build --target test media-api     # runs pytest inside the real image
```

The tests run the whole pipeline with real ffmpeg and check the result with ffprobe (resolution, duration, audio track, subtitles). Claude, OpenAI and ElevenLabs are replaced with fake HTTP endpoints that answer like the real APIs, including the retry after an invalid script, API errors, bad image URLs and the bearer token.

CI on GitHub Actions builds the image, runs the tests inside it, starts the container and makes a demo video.

## Ideas for next steps

- Publish to YouTube Shorts and TikTok through their APIs.
- Background music under the text, with automatic ducking when there is a voice-over.
- AI-generated visuals per scene (image or video model) instead of gradient slides.
- A queue (Redis) for long videos instead of synchronous requests.

## License

MIT
