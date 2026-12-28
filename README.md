# Noor LMS

A Google-Classroom-style learning platform with an **accessibility mode for blind students**.
Teachers upload PDF / DOCX / PPTX / TXT material. The system turns it into chapter-organised audio
(an "audiobook") with free, open-source text-to-speech, and into **spoken summaries and answers**
(a NotebookLM-style study assistant). Students listen, ask questions and navigate **by voice or keyboard**.

> **Status:** English is complete. **Urdu voice (TTS) and Urdu OCR are being built on a teammate's branch**
> (`feature/notes-ocr-rag`) and will be merged next. Everything marked *(planned)* below is not in the code yet.

---

## Contents

1. [Features](#1-features)
2. [Tech stack](#2-tech-stack)
3. [Repository layout](#3-repository-layout)
4. [How the study assistant works](#4-how-the-study-assistant-works)
5. [Prerequisites](#5-prerequisites)
6. [Configuration (.env)](#6-configuration-env)
7. [Run with Docker](#7-run-with-docker)
8. [Run locally (no Docker for the app)](#8-run-locally-no-docker-for-the-app)
9. [Run the tests](#9-run-the-tests)
10. [User guide](#10-user-guide)
11. [Voice commands (English and Urdu)](#11-voice-commands-english-and-urdu)
12. [API overview](#12-api-overview)
13. [Troubleshooting](#13-troubleshooting)
14. [Known limitations and what to add next](#14-known-limitations-and-what-to-add-next)
15. [Deploy on AWS](#15-deploy-on-aws)
16. [Deploy on Azure (outline)](#16-deploy-on-azure-outline)
17. [Git workflow](#17-git-workflow)
18. [Demo walkthrough and checklist](#18-demo-walkthrough-and-checklist)

---

## 1. Features

**Core LMS**
- Auth (JWT; roles admin / teacher / student), classrooms with join codes and archiving, announcements, assignments,
  materials, quizzes (with retakes and manual grading), comments, notifications (WebSocket), to-do list, file uploads.

**Audiobooks (accessibility)**
- A teacher uploads a file and creates an audiobook. A Celery worker extracts chapters / topics / pages, splits the text into
  ~800-1500 character segments and synthesises each with **Piper** (espeak-ng fallback) to MP3. Segments become playable
  while the book is still building.
- Manifest, segment audio (HTTP Range), search and playback progress (resume where you left off).
- Supported files: PDF (born-digital), DOCX, PPTX, TXT.

**Study assistant (new)**
- **Summaries** of a whole document or one chapter, in three modes: *brief*, *detailed* and *exam revision* (key points).
  Summaries are generated in the background, cached in the database and **read aloud** with Piper.
- **Spoken questions and answers.** The student speaks a question; the answer is grounded in the class documents and
  read aloud. If the documents do not cover the question, the assistant answers from general knowledge and says
  **"This is outside the provided material."**
- **Free-tier LLMs with automatic fallback:** Groq, Gemini, DeepSeek and local Ollama, tried in the order you configure.
- **Safety:** per-user daily token budget (Redis), rate limits, document text treated as untrusted (prompt-injection guard),
  and `422 "extraction unavailable"` when a file has no readable text (the model is never asked to guess).
- **Document assistant** (Study tab): choose a file, then Summarize, Ask (typed or spoken), Ask without a document,
  Play answer (Piper audio), or Generate quiz. Screen-reader and keyboard friendly.
- **AI quizzes:** a student gets a private practice quiz from a document or chapter; a teacher gets a draft quiz to review.
- **Voice in English and Urdu** (Urdu script and Roman Urdu): summarize, ask, quiz me, read the summary, stop reading.
- **Monthly token budget** (global, optional per user) on top of the daily per-user budget.
- Study tab in every classroom, and a study panel inside the audiobook player.

**Voice and keyboard**
- Header toggle "A11y", microphone button and the `V` key. Browser speech recognition first, server Whisper as fallback.
- Navigation, playback, summarising and asking questions by voice (see [section 11](#11-voice-commands-english-and-urdu)).

**Bug fixes made while building the study assistant**
- Text extraction: no 2000-character page cap, DOCX tables and text around page breaks kept, UTF-8 BOM handling,
  PPTX support, images/audio/zip are rejected instead of being decoded as text.
- Segmenter: sentences without punctuation are word-wrapped so a segment never exceeds the TTS limit.
- TTS: clearer errors when ffmpeg is missing or blocked, empty-audio check, 120 s timeout, Windows event-loop fallback.
- Speech-to-text now receives the real audio file type from the browser.

## 2. Tech stack

| Layer | Technology |
|---|---|
| Backend | FastAPI, SQLAlchemy 2.0 (async), Alembic, PostgreSQL 16 (`pg_trgm`, optional `pgvector`), Redis 7, Celery |
| Audio | Piper TTS (`piper-tts`), espeak-ng fallback, ffmpeg / ffprobe |
| Voice | rapidfuzz + regex intent parser, faster-whisper `base.en` (int8, CPU) |
| LLM | Groq, Gemini, DeepSeek (OpenAI-compatible APIs) and Ollama (local), through one `LLMRouter` |
| Frontend | React 19, TypeScript, Vite, Tailwind, TanStack Query, Vitest |
| Packaging | Docker Compose (postgres, redis, backend, worker, frontend) |

## 3. Repository layout

```text
educonnect/
  README.md  AGENTS.md  docker-compose.yml
  backend/
    app/
      main.py                     FastAPI app, middleware, error handlers
      core/                       config, errors, openapi tags, file_access.py (require_file_access), security
      api/v1/routers/             auth, classrooms, files, audiobooks, quizzes, voice, accessibility, study, ...
      models/                     SQLAlchemy models (file_extraction, document_chunk, document_summary, ...)
      schemas/                    Pydantic request/response models (study.py, voice.py, ...)
      services/
        structure_extraction.py   born-digital PDF/DOCX/PPTX/TXT -> chapters, topics, pages
        text_extraction_service.py  extraction + (teammate) OCR fallback -> FileExtraction
        chunk_service.py          ~800-char chunks with overlap -> document_chunks
        llm_service.py            LLMRouter: Groq / Gemini / DeepSeek / Ollama, budget, errors
        study_service.py          retrieval (BM25, optional pgvector), grounded answers, speakable text
        summary_service.py        background summaries, map-reduce for long documents, caching
        voice_parser.py / voice_command_service.py   intents and replies
        tts_service.py            Piper provider (LocalTTSProvider), ffmpeg transcode
        audiobook_service.py, segmenter.py, transcription_service.py, ...
      worker/                     Celery app and audiobook task
    alembic/versions/             0001 init ... 0005 extraction+chunks, 0006 document_summaries
    tests/                        pytest suite (needs PostgreSQL)
    requirements.txt  requirements-dev.txt  Dockerfile  .env.example
  frontend/
    src/
      features/                   audiobooks, study, classrooms, quizzes, ... (one folder per area)
      voice/                      VoiceProvider, voiceClient, useSpeak
      pages/  routes/  lib/  components/
  docs/                           deployment notes
  prompts/                        the phase prompts used to build the project
```

## 4. How the study assistant works

```text
upload file -> text extraction (born-digital first, teammate OCR only for scanned files)
            -> chunks (document_chunks)  -> keyword (BM25) or vector search
student asks (voice/text) -> retrieve best chunks -> LLMRouter (provider order from .env)
            -> plain speakable text -> browser speech / Piper reads it aloud
summary request -> background job -> map-reduce over the text -> stored in document_summaries -> polled -> read aloud
```

- **Provider order** is set per task: `LLM_CHAT_PROVIDERS` (questions) and `LLM_SUMMARY_PROVIDERS` (summaries).
  A provider without a key is skipped; a failing provider falls through to the next one.
- **Local-only use (no internet):** install [Ollama](https://ollama.com), run `ollama pull qwen3:4b` and set
  `OLLAMA_ENABLED=true`, `OLLAMA_MODEL=qwen3:4b`. On a laptop without a GPU it answers in tens of seconds, so answers are kept short.
- **Errors:** no provider configured -> 503; token budget used -> 429; no readable text -> 422 "extraction unavailable".

## 5. Prerequisites

- Git, Docker Desktop, Python 3.12 (3.11 works), **Node.js 22.12+**
- **Google Chrome** for voice control
- Free API keys (optional but recommended): <https://console.groq.com> and <https://aistudio.google.com>
- Only to run the Celery worker outside Docker: ffmpeg (and optionally espeak-ng) on PATH

## 6. Configuration (.env)

Copy `backend/.env.example` to `backend/.env` and fill it in. **Never commit `.env`** (it is git-ignored).

| Variable | Meaning |
|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://user:pass@host:5432/db`. On Windows with the `uv` Python add `?ssl=disable` for local databases |
| `REDIS_URL`, `CELERY_BROKER_URL` | Redis for cache / budget and the Celery queue |
| `SECRET_KEY` / `JWT_SECRET` | Long random string in production |
| `GROQ_API_KEY`, `GEMINI_API_KEY`, `DEEPSEEK_API_KEY` | Any one is enough |
| `LLM_CHAT_PROVIDERS` / `LLM_SUMMARY_PROVIDERS` | e.g. `groq,gemini,deepseek,ollama` |
| `OLLAMA_ENABLED`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | Local model (from Docker use `http://host.docker.internal:11434`) |
| `LLM_DAILY_TOKEN_BUDGET` | Tokens per user per day (default 300000) |
| `LLM_MONTHLY_TOKEN_LIMIT` | Tokens all users together may use per month (default 500000). Over it: `429 llm_budget_exhausted` |
| `LLM_USER_MONTHLY_TOKEN_LIMIT` | Optional per-user monthly limit; leave empty to turn it off |
| `OLLAMA_NUM_CTX` | Context size sent to Ollama (default 8192) |
| `STUDY_RATE_LIMIT` | Default `20/minute` |

## 7. Run with Docker

```powershell
docker compose build
docker compose up -d postgres redis backend worker
docker compose ps                                       # all Up / healthy
docker compose exec backend alembic upgrade head        # first run and after new migrations
```

- API and Swagger: <http://localhost:8000/docs>. Logs: `docker compose logs -f backend` / `worker`.
- Stop with `docker compose stop` (keeps data). **Never run `docker compose down -v`**: it deletes the database and audio.
- Code is baked into the images: after changing backend code or `requirements.txt` run
  `docker compose build backend worker` then `docker compose up -d backend worker`.
- Do not run a local `uvicorn` on port 8000 while the Docker backend runs.

Frontend (separate terminal):

```powershell
cd frontend
npm install
copy .env.example .env        # API URL
npm run dev                   # http://localhost:5173  (open in Chrome)
```

## 8. Run locally (no Docker for the app)

This project uses **uv** (<https://docs.astral.sh/uv/>). There is no `pyproject.toml`: dependencies are in
`backend/requirements.txt` and `backend/requirements-dev.txt`, so you use `uv venv` and `uv pip`.

```powershell
docker compose up -d postgres redis        # only the databases
docker compose stop backend worker         # free port 8000 if the Docker backend is running

cd backend
uv venv --python 3.12                      # first time only: creates backend\.venv
.venv\Scripts\Activate.ps1                 # every new terminal (if blocked: Set-ExecutionPolicy -Scope Process RemoteSigned)
uv pip install -r requirements.txt -r requirements-dev.txt     # first time, and after requirements change
copy .env.example .env                     # first time only, then add your keys and ?ssl=disable (see section 6)
python -m alembic upgrade head             # first time and after every new migration (currently up to a8b9c0d1e2f3)
python -m uvicorn app.main:app --reload --reload-dir app
```

No activation? `uv run` works too: `uv run --no-project python -m uvicorn app.main:app --reload --reload-dir app`.
Always use `python -m alembic` / `python -m pytest` so the virtual environment's copy runs.
The API and the Celery worker must run in the **same environment** (both Docker or both local).
Local worker: `celery -A app.worker.celery_app worker --loglevel=info -P solo` (needs ffmpeg and the Piper voice files).

Frontend (second terminal):

```powershell
cd frontend
npm install                                # first time
copy .env.example .env                     # first time
npm run dev                                # http://localhost:5173, open in Chrome
```

**No new packages were needed for the latest features.** The backend uses what is already in `requirements.txt`
(`httpx`, `redis`, `slowapi`, `rapidfuzz`, ...) and the frontend uses what is already in `package.json`.
After pulling new code you only run `uv pip install -r requirements.txt` (if `requirements.txt` changed),
`python -m alembic upgrade head` and `npm install`.

Pinned on purpose: `bcrypt==4.0.1` (passlib), `av>=14,<16` (faster-whisper). `requirements.txt` must stay UTF-8.

## 9. Run the tests

```powershell
# backend, from backend/ with the venv active (PostgreSQL + Redis running)
python -m pytest -q
python -m alembic check          # must print "No new upgrade operations detected."

# frontend, from frontend/
npx vitest run
npm run build                    # type-check (tsc -b) and build
```

- The test database is `educonnect_test`; tests never touch your dev database. Two test runs at the same time collide
  ("type already exists"): wait for one to finish, or point the second at another database with
  `$env:TEST_DATABASE_URL = "postgresql+asyncpg://user:pass@localhost:5432/educonnect_test2?ssl=disable"`.
- `alembic check` on a Postgres without pgvector reports only the missing `document_chunks.embedding` column. That is expected;
  use a pgvector image (for example `pgvector/pgvector:pg16`) to get a clean result.
- The frontend has no browser test library: the assistant panel is tested by rendering its markup and by testing what each button calls.
- pgvector is optional: if the extension is missing the tests skip the embedding column and use keyword search.
- `test_real_synthesis_produces_mp3` needs a working ffmpeg; on locked-down Windows machines it can fail with "Access is denied".

## 10. User guide

**Teacher**
1. Register as `teacher`, create a class, share the join code.
2. **Audiobooks** tab: upload a PDF / DOCX / PPTX / TXT (25 MB max) and a title. Status goes Queued -> Extracting ->
   Synthesizing -> Ready. Short files take about a minute; a 186-page book about 80 minutes.
3. **Rebuild** re-queues a failed book; **Delete** removes it and its audio.

**Student**
1. Join the class with the code. Use **Audiobooks** in the top menu and press **Play**.
2. Player shortcuts: Space play/pause, Left/Right skip 30 s, `[` `]` slower/faster, `N` / `P` next/previous chapter, `V` voice.
3. **Study tab** (inside a class): pick a document, press **Summarize** (choose brief, detailed or exam), then **Read aloud**.
   Type or speak a question and press **Ask**. Answers marked "outside the provided material" come from general knowledge.
4. Turn on **A11y** in the header for spoken feedback and voice control.

## 11. Voice commands (English and Urdu)

Turn on **A11y**, press **V** (or click the microphone), wait a moment, then say **one** command. Say "help" at any time.

### English (working now)

| Say | What happens |
|---|---|
| "open audiobooks" / "what audiobooks do I have" | Opens the list and reads the titles |
| "play physics 2nd year" | Opens that book and plays it |
| "go home" / "open my classes" / "open to do" | Navigation |
| "help" | Reads the command list |
| "play" / "resume" | Starts or continues |
| "pause" / "stop" | Pauses |
| "forward" / "backward" | Skips 30 seconds |
| "faster" / "slower" | Speed 0.75x to 2x |
| "next chapter" / "previous chapter" | Jumps between chapters |
| "go to chapter two" | Jumps to chapter 2 |
| "go to physics chapter 2 class 1st year" | Chapter 2 of the matching book |
| "play topic kinetic theory" | Jumps to that topic |
| "go to page 23" | Jumps to a page |
| "summarize this" / "give me a summary" | Summarizes the open file or audiobook, read aloud |
| "summarize chapter two" | Summarizes chapter 2 |
| "summarize in detail" | Detailed summary |
| "exam notes" / "key points" / "revise this" | Exam-revision summary |
| "what is this chapter about" | Brief summary |
| "read the summary" / "play the summary" | Plays the last summary aloud again ("There is no summary yet. Say summarize first." if none) |
| "ask a question" / "I have a question" | Starts voice Q&A: the assistant says "What is your question?" and listens for the question |
| "ask a question about chapter two" | Asks that question about the open file |
| "ask what is Newton's second law" | Spoken answer from the open document |
| "what is ..." / "why ..." / "how ..." / "explain ..." / "define ..." | Any question is answered the same way |
| "quiz me on this" / "test me" | Generates a quiz from the open file (students get a private practice quiz; teachers a draft) |
| "make a quiz with five questions" | Quiz with 5 questions (1 to 10) |
| "stop reading" / "cancel" | Stops speech and audio and cancels any request in progress |
| "what can I say" / "help" | Reads the updated command list |
| "switch to Urdu" / "switch to English" | Changes the language you speak to the assistant |

If the answer is not in the document the assistant says "This is outside the provided material." before answering.
After each result the assistant keeps the summary, so "read the summary" works until you summarize something else.

If nothing is found the assistant says so aloud. Questions the documents cannot answer are answered from general knowledge and
announced as "outside the provided material". Long answers can take 10-60 seconds on a slow local model; the assistant says
"One moment, I am working on it." first.

### Urdu (commands work; replies stay English for now)

Say **"switch to Urdu"** (or choose *Urdu* in the Voice language box of the Study tab) and the microphone listens in
`ur-PK`. Both **Urdu script** and **Roman Urdu** are understood; the server turns them into the same commands as English.
Replies are still spoken in English until the teammate's Urdu voice is merged.

| Roman Urdu | Urdu script | Same as |
|---|---|---|
| "khulasa sunao" | خلاصہ سنائیں | "summarize this" |
| "bab do ka khulasa" | باب دو کا خلاصہ | "summarize chapter two" |
| "imtihan ke liye bab teen ka khulasa" | | "exam notes for chapter three" |
| "khulasa parho" | خلاصہ پڑھو | "read the summary" |
| "sawal poochna hai" / "mera sawal hai" | سوال پوچھنا ہے | "ask a question" |
| "photosynthesis kya hai" | (any question with کیا / کیوں / کیسے) | asks the question |
| "quiz banao" / "teen sawal ka quiz banao" | کوئز بناؤ | "quiz me" / "quiz me with 3 questions" |
| "parhna band karo" / "band karo" | پڑھنا بند کرو | "stop reading" |
| "ruko" / "ruk jao" | رکو | "pause" |
| "chalao" / "shuru karo" | چلاؤ | "play" |
| "jari rakho" | جاری رکھو | "resume" |
| "agla bab" / "pichla bab" | اگلا باب / پچھلا باب | next / previous chapter |
| "bab teen kholo" | باب تین | "go to chapter three" |
| "tez" / "dheere" | تیز / آہستہ | faster / slower |
| "main kahan hoon" | میں کہاں ہوں | "where am I" |
| "madad" | مدد | "help" |
| "switch to English" / "english mein bolo" | انگریزی | back to English |

Speech recognition in Urdu depends on the browser (Chrome supports `ur-PK`). Questions spoken in Urdu are sent to the model as
they are; Urdu summaries and answers need the teammate's Urdu work to be read well.

### Study tab (screen reader and keyboard)
The **Document assistant** at the top of the Study tab does the same things with buttons: choose a document, optional chapter
number, **Summarize**, **Generate quiz**, **Ask** (Enter), **Ask by voice**, **Ask without a document**, **Play answer**.
Progress and results are announced politely, focus moves to the result heading, and nothing plays until you press a button.

### Keyboard (no voice needed)
Space play/pause - Left/Right skip 30 s - `[` `]` slower/faster - `N` / `P` chapters - `V` voice.

### Known voice gaps
"where am I" is recognised but does not read the position yet. Urdu replies are English until the Urdu voice is merged.

## 12. API overview

Interactive docs at <http://localhost:8000/docs>. Main study endpoints (all need a logged-in user):

| Method and path | Purpose |
|---|---|
| `GET /api/v1/study/classrooms/{id}/sources` | Documents of a class that can be studied |
| `POST /api/v1/study/files/{file_id}/summary` | Start or fetch a summary (`202` while pending) |
| `GET /api/v1/study/files/{file_id}/summary` | Poll the summary |
| `POST /api/v1/study/ask` | Ask a question (optionally with `file_id`) |
| `POST /api/v1/accessibility/summarize` | Quick summary of text, a file or one chapter (5/min) |
| `POST /api/v1/accessibility/ask` | Question about a file / class / general knowledge (10/min) |
| `POST /api/v1/accessibility/ask-and-speak` | Same, answer as Piper MP3; headers `X-Answer-Text`, `X-Grounded` (5/min) |
| `POST /api/v1/quizzes/generate` | AI quiz from a file or chapter (3/min). Students: private practice quiz; teachers: draft |
| `POST /api/v1/quizzes/generate-and-speak` | Same, returns the first question as MP3 (`X-Quiz-Id`) |
| `POST /api/v1/voice/command` | Voice sentence (English or Urdu) -> `action` + `params`; never calls the AI itself. Actions: `summarize_file`, `ask_question`, `generate_quiz`, `read_summary`, `stop_speech` and the playback ones |
| `POST /api/v1/voice/transcribe` | Server speech-to-text fallback |
| `POST /api/v1/accessibility/tts` | Piper synthesis (used to read summaries aloud) |

Do not send Swagger's placeholder `3fa85f64-...` as an id.

## 13. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Login shows "Cannot reach the server" (`ERR_EMPTY_RESPONSE`) | A crashed Docker backend holds port 8000 (often a missing package in an old image). `docker compose build backend worker && docker compose up -d`, or stop the containers and run uvicorn locally. Only one backend on port 8000. |
| `Fatal error in launcher ... C:\Python312\python.exe` | Old global `pytest.exe`/`alembic.exe`. Use `python -m pytest` / `python -m alembic` inside the activated venv. |
| `OPENSSL_Applink` and the process dies | asyncpg SSL negotiation crashes some Windows Python builds. Add `?ssl=disable` to a local `DATABASE_URL`. |
| `Can't locate revision 'xxxx'` in Alembic | The database was migrated on another branch. Use a fresh database or merge the branches and their migration heads. |
| Study tab: "No AI provider is configured" (503) | Set `GROQ_API_KEY` or `GEMINI_API_KEY` (or enable Ollama) and restart the backend. |
| "extraction unavailable" (422) | The file has no readable text (scanned PDF). It needs OCR (teammate branch). |
| Answers are slow or time out | Local CPU model: use a cloud provider first in `LLM_CHAT_PROVIDERS`, or a smaller model. |
| `type "vector" does not exist` / `$libdir/vector` | pgvector is not installed in Postgres. It is optional; keyword search is used. |
| Register returns 500 ("72 bytes") | `bcrypt` 5.x vs passlib; keep `bcrypt==4.0.1`. |
| Audiobook stays `queued` | Backend cannot reach Redis or the worker is down; check `docker compose logs worker`. |
| Audiobook `failed` | `GET /audiobooks` shows the error; fix it, then `POST /audiobooks/{id}/rebuild`. |
| Whisper crashes with `metadata_errors` | `pip install "av>=14,<16"`. |
| Voice does nothing | Use Chrome, allow the microphone, turn on **A11y**. HTTPS is required outside localhost. |
| `Token has expired` | Access tokens last 15 minutes; log in again. |
| `Cannot find native binding` on `npm install` | Node too old; install 22.12+. |

## 14. Known limitations and what to add next

**Next step (already planned): merge the teammate branch** `feature/notes-ocr-rag`: OCR for scanned documents
(`ocr_service.extract_text`), Urdu OCR, Urdu Piper voices, embeddings for vector search. Merge steps: resolve the two Alembic heads
(`alembic merge`), keep **one** `FileExtraction` model and one `file_extractions` table, then run the tests.

**Can be added later**
- Urdu replies, summaries and answers read in an Urdu voice (commands already work).
- An admin page for the monthly LLM token budget and per-user usage history.
- "where am I" reading the position; the quiz explanation text is not saved with a quiz yet.
- Flash cards and an exam planner; study progress per student; teacher view of what students asked (with consent).
- Students requesting audio for a single chapter; skipping cover/contents pages in audiobooks.
- Stale-build recovery for audiobooks, notification WebSocket fix.
- CI (GitHub Actions), browser end-to-end tests, axe accessibility checks, dependency lock file.
- S3 storage backend, HTTPS/CDN for the frontend, structured monitoring (CloudWatch / OpenTelemetry).
- Images inside documents: image description with a vision model.

**Known limitations**
- Scanned PDFs and images need OCR (not on this branch).
- Summaries of very long books call the model several times (map-reduce); the first summary can take minutes on a local model.
- The free-tier LLM limits (requests/minute, tokens/day) apply; the router falls back to the next provider.
- The test `test_real_synthesis_produces_mp3` can fail on Windows when ffmpeg is blocked.

## 15. Deploy on AWS

Recommended architecture (check names, instance sizes and prices in the AWS console before use):

| Component | AWS service |
|---|---|
| Container images | Amazon ECR |
| API | ECS on Fargate behind an Application Load Balancer (port 8000, health check `/api/v1/health` or `/docs`) |
| Celery worker | A second ECS service from the **same image**, no load balancer, command `celery -A app.worker.celery_app worker --loglevel=info` |
| Database | Amazon RDS for PostgreSQL 16 (`pg_trgm`; `pgvector` is available on RDS if you want vector search) |
| Redis (cache, token budget, Celery broker) | Amazon ElastiCache for Redis (TLS) |
| Uploads and audio | Amazon EFS mounted into **both** API and worker tasks (they must see the same files) |
| Frontend | S3 bucket + CloudFront (build with `npm run build`) or an nginx container on ECS |
| HTTPS | AWS Certificate Manager certificate on the ALB and CloudFront (the microphone needs HTTPS) |
| Secrets | AWS Secrets Manager / SSM Parameter Store -> ECS task environment |
| Logs | CloudWatch Logs |

Steps:

1. **Network:** a VPC with two public subnets (ALB) and two private subnets (ECS, RDS, ElastiCache, EFS). Security groups:
   ALB -> API on 8000; API/worker -> RDS 5432, Redis 6379, EFS 2049.
2. **Images:**
   ```powershell
   aws ecr create-repository --repository-name noor-backend
   aws ecr get-login-password | docker login --username AWS --password-stdin <account>.dkr.ecr.<region>.amazonaws.com
   docker build -t noor-backend ./backend
   docker tag noor-backend:latest <account>.dkr.ecr.<region>.amazonaws.com/noor-backend:1
   docker push <account>.dkr.ecr.<region>.amazonaws.com/noor-backend:1
   ```
3. **Data services:** create RDS PostgreSQL (database `educonnect`), ElastiCache Redis (in-transit encryption -> `rediss://`), and an EFS file system with an access point.
   In RDS run `CREATE EXTENSION IF NOT EXISTS pg_trgm;` (and `vector` if you use it).
4. **Task definitions** (API and worker, same image): environment `DATABASE_URL`, `REDIS_URL`, `CELERY_BROKER_URL`, `SECRET_KEY`,
   `CORS_ORIGINS` (your frontend URL), `ENVIRONMENT=production`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `LLM_*` (from Secrets Manager).
   Mount EFS at the paths of `STORAGE_DIR`, `AUDIOBOOK_AUDIO_DIR` and `TTS_CACHE_DIR` in both tasks. Start with 2 vCPU / 4 GB for the worker
   (Piper and Whisper are CPU heavy) and measure.
5. **Migrations:** run once as a one-off task: `python -m alembic upgrade head` (override the command of the API task definition).
6. **Services:** ECS service for the API (desired count 1-2) attached to the ALB target group; ECS service for the worker (count 1).
7. **Frontend:** `VITE_API_URL=https://api.yourdomain.com npm run build`, upload `dist/` to S3, serve through CloudFront with an ACM certificate.
   Add your frontend origin to `CORS_ORIGINS`.
8. **DNS:** Route 53 records for the frontend (CloudFront) and `api.` (ALB).

Things that bite if forgotten:
- Ollama is not practical on Fargate (no GPU): rely on Groq/Gemini/DeepSeek keys in production.
- API and worker must share the same EFS paths; mismatched UID/GID causes permission errors.
- Whisper downloads its model on first use: put the model cache on EFS or bake it into the image.
- Use `rediss://` for ElastiCache with TLS; keep a long Celery visibility timeout for the audiobook task.
- Rotate any API key that was ever pasted in a chat or committed.

A simpler (cheaper) option for a demo: one EC2 instance (4 vCPU / 8 GB) with Docker Compose, an Elastic IP, Caddy or nginx with
Let's Encrypt for HTTPS, and the same `docker-compose.yml`.

## 16. Deploy on Azure (outline)

| Component | Azure service |
|---|---|
| Images | Azure Container Registry |
| API | Azure Container Apps (external ingress, port 8000) |
| Celery worker | Second Container App, no ingress, same image |
| Database | Azure Database for PostgreSQL - Flexible Server (allow `PG_TRGM` in `azure.extensions`) |
| Redis | Azure Managed Redis (TLS, `rediss://`) |
| Uploads + audio | Azure Files share mounted into both apps |
| Frontend | Azure Static Web Apps or an nginx container |
| Secrets | Key Vault / Container Apps secrets |

See `docs/DEPLOY-AZURE.md` and `docs/azure-deploy.md` for details.

## 17. Git workflow

```powershell
git status
git add -A
git commit -m "feat(scope): short description"
git push
```

Check that `git status` shows no `.env`, `storage/`, `*.mp3`, `physics_audio/`, `.venv/`, `node_modules/` or helper scripts before committing.

## 18. Demo walkthrough and checklist

### Run it (about 10 minutes the first time)

1. Start **Docker Desktop**, then in the project folder: `docker compose up -d postgres redis` and `docker compose stop backend worker`.
2. Backend: `cd backend`, activate the venv, `python -m alembic upgrade head`, then
   `python -m uvicorn app.main:app --reload --reload-dir app` (wait for "Application startup complete").
   Check `backend\.env` has `GROQ_API_KEY` or `GEMINI_API_KEY` and `?ssl=disable` in `DATABASE_URL`.
3. Frontend: `cd frontend`, `npm run dev`, open <http://localhost:5173> in **Chrome**.
4. Register a **teacher** and a **student** (use a private window for the second). Teacher: create a class, copy the join code.
   Student: join with the code.
5. Teacher: **Audiobooks** tab, upload a short PDF/DOCX/TXT (one or two pages with a "Chapter 1 ..." heading), wait for **Ready**.
   Also post the same file as a **Material** (Classwork) so it appears in the Study tab.

### What to show (student, about 5 minutes)

| Step | Do | Expect |
|---|---|---|
| 1 | Open the class **Study** tab | "Document assistant" at the top; your file is in the Document list |
| 2 | Choose the file, press **Summarize** | "Working on it..." then the summary; focus lands on the "Summary" heading |
| 3 | Type "What is ... ?" (something from the file), press Enter | An answer from the document |
| 4 | Tick **Ask without a document**, ask "Who discovered penicillin?" | Answer with the note "This answer is outside the provided material." |
| 5 | Untick it, type a question, press **Play answer** | Piper reads the answer; the button becomes **Stop audio** |
| 6 | Press **Generate quiz** | "Quiz ready." and the quiz page opens (private to you) |
| 7 | Turn on **A11y** in the header, press `V` | "Voice control on. Press V to speak." |
| 8 | Say "summarize this", then "read the summary", then "stop reading" | Summary is spoken, repeated, then stops ("Stopped.") |
| 9 | Say "ask a question" | "What is your question?" then it listens; say the question, the answer is spoken |
| 10 | Say "quiz me with three questions" | "Quiz ready." and the quiz opens |
| 11 | Say "switch to Urdu", then "khulasa sunao" or "bab do ka khulasa" | Same actions from Urdu phrases; replies are English |
| 12 | Teacher: open the Quizzes list | The student's practice quiz is **not** visible to the teacher or classmates |

If a step fails: "No AI provider is configured" means the key is missing; a 429 means a rate/budget limit; "I can't read this
file yet" means the file has no readable text.

### Automated checks

```powershell
cd backend;  python -m pytest -q;  python -m alembic check      # see section 9 for the expected pgvector note
cd frontend; npx vitest run; npm run build
```

### Demo-day checklist

1. Start Docker Desktop, then `docker compose up -d postgres redis` (and `backend worker` if you run the app in Docker).
2. `cd frontend; npm run dev`; open <http://localhost:5173> in **Chrome**.
3. Log in as the student, open **Audiobooks**; press Play once to confirm sound.
4. Open a class **Study** tab: summarize a short document and ask one question (check your API key works beforehand).
5. Turn on **A11y**, allow the microphone, press `V` and say "help".
6. Have a teacher account and a **short** file for a live upload (about a minute). Do not upload a large book live.
7. Close other tabs that use the microphone. Use speakers or headphones at moderate volume.

Suggested flow (5 minutes): teacher uploads a short file -> Ready -> student: "open audiobooks" -> "play physics 2nd year" ->
"go to chapter two" -> "summarize chapter two" -> "what is Newton's second law" -> "quiz me on this" -> "stop reading".
