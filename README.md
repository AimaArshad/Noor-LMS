# Noor LMS

![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![Celery](https://img.shields.io/badge/Celery-37814A?style=flat-square&logo=celery&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL%2016-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![pgvector](https://img.shields.io/badge/pgvector-336791?style=flat-square)
![Redis](https://img.shields.io/badge/Redis%207-DC382D?style=flat-square&logo=redis&logoColor=white)
![React](https://img.shields.io/badge/React%2019-20232A?style=flat-square&logo=react&logoColor=61DAFB)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white)
![Vite](https://img.shields.io/badge/Vite-646CFF?style=flat-square&logo=vite&logoColor=white)
![Tailwind](https://img.shields.io/badge/Tailwind-06B6D4?style=flat-square&logo=tailwindcss&logoColor=white)
![Docker](https://img.shields.io/badge/Docker%20Compose-2496ED?style=flat-square&logo=docker&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-000000?style=flat-square&logo=ollama&logoColor=white)
![Qwen3-VL](https://img.shields.io/badge/Qwen3--VL%204B-6A4C93?style=flat-square)
![e5](https://img.shields.io/badge/multilingual--e5--small-FFD21E?style=flat-square&logo=huggingface&logoColor=black)
![Piper](https://img.shields.io/badge/Piper%20TTS-4B8BBE?style=flat-square)
![Urdu TTS](https://img.shields.io/badge/Urdu%20Matcha%20TTS-01411C?style=flat-square)
![Whisper](https://img.shields.io/badge/faster--whisper-FF6F00?style=flat-square)
![Tesseract](https://img.shields.io/badge/Tesseract%20urd%2Beng-5C2D91?style=flat-square)

![Offline](https://img.shields.io/badge/runs-100%25%20offline-2E7D32?style=flat-square)
![GPU](https://img.shields.io/badge/GPU-not%20required-2E7D32?style=flat-square)
![Languages](https://img.shields.io/badge/languages-English%20%7C%20Urdu-2F4A6B?style=flat-square)
![First audio](https://img.shields.io/badge/handwritten%20page%20to%20first%20audio-99.9%20s-2F4A6B?style=flat-square)
![First answer](https://img.shields.io/badge/voice%20question%20to%20first%20sentence-44.5%20s-2F4A6B?style=flat-square)
![Tests](https://img.shields.io/badge/tests-646%20backend%20%7C%2097%20frontend-2E7D32?style=flat-square)
![Licences](https://img.shields.io/badge/model%20licences-commercial%20use%20OK-2E7D32?style=flat-square)

A Google-Classroom-style learning platform with an **accessibility mode for blind students**.

A teacher uploads typed notes, a scanned PDF or a phone photo of handwritten notes. Noor LMS turns it into a
chapter-organised audiobook, in English or Urdu, that a blind student controls entirely by voice or keyboard. Ask it
*"explain the code on page 13"* and it pauses the book, answers from the teacher's notes with the page number, and
carries on. Ask it something that is not in the notes and it says so instead of guessing.

Everything runs offline on an ordinary 16 GB laptop with no graphics card.

---

## Contents

- [Before and after the upgrades](#before-and-after-the-upgrades)
- [What makes it different](#what-makes-it-different)
- [Part A: the platform before the upgrades](#part-a-the-platform-before-the-upgrades)
- [Part B: the AI upgrades](#part-b-the-ai-upgrades)
- [Measured, not asserted](#measured-not-asserted)
- [Architecture](#architecture)
- [Quick start](#quick-start)
- [Using the app](#using-the-app)
- [Voice commands](#voice-commands)
- [Configuration](#configuration)
- [Layout](#layout)
- [Tests and CI](#tests-and-ci)
- [Demo-day checklist](#demo-day-checklist)
- [Engineering notes](#engineering-notes)
- [Troubleshooting](#troubleshooting)
- [Known limitations](#known-limitations)
- [Roadmap](#roadmap)
- [Deploying to Azure](#deploying-to-azure)
- [Credits](#credits)

---

## Before and after the upgrades

The project was built in two stages. The original prototype lives on `feature-fullstack-ai`; the AI upgrades were
built on `feature/notes-ocr-rag` (15-17 Dec 2026) and merged back through PR #1.

| | Before upgrades | After upgrades |
|---|---|---|
| Uploads | Typed PDF, DOCX, TXT | + JPG, PNG, WEBP, ZIP of page photos, scanned and CamScanner PDFs, handwriting |
| Language | English only | English, Urdu, and mixed Urdu-English sentences |
| Voices | Piper (English) | Piper + offline Urdu voice, mixed sentences joined into one clip |
| Scanned pages | Skipped, marked "Needs OCR" | Read by a local vision model; printed Urdu by Tesseract |
| Code in notes | Read as plain text | Kept whole, read line by line with every symbol and indentation |
| Pictures | Skipped | Spoken description: "Picture on this page: ..." |
| Student can | Listen, navigate, search by keyword | + **ask the notes questions** and hear answers with page numbers |
| Search | Keyword (`pg_trgm`) | + meaning search (pgvector + multilingual-e5-small), fused with keyword |
| Stuck builds | Rebuild returns 409 | Rebuild allowed after 30 min; looping pages are stopped |
| Services | postgres, redis, backend, worker, frontend | + `ollama` (local AI engine); Postgres image with pgvector |
| Tests | Backend + frontend | 646 backend, 97 frontend, CI with pgvector + Tesseract |

---

## What makes it different

**It reads what teachers actually hand out.** Most class material in Pakistan is handwritten, photocopied or scanned,
and a text-only pipeline skips it. A vision model reads each page, so the same audiobook player and voice control work
on a phone photo of a notebook.

**Listening starts before reading finishes.** The model's reply is streamed, and each paragraph is spoken as soon as
it is written. A student hears page 1 while pages 2 and 3 are still being read.

**Answers never come from outside the notes.** The answering model only sees passages retrieved from the teacher's
material, and every passage belongs to exactly one page, so each answer can say *"On page 13, ..."*. If nothing
matches, the student hears *"I could not find that in this document."*

**Page questions skip the vector search.** "What is on pages 3 to 5?" or "Where is Ayesha first mentioned?" are routed
to exact page lookups, because a page number has no meaning a similarity search can match.

**Nothing is guessed.** Unreadable handwriting is spoken as "unclear word" and the page ends with a note that parts
were hard to read. A wrong word read confidently is worse for a blind student than a gap.

**Speed came from engineering, not a weaker model.** One 4B vision model reads and answers, stays loaded in memory,
and is never reloaded between requests. No smaller model, no lower image quality.

---

## Part A: the platform before the upgrades

Everything here still works unchanged.

**Core LMS.** JWT auth with roles admin / teacher / student, classrooms (join codes, archive), announcements,
assignments, materials, quizzes with retakes, comments, notifications, to-do, file uploads.

**Audiobook pipeline.**

1. A teacher uploads a file and creates an audiobook in a classroom.
2. A Celery worker extracts the structure. PDFs with bookmarks use them; PDFs without bookmarks use chapter-opener
   pages ("After studying this chapter...") and the Contents page; numbered ALL-CAPS headings become topics. DOCX uses
   headings, TXT uses "Chapter N" lines.
3. Text is split into ~800-1500 character segments, each synthesised with **Piper** (espeak-ng fallback) and stored as
   MP3. Segments become playable while the book is still building.
4. The API serves a manifest (chapters, topics, segments, durations), segment audio (HTTP Range), search and playback
   progress.

A 186-page physics book takes about 80 minutes to build (346 minutes of audio). Short files take about a minute.

**Voice backend.** `POST /api/v1/voice/command` turns a sentence into an action (play, pause, stop, forward/backward
30 s, faster/slower, next/previous chapter, go to chapter / topic / page) with fuzzy book matching (rapidfuzz) and a
spoken reply, including "not found" messages. `POST /api/v1/voice/transcribe` is a server speech-to-text fallback
(faster-whisper `base.en`).

**Frontend.**

- Teacher: classroom **Audiobooks** tab with upload form (25 MB), progress bar, status badge, polling, Rebuild, Delete.
- Student: **Audiobooks** library (`/audiobooks`) and **player** (`/audiobooks/:id`): sequential playback,
  chapter/topic list, ±30 s across segments, speed 0.75x-2x, resume position, keyboard shortcuts.
- Voice: header toggle "A11y: on/off", microphone button and the `V` key. Browser speech recognition first, server
  Whisper as fallback; spoken replies use the browser's speech synthesis.
- App-wide voice navigation: "open audiobooks", "go home", "open my classes", "play physics 2nd year" from any page.

---

## Part B: the AI upgrades

Design rules: offline-first, CPU-only, commercial-use licences only, and never trade quality for speed.

| Step | Upgrade | What it does |
|---|---|---|
| 1 | Foundations | `ollama` service, Postgres with pgvector, `GET /ai/health`, `POST /ai/warm-up`, model kept in memory |
| 2 | Handwritten notes | Photos, ZIPs and scanned PDFs are read page by page; each page is spoken as soon as it is read. Code spoken with symbols, pictures described |
| 2b | Faster reading | Streamed OCR, paragraphs spoken while the page is being read, worker warms the model on start, no model reloads |
| 2c | Speed test tool | `app/ai/ocr_benchmark.py` compares image sizes, CPU threads and servers with a word-match accuracy check |
| 3 | Search index | Passages never cross a page and never cut code; embedded with multilingual-e5-small into pgvector; hybrid meaning + keyword search |
| 4 | Voice Q&A | `POST /audiobooks/{id}/ask` streams the answer sentence by sentence with audio; the book pauses, answers, resumes |
| 5 | Urdu voice | Offline Urdu Matcha TTS + Vocos vocoder; Urdu parts in the Urdu voice, English parts in Piper; numbers read as Urdu words |
| 5b | Smooth Urdu-English | Short English words inside Urdu are transliterated and spoken by the Urdu voice, so mixed sentences have no voice-switch gaps |
| 5c | Urdu documents | Urdu pages are read from the image (their PDF text layers are scrambled); headings announced as باب / عنوان |
| 5d | Stuck pages | Token limit and loop detector per page, long Urdu lines split at ۔ ؟, Rebuild enabled after 30 minutes |
| 5e | Urdu reading | Tesseract (urd + eng) reads printed Urdu; Urdu page numbers (صفحہ N) and Urdu questions (صفحات, سے, پہلی بار) |
| CI | CI fix | GitHub Actions on `pgvector/pgvector:pg16` with Tesseract installed |

### Questions students can ask

| Type | Example |
|---|---|
| Meaning or fact | "What is an algorithm?" |
| One page, several pages, a range | "What is on page 4?" · "pages 64, 71 and 110" · "pages 3 to 5" |
| First mention | "Where is Ayesha first mentioned?" |
| Trace across the notes | "How does the idea of loops develop through the notes?" |
| Explain code | "Explain the code on page 13" |
| Which problem a code solves | "What problem does the program on page 12 solve?" |
| Find code for a task | "Which code finds the largest number?" |
| Write code | "Write code for problem 1 on page 6" |
| Pictures and comics | "What does the flow chart on page 14 show?" |
| Compare | "Compare the problems on pages 2 and 6" |
| Urdu | "صفحہ 3 پر کیا ہے؟" (answered in Urdu) |
| Not in the notes | "Who is the prime minister?" → *"I could not find that in this document."* |

### Models

| Part | Job | Licence |
|---|---|---|
| Qwen3-VL 4B Instruct (Ollama) | Reads handwriting, describes pictures, writes answers | Apache 2.0 |
| multilingual-e5-small (ONNX, in-process) | Meaning search, 100 languages incl. Urdu | MIT |
| PostgreSQL + pgvector | Pages, passages, vectors | PostgreSQL |
| Piper | English speech | MIT engine; each voice checked separately |
| Urdu Matcha TTS + Vocos (ONNX) | Urdu speech | Apache 2.0; data CC-BY 4.0, credit AI4Bharat |
| Tesseract `urd`, `eng` | Printed Urdu | Apache 2.0 |
| faster-whisper | Spoken question to text | MIT |

Rejected for licence reasons: Meta MMS-TTS (non-commercial), Piper `ur-fasih` (unlicensed dataset), XTTS (CPML).

### New API endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/ai/health` | Ollama up, model downloaded and loaded, pgvector on |
| `POST` | `/api/v1/ai/warm-up` | Teacher/admin: load the model now |
| `GET` | `/api/v1/audiobooks/{id}/passages` | Hybrid search over a book's passages |
| `POST` | `/api/v1/audiobooks/{id}/ask` | NDJSON stream of answer sentences with base64 MP3 |

New tables `document_pages` and `document_chunks`; migrations `0005_enable_pgvector`, `0006_document_pages`,
`0007_document_chunks`.

---

## Measured, not asserted

Timings from the app's own logs on the development laptop (Intel Core i7-1185G7, 16 GB RAM, CPU only, one-page
CamScanner scan, 16 Dec 2026):

| Measure | Before tuning | Now |
|---|---|---|
| One handwritten page, total reading time | 171.9 s | **116.7 s** |
| One handwritten page, until first audio | 179 s (whole page first) | **99.9 s** |
| Voice question, until first spoken sentence | n/a | **44.5 s** |
| Model load time per request | reloads on settings mismatch | **0 s** (kept warm) |

Where the time goes on one page: the image and prompt (1,423 tokens) take 94.7 s to read on the CPU; writing runs at
about 4 tokens per second. The image read is the bottleneck, which is why the next speed-up targets the laptop's
integrated graphics rather than a smaller model.

Fixed test set: two English files (3 handwritten pages, 6 typed pages) with 25 expected questions and answers, plus
six Urdu and mixed files (typed DOCX/PDF, scanned pages with a diagram and a flowchart) in `test-files-v2`.

---

## Architecture

Ingestion converges typed and handwritten sources on one structure, pages made of passages:

```
   typed PDF / DOCX / TXT ──▶ text layer ──────────────┐
                                                       ├─▶ pages ─┬─▶ segments ─▶ Piper / Urdu TTS ─▶ MP3 player
   photo / ZIP / scan ──▶ page images ─┬─▶ Qwen3-VL ───┤          │
                                       └─▶ Tesseract ──┘          └─▶ passages ─▶ e5-small ─▶ pgvector
                          (printed Urdu)       (code, pictures, "unclear word")
```

A question is routed before any search runs:

```
                        ┌──────────────┐
   spoken / typed ─────▶│ faster-whisper│  (spoken questions only)
                        └──────┬───────┘
                               ▼
                        ┌──────────────┐
                        │    router    │  regex, English + Urdu, no model call
                        └──────┬───────┘
          ┌────────────────────┼─────────────────────┐
          ▼                    ▼                     ▼
     page / range        first mention            search
     ────────────        ─────────────            ──────
     exact pages         earliest match           vector + keyword
          └────────────────────┼─────────────────────┘
                               ▼
                  Qwen3-VL answers from passages only
                               ▼
                 sentence by sentence ─▶ TTS ─▶ player
```

All services run in Docker Compose on one machine: `postgres` (16 + pgvector), `redis` (cache and Celery broker),
`backend` (FastAPI), `worker` (Celery: extraction, OCR, TTS, indexing), `ollama` (vision model), `frontend` (Vite).

---

## Quick start

Prerequisites: Git, Docker Desktop (about 10 GB RAM for WSL), Node.js 22.12+ (Vite 8 / Vitest 5 fail on Node 20),
Google Chrome for voice control, Python 3.11 or 3.12 only to run outside Docker.

```powershell
git clone https://github.com/AimaArshad/Noor-LMS.git
cd Noor-LMS
git checkout feature-fullstack-ai
copy backend\.env.example backend\.env           # then set JWT_SECRET

docker compose build
docker compose up -d
docker compose exec backend alembic upgrade head # first run and after new migrations (not automatic)
```

One-time AI setup (needs internet once, then fully offline):

```powershell
docker compose exec ollama ollama pull qwen3-vl:4b-instruct
docker compose exec worker python -m app.ai.download_urdu_voice
docker compose restart worker
docker compose logs -f worker      # wait for "Model qwen3-vl:4b-instruct is loaded and warm"
```

The search model downloads itself on first use and is cached in a volume.

| Open | URL |
|---|---|
| App | <http://localhost:5173> (Chrome) |
| API + Swagger | <http://localhost:8000/docs> |
| AI status | <http://localhost:8000/api/v1/ai/health> |

Good to know:

- Stop with `docker compose stop`. **Never run `docker compose down -v`**: it deletes the database, all audio and the
  downloaded models.
- Code is mounted into backend and worker; after changing a Dockerfile or `requirements.txt` run
  `docker compose up -d --build backend worker`.
- Do not run a local `uvicorn` on port 8000 while the Docker backend runs.
- Volumes: `audiobook_audio`, `tts_cache`, `piper_voices` (incl. Urdu voice), `whisper_cache` (incl. e5 model),
  `ollama_models`, `storage_data` (uploads), `postgres_data`.
- Urdu listening test: `docker compose exec worker python -m app.ai.urdu_say "یہ ایک آزمائشی جملہ ہے۔ Python میں loop کیا ہے؟" /tmp/test.mp3`, then `docker compose cp worker:/tmp/test.mp3 .`
- Run an older version beside it with its own database: `docker compose -p noorlms-old up -d --build`.

**Frontend outside Docker:** `cd frontend`, `npm install`, `copy .env.example .env`, `npm run dev`.

**Backend outside Docker:**

```powershell
docker compose up -d postgres redis ollama
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env             # OLLAMA_BASE_URL=http://localhost:11434
alembic upgrade head
uvicorn app.main:app --reload
```

The API and the Celery worker must run in the same environment (both Docker or both local): they share a Redis queue
but not file storage. Local worker: `celery -A app.worker.celery_app worker --loglevel=info -P solo` (needs ffmpeg,
Tesseract with Urdu, and the voice files). Pinned versions that matter: `bcrypt==4.0.1` (passlib), `av==15.1.0`
(faster-whisper breaks on `av` 19). Save `requirements.txt` as UTF-8.

---

## Using the app

**Teacher**

1. Register as `teacher`, create a class, open its **Audiobooks** tab.
2. Upload a PDF, DOCX, TXT, JPG, PNG, WEBP or a ZIP of page photos (25 MB) with a title. The card shows
   Queued → Extracting → Synthesizing → Ready.
3. Handwritten and scanned pages take about 2 minutes each; students can listen after the first page. Upload one file
   at a time.
4. **Rebuild** re-queues a failed book, or one stuck for more than 30 minutes. **Delete** removes it and its audio.
5. For typed Urdu, upload the DOCX rather than the PDF: it is read exactly, with no OCR.

**Student**

1. Join with the class code, open **Audiobooks** in the top menu, press **Play**.
2. Keys: `Space` play/pause, `←` `→` skip 30 s, `[` `]` slower/faster, `N` `P` next/previous chapter, `V` voice.
3. Position is saved every 10 s and restored on the next visit.
4. Ask a question by pressing `V`, or type it in the box under the player. The book pauses, the answer is spoken with
   page numbers, then the book resumes.

---

## Voice commands

Turn on **A11y**, press `V` or the microphone, wait a moment, say one command. "help" lists them.

| Anywhere | Inside a book | Ask the notes |
|---|---|---|
| "open audiobooks" / "what audiobooks do I have" | "play" / "resume" / "pause" / "stop" | "what is on page 13?" |
| "play physics 2nd year" | "forward" / "backward" (30 s) | "explain the code on page 13" |
| "go home" | "faster" / "slower" (0.75x-2x) | "where is Ayesha first mentioned?" |
| "open my classes" | "next chapter" / "previous chapter" | "write code for problem 1 on page 6" |
| "open to do" | "go to chapter two" | "compare pages 2 and 6" |
| "help" | "play topic kinetic theory" | typed Urdu: "صفحہ 3 پر کیا ہے؟" |
| | "go to page 23" / "play page number 23 of physics class 1st year" | |
| | "go to physics chapter 2 class 1st year" | |

Not-found cases are spoken ("I could not find chapter 12"). The microphone needs a secure context: `localhost` is
fine, production must use HTTPS.

**Swagger walkthrough** (<http://localhost:8000/docs>): register and log in, **Authorize** (tokens last 15 minutes) →
`POST /classrooms` → `POST /files/upload` → `POST /classrooms/{id}/audiobooks` with `{"file_id": "...", "title": "..."}`
→ poll `GET /audiobooks` until `ready` → `GET /audiobooks/{id}/manifest`, `/segments/0/audio`, `/passages?q=loops`,
`POST /audiobooks/{id}/ask`. For `POST /voice/command`, do not send Swagger's placeholder `3fa85f64-...` as
`audiobook_id`. Copy audio out with `docker compose cp worker:/app/storage/audiobooks/<id> .\audio`.

---

## Configuration

Read from `backend/.env`; see `.env.example`. AI settings added by the upgrades:

| Setting | Default | Notes |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://ollama:11434` (Docker) | Local AI engine |
| `OCR_MODEL` / `QA_MODEL` | `qwen3-vl:4b-instruct` | Same model for both, so it is never swapped out |
| `OLLAMA_KEEP_ALIVE` | `-1` | Keep the model loaded forever |
| `OLLAMA_NUM_CTX` | `8192` | Must equal `OLLAMA_CONTEXT_LENGTH` in compose, or the model reloads |
| `OLLAMA_NUM_THREAD` | `0` | 0 = Ollama decides |
| `OLLAMA_TIMEOUT_SECONDS` | `300` | Per request |
| `OCR_MAX_IMAGE_SIDE` | `1280` | 1024 only after a side-by-side word check |
| `OCR_MAX_PAGES` | `60` | Per upload |
| `OCR_MAX_TOKENS` | `2500` | Stops a page that runs away |
| `OCR_WARM_UP_ON_START` | `true` | Worker loads the model on start |
| `URDU_OCR_ENABLED` | `true` | Tesseract pass for Urdu pages |
| `EMBEDDING_MODEL` | `intfloat/multilingual-e5-small` | Full precision ONNX, not 8-bit |
| `EMBEDDING_THREADS` | `2` | |
| `URDU_TTS_ENABLED` / `URDU_TTS_DIR` | `true` / `./voices/urdu` | |
| `URDU_TTS_LENGTH_SCALE` | `1.0` | Urdu speaking speed |
| `WHISPER_MODEL` | `base.en` | English speech-to-text |

Compose sets `OLLAMA_MAX_LOADED_MODELS=1` and `OLLAMA_NUM_PARALLEL=1` for a 16 GB laptop.

---

## Layout

| Path | Responsibility |
|---|---|
| `backend/app/ai/ollama_client.py` | Sync (worker) and async (API) Ollama client, streaming, warm-up |
| `backend/app/ai/ocr.py` | Vision OCR prompt, streamed Markdown parsing, loop detector |
| `backend/app/ai/urdu_ocr.py` | Tesseract urd/eng pass, decides when it beats the vision model |
| `backend/app/ai/page_images.py` | Render PDFs, fix photo rotation, resize |
| `backend/app/ai/embeddings.py` | e5-small on ONNX Runtime, loaded once per process |
| `backend/app/ai/qa.py` | Answer prompt: passages only, page citations |
| `backend/app/ai/urdu_tts.py`, `urdu_translit.py` | Urdu voice, script splitting, English-in-Urdu transliteration lexicon |
| `backend/app/ai/ocr_benchmark.py` | Speed and accuracy test tool |
| `backend/app/services/ocr_pages.py` | OCR page → spoken text (code symbols, "unclear word", picture note) |
| `backend/app/services/chunking.py`, `indexing.py` | Page-bounded passages and the vector index |
| `backend/app/services/qa_service.py` | Question routing (pages / first mention / search), streaming answers |
| `backend/app/services/build_staleness.py` | 30-minute stale-build rule |
| `backend/app/worker/ocr_build.py` | Page-by-page reading, speaking and indexing |
| `frontend/src/features/audiobooks/` | Upload dialog, player, question box (`useAsk`, `askEvents`) |
| `docker/postgres/Dockerfile` | PostgreSQL 16 + pgvector |
| `docs/` | Viva notes, Azure deploy guide, reference |
| `docker-compose.prod.yml`, `Caddyfile` | Production compose with HTTPS |

---

## Tests and CI

```powershell
# backend/ with the venv active and Postgres (pgvector) running
pytest -q
alembic check            # "No new upgrade operations detected."

# frontend/
npx vitest run
npm run build            # tsc -b + build
npm run test:e2e         # Playwright smoke + axe accessibility checks
```

646 backend and 97 frontend tests pass. GitHub Actions runs backend (alembic + pytest on `pgvector/pgvector:pg16` with
Tesseract), frontend (lint, test, build) and Playwright e2e on every push and pull request.

---

## Demo-day checklist

1. Start Docker Desktop, `docker compose up -d`, check `docker compose ps`.
2. Wait for the worker log "Model qwen3-vl:4b-instruct is loaded and warm".
3. Upload the handwritten demo file **before** the audience arrives (about 2 minutes per page).
4. Open <http://localhost:5173> in Chrome, log in as the student, confirm **Ready**, press Play once.
5. Turn on A11y, allow the microphone, press `V`, say "help". Close other tabs that use the microphone.

Suggested flow (about 8 minutes): show the photo of the handwritten page → play it (code read line by line, flow chart
described) → ask "What is on page 13?", "Explain the code on page 13", "Where is Ayesha first mentioned?", "Who is the
prime minister of Pakistan?" (it refuses to make things up) → turn off Wi-Fi and ask once more → "open audiobooks" →
"go to chapter two" → "faster" → "pause" → reload to show resume. While an answer is prepared, say *"It is now reading
the notes for the answer."*

---

## Engineering notes

Problems worth recording, because each one produced something that **looked fine and was not**.

**Urdu PDFs that extracted perfectly and meant nothing.** Typed Urdu PDFs have a text layer, so they skipped OCR. The
extracted text was in visual order with presentation-form letters: every character present, every word scrambled. The
voice read it fluently. Urdu pages now go to OCR whenever the text layer contains right-to-left script.

**A vision model that wrote Urdu backwards.** Qwen3-VL read printed Urdu with letters reversed inside words
(چکر became رکچ), confidently and consistently. Tesseract's Urdu model now reads printed Urdu first and is trusted when
it finds enough sure words at high confidence; the vision model still handles English words, code and pictures.

**A page that never finished.** One Urdu page ran for 30 minutes: the model fell into a loop repeating the same line,
with no output limit. Each page now has a token limit and a loop detector that stops the stream and marks the page
"partly unclear" instead of hanging the whole book.

**A model that reloaded on every request.** Warm-up and real requests used different context sizes, so Ollama
discarded the loaded model each time. Every request now sends the same `num_ctx`, matched by `OLLAMA_CONTEXT_LENGTH`.

**Mixed sentences that sounded broken.** Switching between the Urdu and English voices left 0.3-0.5 s gaps in the
middle of a sentence. Short English words are now transliterated into Urdu script and spoken by the Urdu voice in one
pass; longer English runs and code still use the English voice, with silences trimmed and loudness matched.

**Uploading three files froze the laptop.** Several builds at once pushed Docker's WSL VM out of memory; Ollama became
unreachable and Docker Desktop hung. Fix: cap WSL memory in `.wslconfig` and upload one file at a time.

**CI that failed on the database, not the code.** Plain `postgres:16` has no pgvector, so the migration failed before
any test ran. CI now uses `pgvector/pgvector:pg16` and installs Tesseract.

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Register returns 500 ("password cannot be longer than 72 bytes") | `bcrypt` 5.x vs passlib; keep `bcrypt==4.0.1` |
| Audiobook stays `queued` | Backend cannot reach Redis or worker is down; `CELERY_BROKER_URL=redis://redis:6379/2`; check `docker compose logs worker` |
| Audiobook `failed` | `GET /audiobooks` shows the error; fix it, then Rebuild |
| A build stays on "Extracting" | Rebuild is enabled after 30 minutes; or delete and upload again |
| Teacher sees "The AI model that reads handwriting is not available" | Check `/api/v1/ai/health`; pull the model; start `ollama` |
| `extension "vector" is not available` during `alembic upgrade` | Old Postgres image: `docker compose build postgres`, `docker compose up -d postgres` |
| `ollama pull` stops | Run it again; it resumes |
| Docker freezes or Ollama unreachable after uploads | WSL out of memory: `wsl --shutdown`, add `%USERPROFILE%\.wslconfig` with `[wsl2]`, `memory=10GB`, `swap=8GB`; upload one file at a time |
| Page ends with "parts of this page were hard to read" | Unclear handwriting or a stopped loop; rescan in good light or type it |
| Urdu read by the English voice | Run `python -m app.ai.download_urdu_voice` in the worker |
| Tesseract not found | `docker compose up -d --build backend worker` |
| First answer very slow | Model not warm; wait for the log line or `POST /ai/warm-up` |
| Whisper crashes with `metadata_errors` | `av` 19 installed; use `av==15.1.0` |
| Voice does nothing | Use Chrome, allow the microphone, turn A11y on |
| Voice says "open an audiobook first" | Name a book: "play physics 2nd year" |
| Player says "still being prepared" | That part is not synthesised yet; it retries every 5 s |
| Backend unreachable after `taskkill` | `docker compose up -d --force-recreate backend` or restart Docker Desktop |
| `Token has expired` | Tokens last 15 minutes; log in again |
| `WebSocket ... /ws/notifications failed` | Notifications bell only |
| `Cannot find native binding` on `npm install` | Node too old; install 22.12+ |
| Manifest / progress / search return 404 | Use the audiobook id, not the file id |

---

## Known limitations

- **Speed on a laptop CPU.** About 100 s to the first audio of a handwritten page and about 2 minutes per page in
  total; about 45 s to the first sentence of a spoken answer. The image read dominates. Fine for short notes, too slow
  for live upload of long scans.
- **Short documents only.** Up to 60 OCR pages per upload, one AI request at a time. Many uploads at once on 16 GB RAM
  can freeze Docker.
- **Handwritten Urdu is read poorly** by the local model. Printed Urdu is close to exact.
- **Mixed Urdu-English scans** can misread some English words.
- **Typed Urdu PDFs need OCR** because their text layers are scrambled; a DOCX of the same notes is exact and instant.
- **Code in typed files is read as normal text.** Symbol-by-symbol reading applies to handwritten and scanned pages.
- **Spoken questions are English only** (`faster-whisper base.en`). Urdu questions are typed for now.
- **The offline Urdu voice** is clear but below cloud voices such as Azure ur-PK, and some English words inside Urdu
  can be mispronounced until they are added to the lexicon in `urdu_translit.py`.
- **The question router is regex-based.** Fast, free and predictable, but only as good as the phrasings it
  anticipates.
- **Still open from the original platform:** cover, credits and Contents pages are read before chapter 1; topic titles
  from noisy PDFs can contain noise; only teachers create audiobooks; "where am I" only answers "Fetching your current
  position" (avoid it in the demo); notification WebSocket error in the console; no dependency lock file.
- **Licence check before sale:** the English Piper voice `en_US-lessac-medium` may carry a non-commercial dataset
  licence.

---

## Roadmap

- **Spoken Urdu questions:** multilingual Whisper (`small`, or `medium` for better Urdu at more RAM) with Urdu
  detection. Built and tested in code, parked.
- **Faster reading with the same model:** run Ollama for Windows on the Intel Iris Xe graphics (Vulkan), match CPU
  threads to physical cores, test 1024 px images with a side-by-side word check, OpenVINO. The benchmark tool is ready.
- **Urdu handwriting:** optional cloud model behind an admin switch, off by default.
- **Better Urdu voice:** side-by-side test against Indic Parler-TTS; record a voice artist (5-10 hours) and fine-tune our
  own Matcha voice; optional cloud voice (Azure ur-PK, Uplift AI).
- **Summaries:** chapter and page-range summaries, built by our project partner and plugged in through
  `{document_id, page_from, page_to, text, language} → {summary_text}`.
- **Smarter Q&A:** rank problems by difficulty ("which problem should I try next?"), search across every book in a class.
- **Student uploads:** students add their own notes or request audio for a class file, with "generate this chapter
  first".
- **Books:** skip pages before the first chapter; a real "where am I" answer.
- **Security hardening** of the whole LMS.
- **Azure deployment** with the AI services.

---

## Deploying to Azure

| Component | Azure service |
|---|---|
| Images | Azure Container Registry |
| API | Container Apps, external ingress on port 8000 |
| Celery worker | Second Container App, no ingress, same image |
| AI engine | Ollama container with enough CPU and RAM, or a GPU VM |
| Database | PostgreSQL Flexible Server |
| Redis | Azure Managed Redis (TLS) |
| Uploads + audio | Azure Files share mounted into API and worker |
| Frontend | Static Web Apps or an nginx container |
| Secrets | Key Vault / Container Apps secrets |

Things that bite if forgotten: allow `PG_TRGM` **and** `VECTOR` in `azure.extensions` before migrations; run
`alembic upgrade head` once; use `rediss://` URLs and keep the long visibility timeout; mount the same Azure Files share
for `STORAGE_DIR` and `AUDIOBOOK_AUDIO_DIR` in both apps with matching UID/GID; set `DATABASE_URL`, `REDIS_URL`,
`CELERY_BROKER_URL`, `OLLAMA_BASE_URL`, a strong `SECRET_KEY` and `CORS_ORIGINS`; size the worker at 2 vCPU / 4 GB and
Ollama at about 8 GB RAM, with persistent model caches; serve the frontend over HTTPS for the microphone.
Full guide: [`docs/DEPLOY-AZURE.md`](docs/DEPLOY-AZURE.md).

---

## Git workflow

| Branch | Purpose |
|---|---|
| `feature-fullstack-ai` | Main working app (default branch); upgrades merged here |
| `feature/notes-ocr-rag` | AI upgrades: handwriting, voice Q&A, Urdu |
| `feature-Backend`, `feature-frontend`, `development` | Earlier separate backend and frontend work |

New work goes on its own branch and comes in by pull request, so the working app never breaks. Before committing,
`git status` must show no `.env`, `storage/`, `*.mp3`, `physics_audio/` or helper scripts.

---

## Credits

Built by **Aima Arshad** and **Mahnoor Paracha**.

- Urdu voice: [AhsanTalal/urdu-matcha-tts](https://huggingface.co/AhsanTalal/urdu-matcha-tts) (Apache 2.0), trained on
  UrduSpeech from **AI4Bharat** (CC-BY 4.0); vocoder [BSC-LT/vocos-mel-22khz](https://huggingface.co/BSC-LT/vocos-mel-22khz) (Apache 2.0)
- [Qwen3-VL](https://ollama.com/library/qwen3-vl), [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small),
  [Piper](https://github.com/rhasspy/piper), [faster-whisper](https://github.com/SYSTRAN/faster-whisper),
  [Tesseract](https://github.com/tesseract-ocr/tesseract), [pgvector](https://github.com/pgvector/pgvector)
- Project background for the viva: [`docs/viva-notes.md`](docs/viva-notes.md)
