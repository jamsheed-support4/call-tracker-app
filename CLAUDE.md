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

- Backend: FastAPI, SQLAlchemy, PostgreSQL on **Neon** (the `DATABASE_URL` Render uses), `boto3` for
  S3-compatible storage, `passlib[bcrypt]` + `python-jose` for auth.
- Storage: recordings live in **Supabase Storage** via its S3-compatible API
  (not on the server disk — the server disk is ephemeral). Config comes from
  env vars (`S3_ENDPOINT_URL`, `S3_REGION`, `S3_ACCESS_KEY_ID`,
  `S3_SECRET_ACCESS_KEY`, `S3_BUCKET`). The storage layer is `app/storage/`:
  a `StorageBackend` interface (`S3Storage`, `LocalStorage`), picked by
  `STORAGE_BACKEND` (`s3` default, `local` in docker-compose); services use only
  `get_storage()`. It is intentionally swappable — moving to Cloudflare R2 later = change
  those env values only, no code change.
- Frontend: Next.js + Tailwind. API base URL comes from
  `NEXT_PUBLIC_API_URL` (set on Vercel), falling back to localhost.
- DB connection uses the `postgresql+psycopg2://` driver prefix.
- Schema is managed by **Alembic** (`call-tracker-backend/alembic/`). The app
  never creates tables itself. `docker-entrypoint.sh` runs
  `alembic upgrade head` and then starts uvicorn. `alembic/env.py` reads
  `DATABASE_URL` from `app.core.config` and uses the models' metadata.
  `0001_baseline` reproduces the production schema exactly (column order,
  constraint and index names). Any schema change = edit the model **and** add a
  new migration (`alembic revision --autogenerate -m "..."`, then review it);
  `alembic check` must report no differences.
- **Running alembic on the host:** without `DATABASE_URL` set, the URL falls
  back to `.env`, which may hold the **production** URL. Set `DATABASE_URL` to a
  local DB first, or run it inside the container (`docker compose exec api alembic ...`).
  `alembic/env.py` refuses any non-local host (anything but localhost/127.0.0.1/
  ::1/db/host.docker.internal) unless `ALLOW_PROD_MIGRATIONS=1` is set.
- **Production is on Alembic** (stamped `0001_baseline` and upgraded on
  6 Nov 2026). Every deploy runs `alembic upgrade head` via
  `docker-entrypoint.sh` before uvicorn, so merging a migration to `main`
  applies it to production. Head on `main`: `0008_device_status`
  (`0009_whatsapp_audio_privacy` on the WhatsApp-privacy branch, not merged yet).

## How key things work (don't reinvent these)

- **Auth:** one `/auth/login` endpoint for both admins and agents; behaviour
  differs by `role` ("admin" | "agent"). JWT tokens. `get_current_user`
  rejects users whose `is_active` is false — **this is the revocation
  mechanism** (disabling an agent instantly cuts off their phone).
  `require_admin` guards all admin endpoints.
- **Sync:** the app sends calls to `POST /calls/batch`. Duplicate-proofing is a
  DB unique constraint `uq_device_call` on `(device_id, client_call_id)` plus
  `on_conflict_do_nothing` — the app can resend safely (see Devices for the
  resend guard across re-pairings). The app tracks a
  **watermark** (`last_synced_id`) and only reads calls newer than it;
  `CallLogReader.DEFAULT_LIMIT` (200) caps a single read, and each read is
  sent as one batch. The backend rejects batches over 2000 calls with a 422
  (`MAX_BATCH_CALLS` in `call_service.py`).
- **Recordings:** uploaded via `POST /recordings/upload` to Supabase; the DB
  stores only the storage key, never the audio. Playback streams via
  `GET /admin/calls/{id}/recording`. "Upload-once": the batch response's
  `need_recording` list tells the app which recordings are still missing.
  Audio is streamed (upload, AMR conversion via temp files, playback), never
  held whole in memory. Uploads over `MAX_UPLOAD_BYTES` (default 50,000,000,
  under Supabase's 50 MB per-file limit), as sent or after conversion, get a
  413 and the call is marked `too_large`: nothing is stored, and the call
  drops out of `/recordings/pending` and `need_recording` so the phone stops
  retrying (a later upload under the limit still succeeds).
- **WhatsApp room-audio privacy:** Cube ACR sometimes keeps recording after a
  WhatsApp call ends, so WhatsApp audio never reaches storage untrimmed
  (`app/services/audio_trim.py`, shared with `scripts/privacy_cleanup_whatsapp.py --trim`).
  Every upload of an answered call (incoming/outgoing, talk time), re-uploads
  included, is cut to 0 s .. `duration_sec` + 30 s (re-encoded to M4A unless
  already within that); a file that can't be trimmed gets a 503 and nothing is
  stored, counted in `calls.recording_trim_failures`; the 3rd failure
  (`MAX_TRIM_FAILURES`) marks the call withheld (reason "Couldn't trim
  recording") and returns 200, so the phone stops retrying. Unanswered calls (0 s, missed/rejected/blocked): the file is ignored
  (200, `status` "not_needed"). Cube-only calls: withheld (200, `status`
  "withheld", `recording_status` "withheld", reason "No confirmed call") unless
  `STORE_UNCONFIRMED_WHATSAPP_AUDIO` (default false). The upload size check
  (413) still runs on the file as sent. `recordings.source_duration_sec` /
  `stored_duration_sec` (migration 0009) hold the lengths; each upload logs
  call id, file length, stored length and seconds trimmed. A stored Cube
  recording moved by a merge is trimmed to the kept call after the commit
  (`whatsapp_merge.trim_merged`; on failure it is deleted and the call goes
  back to pending). Dashboard: "Recording withheld — call not confirmed"
  (no player). `/admin/health` issue `cube_kept_recording` ("Cube kept
  recording after call") when the active phone had an upload trimmed by more
  than 5 min, or withheld as "No confirmed call", in the last 7 days. Phone (cellular) recordings
  are unchanged.
- **WhatsApp duplicate merge:** apps up to v1.3.1 stored one answered
  WhatsApp call twice when the contact name had symbols ("0016/2118 X" vs
  Cube's "0016_2118 X"): the notification call plus a Cube-only fallback call
  (source 'cube', direction 'unknown') with the recording.
  `app/services/whatsapp_merge.py` merges them in `/calls/batch`, whichever
  arrives first: same device row, names equal by `core/contact_names.py`
  (same rules as the app's `ContactNames.key()`; phone-number names compare by
  digits), Cube file starting 15 s before to 2 min after the call (earlier
  = a rejected earlier attempt). Answered notification without a recording →
  it keeps its type/direction/duration, gets the recording, the Cube row is
  **deleted** and its key saved in `call_key_aliases` (a resend is skipped; its
  key stays in `need_recording_keys` while the kept call wants audio, and
  `/recordings/upload` resolves it, so old APKs keep working). Unanswered
  notification (missed / 0 s) → the Cube file is ringing if at most 90 s
  (`MAX_RINGING_SEC`; WhatsApp rings ~45 s): dropped with its recording,
  logged as "WhatsApp ringing dropped"; longer → kept (undecided), WARNING
  "long Cube recording on unanswered call". An empty Cube file (0 s or
  `not_needed`) is never merged: matching any call it's dropped ("WhatsApp
  empty Cube call dropped"); of several files matching one answered call the
  one with a recording, longest first, is merged.
  Answered match that already has a recording → kept (undecided).
  Cube file matching no call: under 5 s → dropped ("WhatsApp short Cube call
  dropped"), else it stays a Cube-only call.
  Existing pairs: `scripts/merge_whatsapp_duplicates.py`
  (dry run by default, `--apply` after a backup). `--drop-cube-call <call_id>`
  (repeatable) drops just those calls by hand, like a ringing drop (row +
  stored recording, WARNING "dropped by hand"); refused, with nothing
  dropped, unless every id is channel 'whatsapp' + source 'cube'.
- **WhatsApp group calls:** `/calls/batch` accepts optional `is_group` on
  WhatsApp calls (app v1.3.3+; missing = NULL = not reported; ignored on phone
  calls; a non-boolean is logged and ignored, never a 422), stored on
  `calls.is_group` and returned by `/admin/calls` and `/integrations/calls`.
  A merge keeps the notification call's `is_group`. The dashboard shows a
  "Group" tag next to the WhatsApp badge when it is true.
- **Agent attribution:** `/calls/batch` attributes calls to the
  authenticated user (`user.id` from the token), ignoring any user_id in the
  body — tamper-proof.
- **Devices:** one **active** device per agent. Every `/devices/connect`
  creates a new device row and sets `deactivated_at` on the previous one
  (partial unique index `uq_devices_user_active`); old rows stay and keep their
  calls. "Newest device wins": the old phone's token gets 401 "no longer the
  active device", and so does a batch naming a deactivated row. Resend guard:
  a call already stored on another of the user's rows with the same
  `client_call_id` **and** `started_at` is skipped (a re-paired phone resending).
  A WhatsApp call is skipped if the agent already has a WhatsApp call with the
  same `client_key` on another of their rows (any start time).
  Heartbeat, health "last sync" and `/recordings/pending` use only the active
  device; uploads still work for calls on old rows; call count and delete
  cover all rows. `/devices/register` (old app versions) reuses the active row.
- **Agent management:** admin can create / edit / enable-disable / delete
  agents. Delete is **blocked if the agent has calls** (returns 400) — use
  disable to keep history. `GET /admin/agents` includes a `call_count`.
- **Integration API:** read-only `/integrations/*` endpoints for the CRM and
  WorkPulse. Each client has its own key, sent in the `X-API-Key` header:
  `INTEGRATION_API_KEY` (CRM) and `WORKPULSE_INTEGRATION_API_KEY` (WorkPulse).
  Both are separate from admin/agent JWT auth: login tokens aren't accepted
  there, and the keys aren't accepted anywhere else. If neither key is set, the
  API returns 503. Every route also requires a scope
  (`require_integration_scope` in `app/api/deps.py`; who holds what is
  `IntegrationSettings.scopes` in `app/core/config.py`): the CRM holds all of
  them; WorkPulse holds `agents` and `calls`, plus `recordings`
  (`recording-url`) only when `WORKPULSE_RECORDING_ACCESS` is true. A missing
  scope is a 403, and a new route must declare one (a test checks).
  The one exception is `GET /integrations/recordings/{id}`, which takes a
  signed `?token=` instead of a key. Each link is signed with a key derived
  from the API key of the client it was issued to (CRM links have no `kid`
  header, WorkPulse's have `kid: workpulse`), so rotating a client's key kills
  only its links; WorkPulse's also stop when its recording access is turned
  off. `GET /integrations/agents` returns each agent's `employee_code`
  (`users.workpulse_employee_id`) and `created_at` (India time);
  `?employee_code=` finds one agent by code in any case (a malformed code is a
  422, an unknown one an empty list). The local dev keys are
  `local-dev-integration-key` and `local-dev-workpulse-key`.

- **Office hours & agent status:** `OFFICE_HOURS` (per-day JSON, Asia/Kolkata,
  Mon–Fri 09:45–18:00, Sat 09:45–15:30, Sun off), `TIMEZONE`,
  `OFFLINE_AFTER_MINUTES` (30) in `OfficeSettings` (`app/core/config.py`),
  validated at startup. `app/core/office_hours.py` is the only helper
  (`is_office_time`, `office_window`, `check_slots`; windows are [start, end)),
  and `app/core/clock.py` the only "now" (tests freeze it). "Last seen" = the
  active device's `last_synced_at`, stamped by `/sync/heartbeat`,
  `/calls/batch` and `/recordings/upload`. `/admin/health` computes status
  live: online / offline inside office hours, `off_hours` outside (never a
  problem), `never_synced`; plus per-agent `issues` (`app/services/health_issues.py`).
  **Office hours never block sync**: the sync endpoints accept data 24/7.
- **Status check & alerts:** APScheduler (`app/scheduler.py`, started in the
  FastAPI lifespan when `STATUS_CHECK_ENABLED`) runs
  `status_check_service.run_status_check` on every office-hours 30-minute slot
  and `run_end_of_day` at each office day's end, under a Postgres advisory
  lock; unique (agent_id, slot_at) stops duplicates. It opens/closes offline
  episodes and creates alerts only through `alert_service.create_alert` →
  `notify()` (in-dashboard only; plug email/WhatsApp in there). No alerts off
  hours; at most one open alert per agent and type. Thresholds:
  `ALERT_LONG_OFFLINE_MINUTES`, `ALERT_FREQUENT_OFFLINE_COUNT`.
  `POST /internal/jobs/status-check` (header `X-Internal-Job-Token` =
  `INTERNAL_JOB_TOKEN`; unset = 503) runs it for an external cron: in office
  hours it records the slot (a 200 no-op if already recorded); after office
  hours it runs the end-of-day close if anything from a finished office day is
  still open (`end_of_day_closed`), else does nothing (`outside_office_hours`).
  Cron (Asia/Kolkata): `15,45 9-17 * * 1-6`, `0 18 * * 1-5`, `30 15 * * 6`.
  Local token:
  `local-dev-job-token`. Admin API: `/admin/alerts*`,
  `/admin/agents/{id}/status-history`. `LATEST_APP_VERSION` drives the
  `app_outdated` issue (heartbeat now accepts `app_version`).
  Heartbeat also accepts `contacts_permission` (app v1.3.3+; stored on the
  device, missing = keep / NULL = unknown, invalid = ignored). `/admin/health`
  returns it per agent with a `contacts_permission_missing` issue when false;
  it never affects Online/Offline.
  Heartbeat also accepts `device_status` (app v1.3.3+): `app_version`,
  `app_build`, `android_version`, `sdk_int`, `manufacturer`, `model`,
  `permissions` (`{"<key>": bool}`, keys defined by the app; unknown keys
  stored as sent). Each field is parsed on its own (invalid = logged and
  ignored, never a 422; missing = keep). Stored on the active device
  (`app_version` / `android_version` / `model` reuse the pairing columns;
  new: `app_build`, `sdk_int`, `manufacturer`, `permissions` JSONB,
  `device_status_at`); its `app_version` wins over the top-level one, a
  reported `permissions` replaces the stored set, and `permissions.contacts`
  fills `contacts_permission`. `/admin/health` returns these per agent
  (`manufacturer` falls back to the pairing `brand`; `permissions` as a list
  of `{key, granted, label}`: known keys in label-map order, then unknown A–Z,
  since JSONB doesn't keep the app's order) plus `missing_permissions`
  (keys that are false; `notification_listener` only while
  `recording_sources.whatsapp_tracking` is true) and a `permissions_missing`
  issue (high for `call_log` / `all_files_access`, else medium;
  `cube_installed` false counts too, as Cube ACR is installed on almost every
  phone; contacts, and notification access when `notification_access_off`
  fired, aren't repeated). App 1.3.3 sends `call_log`, `contacts`,
  `all_files_access`, `battery_unrestricted`, `notification_listener`,
  `cube_installed`; the `phone_state` / `notifications` / `audio_files` labels
  are kept for later apps. The panel shows a not-counted key as "Off · not needed". Permission
  labels live only in `health_issues.PERMISSION_LABELS` (unknown key = the
  key); the dashboard uses the API's label, falling back to the key. The dashboard shows "App · Android · phone", the permissions
  (Granted / Missing / "Unknown (old app)") and "Update app" when the phone
  runs a version older than the newest any agent's phone reports. Never
  affects Online/Offline.

## Guardrails — do NOT change unless the task explicitly asks

- The `/auth/login` logic, password hashing, and the `is_active` revocation
  check.
- The sync logic, the watermark, and the `uq_device_call` duplicate-proofing.
- Recording upload/storage and the swappable `app/storage/` design.
- `/admin/calls`, `/admin/stats`, agent management endpoints and their
  `require_admin` protection.
- The models' schema (`app/models/`) and existing Alembic migrations, unless
  the task is a deliberate schema change (then add a new migration; never edit
  an applied one).
- The Vercel/Render env-var based config (don't hardcode URLs or secrets).

Never commit secrets. `.env` files and `venv/` are gitignored and must stay
that way.

## Running locally

- Backend: from `call-tracker-backend`, `docker compose up --build` (Postgres 18
  + API; Alembic builds the schema on start). API docs at `/docs`.
  Tests: `TEST_DATABASE_URL=postgresql+psycopg2://dialync:dialync@localhost:5433/call_tracker_test pytest`
  (the test DB is dropped, recreated and migrated with `alembic upgrade head`
  every run).
- Smoke test against a deployed backend (staging): from `call-tracker-backend`,
  `python scripts/smoke_test.py --base-url https://<backend> --admin-email <admin>`
  (prompts for the password; add `--test-too-large` for the 413 path). Covers
  login, pairing, sync + dedupe, a real S3 upload/playback and re-pairing. It
  leaves a `smoke-*@smoke-test.invalid` agent with calls behind, so don't point
  it at production.
- WhatsApp sample data (local only): from `call-tracker-backend`, with
  `docker compose up` running, `python scripts/seed_dev_whatsapp.py --admin-email <local admin>`.
  Goes through the real API; refuses any non-local `--base-url`.
- Frontend: from `frontend`, `npm run dev` (http://localhost:3000).
- Deploys are automatic when `main` changes (Render for backend, Vercel for
  frontend).

## Known production TODO (context, not current tasks)

- `app/db/migrations.py` (pre-Alembic startup migrations) is no longer run by
  the app, but `tests/test_unanswered_calls.py` still imports
  `_migrate_unanswered_calls` from it. Remove both together when cleaning up.
- Agent app tokens being made long-lived / "log in once" (in progress);
  admin tokens stay short (~12h).
- Move storage from Supabase (1 GB free) to Cloudflare R2 / company storage
  for full-team scale.
- Signed release APK, per-phone setup (permissions, auto-record, battery
  "unrestricted"), consent + data-retention policy before real rollout.
- Phase 2 features: call transcription (Groq/Whisper) + AI summaries
  (Gemini Flash).
- WhatsApp health flags: the 7-day "no WhatsApp call / no WhatsApp recording"
  checks are now backend issues on `/admin/health` (no per-phone queries);
  `last_whatsapp_call_at` itself is still not returned.
- Android app: send `device_status` in `/sync/heartbeat` (v1.3.3) so the
  dashboard shows versions, model and permissions.
- Android app: send `app_version` (versionName) in `/sync/heartbeat` so the
  `app_outdated` issue works, and set `LATEST_APP_VERSION` on Render. The
  15-minute WorkManager heartbeat is what makes the 30-minute Offline rule
  work; Doze / OEM battery savers can delay it, so phones need battery
  "Unrestricted".
- WhatsApp recordings: the backend never hears that Cube made no recording,
  so those calls stay `pending` in the DB. `/admin/calls` returns a derived
  `recording_state` (`call_service.recording_state`): a WhatsApp call is
  "pending" only while its device reports `whatsapp_recording` on and it
  ended < 30 min ago, then "no_recording"; unanswered → "none". The
  dashboard's `RecordingCell` uses it (the old 1-hour rule is kept only as a
  fallback for older backends). `/admin/health` WhatsApp coverage follows the
  same rule: a call without audio counts as missing only if its device reports
  `whatsapp_recording` on, it has talk time and it ended > 30 min ago
  (younger = uploading); "No recording"/unanswered calls are left out.


## Git workflow

Never commit directly to `main`.

1. Create a feature branch from an up-to-date `main`
   (`git checkout main && git pull`, then `git checkout -b <branch>`).
2. Test locally in Docker (`docker compose up --build` plus the test suite).
3. For backend changes, deploy the branch to staging
   (`dialync-staging.onrender.com`) and check it there, e.g. with
   `scripts/smoke_test.py`.
4. Open a PR into `main`. Merging it makes Render auto-deploy production,
   which runs the migrations.
