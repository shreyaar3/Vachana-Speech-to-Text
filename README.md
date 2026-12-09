# Vachana: live speech to text for Kannada, Hindi and English

A web app where you speak into the microphone and see the words transcribed in
near real time. It handles Kannada, Hindi, English and mixes of them (for example
Kannada with English words). Every recording is stored in a SQL database, and a
dashboard lets you search, create, edit, copy, download and delete transcriptions.

Built for the Procucev "Real-time Transcription" assignment.

![Vachana: language picker, live waveform and transcript on the left, history on the right](docs/screenshot.png)

## How it works

```
Browser mic ──16 kHz PCM16 frames──▶  WebSocket /ws/transcribe  ──▶ faster-whisper (open source)
     ▲                                        │
     └────── partial / final transcript ◀─────┘            on stop: INSERT into SQL database
                                                                │
Dashboard (HTML/JS) ◀──── REST /api/transcriptions (CRUD) ◀─────┘
```

- **Speech engine:** [faster-whisper](https://github.com/SYSTRAN/faster-whisper), an open-source
  Whisper runtime that runs self-hosted on CPU. Whisper is multilingual, so Kannada, Hindi and
  English work with no extra setup. Picking a language in the UI tells the model which language to
  expect and gives it a short sample in that script, which helps with mixed-language speech.
- **"Real-time" approach:** the browser streams raw audio. Every ~2 seconds the server re-transcribes
  the rolling buffer and sends a partial result, so words are refined as more context arrives. After a
  pause (or 15 s of speech) the text is committed and the buffer is reset to keep latency bounded.
- **Backend:** Starlette (ASGI) + uvicorn. Blocking work (model inference, DB calls) runs in a thread pool.
- **Database:** SQLite by default, PostgreSQL via `DATABASE_URL`. One table, `transcriptions`.
- **Frontend:** plain HTML/CSS/JS (no build step). Text is rendered with `textContent`, so stored
  transcripts can't inject HTML.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
# open http://localhost:8000
```

The first recording downloads the Whisper model (~500 MB for `small`). Set `STT_PRELOAD=1` to load
it at startup. Microphone access works on `localhost` and on any HTTPS site.

No model handy? `STT_ENGINE=mock uvicorn app.main:app` runs the full app with a fake transcriber,
which is useful for checking the UI and the database.

### With Docker (app + PostgreSQL)

```bash
docker compose up --build
# open http://localhost:8000
```

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/transcriptions?q=&limit=&offset=` | List, search (title/text), paginate (limit 1-100) |
| POST | `/api/transcriptions` | Create `{text, title?, language?}` |
| GET | `/api/transcriptions/{id}` | Read one |
| PUT/PATCH | `/api/transcriptions/{id}` | Update any of `title`, `text`, `language` |
| DELETE | `/api/transcriptions/{id}` | Delete |
| GET | `/api/stats` | Totals for the dashboard header: count, seconds recorded, count per language |
| GET | `/api/health` | Health check and active engine |
| WS | `/ws/transcribe` | Send `{"type":"start","language":"auto\|kn\|hi\|en"}`, then binary PCM16 mono 16 kHz, then `{"type":"stop"}`. Receives `partial`, then `final` (with the saved row). |

## Configuration

See [`.env.example`](.env.example). The ones you'll touch most:
`DATABASE_URL`, `WHISPER_MODEL` (`tiny`/`base`/`small`/`medium`), `STT_ENGINE`.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests cover CRUD validation, search (including `%`/`_` escaping), pagination and the WebSocket
streaming flow, using the mock engine so no model is needed.

## Deploying

Any host that runs a Docker container works (Render, Railway, Fly.io, an AWS EC2 instance, Google
Cloud Run, ...):

1. Push this repo to GitHub.
2. Create a web service from the repo using the `Dockerfile`. The container listens on `$PORT`.
3. Add a managed PostgreSQL instance and set `DATABASE_URL`. (SQLite also works, but the data is
   lost on redeploy unless you attach a persistent disk.)
4. Pick enough memory for the model. Use `WHISPER_MODEL=base` or `tiny` on small instances; `small`
   is a better fit for 2 GB or more. Set it as a build argument (`--build-arg WHISPER_MODEL=base`).
5. Use the HTTPS URL the platform gives you. Browsers only allow microphone access over HTTPS.

## Kannada notes

- Choose **Kannada** in the picker for Kannada speech, including Kannada with English words.
  **Auto-detect** works across Kannada, Hindi and English, but picking the language is more accurate.
- Whisper is generally less accurate for Kannada than for English or Hindi. If results are rough,
  use a larger model: `WHISPER_MODEL=medium` (needs roughly 4 GB RAM on CPU).
- Kannada is written in Kannada script. Typed search works with Kannada script too.

## Known limitations

- Streaming is "chunked": results arrive every ~2 s and may be revised, rather than word by word.
- Whisper picks a main language per audio window. For heavy mid-sentence switching between
  languages, accuracy is best with `small` or larger. Hindi is written in Devanagari and Kannada in
  Kannada script, not in Roman letters.
- The page loads its fonts from Google Fonts. Offline, it falls back to system fonts, which still
  display all three scripts on most devices.
- One transcription runs at a time per server process (a lock protects the CPU model), so many
  simultaneous speakers need more workers or a GPU.
- There is no authentication; add it before exposing the dashboard publicly.
