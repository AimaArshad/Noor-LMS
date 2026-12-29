# Noor LMS — Viva Notes

> Everything you need for tomorrow: the project in one minute, the frontend in detail,
> the decisions behind it, and the questions examiners actually ask.
> File paths are relative to the repo root (`frontend/src/...`) so you can open them live.

---

## 1. The project in 30 seconds

**Noor LMS is a Google-Classroom-style learning platform with a Blind Mode built for visually
impaired students.** Teachers run classes, post announcements, assignments, materials and
quizzes. Students join with a code, submit work, take quizzes and follow their grades.

The part that makes it different: a blind student can **hear the interface**, **control it by
voice**, and **listen to their class material as an audiobook** — a PDF/DOCX/TXT uploaded by the
teacher is turned into chapter-organised MP3s by an offline text-to-speech pipeline, and the
student can say *"play biology first year"*, *"next chapter"*, *"forward"*, *"faster"*, *"pause"*.

One sentence if you are nervous: **"It is a normal LMS plus a voice-first accessibility layer that
turns reading material into audio."**

---

## 2. The problem

- LMS platforms are visual: colour, layout, badges, drag targets. A screen reader gets fragments,
  not the meaning.
- Blind students in Pakistan often depend on someone reading material aloud, or on expensive
  assistive software and English-only cloud services.
- Existing LMSs assume constant internet and paid APIs.

So the goal was: **the same LMS for everyone, usable end-to-end without sight, offline and free.**

---

## 3. Users and what they can do

| Role | Main abilities |
|---|---|
| **Student** | Join a class by code, read the stream, open materials, submit assignments (text + file), take quizzes (one attempt, timed), see grades, To-Do, notifications, audiobook library + player |
| **Teacher** | Create/archive a class, post announcements, create assignments and grade submissions, upload materials, build quizzes, see the class gradebook, upload class files and turn them into audiobooks |
| **Admin** | User administration screen (`/admin`) |

**Blind Mode is not a separate app.** It is a per-account setting (`A11y` toggle in the header)
stored on the server, so it follows the student to any device.

---

## 4. The Blind Mode idea — three layers

1. **The interface speaks (TTS).** Page changes, action results and errors are announced through an
   `aria-live` region and spoken aloud. Browser speech synthesis is used first; if it fails, the
   backend's Piper voice returns an MP3.
2. **The interface listens (STT).** Press `V` or the microphone: push-to-talk, never always-on.
   Chrome's SpeechRecognition is used first; if the browser does not support it, the mic records
   with `MediaRecorder` and sends the audio to the backend (faster-whisper).
3. **Class material becomes audio (audiobooks).** Teacher uploads → worker extracts chapters/topics
   → splits into 800–1500-character segments → Piper synthesises each segment to MP3 → student plays
   it with chapter navigation, 30-second skips, speed control, resume, and voice commands.

---

## 5. Architecture (one slide in your head)

```
Browser (React 19 + Vite)
   │  REST /api/v1  (JWT access + refresh)      WebSocket /ws/notifications
   ▼
FastAPI (async)  ──────────────►  PostgreSQL 16   (users, classes, work, grades, audiobooks)
   │                                   ▲
   ├── Redis  (cache, rate limit, Celery broker)
   │
   └── Celery worker  ──►  Piper TTS  ──►  MP3 segments on disk
                           faster-whisper (STT fallback)
```

| Layer | Choice | Why |
|---|---|---|
| UI | React 19 + TypeScript + Vite | Component model, typed API, fast dev server |
| Styling | Tailwind CSS v4 + small Radix-based UI kit | Consistent tokens, accessible primitives, no heavy component library |
| Server state | TanStack Query | Caching, background refetch, polling for audiobook builds |
| Client state | Zustand (auth only) | Tiny, no boilerplate; everything else is server state |
| Routing | React Router 6 (v7 flags) | Nested layouts, guards, route-level code structure |
| Forms | react-hook-form + Zod | Validation shared with tests, no re-render per keystroke |
| API types | `openapi-typescript` generated from FastAPI | Frontend and backend cannot drift |
| Tests | Vitest + Testing Library, Playwright + axe | Logic tests fast, real browser for a11y and smoke |

---

## 6. The frontend, in detail

### 6.1 How the code is organised

```
frontend/src/
  api/          axios client, auth calls, WebSocket, error mapping, generated types
  components/   layout (TopNav, AppLayout, ClassroomLayout), ui kit, common (dialogs, alerts), voice
  features/     one folder per domain: classrooms, announcements, assignments, materials,
                quizzes, grades, comments, notifications, todo, audiobooks, files
  pages/        route screens; pages/classroom/* for the class tabs
  routes/       router + guards (ProtectedRoute, GuestRoute, RoleRoute)
  store/        Zustand auth store
  voice/        VoiceProvider, useSpeak, useSpeechRecognition, voiceClient
  hooks/, lib/  small shared hooks and helpers
```

**Rule we followed:** a feature owns its `api.ts`, `hooks.ts`, `schemas.ts` and `components/`.
Pages only compose. That is why the codebase stays readable at 150+ files.

### 6.2 Routing and guards

All routes live in `routes/index.tsx`:

- `/login`, `/register` behind `GuestRoute` (a signed-in user is redirected away).
- Everything else behind `ProtectedRoute`, which **waits for `hydrated`** before deciding — this
  avoids the classic "flash of login page" on refresh.
- `/admin` behind `RoleRoute roles={["admin"]}`.
- `/classes/:classroomId` uses `ClassroomLayout` (header + tabs) with nested routes: stream,
  classwork, audiobooks, people, grades, assignment, material, quiz builder, quiz.
- Legacy links `/classrooms/:id/*` redirect, so old bookmarks do not break.

Role checks in the UI are **cosmetic**. The backend enforces every permission; the UI only avoids
showing buttons that would 403.

### 6.3 Authentication and session (a favourite viva question)

Files: `store/auth.ts`, `api/client.ts`, `api/auth.ts`, `routes/ProtectedRoute.tsx`

- Login returns an **access token (15 min)** and a **refresh token (7 days)**.
- Tokens are persisted in `localStorage` under `noorlms.auth.v1`; the user object is fetched from
  `/auth/me`, and nothing is stored if that call fails.
- On startup, `hydrate()` restores the session: call `/auth/me`; if it is a 401, refresh once, save
  the new pair, retry; on any other error keep the tokens so a network blip does not log the user out.
- The Axios **request interceptor** attaches `Authorization: Bearer …`.
- The **response interceptor** catches a 401, refreshes, and retries the original request **once**
  (`_retry` flag prevents loops).
- **Refresh is single-flight.** The backend rotates refresh tokens (the old one is revoked), so two
  parallel refreshes would make the second fail and log the user out. A module-level `inflight`
  promise means every caller shares one refresh.
- **Cross-tab sync:** a `storage` listener keeps other tabs consistent after login/logout/rotation.
- Logout clears local state **first** (the UI must not wait for the network), then revokes the
  refresh token server-side, and clears the TanStack Query cache so the next user never sees stale data.

**Trade-off to admit:** `localStorage` is readable by any script, so XSS could steal tokens. We keep
the app free of `dangerouslySetInnerHTML` and third-party scripts; the hardening step would be an
httpOnly refresh cookie. Saying this out loud shows you understand the risk.

### 6.4 Data fetching

Files: `features/*/hooks.ts`, `api/client.ts`, `lib/queryClient.ts`

- One Axios instance for the whole app (auth + refresh + 30 s timeout).
- Each feature exposes hooks like `useClassroom`, `useAnnouncements`, `useAudiobooks`,
  `useQuiz`, built on TanStack Query.
- Mutations **invalidate** the affected queries instead of manually editing caches — fewer bugs.
- **Polling only where it is needed:** an audiobook list refetches every 10 s while any book is
  `queued`/`extracting`/`synthesizing`, and stops once everything is `ready`/`failed`.
- API types are generated from the backend OpenAPI schema (`npm run gen:api`), so a renamed field
  breaks the build, not the demo.
- Errors go through `api/errors.ts` (`getStatus`, `getErrorMessage`) and render in `ErrorAlert`,
  so a 403 reads "You do not have access" instead of "Request failed with status code 403".

### 6.5 Forms and validation

- `react-hook-form` + `zod` for login, register, class create/join, announcements, assignments,
  materials, quiz builder, submissions.
- Zod schemas live in the feature (`features/quizzes/schemas.ts`,
  `features/assignments/schemas.ts`) and are **unit-tested** — e.g. a quiz must have a title, at
  least one question, and every question needs a correct option.
- Shared field components (`TextField`, `TextAreaField`, `FileDropzone`) keep labels, `aria-invalid`,
  error text and `aria-describedby` consistent everywhere.

### 6.6 Screens built

| Screen | What it does | Interesting part |
|---|---|---|
| Login / Register | Email + password, role on register | Guest-only guard, inline field errors, password rules |
| Home | Dashboard cards: classes, due work, recent activity | Role-aware content |
| Classes | List, create (teacher), join by code (student) | Join code copied to clipboard; result announced |
| Class · Stream | Announcements + comments | Composer for teachers, comment drawer, live updates |
| Class · Classwork | Assignments, materials, quizzes in one list | Role-based actions, empty states |
| Class · People | Teachers and students | Teacher can see join code |
| Class · Grades | Student view / teacher gradebook | Two different tables from one route |
| Assignment | Detail, submit (text/file), submissions table, grading | Status badges, file attachments, confirm dialogs |
| Quiz builder | Questions, options, marks, time limit, retake policy | Dynamic form arrays, validation |
| Quiz taking | One question at a time, timer, autosave, submit | Server deadline + clock skew, one attempt |
| To-Do | Derived list of unsubmitted work | Grouped by urgency (`features/todo/grouping.ts`) |
| Notifications | Bell + list | WebSocket, unread count |
| Profile | Name, role, accessibility settings | Voice/speed preferences |
| Admin | User list | Admin-only route |
| Audiobooks (library) | All books the user can open | Status badges, polling, voice entry point |
| Audiobook player | Playback, chapters, speed, resume | Custom segment player + voice commands |

### 6.7 Voice / Blind Mode — how it actually works

**`voice/VoiceProvider.tsx`** is the brain. It:

1. Loads accessibility settings from `GET /users/me/accessibility` and exposes
   `accessibilityMode` + `setAccessibilityMode`, which `PATCH`es `stt_enabled` so the setting is
   **per account, server-side**.
2. Creates the TTS and STT hooks and an always-present visually hidden
   `<div role="status" aria-live="polite">`.
3. Announces through **both** channels: `speak(text)` and the live region. Sighted users hear it,
   screen-reader users get it in their own voice.
4. Registers command handlers (`onCommand`) so any component can react to a resolved command.
5. Resolves a transcript in this order: **local navigation first** (`resolveNavigation` in
   `features/audiobooks/voiceNavigation.ts` — "go home", "open my classes", "open audiobooks",
   "play <book>"), then the **backend** (`POST /voice/command`), which returns
   `{ intent, action, target, speech }`.
6. Speaks the reply, then notifies handlers.

**`voice/useSpeak.ts`** — speech out:

- Primary: `window.speechSynthesis` with `lang="en-US"`, cancelling the previous utterance first.
- On a real synthesis error (not `canceled`/`interrupted`) it falls back to
  `POST /accessibility/tts` and plays the returned MP3 through **one shared `<audio>` element**.
- That "ignore canceled/interrupted" rule is the fix for a bug we hit: cancelling an utterance fired
  `onerror`, which replayed the old sentence through the server voice → **two voices at once**.

**`voice/useSpeechRecognition.ts`** — speech in:

- Native `SpeechRecognition`/`webkitSpeechRecognition` when available (Chrome).
- Otherwise `getUserMedia` + `MediaRecorder`, then `POST /voice/transcribe` (multipart, 60 s
  timeout) and faster-whisper on the server.
- Tracks stop all microphone tracks so the recording indicator goes away.

**`components/voice/MicButton.tsx`** — fixed bottom-right, `aria-pressed` reflects listening,
`V` starts/stops (ignored while typing in inputs), visible focus ring.

**`components/voice/AccessibilityToggle.tsx`** — header button, `aria-pressed`, label changes
between "Enable accessibility mode" and "Accessibility mode on — click to disable".

**`features/audiobooks/AudiobookVoiceRouter.tsx`** — mounted once inside the provider, so voice
navigation works on every page. It reads `intent`/`target` and navigates with the router object;
"play <book>" opens the player and passes the pending command through router state.

**The command grammar is deliberately small.** Constraining what can be recognised is what makes it
safe: misheard input gets a spoken "not found" instead of a random action. Every voice action also
has a keyboard equivalent.

### 6.8 The audiobook player

Files: `pages/AudiobookPlayerPage.tsx`, `features/audiobooks/usePlayer.ts`,
`features/audiobooks/playerLogic.ts`

- Segment MP3s need the auth header, so they cannot be plain `<audio src>`. `usePlayer` fetches each
  segment through the Axios client as a **Blob**, makes an object URL, and plays it in one `<audio>`
  element.
- The book is a **timeline**: all segment durations laid end to end. `locate()` maps a global
  position to (segment index, offset) with binary search, so **±30 s skips cross segment
  boundaries** correctly.
- `buildTimeline`, `locate`, `buildOutline`, `chapterIndexForSeq`, `commandToAction` are **pure
  functions** in `playerLogic.ts` — that is why they are unit-tested without a browser.
- **Prefetch:** the next segment is downloaded while the current one plays; the cache is trimmed to
  the current + next segment so memory stays flat on a long book.
- **Progressive playback:** if a segment is not synthesised yet, the player waits, refetches the
  manifest every 5 s, and starts when it becomes ready. A failed book stops with a message.
- **Progress** is saved every 10 s (`segment_seq`, `offset_ms`) and restored on the next visit.
- Controls: Space play/pause, ←/→ 30 s, `[`/`]` speed (0.75×–2×), `N`/`P` chapter, `V` voice.
- Voice commands inside a book: play, pause, stop, resume, forward, backward, faster, slower,
  next/previous chapter, go to chapter/topic/page.

### 6.9 Quiz experience (security question)

- The backend owns the deadline. The frontend receives `expires_at` **and** `skewMs`
  (server clock − device clock), so changing the laptop clock does not buy extra time.
- `QuizTimer` ticks every second but **only announces at thresholds** (5 min, 1 min, 30 s, time up),
  not every second — a screen reader would otherwise be unusable.
- Answers are kept in `sessionStorage` per attempt, so a refresh does not lose work; the backend
  still enforces one attempt and grades on submit.
- Submission is explicit, with a confirm dialog; after the deadline the client auto-submits.

### 6.10 Notifications

`api/ws.ts` + `features/notifications/useNotificationSocket.ts`: one WebSocket per signed-in tab,
mounted in `AppLayout`. The bell shows unread state and the list; the socket is optional — if it
fails, the rest of the app keeps working (we say this instead of hiding it).

### 6.11 Accessibility work (beyond Blind Mode)

- **Skip link** to `#main-content` in `AppLayout`, visible on focus.
- **Real landmarks and heading order**; one `<h1>` per page; `useDocumentTitle` sets
  `"<page> — Noor LMS"` so navigation is announced.
- **Live regions**: `Announcer` for results that have no visible counterpart (class created, joined),
  `role="status"` for loading, `role="alert"` for errors.
- **Focus management**: Radix dialogs trap focus and return it; `ConfirmDialog` deliberately focuses
  **Cancel** (the safe choice), never the destructive button.
- **Keyboard parity**: every action reachable by keyboard, visible `focus-visible` rings, `aria-current`
  on the active tab, `aria-pressed` on toggles.
- **Colour is never the only signal**: status badges have text, not just red/green.
- **Reduced motion**: `@media (prefers-reduced-motion: reduce)` disables animations in `index.css`.
- **Contrast**: colour tokens chosen so text passes AA on the brand gradient (comment in `index.css`).

### 6.12 Testing and CI

- **38 Vitest tests** (`npm test`), focused on logic that is easy to get wrong: player timeline and
  voice-command mapping, voice navigation matching, quiz/assignment schemas, To-Do grouping, error
  mapping, file helpers, formatting, speech hooks.
- **Playwright e2e**: smoke (public pages, redirects), authenticated flows, and an **axe** spec that
  fails on serious/critical WCAG 2.0/2.1 A/AA violations on the public pages.
- **GitHub Actions** (`.github/workflows/ci.yml`): backend job (Postgres + Redis services,
  `alembic upgrade head`, `alembic check`, 429 pytest tests) and a frontend job (lint, unit tests,
  `tsc -b` + build).
- `npm run build` runs `tsc -b` first, so type errors fail the build — no "works on my machine".

---

## 7. Frontend decisions and trade-offs (say these confidently)

| Decision | Why | Cost / what I would change |
|---|---|---|
| TanStack Query for server state | Caching, polling, invalidation for free; no hand-written loading flags | A little boilerplate per feature |
| Zustand only for auth | Server state does not belong in a global store | — |
| Generated API types | Backend changes break the build instead of the demo | Must re-run `gen:api` |
| Browser TTS/STT first, server fallback | Instant, free, works offline; server path is slower | Chrome-first; Firefox/Edge use Whisper |
| Segment blobs instead of `<audio src>` | Audio endpoint needs the JWT | More memory work: prefetch + trim |
| localStorage tokens | Simple, survives reload, works with the refresh interceptor | XSS risk; httpOnly cookie is the hardening step |
| Polling for audiobook status | Build takes minutes; WebSocket would need worker→API events | 10 s delay at worst |
| Pure logic in separate files | Testable without a DOM; the player is the riskiest code | Slightly more files |

---

## 8. Numbers worth remembering

- **152** TypeScript/TSX files in `frontend/src`, about **17,400** lines.
- **38** frontend unit tests, **429** backend tests (**467** total).
- **11** feature modules, **20+** routes, **3** roles.
- Audiobook segments: **800–1500 characters**, MP3, chapter + topic structure.
- Progress saved every **10 s**; player speed **0.75×–2×**; skip **30 s**; build poll **5 s**
  (player) / **10 s** (list).
- Access token **15 min**, refresh **7 days**; uploads up to **25 MB**.

---

## 9. Demo script (5 minutes, if they ask)

1. Log in as **teacher** → create/open a class → **Audiobooks** tab → upload a 1–2 page TXT/PDF.
   Status goes Queued → Extracting → Synthesizing → Ready (about a minute for a short file).
2. Log in as **student** → top nav **Audiobooks** → press **Play**.
3. Turn on **A11y** (header) → press **V** → say *"play biology first year"* → *"next chapter"* →
   *"faster"* → *"pause"*.
4. Reload the page → show the position was restored.
5. Open DevTools → **Lighthouse/Accessibility** or run `npx playwright test e2e/a11y.spec.ts`.

**Fallback if the mic fails:** use the keyboard (`Space`, arrows, `[`/`]`, `N`/`P`) and say
"the same commands exist as keys". If the network is down, show the recorded screenshots in
`docs/presentation/screenshots/`.

---

## 10. Likely viva questions — and answers

**Q1. What is Noor LMS in one line?**
A Classroom-style LMS with an accessibility layer: the UI speaks, listens to voice commands, and
turns class documents into chapter-organised audiobooks.

**Q2. Why not just use an existing LMS?**
Existing LMSs are visual-first and their accessibility stops at "screen-reader compatible". We needed
the *content* to become audio, offline and free, and voice control over the player — that is the gap.

**Q3. What exactly is Blind Mode?**
A per-account mode stored on the server (`stt_enabled` in accessibility settings) that enables spoken
announcements, push-to-talk voice commands, and audiobook playback. It is a layer over the normal
app, not a separate app.

**Q4. Walk me through a voice command.**
Mic/`V` → transcript (browser SpeechRecognition or server Whisper) → local navigation matcher first
("open audiobooks", "play <book>") → otherwise `POST /voice/command` with the transcript and optional
audiobook id → backend returns `{intent, action, target, speech}` → we speak the reply, announce it in
the live region, and route/act on the target.

**Q5. What if the browser has no speech recognition?**
`useSpeechRecognition` records with `MediaRecorder` and posts to `/voice/transcribe`; faster-whisper
runs on the backend. Chrome uses the native API because it is faster and free.

**Q6. What if speech synthesis fails?**
`useSpeak` falls back to `POST /accessibility/tts` (Piper) and plays the MP3. We ignore
`canceled`/`interrupted` errors, otherwise cancelling an utterance would replay the previous sentence
and you would hear two voices.

**Q7. How is the audio generated?**
Celery worker: extract structure (PDF bookmarks/chapter openers/headings, DOCX headings, TXT
`Chapter N`) → split into 800–1500-character segments that never cross page or heading boundaries →
Piper synthesises each to MP3 → ffmpeg encodes → the API serves a manifest and segment audio with
HTTP Range support. Segments become playable while the rest is still building.

**Q8. Why Piper and not Google/Azure TTS?**
Offline, free, no API key, no student data leaving the machine. The cost is a less expressive voice
and CPU time (a 186-page book is about 80 minutes of processing).

**Q9. How do you skip 30 seconds across segments?**
All segment durations form one timeline. `locate()` binary-searches the global position to
(segment, offset); if the target is in another segment we load that segment and seek inside it.

**Q10. Why fetch audio as blobs?**
The segment endpoint requires the Authorization header, and `<audio src>` cannot send headers. So we
fetch with Axios, create an object URL, and revoke it when done. We prefetch the next segment and
trim the cache to keep memory flat.

**Q11. How does the session stay alive?**
15-minute access token + 7-day refresh token. The Axios response interceptor refreshes on a 401 and
retries once. Refresh is **single-flight** because the backend rotates refresh tokens — parallel
refreshes would invalidate each other and log the user out.

**Q12. Where are tokens stored? Is that safe?**
`localStorage`. It is convenient and survives reloads, but readable by scripts, so XSS could steal
them. We avoid `dangerouslySetInnerHTML` and third-party scripts; the proper fix is an httpOnly
refresh cookie plus a short-lived access token in memory.

**Q13. How is the quiz timer not cheatable?**
The deadline comes from the server (`expires_at`) and we correct for device clock skew. The server
enforces the deadline and one attempt when answers are submitted; the client timer is only UX.
Answers are autosaved in `sessionStorage` so a refresh does not lose them.

**Q14. How did you make it accessible, not just "works with a screen reader"?**
Skip link, one `<h1>`, document title per route, live regions for results/errors, focus trapped in
dialogs and returned to the trigger, Cancel focused in destructive dialogs, keyboard parity for every
action, `aria-current`/`aria-pressed`, text labels alongside colour, reduced-motion support, and an
axe test in CI that fails on serious/critical issues.

**Q15. Why TanStack Query and not Redux?**
Most state is server state: lists, details, mutations. Query gives caching, refetching, polling and
invalidation without writing reducers. Redux would be extra ceremony for the same result. Zustand
covers the only real client state — the session.

**Q16. How do roles work?**
Backend enforces permissions on every endpoint. The frontend has `RoleRoute` and role-aware buttons
only to avoid dead ends; hiding a button is not security.

**Q17. What happens if two tabs are open?**
The auth store listens to the `storage` event: a logout in one tab clears the others; a token
rotation updates them; a login in another tab hydrates the user.

**Q18. How do you handle errors and loading?**
Shared `AsyncList`/`Spinner`/`ErrorAlert`/`StatusMessage` components; `getErrorMessage` maps status
codes to human sentences; skeletons/spinners keep layout stable; empty states are explicit ("No
audiobooks yet").

**Q19. What was the hardest bug?**
Two candidates: (a) the double-voice bug — cancelling an utterance fired `onerror`, which triggered
the server TTS fallback, so the old sentence played again; fixed by ignoring `canceled`/`interrupted`
and using one shared audio element. (b) The refresh race — parallel 401s each tried to refresh a
rotating token and logged the user out; fixed with a single-flight promise.

**Q20. What is not finished?**
Scanned PDFs need OCR (marked "Needs OCR"); English only; no Urdu/mixed-language speech; students
cannot request audio for a file (teachers only); no per-student gradebook analytics; mobile app and
true offline mode are future work; stale-build recovery exists but could be more automatic.

**Q21. If you had one more month?**
OCR + language detection, student-requested chapter generation, a real httpOnly-cookie auth flow,
audio caching in a service worker for offline listening, and end-to-end tests for the authenticated
flows.

**Q22. How would this scale?**
Frontend is static (CDN / Static Web Apps). API is stateless behind a load balancer. Move audio to
object storage + signed URLs (then the blob workaround disappears), scale Celery workers
horizontally, and keep Postgres/Redis managed.

---

## 11. If they ask "show me the code"

| They ask about | Open this |
|---|---|
| Routing / guards | `frontend/src/routes/index.tsx`, `ProtectedRoute.tsx` |
| Auth + refresh | `frontend/src/api/client.ts`, `store/auth.ts` |
| Voice layer | `frontend/src/voice/VoiceProvider.tsx`, `useSpeak.ts`, `useSpeechRecognition.ts` |
| Mic / A11y toggle | `frontend/src/components/voice/MicButton.tsx`, `AccessibilityToggle.tsx` |
| Audiobook player | `frontend/src/features/audiobooks/usePlayer.ts`, `playerLogic.ts` |
| Voice navigation | `frontend/src/features/audiobooks/voiceNavigation.ts`, `AudiobookVoiceRouter.tsx` |
| Quiz timer | `frontend/src/features/quizzes/components/QuizTimer.tsx` |
| Accessibility | `AppLayout.tsx`, `components/common/Announcer.tsx`, `ConfirmDialog.tsx`, `index.css` |
| Tests / CI | `frontend/src/**/*.test.ts`, `frontend/e2e/*.spec.ts`, `.github/workflows/ci.yml` |

---

## 12. Cheat sheet — five sentences to memorise

1. **"Noor LMS is a Classroom-style LMS where blind students can hear the interface, control it by
   voice, and listen to class material as chapter-organised audio."**
2. **"The frontend is React 19 + TypeScript + Vite, with TanStack Query for server state, Zustand for
   the session, and generated API types so the client cannot drift from FastAPI."**
3. **"Blind Mode is a server-side per-account setting: speech out via Web Speech with a Piper
   fallback, speech in via Chrome recognition with a Whisper fallback, and an audiobook player built
   on a segment timeline."**
4. **"The player fetches authenticated MP3 segments as blobs, prefetches the next one, saves progress
   every 10 seconds, and supports both keyboard and voice control."**
5. **"We tested the risky logic with 38 unit tests, added axe checks and smoke tests in Playwright,
   and run everything in GitHub Actions."**
