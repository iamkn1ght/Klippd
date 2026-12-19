# Klippd — Project Recap and Sprint Plan

**Date:** 2026-12-19 (recap update; last code update 2026-12-19)
**Source of truth:** `Klippd_Claude_Build_Instruction_Pack.md` (v1.0), changed where the
reconciliation document of 2026-12-13 says so (Section 9). Section 9 wins over
Sections 3 and 8 where they disagree.
**Current sprint plan and progress:** Section 9.3 (table), Section 9.12 (what
was built on 2026-12-16, migration `c3d4e5f6a7b8`) and Section 9.13
(backlog: done and undone for each sprint; private-beta deploy work of
2026-12-17 and free-tier work of 2026-12-19). 131 tests collected. Overall about 60%.
**Product:** AI short-video clipping, publishing and analytics SaaS
**Promise:** One long video → many clips → human approval → controlled publishing → real metrics

---

## 1. What exists now

| Item | State |
| --- | --- |
| API | FastAPI under `/api/v1`, 87 paths and 101 operations, OpenAPI at `/api/docs` |
| Worker | `python -m app.worker`, durable database job queue, heartbeat, job timeout and stuck-project recovery |
| Database | SQLAlchemy 2.0 models, 34 tables, Alembic at head (`c3d4e5f6a7b8`) |
| Auth | scrypt passwords, signed session tokens, roles, workspace isolation, account type, age check |
| Storage | Local disk (default) and an S3-compatible adapter with SigV4 |
| Media | FFmpeg probe, 720p analysis proxy, audio extraction, 9:16 render, captions, validation |
| AI | OpenAI transcription adapter, manual transcript path, heuristic analyzer |
| Social | TikTok and YouTube adapters, encrypted tokens, OAuth state |
| Publishing | Preview, confirmation, queue, two modes, reconcile, safe retry |
| Analytics | Snapshots, per-post metrics, overview, CSV export, honest gaps |
| Ops | Rate limits, health, system status, retention, backup and restore, request IDs, JSON logs |
| Web app | `web/`, served by FastAPI at `/`, no build step. One dark theme, orange accent `#E85002` (D1 resolved) |
| Admin | Staff flag, `/admin/*` routes and ops page. User settings shows no server state |
| Import | File upload with resumable chunks, Google Drive picker, YouTube metadata. Direct link import removed from the UI |
| Clipper | Campaign presets with brief fields, brief reader, three check kinds, duplicate guard, lifecycle, ranking hints, render, export pack |
| Earnings | Submissions, rate, minimum payout, per-clip cap, totals, rejections, last 7 days, best clip, duplicates |
| Quality | Licensed evaluation set and a usable-clip percentage. Hidden from the menu |
| Usage | Append-only usage ledger, monthly summary endpoint, optional cap. No price yet |
| Tests | 131 tests collected: 125 passed, 6 skipped on SQLite and 126 passed, 5 skipped on PostgreSQL 18 (skips: MinIO tests without env; PostgreSQL gate on SQLite), plus a 25-check end-to-end script |
| Deployment | Live free-tier private beta since 2026-12-19: web `https://klippd-web.vercel.app` on Vercel, API `https://klippd.onrender.com` on Render. Render `/health/ready` returns `database: ok` with Neon. `web/config.js` points to the Render API. Both `vercel.json` (repo root) and `web/vercel.json` (root directory `web`) carry the same headers, CSP and legal rewrites. Also Dockerfile, `docker-compose.prod.yml`, Caddy, backup/restore, CI. Docker, Caddy and CI not run here |

**Conclusion:** Stage 1 (clipper tool) is partly built and runs locally. The
free-tier private beta is live on Vercel and Render with Neon. Open work: run a
real end-to-end live flow with the laptop worker and S3, review legal pages,
Drive cloud-to-cloud import, clipper phone UX, real platform access, cost
measurement, and the open owner decisions in Section 9.6.

---

## 2. Rules that shape every sprint

These come from the pack. They are not optional.

1. **Approval before publishing.** No clip goes out without `approved_at`.
2. **No fake state.** An account that is not connected must not look connected. A draft must not say "Published".
3. **Real data only.** No mock data in production paths. Provider mocks only in tests.
4. **Workspace scope on every query.** Every project, clip, asset, post and metric belongs to one workspace.
5. **Long jobs go to a worker.** No video work inside an HTTP request.
6. **Honest metrics.** A metric the platform does not return shows "Not available", never zero.
7. **Tests as we build.** Each subsystem ships with its tests.
8. **Gate approval.** Each gate (A–F) needs product-owner sign-off before the next phase.

---

## 3. Sprint plan

Sprints are one week unless noted. Each sprint ends with a working increment and a short report: what changed, migrations, env vars, tests run, known limits, decisions needed.

### Sprint 0 — Foundation decisions (Gate A)

**Goal:** agree on the stack and write the plan the owner signs off.

- Pick the stack: the pack suggests Next.js + TypeScript + Tailwind on the front, Python + FastAPI + SQLAlchemy + Alembic on the back.
- Decide the host, region, database (PostgreSQL), queue (Redis + worker), storage (S3-compatible).
- Write the ER diagram and the state machines for projects, clips and jobs.
- Write the API route plan.
- Write `.env.example` and the secrets plan.
- Get **Gate A** approval.

**Out:** no product code. Only decisions and documents.

### Sprint 1 — Skeleton and identity (Gate B part 1)

**Goal:** a user can sign up, sign in, and get a workspace.

- Repo layout: web app, API, worker.
- Database migrations for `users`, `workspaces`, `workspace_members`.
- Auth: sign up, sign in, sign out, session handling.
- Workspace creation. Role field on membership (start with owner).
- Workspace-scope guard used by every later route.
- Tests: auth flow, workspace isolation.

**Done when:** two users cannot see each other's workspace.

### Sprint 2 — Projects, assets and upload (Gate B part 2)

**Goal:** a user can create a project and upload a video safely.

- `projects` and `assets` tables plus migrations.
- Signed direct-to-storage upload, with progress in the UI.
- File type, size and duration checks. Metadata extraction (duration, size, resolution, codec, checksum).
- Rights confirmation before upload.
- `processing_jobs` table and the worker skeleton with explicit states and retries.
- Tests: upload, metadata, job transitions.

**Gate B** opens when auth, workspaces, projects, storage and the job system all pass.

### Sprint 3 — Transcription

**Goal:** a source video becomes a timed transcript.

- Audio extraction with FFmpeg.
- Transcription provider behind an interface. Word-level timestamps where possible.
- `transcripts` and `transcript_segments` tables.
- Processing screen with stages and progress. Failure state with retry.
- Tests: provider adapter with a fake, segment storage, retry on transient error.

### Sprint 4 — Highlight detection and candidates

**Goal:** the system proposes 7–10 good clips, or fewer with a reason.

- LLM analysis over the transcript. Score each moment on standalone meaning, opening, coherence, length.
- `clip_candidates` table: start, end, title, rationale, excerpt, score.
- Ranking and de-duplication. Return fewer than 10 when quality is low.
- Review queue screen: cards, preview, rationale, filters, status counts.
- Tests: ranking rules, budget of 7–10, no duplicate overlap.

### Sprint 5 — Rendering and reframing

**Goal:** approved candidates become ready 9:16 clips.

- Render pipeline: cut, reframe to 9:16, burn captions.
- Simple reframing (follow the speaker where possible). Manual crop override.
- `clips`, `edit_versions`, `caption_styles` tables.
- Rendering validation: duration, resolution, audio stream, decode, safe-area check.
- Clip editor, simple mode: trim, caption style, aspect ratio, crop, title.
- Approve / reject / bulk actions.
- **Rule:** if an approved clip is edited, its approval is void and it returns to review.
- Tests: render validation, approval invalidation, bulk actions.

**Gate C** opens when upload → transcript → candidates → render → approve works end to end.

### Sprint 6 — Social connection foundation (Gate D part 1)

**Goal:** one real platform connects through official OAuth.

- `SocialPlatformProvider` interface as the pack defines it.
- First platform: TikTok, after checking current official docs (scopes, publish flow, app review, metrics).
- Tables: `social_platforms`, `social_connections`. Tokens encrypted at rest. Never sent to the browser.
- Connected Accounts screen: identity, status, scopes in plain words, last sync, reconnect, disconnect.
- OAuth: `state` validation, CSRF protection, callback bound to the session.
- Tests: state validation, token refresh, disconnect clears tokens.

**Done when:** a real test account connects, and the UI shows the true state.

### Sprint 7 — Publishing (Gate D part 2)

**Goal:** an approved clip goes out to one account, once, with a clear result.

- Tables: `social_posts`, `social_publish_jobs`, `publish_confirmations`, `approval_records`, `audit_logs`.
- Publishing composer: account picker, per-platform preview, caption and hashtag editor, character limits.
- Final confirmation screen. Records actor, time, account, content version.
- Idempotency key on every post. Reconcile before retry.
- Two publish modes: direct post, or "send to platform for final step". Label each truthfully.
- Publish queue: queued, submitting, processing, awaiting user action, published, failed. Retry only when safe.
- Tests: approval gate, duplicate prevention, reconcile after timeout, error mapping, wrong-account block.

**Gate D** opens when a test post succeeds through the real API and the status matches the platform.

### Sprint 8 — Analytics (Gate E)

**Goal:** real numbers, with honest gaps.

- Tables: `social_post_metrics`, `social_account_snapshots`, `social_sync_jobs`.
- Sync jobs on a schedule. Timestamped snapshots, never overwrite history.
- Analytics screen: account and platform pickers, date range, growth chart, post table.
- Nullable metrics. Unavailable shows "Not available from this platform".
- Last synced time, stale warning, manual refresh.
- Export.
- Tests: normalization, null handling, idempotent sync, delayed metrics.

### Sprint 9 — Hardening (Gate F)

**Goal:** safe to release.

- Security review: cross-workspace access, secrets in logs, signed URL expiry, rate limits.
- Privacy flows: data export, delete project, delete account, retention rules.
- Monitoring: error tracking, queue depth, worker health, publish failures, sync freshness.
- Backups and a tested restore.
- Accessibility and mobile layout pass.
- Deployment and rollback runbook.
- Full end-to-end test list from the pack, section 12.3.

**Gate F** opens when every acceptance criterion in pack section 16 passes.

### Sprint 10+ — Later

Only after release: scheduling calendar, brand kits, templates, team roles and approvals, usage metering and billing, agency workspaces, more platforms (YouTube, Instagram, Facebook, LinkedIn, X).

---

## 4. Decisions needed before Sprint 0 ends

The pack (section 17) says these must not be decided silently.

1. **Stack:** accept the suggested stack, or name another.
2. **Cloud and region** for app, database and storage.
3. **Paid AI providers** for transcription and analysis, and a monthly cost ceiling.
4. **First social platform.** TikTok is suggested. It may fail app review. Confirm the fallback order.
5. **Draft/upload flow.** Is "send to platform for final step" acceptable for the first release?
6. **Scheduling.** In the first release or later?
7. **Retention periods** for source video, clips, logs and metrics.
8. **Pricing and free limits.** Do not fix these before real cost per source minute is measured.

---

## 5. Risks

| Risk | Effect | Response |
| --- | --- | --- |
| Platform app review is slow or refused | No publishing at launch | Build the provider boundary early. Keep status honest. Pick a second platform in Sprint 0. |
| Clip quality is poor | Product feels like a demo | Human review set, quality benchmark in Sprint 4. Return fewer clips. |
| Render cost and time | High bills, slow jobs | Measure cost per source minute. Set a budget in Sprint 0. |
| Duplicate posts | Serious user harm | Idempotency key plus reconcile-before-retry from the first publish |
| Long video uploads fail | Lost work | Resumable upload, retry, clear progress |
| Scope grows | Nothing ships | Gates A–F. No feature outside the current sprint. |

---

## 6. Current status log

| Sprint | Status | Code | Note |
| --- | --- | --- | --- |
| 0 Foundation | Done | 100% | Stack, schema, state machines, route plan, env template |
| 1 Identity | Done | 100% | Sign up, sign in, workspaces, roles, isolation tests |
| 2 Projects and upload | Done | 100% | Signed upload, rights check, probe, job queue, retries |
| 3 Transcription | Done | 100% | Audio extraction, OpenAI adapter, manual transcript path, honest failure |
| 4 Highlights | Done | 100% | Heuristic scoring, 1–10 candidates, dedupe, review queue, reason when few |
| 5 Render and review | Done | 100% | 9:16 render, captions, crop, edit versions, approve, reject, bulk, invalidation |
| 6 Connections | Code done | 100% | Provider contract, OAuth state, encrypted tokens, TikTok and YouTube adapters, UI |
| 7 Publishing | Code done | 100% | Preview, confirmation, idempotency, two modes, queue, reconcile, safe retry |
| 8 Analytics | Done | 100% | Sync, snapshots, overview, per-post metrics, CSV, missing-value states |
| 9 Hardening | Code done | 95% | Rate limits, S3 adapter, monitoring, privacy, retention, backup, headers, docs. Open: deploy runbook, pack acceptance sign-off |
| Web app | Done | 100% | 8 screens on one page, served by FastAPI, no build step |
| 10+ Later | Not started | 0% | Billing, calendar, team invites, more platforms |

Gates:

| Gate | State |
| --- | --- |
| A — stack and plan | Met |
| B — identity, upload, jobs | Met |
| C — full clip pipeline | Met, proven with real FFmpeg |
| D — real connection and post | Code met, live proof blocked |
| E — real metrics | Code met, live proof blocked |
| F — release ready | Open: deployment, acceptance list sign-off |

### What is done, by sprint

- **Sprint 0:** FastAPI, SQLAlchemy, Alembic, SQLite locally and PostgreSQL for
  production, FFmpeg media, database job queue, local or S3 storage.
- **Sprint 1:** 27 tables, scrypt passwords, signed tokens, 5 roles, every route
  workspace scoped, 404 for other workspaces.
- **Sprint 2:** signed upload link with 2 hour expiry, size and type checks,
  rights confirmation, checksum, probe, retry with backoff.
- **Sprint 3:** audio extraction, OpenAI whisper adapter, segment timestamps,
  `provider_not_configured` when no key, manual transcript endpoint.
- **Sprint 4:** deterministic analyzer, score per candidate, title, rationale,
  excerpt, ranking, no overlap, fewer clips with a reason.
- **Sprint 5:** render to 9:16, 1:1, 4:5 or 16:9, caption burn with fallback,
  crop override, version history, approval tied to a version, bulk actions.
- **Sprint 6:** TikTok and YouTube OAuth, PKCE challenge, single-use state,
  encrypted access and refresh tokens, refresh, revoke, disconnect, true status.
- **Sprint 7:** approval gate, per-destination idempotency, confirmation record,
  schedule, cancel, reconcile before retry, retry only after a clear rejection.
- **Sprint 8:** nullable metrics, timestamped snapshots, per-post and account
  views, stale warning, manual sync, CSV export.
- **Sprint 9:** input rate limits, S3 adapter, worker heartbeat and queue depth,
  sync freshness, `/health/ready`, exports, purge, account delete, retention,
  backup and verify, security headers, no secret in logs or exports.
- **Web:** sign in, projects, upload with progress, pipeline stages, review with
  filters and bulk actions, clip editor, publish composer, queue, analytics,
  settings with export and delete.

### What is left

1. A real speech-to-text key, or keep using the manual transcript path.
2. One approved developer app (TikTok or YouTube) to prove connection, post and
   metrics end to end.
3. A live test of the S3 adapter and the YouTube adapter.
4. Deployment: host, PostgreSQL, object storage, TLS, worker service, rollback
   runbook.
5. Pack section 16 acceptance sign-off for Gate F.
6. After release: billing, calendar, team invites, more platforms.

### Last check results (2026-12-10)

- `pytest`: 52 passed, about 2 minutes, real FFmpeg render in the pipeline tests.
- `scripts/verify_local.py`: 25 of 25 passed against a running API and worker.
- `alembic upgrade head`: applied `7b1c2d4e9f01` (worker heartbeats).
- Rate limit, live: 429 returned after the limit.
- Backup: created, verified, checksum listed; retention dry run clean.
- Browser: sign in, project create, all 8 screens render, no console errors.

**Next action:** add a speech provider key and one approved developer app, then
run the check on real media and a real account. Run the YouTube and S3 adapters
against live services before production.

### Sprint 9 and web app log (2026-12-10, second pass)

- Rate limits on auth, upload, publish and default API groups. In-process
  sliding window. `KLIPPD_RATE_LIMIT_ENABLED=false` turns it off in tests and
  local work. Production refuses to start with the limiter off.
- S3-compatible storage adapter with AWS SigV4 presigning and object calls.
  Local storage stays the default. Neither adapter hides a missing file.
- Monitoring: worker heartbeat table (migration `7b1c2d4e9f01`), queue depth,
  failed jobs, stale workers, stale analytics syncs, publishing counts.
  `/health/ready` checks the database.
- Privacy: workspace and account JSON export, project purge, workspace purge,
  account delete with password and owner checks. Exports never include
  provider secrets.
- Retention: `scripts/retention.py`. Backup, verify and restore:
  `scripts/backup.py`. Both run by hand.
- Publishing: explicit `publish_mode` (`direct`, `upload_draft`) checked against
  provider capabilities and stored on the post.
- Second platform: YouTube adapter (OAuth, resumable upload, video status,
  metrics). Written to the official API shape, not yet run live.
- Manual transcript path so a local install can finish the pipeline without a
  paid speech key: `POST /projects/{id}/transcript` with real timings.
- Web app: `web/index.html`, `web/styles.css`, `web/app.js`. Served by FastAPI
  at `/`. No build step.
- Checks: `pytest` 52 passed; migration applied; `scripts/verify_local.py`
  25 of 25 checks passed against a running API and worker, with a real FFmpeg
  upload, render, approval, export and status.

### Backend build log (2026-12-10)

- Created `backend/` with a FastAPI app, worker, Alembic migration and 26 tables.
- Endpoints follow pack section 8 under `/api/v1`.
- Tests: auth, workspace isolation, upload, full clip pipeline with real FFmpeg render,
  approval rules, edit invalidation, publishing safeguards, duplicate prevention,
  analytics, token cipher and analyzer units.
- Design choices: SQLite for local dev; job queue stored in the database (durable,
  no Redis dependency yet); token encryption with a stdlib authenticated cipher.
- Not done, and deliberately honest: no fake connections, no fake metrics, no
  placeholder clips. Missing credentials produce a setup error, not a mock.

---

## 7. Way Forward v2 (2026-12-11)

Direction: Klippd is a premium clipping tool for campaign clippers. It produces
more usable clips per hour, checks them against each campaign's rules, and
tracks earnings in a calm interface.

### Phase 1 — Clean up what exists

| Item | State |
| --- | --- |
| Server state moved out of user Settings | Done. Users see only their own failed jobs, with a Retry button on Projects. |
| Admin side | Done. `is_staff` on users, `/api/v1/admin/*` routes and an Admin page with queue depth, workers, failed and stuck jobs with retry, user lookup and a staff toggle. |
| Storage abstraction | Done. `put`, `get`, `signed_url`, `delete`, plus the original helpers. MinIO and PostgreSQL start with `docker compose up -d`. S3 stays a config choice. |
| Safety tests | Done. `tests/test_safety.py` covers timeout, timeout after accept, a person resolving the outcome, and a clear platform rejection. `outcome_unknown` posts have no auto-retry. `scripts/test_postgres.sh` runs the suite on PostgreSQL in Docker. |

Admin access is a server role, not a workspace role. Use
`python scripts/make_staff.py you@example.com`.

### Phase 2 — Design system

- `web/tokens.css` holds every colour, type size, space and radius token for
  light and dark mode. Nude brown `#C9AE94` replaces the lime accent.
- `web/styles.css` is rebuilt: warm white or near-black, glass only on the
  sidebar, modals and toasts, solid surfaces for tables and forms, 8px spacing,
  pill buttons, segmented controls, serif headings and the system UI font.
- A `Theme` button switches light and dark. The system preference is the
  default. Focus rings are nude and visible. Status always has a word.
- Screens restyled: sidebar, Projects, project page, review, editor, Settings,
  Publishing, Analytics, plus the new Campaigns, Earnings, Quality and Admin
  pages.

### Phase 3 — Import

- Resumable uploads: `PUT /uploads/{id}/chunk?offset=` keeps a server spool,
  `GET /uploads/{id}/status` reports the offset, `POST /uploads/{id}/finalize`
  moves the file into storage. The web app chunks files over 32 MB and resumes
  after a drop.
- Direct URL import runs in the worker. Only http and https; every redirect hop
  is checked; loopback, private, link-local and reserved addresses are blocked;
  content type and size are checked before download.
- Google Drive: the web app uses the Google Picker with the `drive.file` scope
  only, downloads the chosen file and sends it through the same upload path.
  Needs `KLIPPD_GOOGLE_CLIENT_ID`, `KLIPPD_GOOGLE_API_KEY` and
  `KLIPPD_GOOGLE_PROJECT_NUMBER`.
- YouTube link: metadata only (title, channel, thumbnail, chapters) through the
  official Data API. Needs `KLIPPD_YOUTUBE_API_KEY`. The UI asks for the
  original file.
- Schema: `assets.source_type` (`upload` / `url` / `gdrive` / `youtube_ref`) and
  `assets.source_ref`.

### Phase 4 — Clipper features

- Clip count 5–50 with min/max length. The analyzer never pads: it returns fewer
  clips with a reason.
- `campaigns` table and page: name, platforms, rate per 1k, minimum payout, cap
  per clip, length range, required hashtags, required caption text, overlay
  asset and position, fan-page flag and notes. `projects.campaign_id` links a
  project to one preset.
- Overlay burn-in in the FFmpeg render, with five positions. The version record
  says whether the overlay was applied.
- Requirement checker on each clip page: length, vertical 9:16, required text,
  required hashtags, platform, overlay and the fan-page rule. A rule with no
  input reports "cannot tell yet", never a pass.
- Export pack: one zip per project with each `.mp4`, a matching `.txt` caption,
  `campaign.txt`, `requirements.txt`, `MISSING.txt` and a short README.

### Phase 5 — Clip quality

- `evaluation_items` and `evaluation_ratings` tables, a Quality page, and a
  tracked usable-clip percentage. The set is empty until licensed videos are
  added by hand. No ratings means "not available".
- The LLM ranking pass is not built. It waits for the evaluation set and a
  measured improvement.

### Phase 6 — Earnings

- `submissions` table and Earnings page: platform, post link, status,
  rejection reason, views and estimated earnings.
- The estimate is views / 1000 × rate. It is zero below the campaign minimum,
  capped at the per-clip cap, and `None` when the campaign has no rate.
- Totals by campaign and clip, rejection reasons grouped, and clips close to
  the payout minimum.

### Phase 7 — Beta

Not started. It needs real clippers and a check that Kenyan clippers can
withdraw from the clipping platforms. The measure to track is usable clips per
video, time to first post, rejection rate and willingness to pay.

### Honest limits after v2

1. Google Drive, YouTube metadata, MinIO and S3 are written to the official
   shapes but were not run against live services here. Add keys and test.
2. Resumable uploads spool on the API server. This is not S3 multipart, so a
   multi-instance API needs shared spool storage or a move to multipart.
3. TikTok and YouTube publishing still need approved developer apps.
4. Staff users are set by script. There is no invite or staff-management UI
   for normal users, and no audit trail just for staff changes.
5. No deployment, CI or acceptance sign-off for Gate F yet.

### Checks run (2026-12-11)

- `pytest`: 72 passed, real FFmpeg render included.
- `alembic upgrade head`: applied `9a1b2c3d4e5f`.
- OpenAPI: 84 paths and 98 operations.
- Browser: signed in, projects, campaign create, earnings, quality add and
  rate, admin status and failed jobs, Settings without server state, light and
  dark mode. No console errors.
- Not run live: Google Drive picker, YouTube API, MinIO/S3, TikTok/YouTube publishing.

---

## 8. Sprint backlog and progress (2026-12-13)

This section is the current status. Read it with Section 7, which describes v2.
Nothing here is a promise. A row says "Done" only when it was seen working.

### 8.1 Snapshot

| Item | State today | How it was checked |
| --- | --- | --- |
| API | Runs. 84 paths, 98 operations | `GET /api/openapi.json`, `GET /health` returned 200 |
| Database | At head, `9a1b2c3d4e5f` | `alembic current` |
| Tests | 72 collected. Last full run: 72 passed (2026-12-11) | `pytest --collect-only`. The suite was not run again today. |
| Backend config | **No `backend/.env` file.** All settings are defaults | File check. This is why transcription fails. |
| Web app | 13 views on one page: landing, sign in, 11 signed-in screens. Dark theme on every screen | View list in `web/app.js`, browser checks on 2026-12-12 |
| Landing page | Hero, workflow band, 6 features, honest band, FAQ, footer. SEO meta and 2 JSON-LD blocks | `web/index.html`, `web/app.js`, browser check |
| Signed-in pages | `noindex, nofollow`, no canonical | Browser check |
| Version control | Git repo on branch `main`, pushed to `https://github.com/iamkn1ght/Klippd` (2026-12-17) | `git ls-remote origin` |
| Deployment | **None.** No host, no CI, no runbook | No Dockerfile, CI config or host config in the repo |

Overall build progress: about **78%** of the v2 plan.
Overall readiness to sell: about **30%**.

### 8.2 Backlog by sprint

Sprints 0 to 8 are code complete. "Code complete" means the feature is written
and tested, and it does not mean it has run against a live outside service.

| Sprint | Code | Live proof | Status |
| --- | --- | --- | --- |
| 0 Foundation | 100% | n/a | Done |
| 1 Identity and workspaces | 100% | Yes, local | Done |
| 2 Projects and upload | 100% | Yes, local | Done |
| 3 Transcription | 100% | **No** | Blocked: no speech provider key |
| 4 Highlight candidates | 100% | Yes, heuristic only | Done, weak quality |
| 5 Render and review | 100% | Yes, real FFmpeg | Done |
| 6 Connections (TikTok, YouTube) | 100% | **No** | Blocked: no approved developer app |
| 7 Publishing | 100% | **No** | Blocked: same app review |
| 8 Analytics | 100% | **No** | Blocked: needs one live post |
| 9 Hardening | 95% | Partly | Open: deployment, Gate F sign-off |
| Landing page and SEO | 100% | Yes, local | Done (2026-12-12) |
| 10+ Later | 0% | n/a | Not started, by design |

### 8.3 Not done, and why

1. **One full run with real speech.** Not done. `backend/.env` does not exist,
   so no transcription provider is set. The pipeline stops at `transcribe`
   with `provider_not_configured`. A manual transcript path works, but it adds
   user work and it is not the product promise. Why: a paid provider key and a
   monthly cost ceiling are product-owner decisions that are still open
   (Section 4, item 3).
2. **A real connection, a real post, real metrics.** Not done. TikTok needs an
   approved developer app and the `video.publish` scope. YouTube needs verified
   OAuth. Why: app review is outside the build and takes days to weeks.
3. **Live tests of S3, MinIO, Google Drive and the YouTube API.** Not done. The
   adapters are written to the official shapes. Why: no keys were available,
   and a guessed test would prove nothing.
4. **Deployment, CI and a rollback runbook.** Not done. Why: no host and no
   region were chosen, and Gate F needs the owner's sign-off first.
5. **Gate F acceptance list (pack section 16).** Not done. Why: it depends on
   items 1 to 4.
6. **Pricing and checkout.** Not done. Why: there is no price, no plan and no
   cost per source minute. A price guessed now would be wrong, and the landing
   page does not invent one. The reference design shows a pricing block with
   `[PRICE]`; that block was left out on purpose.
7. **Real creator proof on the landing page.** Not done. The three clip
   captions `1.2M`, `480K` and `2.4M` are demo images, not customers. Why: there
   are no users yet, so there is no quote or number that can be shown honestly.
8. **An LLM ranking pass for clip quality.** Not done. Why: the evaluation set
   is empty, so there is no way to measure an improvement. Heuristic scoring
   stays until there is a benchmark.
9. **Billing, scheduling calendar, team invites, more platforms.** Not started.
   Why: the plan puts these after release (Sprint 10+).
10. **Version control.** Done 2026-12-17: git repo created, first commit
    pushed to `https://github.com/iamkn1ght/Klippd` (branch `main`).
11. **Accessibility and small-screen review by eye.** Only partly done. Layout
    was checked by measured widths at 1440 and 390 px, not with my eyes,
    because screenshots come out stretched in this environment. Why: the tool
    limit, not a code limit.
12. **Member invite flow.** Not done. Why: member endpoints stop at listing
    members. Roles exist in the data, but there is no way to add a person.

### 8.4 Next three actions, in order

1. Set up git and commit the current tree. One hour, no decisions needed.
2. Create `backend/.env`, add one speech provider key, and run one real video
   from upload to approved clip with a real transcript. This proves the product
   promise for the first time.
3. Choose a host and put the app behind a password on one small server. Then
   watch one stranger use the review queue.

Each of these needs a product-owner decision before work starts: provider and
budget for step 2, host and region for step 3.

### 8.5 Known limits that did not change

- Clip quality is a heuristic, not a quality prediction.
- Resumable uploads spool on one API server. A second API instance needs
  shared spool storage or true multipart.
- The rate limiter is in process. A gateway or shared store is needed for more
  than one instance.
- Retention, backup and restore are commands. No scheduler runs them.
- Staff access is set by script only.
- The `og:image` is a relative path, and the canonical URL comes from
  `location.origin`. Both need the real domain before launch.

---

## 9. Reconciliation update (2026-12-13)

Source: `Klippd implementation reconciliation.pdf` (13 December 2026).
It replaces the parts of pack v1.0 that it names. Where the two disagree, the
reconciliation wins. This section replaces the sprint plan in Section 3 and the
status in Section 8 for all work after today.

### 9.1 Where the product now stands

Klippd is a clipping tool for **campaign clippers** who earn per 1,000 views on
paid campaigns. A later second side serves **campaign owners** who post private
campaigns. Work runs in three stages:

| Stage | Who | What | Status |
| --- | --- | --- | --- |
| 1 | Clipper | Import footage, get clips, check against campaign rules, export, log post links, track earnings | **Current focus** |
| 2 | Campaign owner | Post private campaigns with brief, rate and source files; invite clippers; review submissions with a reason | Later |
| 3 | Payouts | Money moves through Klippd via a payments partner | Only with traction and legal advice |

Money rule: the campaign owner or marketplace pays the clipper's rate. Klippd
charges for the tool. No price is set until cost per source minute is measured.

### 9.2 What changed: dropped, parked and added

**Dropped or replaced**

| Old plan | Now |
| --- | --- |
| Direct URL link as a source import (YouTube, Twitch, Drive) | **Removed as a source.** Drive Picker and resumable upload first. A pasted YouTube link only pre-fills title, thumbnail, duration and chapters; the user then supplies the file. No YouTube downloader. |
| Frame.io import | **Not built.** No importer until its terms and API are reviewed. |
| Wide analytics metric list | Only metrics the platform API returns. Watch time, completion rate and reach show "not available" until confirmed on real data. |
| Project states stored on the project | Most states are derived from clip states. Publishing state lives on `social_posts.status`. |
| Approval stored twice | One source: `approved_version_id` on clips. History stays in `approval_records`. |
| 12 sidebar items | 5 main items: Projects, Campaigns, Earnings, Accounts, Settings. Publishing only when live. Analytics under Earnings. Quality renamed or hidden. |
| "Paste a YouTube, Twitch or Drive link" | "Import from Google Drive or upload a file." |
| Orange accent on every screen | Nude brown `#C9AE94` on dark base `#0B0A09` (see decision D1 below). |
| Marketplace, payouts, escrow | **Not built.** Klippd works with campaigns from any marketplace. |
| Scheduling calendar, brand kits, team roles, timeline editor | **Parked** until clippers and private campaigns work. |
| TikTok publishing first | **Blocked.** Export pack plus manual post links ship first. TikTok is a parallel lane, not a blocker. |

**Added or strengthened**

| New item | Why |
| --- | --- |
| Account types `creator` and `campaign_owner` on users, plus `date_of_birth` with a minimum age | Two sides; payout platforms require adults |
| Drive cloud-to-cloud transfer (ranged chunks, resume, token used for one job only) | A 2.6 GB file must not re-upload through the user's phone |
| Local proxy (~720p) for analysis, final render from the original, time-range picker, cost shown before start, file and duration limits | Cost control on 40-minute episodes |
| Campaign preset fields: marketplace, status, ends_at, budget_paid_pct, allowed_formats, disclosure_hashtags, overlay_allowed (default off), music_allowed, story_allowed, collab_allowed, unique_per_account, ai_no_training_required, language, source_link, theme_notes, manual_checklist | Match real briefs (one real Vyro brief is the sample) |
| Paste-the-brief draft: Klippd extracts rules from pasted text, user confirms each one, unclear ones are flagged | Less typing, no guessed rules |
| Three check kinds: auto-checked, you confirm, cannot be checked. A green list never means the campaign will approve. | Honest rule checking |
| Duplicate guard: warn on the same clip on two accounts, or twice on one account | Briefs forbid both |
| Campaign lifecycle: Live, Locked, In review, Completed, with a warning before work goes into a locked campaign | Views before the end date still count |
| Ranking hints from `theme_notes` | Clips should match what the campaign asks for |
| No Klippd watermark on any clip | Briefs forbid unaffiliated logos; TikTok forbids promotional marks |
| Export: one-tap save to gallery, copy caption and hashtags, open-app buttons | Phone-first users |
| Manual post links and views feed earnings; weekly total, best clip, near-qualifying list | Earnings work before any platform connection |
| Earnings formula: 0 below the minimum, else min(views/1000 x rate, cap) | Already matches the code |
| Sign-up: email and password plus Google sign-in or magic link; no workspace field; show/hide password | Less friction |
| Onboarding: three questions plus a sample video | First result without an upload |
| Review: full-screen swipe on phone, keys A, R and E on desktop | Speed |
| Low-data mode: small thumbnails, no autoplay on mobile data | Costly mobile data |
| Five-item bottom bar on mobile | Phone-first |
| `outcome_unknown` publish state, already in code | A timeout after the platform may have accepted has no auto-retry |
| Rights: attestation by user and owner, delete source after export, auto-delete later, takedown contact and procedure, no training on user content, zero-retention providers | Disney-style briefs; legal review before launch |
| Staff see metadata only; media access needs a reason and an audit-log entry | Privacy |
| Job timeout; failed import ends in a clear message, never stuck on Importing | Current bugs |
| Structured logs with correlation IDs, metrics, error tracking | Operations |
| Usage ledger (append-only) and per-workspace caps | Bound cost from the first user |
| Postgres test run as a quality gate | Duplicate-publish protection relies on its locks |

### 9.3 Reconciled sprint plan and progress

The document groups work into five phases plus a TikTok lane. The sprints below
are this plan's work broken into small units. Status is from the repo today.

| Sprint | Goal | Status | % |
| --- | --- | --- | --- |
| R0 Fixes now | Link-import bug, job timeout, stuck projects, landing copy, small text, nav | **Done:** fixes and checks are in (9.12). D1 resolved: orange stays. Project "42" and failed jobs confirmed in the local DB | 100% |
| R1 Data model | `account_type`, `date_of_birth`, new campaign tables, `import_jobs`, `usage_ledger`, derived states, `proxy_asset_id` | **Done:** migrations `b2c3d4e5f6a7` and `c3d4e5f6a7b8`; derived project states now read from clips; unique post link index | 100% |
| R2 Import | Drive cloud-to-cloud, resumable upload, time range, proxy, limits, fail timeout, retention delete | **Mostly:** upload and chunked resume, timeout and recovery, time range, 720p proxy, 90 minute limit, delete-source route and UI, long-audio chunking, S3 adapter tested on MinIO, automatic source delete after export, 1 GB storage guard. Drive cloud-to-cloud waits on D9 keys | 84% |
| R3 Campaigns and checks | Full preset fields, paste-the-brief, three check kinds, duplicate guard, lifecycle, ranking hints | **Mostly:** brief modal shows every extracted rule as an editable form to review and correct before save; duplicate guard backed by DB unique index | 92% |
| R4 Clipper UX | Google sign-in, onboarding, processing stages, swipe review, one-tap export, 5-item nav, low-data, nude restyle | **Partly:** 5-item nav, email+password sign-up, age field, copy, larger text, orange kept (D1), wake notice, cross-origin sign-in and upload checked. Missing: Google sign-in (D9), onboarding, swipe, one-tap export, low-data | 48% |
| R5 Earnings and manual links | Weekly total, best clip, near-qualifying list, post link plus views entry, labels as estimate | **Mostly:** statuses are `pending`, `approved`, `rejected`; `paid` tile removed; duplicate post blocked by DB constraint; missing views vs missing rate note | 98% |
| R6 Rights, privacy and compliance | Attestation wording, takedown contact and procedure, no-training terms, age, source deletion, staff media reason | **Partly:** age 18+ check, no-training warning, delete-source route and project button, auto-delete after export, privacy export and account delete, DRAFT `/terms`, `/privacy`, `/takedown` pages. Legal review, real contact, takedown procedure and staff media reason are open | 55% |
| R7 Admin, jobs and observability | Admin ops page, job timeouts, structured logs with correlation IDs, error tracking, Postgres gate | **Mostly:** error webhook (`KLIPPD_ERROR_WEBHOOK_URL`) wired to API and worker; Postgres gate script; storage warning tile; live free-tier beta on Vercel (`https://klippd-web.vercel.app`) and Render (`https://klippd.onrender.com`) with Neon health `database: ok`, CSP, cache rules, legal rewrites and CORS verified live | 99% |
| R8 TikTok lane (blocked) | Unaudited rules, creator-info fetch, privacy options, disclosure default off, music consent line, `PULL_FROM_URL` | **Blocked:** no developer app. Internal composer fields (privacy options, comments/duet/stitch, disclosure default off, music consent) are behind `KLIPPD_FEATURE_TIKTOK_COMPOSER`; no live call | 30% |
| R9 Pricing and usage ledger | Cost per source minute, KES pricing, free tier, caps, credit estimate before a job | **On hold:** `usage_ledger`, hooks, monthly summary and cap are in. Price waits for the measurement run | 25% |
| Quality evaluation gate | Evaluation set, usable-clip rate, cost per source minute together, Quality page | **Exists, hidden:** Quality page, `/evaluation` API, seed set and tests are in. Full measurement run not done; this is the gate for the clipper-features phase | 70% |
| S2 Private campaigns | Owner campaigns, assets, members, submissions review with reasons | **On hold:** tables only; routes and UI held | 10% |
| S3 Payouts | Payments partner, escrow, identity, disputes | **Not started, on hold** | 0% |

Overall against this reconciled plan: about **60%**.

### 9.4 Docs snapshot versus the repo

At the top of the reconciliation the document says: 35 tests, 26 tables, 50 API
paths, Settings shows rate limits, orange accents, `approved_version_id` is
new. The repo is ahead of that snapshot in some places:

- 81 tests, 86 paths and 100 operations, migration at head `b2c3d4e5f6a7` (on 2026-12-15).
- The Server state card is already out of user Settings.
- The Admin area already exists with queue, workers, failed jobs, retry, user
  lookup and the staff flag.
- `clips.approved_version_id` and `outcome_unknown` already exist.
- `web/tokens.css` is a single dark theme. Its accent is orange `#E85002`.

### 9.5 Fixes to make now: current state

| Fix | State in repo |
| --- | --- |
| `'URL' object has no attribute 'url'` in link import | **Fixed 2026-12-15.** `services/imports.py` passes the `httpx.URL` directly. Covered by a test. |
| Plain message on a failed link import | **Fixed 2026-12-15.** Any other error gives a written message. |
| Job timeout | **Fixed 2026-12-15.** `KLIPPD_JOB_TIMEOUT_SECONDS` (default 1800); worker reaper fails the job and project. |
| Project "42" stuck on Importing, "DOAC" failed | **Cleared and re-checked 2026-12-16 in `data/klippd.db`.** "42" is `failed` (`stuck`). "Local verification" rows are `failed` (`stuck`), `failed` (`no_candidates`) and `partially_approved`. "DOAC" stays `failed` (`provider_not_configured`). No pending, running or retrying jobs. 5 old failed jobs stay in history (3 `provider_not_configured`, 1 `no_candidates`, 1 old `import_url` worker crash). Backups: `data/klippd.db.bak-before-migration` and a `/tmp` copy before `c3d4e5f6a7b8`. |
| Landing and sign-in copy | **Changed 2026-12-15.** "Import from Google Drive or upload a file." Direct-link import removed from the UI. |
| Replace orange accents with nude | **Closed 2026-12-16.** D1 resolved: orange `#E85002` stays. No nude restyle. |
| Server state out of Settings; failed-jobs count scoped to the workspace | Server state removed. A check of the scoped failed-jobs count was not done today. |
| Sign-up cut to email and password, no workspace field, show/hide password | **Done 2026-12-15.** Name is derived from email; workspace is created for the user. |
| Rename or hide Quality in the sidebar | **Done 2026-12-15.** Quality is hidden from the menu; the page and API still exist. |
| Small and dim text on landing and auth pages | **Done 2026-12-15.** Text below 14 px raised on landing and auth. Not viewed in a browser. |
| Stock photos on the landing page licensed or replaced | **Cannot check.** The three images in `web/img/` have no recorded licence. |

### 9.6 Open decisions (owner only)

1. **D1 Accent colour. Resolved 2026-12-16:** orange `#E85002` stays. No nude restyle.
2. **D2 Minimum age. Resolved 2026-12-16:** minimum age is 18 (`KLIPPD_MIN_AGE`).
3. **D3 Maximum source length.** Default set to 90 minutes (`KLIPPD_MAX_SOURCE_MINUTES`). Change after measured cost.
4. **D4 Free tier size.** Set after measuring cost per source minute.
5. **D5 Frame.io import.** Build after terms review, or never.
6. **D6 Private campaigns timing.** After the clipper tool and Drive import.
7. **D7 Payouts.** Never, or partner-based later.
8. **D8 Transcription and AI providers.** Pick on zero-retention terms and verify each.
9. **D9 Google Cloud project** for Drive Picker and Google sign-in. **Setup steps received 2026-12-16; keys not supplied yet.** Needed env vars: Google OAuth client ID, client secret, API key and project number (Picker app ID). Only client ID and API key reach the browser. Drive cloud-to-cloud transfer and Google sign-in wait on these keys.

### 9.7 Risks to watch

| Risk | Mitigation in the plan |
| --- | --- |
| TikTok access and audit refused | Keep export and manual links fully working; frame the use case as clippers posting their own edits; YouTube Shorts as fallback |
| Crowded market (OpusClip and others) | Win on campaign presets, the rule checker, local pricing and earnings tracking |
| Kenyan payout withdrawal limits | Confirm routes on each platform before a local beta |
| AI and large-file cost | Proxy analysis, time ranges, caps, usage ledger from the first user |
| Brand terms forbid third-party processing | Clear rights text, delete-after-export, no-training promise |
| Self-reported earnings claims | Treat income figures as marketing when setting prices |

### 9.8 Data model work list

| Change | State |
| --- | --- |
| `clips.approved_version_id` instead of `approved_by` and `approved_at` | Done (already in the model) |
| `social_posts.status` includes `outcome_unknown` | Done |
| `users.account_type`, `users.date_of_birth` | Done (`b2c3d4e5f6a7`) |
| New tables: `campaign_assets`, `campaign_members`, `usage_ledger`, `import_jobs` | Done (`b2c3d4e5f6a7`) |
| `campaigns`: new preset fields, `owner` or clipper flag, `ends_at`, `status` | Done (`b2c3d4e5f6a7`) |
| `assets.proxy_asset_id` | Done (`b2c3d4e5f6a7`) |
| `clip_candidates.workspace_id`, `clip_candidates.asset_id` | Done (`b2c3d4e5f6a7` adds `asset_id`) |
| `transcript_segments`: word-level timing | Done (`words_json`) |
| `social_posts`: drop `media_asset_id`, add typed `post_options` | `post_options_json` in use for flagged TikTok composer fields; `media_asset_id` kept for exports |
| Project states `partially_approved`, `publishing`, `published` derived, not stored | Done (`derive_project_status` reads clip states; called after render and publish outcomes) |

### 9.9 What is done in the repo that still counts

These exist and remain valid under the new plan: accounts, sign in, workspaces,
roles, workspace isolation; signed upload, chunked resumable upload on the
client, probe; audio extraction and the OpenAI adapter with the manual
transcript fallback; heuristic clip candidates with a clip count from 5 to 50;
9:16 render with captions, 5 overlay positions; review queue, approve, reject,
bulk, edit invalidates approval; approval tied to a version; campaign presets
with length range, required caption text and hashtags, platform list, rate,
minimum, cap; requirement checker that returns "cannot tell yet" for missing
input; export pack zip with captions, `requirements.txt`, `MISSING.txt`;
submissions with the minimum, cap and near-minimum list; quality evaluation set
screens; Admin page; S3 adapter; rate limits; privacy export, purge, account
delete; retention and backup scripts; queue monitoring; 72 tests; the rebuilt
landing page with SEO.

These do **not** count as validated yet: TikTok and YouTube live publishing and
metrics, S3, MinIO, Google Drive picker, YouTube API, analytics against real
platform data, real transcription, LLM ranking.

### 9.10 Next actions, in order

1. When D9 keys arrive: Drive Picker with cloud-to-cloud transfer, then Google
   sign-in. Both use the same Google Cloud project.
2. Clipper experience (R4): onboarding with a sample video, swipe review,
   one-tap export and copy-caption, low-data mode.
3. Trust work (R6): terms, privacy policy, takedown procedure, staff
   media-access reason. Verify each AI provider's no-training and retention
   terms.
4. Measure, then beta: run the evaluation set with the usage ledger on, to get
   usable-clip rate and cost per source minute together. Then invite 10 to 20
   clippers for an export-only beta.
5. Hold for now: S2 routes and screens, S3 payouts, R9 price. R8 stays on
   internal flag-only pieces until a TikTok developer app exists.

### 9.11 Code progress (2026-12-15)

Done in code and checked with tests (81 passed). API and worker start on the
new code. Migration at head `b2c3d4e5f6a7`. 86 API paths, 100 operations.

| Change | Where |
| --- | --- |
| `'URL' object has no attribute 'url'` fixed; plain message on any import failure | `services/imports.py` |
| Job timeout (`KLIPPD_JOB_TIMEOUT_SECONDS`, default 1800) and stuck-project recovery in the worker loop | `jobs.py`, `worker.py` |
| Stuck projects "42" and old "Local verification" cleared to `failed` (`stuck`), DB backup at `data/klippd.db.bak-before-migration` | `data/klippd.db` |
| Data model: `users.account_type`, `users.date_of_birth`, `assets.proxy_asset_id`, 16 new campaign brief fields, `clip_candidates.asset_id`, `transcript_segments.words_json`, `social_posts.post_options_json`, tables `campaign_assets`, `campaign_members`, `import_jobs`, `usage_ledger` | `models.py`, migration `b2c3d4e5f6a7` |
| Sign-up takes email and password only, derives a name, accepts `account_type` and `date_of_birth`, rejects age under 18 (`KLIPPD_MIN_AGE`) | `api/auth.py`, `schemas.py` |
| Campaign preset fields for marketplace, status, end date, allowed formats, disclosure hashtags, overlay off by default, music/story/collab, one-per-account, no-training, language, source link, theme notes, manual checklist | `services/campaigns.py`, `schemas.py`, web form |
| Brief reader: `POST /workspaces/{id}/campaigns/brief-preview` reads rules from pasted text, flags unclear lines, saves nothing; UI checks each rule before create | `services/campaigns.py`, `api/campaigns.py`, web |
| Check kinds `auto`, `confirm`, `cannot`; new checks for allowed format, disclosure hashtags, overlay allowed, one post per account, language, manual checklist; lifecycle warning; duplicate warnings; ranking hints | `services/campaigns.py` |
| Duplicate guard: same post link rejected (409 `duplicate_post`); clips with more than one post listed in earnings | `services/earnings.py` |
| Earnings: last 7 days total, best clip by views, duplicates list | `services/earnings.py`, web |
| Usage ledger: records source, transcription and render minutes; `GET /workspaces/{id}/usage`; optional monthly cap `KLIPPD_WORKSPACE_MONTHLY_MINUTES_CAP` | `services/usage.py`, `api/usage.py`, `pipeline.py` |
| Logging: request id on every line, `X-Request-ID` header, optional JSON (`KLIPPD_LOG_JSON`) | `logging_setup.py`, `main.py`, `worker.py` |
| Web: landing copy and CTA to “Import from Google Drive or upload a file”; direct-link import removed; sign-up has show/hide password and date of birth, no name or workspace field; 5-item sidebar; Quality and Analytics and Publishing out of the menu; text below 14 px raised on landing and auth; assets at `?v=5` | `web/app.js`, `web/styles.css`, `web/tokens.css`, `web/index.html` |

Still open and why (after 2026-12-16 see 9.12):

* Nude accent - closed. D1 resolved: orange `#E85002` stays.
* Google sign-in, onboarding, swipe review, one-tap export, low-data mode - UI work not built.
* Drive cloud-to-cloud transfer - needs Google Cloud keys (D9).
* Terms, privacy and takedown pages drafted in `web/legal/` (marked DRAFT, placeholder
  `contact@example.com`); need legal review, a real contact email and a takedown
  procedure. Staff media access reason still not built.
* Deployment stack is in the repo, but no host, Docker/Caddy run or GitHub Actions
  run yet.
* Price in KES - on hold until the measurement run.
* Stock photo licences in `web/img/` - cannot check.
* Overlay is applied only when the campaign says `overlay_allowed`.

### 9.12 Work done 2026-12-16 (no Google keys needed)

Decisions: **D1 orange `#E85002` stays**; **D2 minimum age 18**. Holds kept:
S2 routes and screens, S3 payouts, R9 price. R8: only internal composer fields
behind a feature flag. D9 setup steps are recorded in 9.6; keys not supplied.

| Change | Where |
| --- | --- |
| Postgres test gate: conftest uses `KLIPPD_TEST_DATABASE_URL`; `scripts/test_postgres.sh` uses that env var, Docker Compose, or a temp local PostgreSQL cluster (port 55432, trust auth), runs `alembic upgrade head` then the full suite. Test fixture DDL now commits (needed on Postgres). Postgres-only unique-constraint test added | `tests/conftest.py`, `scripts/test_postgres.sh`, `tests/test_postgres_gate.py` |
| R2 time range: project settings `source_start_seconds`, `source_end_seconds`; analysis uses only transcript inside the range and drops candidates outside; render uses absolute times; bad range returns 422 | `schemas.py`, `services/projects.py`, `services/pipeline.py`, `web/app.js` |
| R2 proxy: `make_proxy` job makes a 720p analysis copy; audio extraction uses the proxy if present, else the original; a proxy failure does not fail the pipeline | `media.py`, `services/pipeline.py` |
| R2 source length limit: probe fails with `source_too_long` and a plain message above `KLIPPD_MAX_SOURCE_MINUTES` (default 90) | `services/pipeline.py` |
| R2 delete-source: `POST /workspaces/{ws}/projects/{pid}/delete-source` deletes source, proxy and audio files and rows, keeps rendered clips; editor role, audit record; project button with confirm | `services/privacy.py`, `api/projects.py`, `web/app.js` |
| Error tracking: `capture_exception` logs JSON and posts to `KLIPPD_ERROR_WEBHOOK_URL` when set (log only when empty); wired to API unhandled-exception handler (returns `internal_error`) and worker crash path | `error_tracking.py`, `errors.py`, `worker.py` |
| Submission statuses: `pending`, `approved`, `rejected` (old `submitted` -> `pending`, `accepted`/`paid` -> `approved`); `paid` removed from earnings; `EarningsOut.paid` removed; `pending` total now excludes only `rejected` | `constants.py`, `schemas.py`, `services/earnings.py`, web earnings view |
| Duplicate post guard: DB unique index on `submissions (workspace_id, post_url)`; API catches `IntegrityError` and returns 409 `duplicate_post` | `models.py`, migration `c3d4e5f6a7b8`, `services/earnings.py` |
| Derived project states: `derive_project_status` reads states from clips; a rendering clip keeps the project in generating; called after render and after publish reconcile/resolve | `services/projects.py`, `services/pipeline.py`, `services/publishing.py` |
| R3 brief edit screen: paste-the-brief now opens an editable review-and-correct form for every rule (platforms, rate, payouts, length, hashtags, caption, formats, language, end date, checkboxes); unclear lines listed; saves only after the user corrects and confirms | `web/app.js` |
| R8 internal pieces only: `PublishPreviewOut.composer_fields` (privacy level options, comments/duet/stitch flags, disclosure default off, music consent) only when `KLIPPD_FEATURE_TIKTOK_COMPOSER` is on; chosen `post_options` stored in `social_posts.post_options_json`; no live TikTok call | `config.py`, `schemas.py`, `services/publishing.py`, `api/clips.py` |
| Web asset version `?v=6` | `web/index.html` |

**Tests run on 2026-12-16:**

* SQLite: 91 passed, 1 skipped (the Postgres-only test).
* PostgreSQL 18 through the gate: migrations `3e3e6adaf2fe` through
  `c3d4e5f6a7b8` applied, full suite 92 passed, exit 0.
* `node --check web/app.js` OK.
* API and worker restarted on the new code; `GET /health` returned 200; API
  reports 87 paths and 101 operations.
* Local DB check: project "42" is `failed`/`stuck`; no pending, running or
  retrying jobs; 5 old failed jobs remain as history (3 `provider_not_configured`,
  1 `no_candidates`, 1 old `import_url` error text); `submissions` table empty.
* Web screens were not viewed in a browser. Time range inputs, delete-source
  button, earnings status list and brief edit form are checked by code review
  and `node --check` only.

**Migration notes:**

* `c3d4e5f6a7b8` (down revision `b2c3d4e5f6a7`): renames submission status
  values, then adds unique index `uq_submissions_workspace_post_url` on
  `submissions (workspace_id, post_url)`. Checked before applying: no duplicate
  links in local data. Applied to `data/klippd.db`; backup made in `/tmp`
  before the run, older backup at `data/klippd.db.bak-before-migration`.
  Downgrade drops the index and maps `approved` back to `accepted`, `pending`
  back to `submitted`; old `paid` rows are not split out again.
* A fresh database needs both `b2c3d4e5f6a7` and `c3d4e5f6a7b8`. On Postgres the
  migration and the test fixture run in committed transactions; SQLite DDL is
  not transactional.

**Beta minimum checklist:**

| Item | State |
| --- | --- |
| Import: upload | In |
| Import: Drive | Waits on D9 keys |
| Clips | In |
| Review | In |
| Rule checker | In |
| Export with captions | In |
| Manual post log | In |
| Earnings | In |
| Postgres gate | In and passing |
| Error tracking | In; send to a webhook needs `KLIPPD_ERROR_WEBHOOK_URL` (log only without it) |
| Terms and takedown | DRAFT pages in (`/terms`, `/privacy`, `/takedown`); legal review and real contact are open (R6) |

### 9.13 Sprint backlog: done and undone (updated 2026-12-19)

Sprints match Section 9.3. "Done" means code and tests exist. It does not mean
a live outside service was tested, unless the row says so. The tree is pushed
to GitHub (`main`), so this list matches the remote.

Next work in order: run a real live flow on `https://klippd-web.vercel.app`
with an account, laptop worker and S3 bucket; run the live S3 and Neon checks in
`DEPLOY.md`; review and fill the DRAFT legal pages; then Drive Picker and Drive
transfer when D9 keys arrive; then R4 clipper UX; then the measurement run. On
hold: S2 routes and screens, S3 payouts, R9 price. R8 stays flag-only.

| Sprint | Done | Undone |
| --- | --- | --- |
| R0 Fixes now (100%) | Link-import fix, plain failure message, job timeout, stuck projects cleared, project "42" cleared, sign-up cut to email and password, copy and text size, nav, D1 orange kept | Nothing open in code. Not checked: failed-jobs count scoped to workspace; stock photo licences in `web/img/` |
| R1 Data model (100%) | `account_type`, `date_of_birth`, new campaign fields, tables `campaign_assets`, `campaign_members`, `import_jobs`, `usage_ledger`, `proxy_asset_id`, derived project states, unique post link index | Nothing open. `social_posts.media_asset_id` is kept for exports |
| R2 Import (84%) | Resumable upload, fail timeout and recovery, time range, 720p proxy, 90 minute limit, delete-source route and button, long-audio transcription in 15-minute MP3 chunks under 25 MB with timestamps offset and merged, streamed audio WAV, S3 adapter fixed (streaming upload, ETag/size cache with prune, signed URLs, server-side copy) and tested against MinIO; automatic delete of source, proxy and audio after export pack is built (on by default, project page note, audit entry); storage quota guard at 1 GB with admin warning at 80% and upload block at full | Drive Picker and Drive cloud-to-cloud transfer (wait on D9 keys). Live AWS S3 (tested against local MinIO only) |
| R3 Campaigns and checks (92%) | Full preset fields, brief reader, editable review-and-correct brief form, three check kinds, duplicate guard with DB unique index, lifecycle, ranking hints. Brief edit form viewed in a browser | LLM ranking pass (waits for the evaluation set) |
| R4 Clipper UX (48%) | 5-item nav, email and password sign-up, age field, copy, larger text, orange kept (D1). All 17 screens viewed at 1440x950 and 390x844; no horizontal overflow; "server is waking up" notice after 4 s of slow API and clears when the API answers; cross-origin sign-in, chunked upload, status and download checked in a browser | Google sign-in (D9 keys), onboarding with a sample video, swipe review with A/R/E keys, one-tap export and copy caption, low-data mode |
| R5 Earnings (98%) | Weekly total, best clip, near-qualifying list, post link and views entry, estimate labels, statuses `pending`/`approved`/`rejected`, `paid` tile removed, duplicate post blocked by DB constraint, note names missing views vs missing rate. Earnings screen viewed in a browser | None open in code |
| R6 Rights and privacy (55%) | Age 18+ check, no-training warning, delete-source route and button, automatic source delete after export pack (default on, clear project page note), privacy export and account delete, retention and backup scripts, DRAFT `/terms`, `/privacy` and `/takedown` pages with footer links and placeholder contact; pages describe only code behaviour | Legal review, real contact email, takedown procedure, staff media access reason with audit entry, verify AI provider no-training and retention terms |
| R7 Admin, jobs, observability (99%) | Admin ops page, job timeout, structured logs with request IDs, error webhook (`KLIPPD_ERROR_WEBHOOK_URL`) with Slack/Discord/raw JSON payloads, Postgres gate script with full suite on PostgreSQL 18, Dockerfile (FFmpeg and caption fonts), prod compose (api, worker, migrate, postgres, Caddy HTTPS), `.env.production.example`, pg_dump backup/restore scripts, `DEPLOY.md` with free-tier runbook first and rollback, trusted proxy CIDRs so rate limits see real client IPs only from the proxy, GitHub Actions CI (SQLite and PostgreSQL), Vercel static config (`vercel.json` and `web/vercel.json`) with CSP and cache headers, Render Blueprint with `/health/ready`, CORS origin allow-list (`KLIPPD_CORS_ORIGINS`), Groq/OpenAI-compatible transcription URL, Neon suspend/wake handling and channel_binding cleanup, admin storage warning; live web and API deployed (Vercel and Render) with health, headers, legal routes and CORS verified | Set a real error webhook URL. Run Docker/Caddy stack, run CI on GitHub, run live real-account sign-in, upload, worker, S3 and Groq checks, Gate F acceptance sign-off |
| R8 TikTok lane (30%, blocked) | Internal composer fields behind `KLIPPD_FEATURE_TIKTOK_COMPOSER`, `post_options` stored, no live call | TikTok developer app, live post, creator-info fetch, `PULL_FROM_URL`, live privacy and disclosure rules check |
| R9 Pricing and ledger (25%, on hold) | Usage ledger, hooks, monthly summary endpoint, optional monthly cap | Measurement run for cost per source minute, KES price, free tier size, credit estimate before a job |
| Quality evaluation gate (70%) | Quality page, `/evaluation` API, seed set, tests | Full measurement run with the usage ledger on (usable-clip rate plus cost per source minute). Licensed videos added by hand |
| S2 Private campaigns (10%, on hold) | Tables only | Owner campaign routes, source asset upload, member invites, submission review with reasons, UI |
| S3 Payouts (0%, on hold) | None | Payments partner, escrow, identity, disputes. Needs legal advice first |

**Free-tier private beta work (2026-12-19), per item:**

| Item | Commit | Verified | Not verified |
| --- | --- | --- | --- |
| 1 Vercel static web | `9f7a6f4`, `8981d16` | `vercel.json` at repo root and `web/vercel.json` for a Vercel project with root directory `web`: no build step, static `web/`, security headers and CSP, cache rules, legal rewrites; `web/config.js` points to `https://klippd.onrender.com`; live Vercel site sends CSP, X-Content-Type-Options, X-Frame-Options, Referrer-Policy, Permissions-Policy and HSTS on `/` and CSP on `/terms`; `/app.js` cache `max-age=3600`; `/terms`, `/privacy`, `/takedown` return 200; 2 config tests pass; `node --check` and JSON parse OK | Live sign-in, upload and playback not run with an account. A custom API domain needs a CSP change. Local browser test added the local HTTP API origin to `connect-src` and `media-src` only in the test server |
| 2 CORS and sessions | `38d3dba` | `KLIPPD_CORS_ORIGINS` comma list with trailing slash cleanup; explicit methods, headers and exposed headers; local two-origin browser test: sign-in, 35 MB chunked upload (6 chunks direct to API origin), status, finalize, complete and download pass. Live `https://klippd-web.vercel.app` origin: sign-in preflight returns 200 with `access-control-allow-origin`; a sign-in POST with an unused address returns 401 with `access-control-allow-origin` and `access-control-expose-headers`; 4 CORS tests pass | Session is a Bearer token in `localStorage`, not a cookie, so `allow_credentials=False` is deliberate. Live real-account sign-in not run |
| 3 Groq transcription | `23b5022` | `transcription_base_url` and `transcription_model` settings (defaults to OpenAI; Groq alias `groq` uses `whisper-large-v3-turbo`); 429 waits per `Retry-After` with backoff; segment timestamp parsing accepts seconds, milliseconds and nested words; chunking kept; 5 mock tests pass | No real Groq call (no key in env) |
| 4 Neon suspend and free-tier guards | `436f270` | URL cleanup strips `channel_binding` with a warning and maps `postgresql://` to `postgresql+psycopg://`; pool size 5 + 5 overflow, recycle 300 s, `pool_pre_ping`, 3 startup connect retries; storage quota 1024 MB: admin status `near_limit` at 80%, `full` at 100%, upload start returns 507 with plain message when full; admin page shows Storage tile and warning; 4 tests pass | No real Neon project (no URL in env or file) |
| 5 S3 storage providers | `18868fd` (variables and warning; warning code in `436f270`) | Admin storage warning and 1 GB cap test pass on local disk; exact Neon object storage and Supabase S3 variables are listed in `DEPLOY.md`; earlier MinIO S3 adapter tests pass | No `.env` file or S3 credentials here, so live tests against Neon object storage or Supabase S3 did not run |
| 6 Auto-delete source after export | `d088d91` | Default on (`KLIPPD_AUTO_DELETE_SOURCE_AFTER_EXPORT`); after export pack zip is built, editor role and above delete source, proxy and audio, keep rendered clips, write `project.source_deleted` audit with automatic flag; API exposes the flag; project page shows clear note; tests for on, off and viewer-denied pass | No live export pack download on the deployed stack |
| 7 Render API and wake state | `b37a43d` | `render.yaml`: free web service, root `backend`, install/build start, start runs Alembic then Uvicorn on `$PORT`, health `/health/ready`, secrets `sync: false`; `APP_ENV=production` refuses to start without Postgres, S3 and secret keys; `X-Forwarded-For` trusted only from proxy range `10.0.0.0/8`; web app shows "server is waking up" after 4 s and hides it on answer; 5 tests pass; browser slow-API check saw the notice and its removal; live `https://klippd.onrender.com/health/ready` returns 200 with `{"status":"ok","database":"ok","version":"0.1.0"}` | Live upload and worker flow not run. Render does not publish one fixed proxy range; check and set the trusted range in `DEPLOY.md` after the first deploy |
| 8 Landing counts | `2ccd96c` | No 1.2M, 480K or 2.4M captions in `web/`; landing page test and browser check pass | - |
| 9 Tests, Neon check and browser review | `533627a` | SQLite: 131 collected, 125 passed, 6 skipped, exit 0. PostgreSQL 18 through `test_postgres.sh`: 126 passed, 5 skipped, exit 0. `node --check web/app.js` and `web/config.js` OK. Chromium at 1440x950 and 390x844 with seeded data: 34 screenshots (17 screens per width), no horizontal overflow, no console errors, project page note, admin Storage tile, DRAFT legal pages, wake notice; cross-origin sign-in, chunked upload (35 MB, 6 chunks), status and signed clip download pass. Temp API on 127.0.0.1:8011 and local static stand-in on 127.0.0.1:8020; no direct-to-API or proxy upload went through the web origin | Live sign-in/upload/signed download not run. No direct `alembic upgrade head` or `verify_local.py` run against Neon (live health says database ok). No live Groq call |
| 10 DEPLOY runbook | `18868fd` | `DEPLOY.md` free-tier steps in order: Render service, Vercel project, set `KLIPPD_CORS_ORIGINS` and redeploy; env tables for Render, Vercel (none), laptop worker and source; Neon, S3, Groq, secrets; live S3/Neon checks; rollback; EC2 runbook kept in appendix; 7 targeted config/render tests pass after the live URL update; no secrets printed | Live S3 and Groq flows and worker job not run |

**Tests run on 2026-12-19:**

* SQLite full suite: 131 collected, 125 passed, 6 skipped (5 MinIO tests without env; PostgreSQL gate test), exit 0.
* PostgreSQL 18 through `test_postgres.sh`: 131 collected, 126 passed, 5 skipped (MinIO tests without env), exit 0.
* `node --check web/app.js` and `node --check web/config.js`: OK.
* Browser (Chromium via Playwright, temp servers): two origins `http://127.0.0.1:8020` (static web) and `http://127.0.0.1:8011` (API). Sign-in, chunked upload UI (35 MB, 6 chunks), upload status, finalize, complete, signed clip download, wake notice, 34 screenshots at 1440x950 and 390x844, zero console errors after the local test server allowed the local API origin for media. No horizontal overflow.
* Not run on that date: Docker build, compose stack, Caddy HTTPS, GitHub Actions, real EC2.

**Live free-tier deployment (2026-12-19, after `8981d16`):**

* Web: `https://klippd-web.vercel.app` serves `config.js` with `apiBaseUrl: "https://klippd.onrender.com"`; `/`, `/terms`, `/privacy`, `/takedown` return 200; security headers and CSP are present. The live Vercel project uses root directory `web`, so the first live deploy ignored the root `vercel.json`; `web/vercel.json` now supplies the same headers, cache rules and rewrites. Both config files are checked by `tests/test_vercel_config.py`.
* API: `https://klippd.onrender.com/health/ready` returns 200 with `{"status":"ok","database":"ok","version":"0.1.0"}`. Preflight from `https://klippd-web.vercel.app` returns 200 with that allow-origin. A sign-in POST with an unused address returns 401 with the allow-origin and exposed headers. No account or other production data was created.
* Not verified live: sign-in with a real account, sign-up, upload to S3, worker processing, transcription, playback, download, publish. No Neon/S3/Groq credentials are in this workspace. Docker, Caddy, CI and EC2 still not run.

**Private-beta deployment work (2026-12-17), per item:**

| Item | Commit | Verified | Not verified |
| --- | --- | --- | --- |
| 1 email-validator | `6824302` | Fresh Python 3.14 venv installed `requirements.txt` and imported `app.main` (version 0.1.0) | - |
| 2 S3 adapter | `6fcfe6b` | 5 tests against local MinIO RELEASE.2026-12-14: put/get/delete, signed URL GET, 32 MB `save_stream` peak memory under 16 MB, cache refresh after outside change and prune to 4 MB, `copy_to_workspace` server-side copy | Real AWS S3 (no keys) |
| 3 Long audio | `603336d` | 90-minute generated WAV with a fake provider: 6+ MP3 chunks each under 25 MB, timestamps offset and merged | Real transcription provider on 90 minutes |
| 4 Landing counts | `13b9863` | 1.2M / 480K / 2.4M captions removed from `web/app.js`; landing page viewed in browser | - |
| 5 Deployment stack | `39579fd` | Bash syntax OK; `backup_postgres.sh` and `restore_postgres.sh` tested on temp PostgreSQL 18 (backup written, restore refuses without `--yes`, restore with `--yes` brings value 42 back); trusted-proxy rate-limit test passes in the suite | Docker image build, compose stack, Caddy HTTPS (Docker not installed here); real EC2 and AWS S3 |
| 6 GitHub Actions CI | `ecdd367` | Workflow file: SQLite job and PostgreSQL 16 service job, `alembic upgrade head`, full pytest | Not run on GitHub yet |
| 7 Error webhook | `41c235a` | Tests for Slack (`text`), Discord (`content`) and raw JSON payloads; non-2xx responses logged | Not sent to a real Slack or Discord webhook |
| 8 Legal drafts | `aae7f4e` | `/terms`, `/privacy`, `/takedown` routes, DRAFT banner, placeholder `contact@example.com`, favicon; route tests pass; pages viewed at desktop and mobile | Legal review, real contact email and takedown procedure |
| 9 Screens | `dec6a7d` | 34 screenshots at 1440x950 and 390x844 in Chromium via Playwright on seeded data: landing, sign in, sign up, legal, projects, project, clip, campaigns, earnings, connections, analytics, quality, publishing, settings, admin; no horizontal overflow; video preview loaded (readyState 4, 1080x1920); earnings note and legal favicon fixed | Real upload, transcode and publish flows |

**Tests run on 2026-12-17:**

* SQLite: 109 collected, 104 passed, 5 skipped (MinIO tests need env), exit 0.
* PostgreSQL 18 through `test_postgres.sh`: 104 passed, 5 skipped, exit 0.
* MinIO S3 tests with env: 5 passed.
* `node --check web/app.js` OK. Fresh venv import OK.
* Not run: Docker build, compose stack, Caddy HTTPS, GitHub Actions jobs, real AWS S3, live Slack/Discord webhook, real transcription provider.

**Build check 2026-12-19:**

* `python -m compileall` on `backend/app`, `backend/migrations`, `backend/scripts`: OK.
* `import app.main` (version 0.1.0): OK. `node --check web/app.js`: OK.
* `alembic upgrade head` on a fresh temp SQLite database: OK.
* Temp API and worker started on port 8011 with a temp data dir; `backend/scripts/verify_local.py`: 25 passed, 0 failed. This covers sign up, upload, probe, missing speech key message, manual transcript, clips generated and rendered with FFmpeg, download, approve, publish needs connection, analytics, export, system status and jobs.
* Fixed `verify_local.py` to use `target_clips: 5` (schema minimum is 5) and to note that `KLIPPD_API_BASE_URL` must match the test server port.
* Docker build, compose stack and Caddy HTTPS still not run (Docker is not installed here).

Other open items that do not belong to one sprint:

1. Version control is in place since 2026-12-17: repo pushed to
   `https://github.com/iamkn1ght/Klippd` (branch `main`).
2. Deployment: live free-tier private beta on Vercel (`https://klippd-web.vercel.app`)
   and Render (`https://klippd.onrender.com`), with Render health `database: ok`.
   Web config, headers, legal routes and CORS preflight are verified live. Not
   verified live: real-account sign-in, sign-up, S3 upload, worker job,
   transcription, playback, download, publish. Docker image, compose stack,
   Caddy HTTPS, GitHub Actions run, live EC2/S3 and live Groq are not run.
3. UI was viewed in a browser on 2026-12-17 and 2026-12-19 at 1440x950 and
   390x844 on seeded data. No horizontal overflow, no console errors. On
   2026-12-19 a real 35 MB browser chunked upload, status and download ran
   against the local API. Not viewed: processing of a browser upload (transcode
   was seeded by the worker), live publish and live provider flows.
4. Live tests: S3 adapter tested against local MinIO (including signed URLs and
   `copy_to_workspace`); backup/restore tested on temp PostgreSQL 18. Not live
   tested: Google Drive, YouTube API, AWS S3, real transcription, TikTok or
   YouTube publishing.
5. Stock photo licences in `web/img/` have no record.
6. After release: billing, scheduling calendar, team invites, more platforms.

