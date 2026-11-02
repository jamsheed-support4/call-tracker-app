# Call Tracker — Project Guide

Employee call-tracking system for a sales team. An Android app on each
salesperson's phone captures call logs + recordings and syncs them to a
backend; an admin dashboard shows all calls, plays recordings, and manages
agents.

## Repository layout

This repo (`call-tracker`) holds two of the three parts:

- `call-tracker-backend/` — FastAPI backend (Python). Deployed on **Render**.
- `frontend/` — Next.js admin dashboard (TypeScript, App Router, Tailwind).
  Deployed on **Vercel**. Note: it has **no `src/` folder** — code lives in
  `frontend/app/` and `frontend/lib/`. The `@/` import alias maps to the
  frontend root (`"@/*": ["./*"]`).

The **Android app** (Kotlin, Jetpack Compose) is a **separate** Android Studio
project (package `com.example.calltrackerpoc`), not in this repo. Key files:
`MainActivity.kt`, `LoginScreen.kt`, `ApiClient.kt` (all networking + the
`BASE_URL`), `CallLogReader.kt`, `RecordingFinder.kt`, `SyncWorker.kt`,
`SyncScheduler.kt`.

## Tech stack

- Backend: FastAPI, SQLAlchemy, PostgreSQL (Render managed), `boto3` for
  S3-compatible storage, `passlib[bcrypt]` + `python-jose` for auth.
- Storage: recordings live in **Supabase Storage** via its S3-compatible API
  (not on the server disk — the server disk is ephemeral). Config comes from
  env vars (`S3_ENDPOINT_URL`, `S3_REGION`, `S3_ACCESS_KEY_ID`,
  `S3_SECRET_ACCESS_KEY`, `S3_BUCKET`). The storage layer is in `storage.py`
  and is intentionally swappable — moving to Cloudflare R2 later = change
  those env values only, no code change.
- Frontend: Next.js + Tailwind. API base URL comes from
  `NEXT_PUBLIC_API_URL` (set on Vercel), falling back to localhost.
- DB connection uses the `postgresql+psycopg2://` driver prefix.

## How key things work (don't reinvent these)

- **Auth:** one `/auth/login` endpoint for both admins and agents; behaviour
  differs by `role` ("admin" | "agent"). JWT tokens. `get_current_user`
  rejects users whose `is_active` is false — **this is the revocation
  mechanism** (disabling an agent instantly cuts off their phone).
  `require_admin` guards all admin endpoints.
- **Sync:** the app sends calls to `POST /calls/batch`. Duplicate-proofing is a
  DB unique constraint `uq_device_call` on `(device_id, client_call_id)` plus
  `on_conflict_do_nothing` — the app can resend safely. The app tracks a
  **watermark** (`last_synced_id`) and only reads calls newer than it;
  `CallLogReader.DEFAULT_LIMIT` caps a single read.
- **Recordings:** uploaded via `POST /recordings/upload` to Supabase; the DB
  stores only the storage key, never the audio. Playback streams via
  `GET /admin/calls/{id}/recording`. "Upload-once": the batch response's
  `need_recording` list tells the app which recordings are still missing.
- **Agent attribution:** `/calls/batch` attributes calls to the
  authenticated user (`user.id` from the token), ignoring any user_id in the
  body — tamper-proof. One device per user (reused on re-register).
- **Agent management:** admin can create / edit / enable-disable / delete
  agents. Delete is **blocked if the agent has calls** (returns 400) — use
  disable to keep history. `GET /admin/agents` includes a `call_count`.

## Guardrails — do NOT change unless the task explicitly asks

- The `/auth/login` logic, password hashing, and the `is_active` revocation
  check.
- The sync logic, the watermark, and the `uq_device_call` duplicate-proofing.
- Recording upload/storage and the swappable `storage.py` design.
- `/admin/calls`, `/admin/stats`, agent management endpoints and their
  `require_admin` protection.
- `models.py` schema, unless the task is a deliberate schema change.
- The Vercel/Render env-var based config (don't hardcode URLs or secrets).

Never commit secrets. `.env` files and `venv/` are gitignored and must stay
that way.

## Running locally

- Backend: from `call-tracker-backend`, activate venv, then
  `uvicorn main:app --reload --host 0.0.0.0`. API docs at `/docs`.
- Frontend: from `frontend`, `npm run dev` (http://localhost:3000).
- Deploys are automatic on `git push` (Render for backend, Vercel for
  frontend).

## Known production TODO (context, not current tasks)

- `DEFAULT_LIMIT` in the Android app is set low (testing) — set to ~200 for
  production.
- Agent app tokens being made long-lived / "log in once" (in progress);
  admin tokens stay short (~12h).
- Move storage from Supabase (1 GB free) to Cloudflare R2 / company storage
  for full-team scale.
- Signed release APK, per-phone setup (permissions, auto-record, battery
  "unrestricted"), consent + data-retention policy before real rollout.
- Phase 2 features: call transcription (Groq/Whisper) + AI summaries
  (Gemini Flash).


## Git
- Commit and push directly to `main`. Don't create branches or pull requests unless I ask.
