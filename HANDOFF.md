# Handoff

## Daily Pipeline and Environment Repair (2026-12-02)

- Repaired the reported dashboard-test collection blocker by declaring `httpx2` in the test extra and adding a 60-second `pytest-timeout` default. Added `tzdata` for Windows timezone database support. The current `.venv` has not installed these added packages yet, so the dashboard test remains uncollectable in this environment.
- Added an explicit Python 3.11/3.12 runtime guard and actionable error in `run.py`.
- Wired the daily runner to score newly fetched jobs, generate and verify eligible per-job CVs, create reviewed application drafts with fact-checked cover-letter documents, and create local LinkedIn message drafts. Auto-submit remains disabled. Dry-run permits read-only public source fetches but suppresses Gmail access/drafts and all sends/submissions.
- Added per-item pause checks and database audit entries for daily stages, job scoring/CV/application preparation, LinkedIn drafts, email drafts/sends/bounces/replies, ATS form fills/submission events, and pause/stop controls. Outbound HTTP/navigation calls have finite timeouts.
- No schema change or migration was made.

### Verification from the user's Windows run and follow-up repair

- `pip install -r requirements.txt` succeeded on the user's Windows environment. `httpx2 2.17.0`, `tzdata 2026.6`, and `pytest-timeout 2.4.0` were installed.
- Root cause of the one test failure in the user's first full run: `tests/test_phase6_dashboard.py` hand-created an outdated `sources` table without `method`; the current `/sources/add` route correctly inserts `method`. Updated that test fixture to match the registry columns. No production schema or route change was needed.
- Latest full suite after the fixture and fetch-reporting fixes: **89 passed, 1 skipped, 0 failed in 11.03s** (`pytest -q -rs --timeout=60`). Skip: `tests/test_phase1.py:34`, because the private resume fixture is not included in a clean clone. The full run used a fresh `--basetemp` directory because the shared Windows pytest temp cleanup path raised `PermissionError` in an earlier isolated attempt.
- The user's first full run before those fixes reported **87 passed, 1 failed, 1 skipped in 11.43s**. The single failure was the stale test fixture described above.
- The user's Ollama service responded at `127.0.0.1:11434`; `ollama list` showed `qwen3:4b`, `qwen3:8b-q4_K_M`, and `nemotron-3.5-lightning:latest`. This proves service/model availability only; the dry run had no job to process, so an actual local CV generation call remains unverified.
- The user's `run.py sources` and `run.py daily --dry-run` output showed DNS resolution for `boards.greenhouse.io` failed (`getaddrinfo failed`). The Greenhouse source remained inactive/discovery-only and produced zero jobs. Scoring, CV tailoring, application preparation, and LinkedIn drafting each processed zero jobs; no application was queued. Gmail stages were suppressed in dry-run; no email or application was sent/submitted. The captured transcript did not include `$LASTEXITCODE`.
- The pasted dry-run summary showed `sources_failed: 0` even though the inspection stored a page-fetch DNS error. The daily runner now surfaces inspection errors and classifies a page transport error as a failed source; a regression test covers this mapping. A live rerun after this reporting correction is not verified because the source remains inactive and network resolution failed.
- No schema change or migration was made. `FEATURES.md` keeps scoring and daily automation partial until actual jobs flow through a live fetch and local CV/application-draft workflow.

### User-side verification commands

Run in PowerShell from the repository (the path must be quoted because it contains spaces):

```powershell
Set-Location -LiteralPath "C:\Users\Abhishek Sharma\OneDrive\Desktop\Job Agent github\job-agent"
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip show httpx2 tzdata pytest-timeout
.\.venv\Scripts\python.exe -m pytest -q --timeout=60
ollama list
Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 5 | ConvertTo-Json -Depth 4
.\.venv\Scripts\python.exe run.py sources
.\.venv\Scripts\python.exe run.py daily --dry-run
```

If public DNS is restored, rerun `run.py add-website <public-careers-URL>` to test a real source, then `run.py daily --dry-run`; paste the complete output. Do not treat the zero-job run above as proof of fetch-to-approval-queue behavior.

## Repository Privacy Baseline (2026-12-02)

- The personal resume was removed from the current Git index with `git rm --cached`; the local PDF remains in `inputs/` and is ignored.
- `.gitignore` now excludes environment files (except `.env.example`), databases, logs, `data/`, `inputs/`, outputs, screenshots, virtual environments, Chrome profile folders, node modules, and test caches.
- Test fixtures use a generic candidate name. The resume parser test skips when the private resume fixture is absent from a clean clone.
- Live ATS scripts containing real contact details are ignored and were not included in the baseline.
- The resume remains present in earlier Git history. History has not been rewritten; purge commands are provided separately for explicit user approval.
- No Chrome profile directory was present inside the repository during this audit.

## Phase 8: Daily Pipeline (Codex)

### Implemented
- Added `python run.py daily [--dry-run]`. The runner logs named pipeline stages, isolates fetch failures per source, writes logs under `data/logs/`, and prints/saves a one-page Markdown summary under `data/`.
- Fetch runs only enabled registry sources. Existing source adapters do URL-level duplicate prevention while ingesting. Gmail inbox processing uses the existing local Ollama classifier; email and follow-up output remains pending approval. This runner has no email-send path and does not submit applications.
- Added `scripts/register_daily_task.ps1 -Time HH:mm` to register a daily interactive-user Windows task. It does not wake the machine and starts only when the user session is available.

### Dry-run evidence (2026-12-01, local time)
- First `python run.py daily --dry-run`: **failed setup check** because the shell's system Python 3.12 did not have Alembic installed. No pipeline work or outbound actions occurred.
- Reran with `.venv\Scripts\python.exe run.py daily --dry-run`: final command exited **0** and wrote `data/daily_summary_20261201_193129.md` (ignored runtime artifact) and `data/logs/daily_20261201_193129.log`.
- Observed: enabled sources **0**, jobs found **0**, open jobs **0**; cold-email candidates/drafts **0/0**; due follow-up drafts **0**; daily email counts drafted/approved/sent/bounced/replied **0/0/0/0/0**. No email was sent, no application submitted, and no Gmail draft was created.
- Inbox stage **failed** with `RuntimeError: Install the google-auth and google-auth-oauthlib dependencies to use Gmail OAuth`; no inbox access occurred. Gmail OAuth consent/client credentials were not exercised.
- Scoring, tailoring, application preparation, auto-submit and LinkedIn message stages were reported as skipped because the corresponding callable workflows or explicit approval configuration are not present in this checkout. These are incomplete features, not passing work.

### Status
- Passed: requested dry-run command execution using project `.venv`; stage-level failure isolation; summary and log artifact creation; no send or submission.
- Failed: system-Python invocation due to missing Alembic; Gmail inbox stage due to missing OAuth dependencies.
- Skipped: live fetch (no enabled sources), real Gmail access, task registration (not created during implementation), and the absent score/tailor/LinkedIn/application workflows. The full daily pipeline is therefore not complete yet.

Phases 1–6 are complete per the user's current project status. Codex owns the shared schema and backend. Phase 7 Gmail is in development; actual Google OAuth and inbox verification remain pending.

## Phase 2: Source Centre (Codex)

### Implemented
- Expanded `sources` registry and added `source_discoveries`; Alembic revisions `0002_source_centre` and `0003_source_identity_index` migrate existing Phase 1 databases and enforce source URL uniqueness. CLI initialization applies migrations.
- Added `add-website`, `sources`, `newly-discovered`, `approve-discovery`, `fetch-source`, `parse-job-alert`, and `gmail-alerts` commands. The Add Website probe detects 16 ATS URL/page signatures, checks public board APIs where supported, feed links and schema.org JobPosting JSON-LD, records robots/terms evidence, and stores extracted jobs idempotently. Enabling requires at least one extracted job, robots allowing the page, and a successful terms-page fetch.
- Added universal JSON-LD extraction, Greenhouse/Lever/Ashby/SmartRecruiters API probes, Jobicy/Arbeitnow/Hacker News public API fetchers, and an optional plain Playwright Chromium render path. No stealth plugins or search-engine results are used.
- Added Gmail installed-app OAuth (`gmail-auth`) for the official API `gmail.readonly` scope, refresh support, and read-only alert fetch (`gmail-alerts`). OAuth JSON credentials must be supplied under ignored `data/`; refreshable OAuth token JSON is base64-encoded in untracked `.env`, never SQLite. Phase 7 extends the grant with `gmail.compose` for drafts and approved sends.
- Added `SOURCE_REGISTRY.md` and `ATS_COMPATIBILITY.md`; aggregator coverage and terms research is recorded. Paid API tiers are not enabled.

### Tests and live checks
- Passed: 18 unit tests, including all 16 ATS URL signatures, JSON-LD `@graph` extraction, plaintext/HTML job-alert parsing, duplicate source/job prevention, and Jobicy response mapping.
- Passed: compile check and Alembic upgrade on the existing local database.
- Failed: live `add-website https://boards.greenhouse.io/airbnb --activate` could not resolve external DNS in this environment (`getaddrinfo failed`). It correctly stayed disabled. No live API extraction or terms check is claimed.
- Skipped: Gmail inbox dry run because no OAuth client JSON/consent is configured; no inbox was read. Playwright live rendering skipped because Playwright is not installed in the current environment (dependency is declared; Chromium setup is still needed). Adzuna/Jooble/The Muse live API checks skipped pending free registration credentials.
- Remaining: external network availability and user Gmail OAuth setup; inspect site terms evidence before enabling each new site. Counts remain null until real searches run.

## Phase 7: Gmail Module (Codex)

### Implemented
- Alembic revisions `0004_phase7_email` and `0005_email_reply_headers` add the local inbox, approval outbox, and do-not-contact tables.
- Gmail OAuth uses `gmail.readonly` plus `gmail.compose` (draft creation and sending); refreshable credentials are kept only in the ignored `.env` as `GMAIL_TOKEN_B64`. OAuth itself uses a desktop OAuth client file under ignored `data/`.
- `email-sync` reads inbox messages through Gmail API without marking them read; classification uses only `OllamaClient` with `data_class="personal"`. Recruiter, interview invite, and info-request mail receive local-model reply drafts saved to Gmail and the local outbox as `pending approval`.
- `cold-email-draft` requires a confirmed contact whose email is sourced from the official company domain or the job post, a confirmed profile name and at least one confirmed resume fact. The generated cold email uses only those facts and job title, stays under 120 words, and includes an opt-out line.
- The loopback-only `/email` dashboard shows inbox messages (interview invites first) and pending drafts. Only its per-draft **Approve and send** action can call the Gmail send API. Default cap is 20 sent messages per local day; `COLD_EMAIL_DAILY_CAP` overrides it.
- Duplicate person and company-role outreach is blocked. Do-not-contact, bounce suppression, reply/opt-out detection, follow-up cancellation and one pending follow-up draft after five days without reply are implemented. `email-sync` scans seven days first, then queues due follow-up drafts; `email-report` writes daily counts under ignored `data/`.

### Tests and live checks
- Passed: full suite **25 passed**; Phase 7 unit cases **7 passed** for daily cap, duplicate prevention, confirmed-fact draft restrictions, do-not-contact, bounce handling, local-only label classification, and single five-day follow-up/opt-out cancellation.
- Passed: compile check, Alembic upgrade to `0005_email_reply_headers`, and `git diff --check`.
- Failed attempt: an initial Phase 7 pytest invocation omitted `src` from `PYTHONPATH` and failed collection (`ModuleNotFoundError: job_agent`). After adding the project source path, the full suite passed.
- Fixed during verification: the first local page render hit missing Windows `tzdata`; report dates now use India's fixed UTC+05:30 offset. The final email review page returned HTTP 200 in its empty state.
- Skipped: real inbox dry run and live Gmail draft creation/sending tests. This checkout has no OAuth client JSON, stored Gmail token, or installed `google-auth-oauthlib`, so no OAuth flow was started and no mailbox was accessed. No email was sent.
- Skipped: interactive browser and dashboard send test. The page function smoke check passed, but the Gmail-backed approval action was not exercised.
- Next: place a Google desktop OAuth client JSON at `data/gmail_oauth_client.json`, install project dependencies, run `python run.py gmail-auth`, then run `python run.py email-sync` for the requested read-only inbox dry run.


## Phase 5: Playwright Form Filler (Antigravity)

### Implemented
- `src/job_agent/ats/profile.py`: `load_verified_profile()` reads only `verification_state == 'confirmed'` rows from `profile_fields` and `answer_bank`, plus the latest `resume_source` from `documents` (with `config.resume_path` fallback).
- `src/job_agent/ats/base.py`: `PlatformFiller` using standard Playwright Chromium (no stealth plugins, anti-detection tools, or proxies). Implements:
  - `detect_blocker()` for CAPTCHA, login walls, and MFA -> marks `"manual action required"`.
  - Pre-submit full-page screenshot + stop (`status="ready_for_review"` when `approved=False`).
  - `needs_my_answer` collection for salary, work authorization, legal/demographic, and custom questions.
  - `detect_confirmation()` on approved submit -> marks `"applied"` only when confirmation text/ID is detected, otherwise `"unconfirmed"`.
- Platform modules: `greenhouse.py`, `lever.py`, `ashby.py`, `workable.py`, and `__init__.py` (`detect_platform`, `get_filler`).

### Actually Tested
- `python -m pytest tests/test_phase5_ats.py -q`: **4 passed in 0.11s** (platform detection, confirmed-only profile/answer loading, sensitive question/blocker detection, confirmation detection).
- Live form testing against `data/job_agent.db` jobs: **not completed** — `data/job_agent.db` currently has `jobs = 0` and all 8 `profile_fields` in `pending` state. Live Playwright run on `jobs.ashbyhq.com/ashby` timed out/stalled in the sandboxed environment without network access.

## Phase 5b: Assisted Fill Mode (Antigravity)

### Implemented
- `scripts/launch_assisted_chrome.bat`: Launches Chrome with `--remote-debugging-port=9222 --remote-debugging-address=127.0.0.1 --user-data-dir="%LOCALAPPDATA%\JobAgent\ChromeProfile"`.
- `src/job_agent/ats/assisted.py`:
  - `AssistedFillSettings` & `load_assisted_settings()`: LinkedIn is **OFF by default** (`assisted_fill.linkedin_enabled = False`); daily caps default to `10` per site and `5` for LinkedIn, tracked in `audit_log` without schema changes.
  - `AssistedFiller.fill_current_page()`: Attaches to `http://127.0.0.1:9222` via `connect_over_cdp`, never reads/copies/stores cookies, passwords, or tokens, checks `detect_blocker()`, fills verified fields with human-paced typing (`delay=45ms`), uploads tailored/verified resume, highlights empty fields on the page and lists them in `needs_my_answer`, and **STOPS** without clicking Submit/Apply/Send/Next.
  - `AssistedFiller.read_confirmation_only()`: Read-only confirmation check on the active tab after user submits.

### Actually Tested
- `python -m pytest tests/test_phase5_ats.py tests/test_phase5b_assisted.py -q`: **6 passed in 0.13s** (`normalize_site_key`, default settings with LinkedIn OFF, daily cap counting in `audit_log`).
- Live CDP testing on 3+ logged-in sites (Naukri, Indeed, Foundit, Wellfound, Internshala): **not yet run** — requires launching `scripts/launch_assisted_chrome.bat` on the user's desktop, logging in, and opening target job pages.

## Custom CV engine (Codex)

### Implemented
- Alembic revision `0006_custom_cv_engine` adds exact-source text and fact status to the fact bank, CV family/fact mapping/match/approval/verification/generation metadata, and editable role families. Existing facts are backfilled from their prior statement and marked verified only when the prior verification state was confirmed; legacy source text is therefore the stored statement, not guaranteed original document text.
- Confirmed profile facts can be synced into the fact bank. Resume lines are imported as unverified until explicitly confirmed. Only confirmed verified/self-reported facts are eligible for generation.
- Six requested default families, add/disable operations, base drafts, job drafts from an approved base, skill-gap lists, local Ollama ranking/rewriting, deterministic fact-ID/token/number checks, blocked drafts, DOCX/PDF export after approval, CV-to-application linking, and dashboard diff/edit/review are implemented.
- Viewing `/cvs` is read-only. An explicit bootstrap action imports confirmed profile data and seeds default families. CV actions record redacted audit events.

### Tests and live checks (2026-12-01)
- Passed: full current suite **34 passed in 2.20s**, including all existing Phase 1–8 tests and new custom-CV tests.
- Passed within the suite: legacy migration backfill; unverified fact blocking; Rust/Kubernetes and unsupported-number injection rejection; gap reporting; local-only model guard; export and one-page PDF; no DOCX tables; approval before attachment; dashboard read-only/bootstrap; redacted audit data.
- Passed: `git diff --check` is pending final closeout below.
- Skipped: personal CV generation against the user's confirmed profile and real open job. Local DB inspection found zero confirmed facts/profile fields and zero open jobs. The available local Ollama models were inspected, but model-backed generation on personal data was not run.
- Skipped: visual review of generated PDF with the user's real content; PDF export replaces characters outside Windows-1252. DOCX keeps Unicode.
- Limits: skill-gap detection recognizes a fixed vocabulary; unknown terms may not be reported. Matching is a heuristic, not a hiring probability. There is no current confirmed name/contact fact in the local DB, so generated CVs cannot invent one.

### Automation inventory

| Trigger | Data used | Action | Approval | Failure behavior | Success verification | Audit log |
|---|---|---|---|---|---|---|
| User runs `cv-facts` or selects dashboard bootstrap | Confirmed profile fields and current fact bank | Add missing confirmed facts; seed default families on bootstrap | Explicit user command/button; imported facts retain verified/self-reported provenance | Raises/logs operation error; no CV export | Returned inserted count and fact list | `cv_profile_facts_synced`, `cv_default_families_seeded` |
| User runs `cv-generate-bases` or dashboard base generation | Eligible facts, family descriptions, local Ollama | Rank facts and create pending base CVs | Review and approve each CV before export/use | Model/verification error blocks approval/export | Independent fact mapping report | `cv_generated` and generation outcome |
| User requests a job CV | Open job text, approved family base, eligible fact bank, local Ollama | Reorder/select/rephrase mapped facts; report known skill gaps | User reviews/edits/approves before export or attachment | Verification failure leaves blocked/pending record; no export/attachment | Saved verification mapping and approval-gated export | `cv_generated`, `cv_approved_exported`, `cv_attached_to_application` |

### Schema log
- `0006_custom_cv_engine` is the schema change for this work; see `SCHEMA.md`. No Tier 1 schema changes have been made.

## Tier 1 (Codex)

### Audit and implementation
- Audit found the Tier 1 tables (`saved_searches`, `job_snapshots`, `company_research`) already present from the forward-compatible Phase 1 schema, but no Tier 1 service/workflows. The dashboard had only basic title/description, status, and remote-mode text filters.
- Added `tier1.py` using existing tables, CLI commands (`job-search`, `saved-search-add`, `saved-search-run`, `job-snapshot`, `company-evidence`), and structured/Boolean filtering in the existing jobs page. No schema migration or new dependency was added.
- T1-01: title aliases, required/preferred skill text, country/state/city/time zone, employment/remote, salary bounds/currency are evaluated where data exists. Other requested dimensions are surfaced as unknown; they are not inferred.
- T1-02: exact phrase/keyword, AND/OR/NOT and small title alias rules work locally. Semantic/vector search is not implemented.
- T1-03: saved queries, career-path text and manual reruns work. Schedule is stored as a preference only; there is no automatic scheduler or search expansion. Saved searches are created disabled.
- T1-04: country/work authorization is evaluated only from explicitly supplied profile data; missing data returns unknown.
- T1-05: manual snapshots record changed fields and preserve the original posting URL. Automatic polling, dedupe integration, and live URL closure checks are not implemented.
- T1-06: evidence excerpts and source URLs can be recorded and listed. Automated public research and employer verification are not implemented; recorded evidence defaults to `unreviewed`.

### Tests and live status
- Before Tier 1 implementation: full suite **34 passed in 2.20s** (Custom CV closeout and prior phases).
- Tier 1 tests passed individually: structured filters/unknowns **1**, Boolean search **1**, saved-search roundtrip **1**, eligibility unknown states **1**, snapshot change detection **1**, company evidence validation/storage **1**.
- Passed: full suite after dashboard integration **41 passed in 2.30s**. `job-search --help` exited successfully. `git diff --check` passed with a line-ending conversion warning for README.
- No real jobs, profile eligibility, public company evidence, network link checks, or scheduled search were available/run. Tier 1 features remain `in development`, not `verified`, in `FEATURES.md`.

### Automation inventory

| Trigger | Data used | Action | Approval | Failure behavior | Success verification | Audit log |
|---|---|---|---|---|---|---|
| User opens `/jobs` or runs `job-search` | Locally stored jobs and optional JSON filters/query | Filter/search records locally | No | Invalid filter JSON falls back to empty filter in dashboard; CLI JSON parse fails visibly | Returned matching job rows | None currently |
| User runs `saved-search-add` / `saved-search-run` | User query, filters, optional career-path and schedule preference; stored jobs | Save a disabled search or execute manually and update `last_run_at` | User initiates each run; no automatic execution | Missing search raises a visible error | Result rows and `last_run_at` | None currently |
| User runs `job-snapshot <id>` | Current local job fields | Append snapshot and changed-field list | User initiates | Missing job raises a visible error; no external fetch | Snapshot row and returned changed fields | None currently |
| User runs `company-evidence` | User-entered URL, claim and evidence excerpt | Store/list evidence with default `unreviewed` confidence | User supplies/reviews evidence | Missing required evidence fields rejected | Evidence row returned from DB | None currently |

### Schema log
- No Tier 1 schema changes. Existing JSON and record tables were reused. Automation limitations are recorded above and in `FEATURES.md`.

## Tier 2 (Codex)

### Audit and implementation
- Baseline test gate before Tier 2: full suite **41 passed in 2.43s**. This is test-suite evidence only; it does not make Phase 8's documented missing workflows complete.
- Reused existing `contacts`, `interactions`, `notifications`, `emails`, `email_inbox`, `email_outbox`, and `audit_log` tables. No migration or dependency was added.
- T2-01: `contact-add`, `contact-confirm`, `contacts`, `interaction-add`, and `interaction-history`. User-provided public-page URLs are pending review until confirmed; confirmation checks the source hostname against the company's stored domain. Duplicate email contacts for a company are not added twice. No people search or page crawler is implemented.
- T2-02: `networking-draft`, `networking-drafts`, `networking-review`, plus `/networking` dashboard review. A local template uses a confirmed name, one confirmed fact, a confirmed contact, and optionally a stored job title. Review marks a draft approved for copying; it does not send. No direct referral claim or outreach delivery is generated.
- T2-03: `followup-schedule`, `followups-due`, `followup-review`, plus `/followups`. Per-item delay or timezone-aware due time is supported for applications, contacts, proposals, interviews, and offers. Reminders are local. Due-list processing cancels records after inbound contact/application mail or interactions and after terminal/replied statuses. Proposal replies need the proposal status to be updated because the existing interaction schema has no proposal link.
- T2-04: Gmail sync now stores deterministic visible-link/title extraction and conservative job/application matching in the existing `emails.extracted_json` fields. Exact stored job links take precedence; a unique stored title can match; ambiguous messages stay unlinked. HTML anchor URLs are retained. Existing Gmail API inbox reading, local Ollama classification, and pending-approval reply drafts are reused. Existing locally stored Phase 7 inbox rows are enriched once on the next sync. The email review page displays extraction/match status.

### Tests and live status
- Tier 2 focused tests exercise contact source/domain confirmation and deduplication, interaction history, networking draft provenance/review, per-type reminders and cancellation, Gmail parsing/extraction/matching, local classification/reply drafting, dashboard review, and redacted audit events.
- Passed: focused Tier 2 suite **14 passed in 1.55s**; final complete suite **55 passed in 3.30s**.
- Passed: `contacts --help`, `followups-due --help`, and `email-sync --help`; `git diff --check` passed with the README line-ending conversion warning.
- One interim dashboard test initially failed because the page listed only pending drafts; it was corrected to show reviewed records and the Tier 2 tests then passed.
- Failed in final verification: **0**.
- No real public contacts, Gmail account, inbox, or real job/application messages were accessed. Gmail tests use an isolated fake API and local fake model; no message was sent. OAuth credentials are still absent, so the live Gmail dry run remains skipped.
- Test fixture data was confined to temporary SQLite databases; no contact, email, job, or profile fixture was added to the user's production database.
- Features remain `in development` in `FEATURES.md`; none is marked verified based on UI or unit tests alone.

### Automation inventory

| Trigger | Data used | Action | Approval | Failure behavior | Success verification | Audit log |
|---|---|---|---|---|---|---|
| User runs `contact-add`, `contact-confirm`, or interaction commands | Company domain, user-provided public URL/contact details, interaction notes | Store pending contact; confirm only matching company host; record history | User verifies public listing before `contact-confirm`; adding/listing requires no approval | Invalid URL/email or unrelated host rejected; duplicate returns existing record | `contacts`/`interaction-history` output | `public_contact_recorded`, `public_contact_confirmed`, `interaction_recorded`; details omit contact body/email |
| User runs `networking-draft` | Confirmed contact/source, confirmed profile name/fact, optional stored job | Save local message in `notifications` as pending | Review needed before copying; no send action exists | Missing confirmed inputs fail closed; dedupe returns existing draft | `networking-drafts` or `/networking`; explicit review state | `networking_draft_created`, `networking_draft_reviewed`; no message body in log |
| User schedules or checks reminders | Entity IDs/status, user delay/due time, inbound interactions/email records | Store local reminder; list due; cancel stale reminders; mark complete/cancel | User initiates scheduling and review; no external message action | Invalid entity/time/state rejected; stale item is cancelled and logged | CLI or `/followups` shows pending/due state | `followup_reminder_scheduled`, `followup_reminder_cancelled`, `followup_reminder_reviewed` |
| User runs `email-sync` or daily inbox stage | Gmail API message, local job/application records, local Ollama output | Classify locally, extract visible links/titles, link only exact/unique match, create Gmail reply draft where eligible | Gmail OAuth consent required; reply remains pending approval; sending still requires its existing individual dashboard approval | Per-message errors are returned; unmatched/ambiguous messages remain unlinked; no send on failure | `email_inbox`, `emails.extracted_json`, pending reply draft and match status in email dashboard | `gmail_message_processed`, `gmail_reply_draft_created`, or redacted `gmail_message_processing_failed`; no message body or sender in details |

### Schema log
- No Tier 2 schema changes. Generic notification/email JSON fields and existing contact/history tables were reused. No new paid dependency was added.

## Tiers 3 and 4 (Codex, 2026-12-01)

### Scope and implementation
- Read `FEATURES.md`, `ARCHITECTURE.md`, `TASKS.md`, and `HANDOFF.md` before implementation. Baseline at start: **55 tests passed** (recorded immediately before this turn's work). Existing Tier 3/4 service workflows were absent; shared tables existed.
- Tier 3 reuses `sources`, `freelance_projects`, `proposals`, and `fact_bank`. `freelance-import` is manual only: exact user-provided listing text, required skills and the user's terms/access evidence are stored; no listing crawler/API fetch or external client contact is included. Reimports by URL are deduplicated. Suitability is literal overlap with confirmed verified/self-reported facts and reports unknown client assessment. Proposal drafts cite fact IDs, remain `pending approval`, and are not submitted. Skill-gap report covers stored freelance listings. GitHub analyzer accepts only a public repository URL and reads unauthenticated public repository metadata; it does not claim code quality or ownership.
- Tier 4 reuses jobs, fact bank, documents, notifications, mock_sessions and offers. Briefs/questions are locally generated from stored job text. `interview-mock` is an interactive text prompt; transcript and a transparent answer-length completeness proxy are saved locally. Prep drafts cite fact IDs and are flagged pending review. Offer intake is user-supplied plain text with conservative currency amount/date extraction and clause keyword excerpts; comparison preserves user assumptions and warns against unlike comparisons. Negotiation/decision text is user-provided and stored as pending approval. No message is sent and no offer is accepted, rejected or signed.
- No new dependencies were introduced. Private text stays local; none of these workflows calls an external model. GitHub analysis is public metadata only.

### Schema log
- `0007_tier3_project_details`: nullable `freelance_projects.details_json` stores exact listing description, requirements, terms evidence and assessment. Existing records remain null. Approved by user before implementation.
- `0008_tier4_offer_documents`: nullable `offers.source_document_id`, `negotiation_draft_document_id`, and `decision_draft_document_id`, all foreign keys to `documents.id`. Approved by user before implementation. SQLite migration uses Alembic batch operations.
- Applied to the current local database: `alembic current` returned `0008_tier4_offer_documents (head)`.

### Tests and real-workflow status
- Passed: `tests/test_tier3_tier4.py` **4 passed**. Coverage includes manual project idempotency/details, confirmed-fact skill matching and gaps, unsupported proposal blocking and pending status, interview question/prep/mock persistence, offer extraction and document links, and GitHub URL/evidence handling (API response stubbed).
- Passed: full suite excluding dashboard tests, `pytest -q -k "not dashboard"`: **52 passed, 7 deselected in 3.04s**.
- Passed: `python run.py init` using project `.venv` applied revisions through `0008`; `freelance-gaps` returned an empty-sample report without error; CLI help for interview brief, mock save, offer import, and daily ran; compile check; `git diff --check` (README line-ending warning only).
- Failed/skipped: no test assertion failures in the focused suite. **Current full suite is not green/complete**: it stalls in the existing dashboard tests after five progress dots; the same dashboard hang has been documented in the prior audit. The system Python lacks Alembic; project `.venv` is required for migration commands. A full current suite result is therefore **incomplete**.
- Real workflow skipped: local database has no stored freelance listings, no confirmed fact bank entries and no stored open jobs/offer documents to exercise with actual user data. No real public listing/GitHub request was made; no real offer, application or interview data was used. The GitHub API adapter was tested against a stub response only. No source was enabled and no external action occurred.
- Features T3-01..04 and T4-01..05 remain **in development**, not verified. Offer extraction supports plain text only, narrow keyword patterns and no deadline reminder integration. Take-home calculations, portfolio pages beyond GitHub, deep client evaluation, milestone/payment lifecycle and answer-quality mock scoring are unsupported in this first increment.

### Automation inventory

| Trigger | Data used | Action | Approval | Failure behavior | Success verification | Audit log |
|---|---|---|---|---|---|---|
| User runs `freelance-import` | User URL, exact listing file, skill list, terms/access evidence | Store manual-only project/source; no network fetch | User must supply terms evidence; no external action | Invalid URL/missing evidence rejected; duplicate URL returns existing project | Stored project details and source shown in DB/report | `freelance_project_imported` (skill count only) |
| User runs `freelance-assess` | Stored project requirements and confirmed eligible facts | Compute literal coverage and gap list; client assessment stays unknown | No | Missing project errors; empty facts yield no unsupported matches | Returned assessment and score basis | `freelance_project_assessed` (score/gap count only) |
| User runs `freelance-proposal-draft` | Stored listing and confirmed facts that match listed skills | Save local fact-cited proposal as pending approval | Review required; no send/submit action | Missing or irrelevant facts block draft | Proposal row and local draft document | `freelance_proposal_drafted` (fact IDs only) |
| User runs `freelance-gaps` | Stored listing skill requirements and confirmed facts | Count demand and label known/gap with sample size | No | Empty sample returns empty report | JSON report sample size and categories | None |
| User runs `freelance-github` | Public GitHub repository URL | Unauthenticated API read of repository metadata | User initiates; public-only | Invalid URL or API/rate-limit failure surfaces; no retry/token | API fields and source limitation in returned JSON | None; report is not persisted |
| User runs `interview-brief` / `interview-prep` | Stored job description and confirmed facts | Build local prompts and save fact-ID-linked prep; prep is pending review | Prep requires user's review before use | Missing job errors; no facts produce no fact examples | Returned questions; saved document + pending notification | `interview_prep_drafted` (document/fact count) |
| User runs `interview-mock` | Stored job prompts and user's typed answers | Save transcript and answer-length completeness proxy locally | User starts session; no external evaluation | `/quit` stops safely; empty answers create no session | `mock_sessions` and transcript document | `mock_interview_saved` (answer count) |
| User runs `offer-import-text` | User-supplied offer text and explicit take-home assumptions | Store source text; extract narrow numeric/date/clause indicators | User reviews all extracted items; no interpretation as advice | Missing offer errors; extraction warning accompanies output | Offer record and source document link | `offer_source_saved` (counts only) |
| User runs `offer-compare` | Offers and user assumptions already stored for an application | Display side-by-side structured fields; no tax estimate | User initiated | Empty offers returns empty comparison; incompatible currencies/periods not normalized | Returned comparison with comparability warning | None |
| User runs `offer-response-draft` | User-authored text and selected offer | Save negotiation or decision draft linked to offer, pending approval | Review required; no send/sign/decision status change | Missing offer/text rejected | Document ID on offer and pending document | `offer_negotiation_drafted` / `offer_decision_drafted` |

## Tier 5 (Codex, 2026-12-01)

### Audit and schema
- Read `FEATURES.md`, `ARCHITECTURE.md`, `TASKS.md`, and this handoff before work. At the start, Tier 5 had no tier service. Reused existing jobs/applications, `calendar_events`, `notifications`, `settings`, `integrations`, and `audit_log`; reused jobs/applications CSV endpoints and per-item follow-up reminders.
- No schema migration was needed. No new dependency was added. Google Calendar remains optional and unconfigured.
- Phase 1–8 baseline before Tier 5: `pytest -q -k "not dashboard"` **52 passed, 7 deselected**. A full baseline run stalled after five progress dots in dashboard coverage and did not finish. Phase 6 dashboard suite is therefore a known gate limitation, not reported as passed.

### Implemented
- T5-01 `analytics-report` and `/analytics`: real local job/application counts, stated denominator, source-level breakdown, rate hidden below minimum sample 5, and a distinction from hiring success.
- T5-02 `calendar-add`, `calendar-list`, `calendar-ics`, `/calendar`: timezone-aware local events, overlap report, 15-minute local notification reminder, ICS download. Existing follow-up scheduling now defers local reminders during configured quiet hours. No Google sync or interview auto-import.
- T5-03 `notification-add`, `notifications-summary`, `/notifications`: local notification queue, dedupe keys, quiet-hour deferral, and in-app summary. No email or browser push delivery.
- T5-04 dashboard downloads and `export-data`: jobs/applications CSV, dependency-free XLSX, and one-page PDF. PDF includes at most 44 data rows; CSV/XLSX retain complete rows.
- T5-05 `/approvals` bulk review now requires selected application IDs and exact typed confirmation (`APPROVE SELECTED` / `REJECT SELECTED`). It validates all selected records remain pending and logs the chosen IDs. Individual review remains explicit. This only changes local application status; no submission occurs.
- T5-06 Settings now lists independent daily workflow controls and configured integration statuses. Daily fetch, cold-email drafts, inbox processing, follow-ups, analytics and notification-summary stages respect their own on/off setting. Auto-submit stays disabled and cannot be enabled from these controls.

### Tests and live checks
- Passed: `tests/test_tier5.py` **7 passed**. It covers sample-threshold denominators, timezone conversion/conflict detection/ICS, quiet hours and dedupe, T2 follow-up deferral, CSV/XLSX/PDF parsing, automation setting isolation and fail-closed auto-submit, exact-selection bulk safety, daily-stage pause controls, and direct dashboard handler/page rendering against isolated temporary SQLite data.
- Passed: all tests excluding those whose names contain `dashboard`: **58 passed, 8 deselected in 5.50s**. The Tier 5 direct dashboard-handler smoke test is included in the focused 7-test result but is among the eight deselected by that name filter.
- Passed: Python compile check and `git diff --check` (README line-ending warning only).
- Current full suite was not reported green. Final full run again stalled after five progress dots and did not finish. The TestClient HTTP harness also stalled when used for Tier 5 pages, so those endpoints are only smoke-checked through direct handler invocation. Dashboard HTTP integration and bulk POST via browser remain unverified.
- No real production job/application/calendar/notification data was available or changed for Tier 5 validation. Test fixtures were isolated to temporary databases. No Gmail, browser push, Google Calendar, message sending, application submission, or other external action occurred.
- All T5-01..06 stay **in development**. Real-user workflow verification remains outstanding. Unsupported: Google Calendar OAuth/sync, automatic interview import, email/browser push, exports beyond jobs/applications, multi-page PDF, and auto-submit.

### Automation inventory

| Trigger | Data used | Action | Approval | Failure behavior | Success verification | Audit log |
|---|---|---|---|---|---|---|
| User opens `/analytics`, runs `analytics-report`, or daily analytics stage runs | Stored jobs, linked applications, source IDs | Count funnel and source breakdown; suppress rate below 5 records | No; user or daily runner triggers a local read | Query/stage failure is returned or isolated by daily runner | Denominators, counts, sample threshold and rate state in report | `analytics_report_generated` with counts only |
| User adds a calendar item or schedules a follow-up | User title, ISO timestamps with offsets, IANA timezone, optional application; notification preferences | Save local event, return overlaps, queue a deduplicated local reminder 15 minutes before; follow-up time moves beyond quiet hours | User initiates each item; no external action | Invalid timezone/range rejected; duplicate notification returns existing row; daily stage failures are isolated | Calendar row, conflict list, local reminder and ICS representation | `calendar_event_added`, `local_notification_scheduled`, `followup_reminder_scheduled`, `calendar_ics_exported` |
| User queues notification or opens `/notifications` | Local notification payload, dedupe key, quiet-hour preference | Store local-only notification at allowed time and summarize counts | User initiated; no email/browser delivery | Invalid timezone/time rejected; duplicate key is idempotent | Notification row and summary counts | `local_notification_scheduled`; preference changes log `notification_preferences_changed` |
| User downloads export in dashboard or runs `export-data` | Stored job/application rows | Generate selected CSV/XLSX/PDF file | Explicit user download/CLI command | Unsupported dataset/format fails visibly; export does not mutate source rows | File response/path, format and row count | `data_export_created` with format/row count |
| User selects pending applications and submits bulk review | Selected application IDs, decision, typed phrase | Mark only selected pending rows ready or rejected | Exact confirmation phrase is required; no submission | Missing IDs, bad phrase, stale/nonpending IDs reject transaction | Changed row count/status returned; other rows remain unchanged | `applications_bulk_reviewed` with IDs/decision |
| User toggles a daily workflow in settings or runs `automation-set` | Local settings row and workflow name | Pause/resume only that daily stage; update integration status display is read-only | User initiates | Unknown control rejected; enabling auto-submit is rejected; stage errors are isolated | Settings page/CLI shows each state; daily runner reports paused stages skipped | `automation_setting_changed` |

## Tier 6 (Codex, 2026-12-01)

### Audit and schema
- Read all four required project documents before starting. Phases 1–8 were exercised before Tier 6: **58 passed, 9 dashboard-named tests deselected**; the full suite stalled in an async dashboard test and did not complete.
- Reused `task_runs`, `audit_log`, SQLite, the local dashboard, the existing Dockerfile, and tier 5 settings. **No schema migration or new dependency was added.** Docker is not installed in this environment.
- The all-tier audit found existing Tier 3–6 dashboard pages/settings panels and added direct-handler checks for them. The Tier 6 audit found and fixed a duplicate `/healthz` route and an emergency-stop mapping that did not pause the actual `fetch` and `email_drafts` settings.

### Implemented
- T6-01: `cost-compare` and deployment settings use only user-entered electricity/cloud cost inputs and currency. Existing Dockerfile now runs non-root, exposes a health check, initializes the DB, and starts the local dashboard. Image build/run was not attempted because Docker is unavailable.
- T6-02: `TaskQueue` reuses `task_runs` with idempotency under an OS file lock, queue/status/cancel/run-once operations, failure recording and audit events. CLI worker handlers are restricted to `health_check` and `backup_verify`; unregistered tasks fail closed. `/healthz` runs SQLite quick-check. Backup uses SQLite's online backup operation, DPAPI encryption for the current Windows user, SHA-256 manifest and integrity verification. Restore refuses to overwrite an existing destination.
- T6-03: local dashboard Basic authentication can be enabled by `auth-issue`; token records store salted scrypt hashes, role, creation/expiry and revocation state in ignored `data/security_tokens.json`. Roles are owner/operator/viewer, token revoke/list/status commands are available, and the dashboard applies loopback, request-rate and role checks. Mutations are blocked if the security audit cannot be recorded. Emergency stop now pauses each supported daily workflow and writes an audit row. DPAPI backup encryption is the encryption-at-rest increment; integrations themselves are not encrypted by this new module.
- T6-04: `cloud-policy-check` is fail-closed. It never enables a worker; no cloud service is deployed. Assisted Fill remains local.

### Tests and all-tier verification
- Passed: `tests/test_tier6.py` **5 passed**, including user-input cost calculations, queue dedupe/run/failure/cancel, DPAPI backup/verify/restore/non-overwrite/corruption detection, token roles/expiry/revocation/rate limit, and cloud-policy denial.
- Passed: Tier 1–6 dashboard page/handler suite **6 passed**; it covers empty-state pages, dashboard settings, `/healthz`, backup/deployment displays and emergency-stop control. Tier 1 and Tier 2 dashboard pages also passed individually as part of these six tests.
- Passed: full test selection excluding names containing `dashboard`: **63 passed, 14 deselected in 6.39s**. Separate Phase 7 cap test: **1 passed**. CLI help for backup, auth, task queue and cloud policy passed. Compile and `git diff --check` passed (README line-ending warning only).
- Before the implementation, the current Phase 1–8 selection was **58 passed, 9 deselected**. Existing dashboard/TestClient tests still stall in this Windows execution environment; the full suite is **not green or complete**. A standalone `asyncio.run()` smoke check also failed to enter its coroutine before timeout, so the stall is not yet attributed to an application defect or fixed.
- All T1–T6 code paths were exercised through unit tests and isolated dashboard handlers, but no real personal jobs, applications, offers, inbox, calendar, freelance listings or confirmed profile facts were used for workflow verification. Therefore no tier is marked `verified`; T1–T6 remain in development. Docker build, live dashboard authentication over HTTP, cloud deployment and real-data workflow verification are skipped.

### Known limits
- The backup hash detects accidental corruption but is not a signature against an attacker who can replace both backup and manifest. DPAPI-protected files are tied to the originating Windows user profile and generally cannot be restored under another user or machine. The Docker Linux container cannot use Windows DPAPI for encrypted backups.
- Queue state is persistent, but running tasks are not automatically recovered after a process crash and there is no retry policy. The task claim lock serializes idempotency/claim operations; task handlers run after releasing the lock.
- Dashboard auth remains optional until a local token is issued. Tokens are delivered once on CLI stdout; the user must retain the token. Rate limits are in memory and reset with process restart. The HTTP middleware was not end-to-end verified because the host TestClient/async path stalls.
- Docker image build/runtime, Google Calendar or cloud providers, multi-user roles beyond local token claims, cross-device backup recovery, full-database-at-rest encryption, and cloud workers are unsupported or unverified. No paid service was enabled.

### Automation inventory

| Trigger | Data used | Action | Approval | Failure behavior | Success verification | Audit log |
|---|---|---|---|---|---|---|
| User runs `cost-compare` or submits the deployment cost form | User-entered local kWh, electricity rate, cloud monthly price and currency | Calculate a transparent monthly arithmetic comparison; no provider prices are fetched | User initiates; no external action | Negative/missing invalid values rejected; no default price invented | Returned totals and stated exclusions | No persistent log; calculation uses only user inputs and changes no records |
| User runs `db-backup` or presses Create Verified Backup | Current file-backed SQLite database | Online consistent copy, DPAPI encrypt, write SHA-256 sidecar manifest | Explicit local user command/button | Existing target rejected; DPAPI/filesystem failure removes partial artifact | `backup-verify` checks digest and SQLite integrity | `database_backup_created` with digest and size |
| User runs `backup-verify` or `backup-restore` | Backup bytes, manifest, chosen new restore path | Verify checksum/decryption/integrity; restore only to a non-existing path | Explicit local command; no overwrite | Digest, decrypt, integrity or destination errors stop operation | Valid report or restored DB passes `PRAGMA integrity_check` | `database_backup_verified`, `database_backup_restored` |
| User enqueues and runs a task, or cancels a queued task | Task type, JSON payload, idempotency key, registered handler | Persist status; execute only registered local handler; capture success/failure | User initiates task; no handler runs for unknown types | Deduped enqueue returns existing task; unknown handler fails; cancel only affects queued task | `task-status`, result/status and health queue counts | `task_enqueued`, `task_cancelled`, `task_finished` |
| User opens health page or `/healthz`; CLI `health-check` | SQLite integrity state and task statuses/counts | Report database health, file size and queue states | No | DB/query failures surface; `/healthz` returns 503 when degraded | `PRAGMA quick_check` result and queue counts | CLI logs `health_report_generated`; read-only HTTP `/healthz` does not log |
| User issues/revokes token; browser request uses local dashboard | Token ID, supplied token, role, expiry/revocation registry, request method/path and loopback peer | Store salted token hash; require Basic auth when enabled; enforce role and process-local rate limit | Token issuance/revocation is an explicit local CLI action | Invalid/expired/revoked role denied; rate limit 429; audit-store failure blocks mutations; replacement token issued through local CLI | `auth-list`, `security-status`; authorized GET/mutation result | `security_token_issued`, `security_token_revoked`, auth failures/limits, and `dashboard_mutation_authorized`; secrets never logged |
| User runs `cloud-policy-check` | Requested platform/action and explicit approval/cookie/private-data flags | Return denied policy result; no worker execution | Explicit policy check only; deployment itself not available | Always denied in this build | `allowed: false` plus reason | No log; no data mutation or external action |


## Tier 1 Dashboard & Real Browser Verification (Antigravity, 2026-12-01)

### Implemented
- Upgraded `src/job_agent/dashboard.py` (single FastAPI dashboard app, zero schema changes) for Tier 1 pages with inner tabs and explicit empty, loading, and error states:
  1. **Today** (`/`): tabs `Summary`, `Interview Invites`, `Approvals Waiting` — real counts from `data/job_agent.db` (observed: `Saved Jobs: 0`, `Sources: 9`, `Companies: 0`, `Applications: 0`, `Approvals Waiting: 0`, `Confirmed Profile Fields: 0`).
  2. **Jobs** (`/jobs`): tabs `Discovery`, `Advanced Search`, `Saved Searches` (`POST /jobs/saved-searches/add`, `POST /jobs/saved-searches/{id}/run`), `Matching & Eligibility` (`tier1.assess_eligibility`), `Side-by-Side Compare` + `job_snapshots` (`POST /jobs/{id}/snapshot`).
  3. **Sources** (`/sources`): tabs `Source Centre` (URL, method, login needed, last sync, jobs, relevant, duplicates, last error, health, enable/disable switch), `Add Website`, `Newly Discovered` (`source_discoveries`), `Health & Free-Tier Tools` (observed: `Total Sources: 9`, `Enabled Sources: 1`, `Sources With Errors: 1`).
  4. **Companies** (`/companies`): tabs `Research & Evidence` (`company_research`, `POST /companies/evidence/add`), `Employer Verification` (`POST /companies/{id}/verify`), `Recruiter Contacts`.
- Added `tests/test_tier1_dashboard.py` and real-browser script `scripts/test_tier1_browser.py`.

### Unit Tests & Real Browser Results
- `python -m pytest tests/test_tier1_dashboard.py tests/test_tier1.py -k "not dashboard_applies" -q`: **7 passed, 1 deselected in 0.85s** (`test_dashboard_applies_json_location_filters` was deselected because FastAPI `TestClient` stalls in this Windows environment, replaced below by real Playwright browser verification).
- `$env:PYTHONPATH='src'; python -m pytest tests/test_tier5.py -q`: **7 passed in 2.87s**.
- Real Playwright Chromium browser test (`python scripts/test_tier1_browser.py` against live `uvicorn` on `127.0.0.1:8767` backed by `data/job_agent.db`): **17/17 checks passed**, screenshots saved under `data/screenshots/`:
  - `/` (`tier1_today_summary.png`, `tier1_today_interviews.png`, `tier1_today_approvals.png`)
  - `/jobs` (`tier1_jobs_discovery.png`, `tier1_jobs_search.png`, `tier1_jobs_saved.png`, `tier1_jobs_matching.png`, `tier1_jobs_compare.png`)
  - `/sources` (`tier1_sources_centre.png`, `tier1_sources_add.png`, `tier1_sources_discovered.png`, `tier1_sources_tools.png`)
  - `/companies` (`tier1_companies_research.png`, `tier1_companies_verification.png`, `tier1_companies_contacts.png`)
  - States (`tier1_loading.png`, `tier1_error.png`)


## Tier 2 Dashboard & Real Browser Verification (Antigravity, 2026-12-01)

### Implemented
- Added/upgraded Tier 2 pages inside `src/job_agent/dashboard.py` (single FastAPI dashboard app, zero schema changes), with inner tabs and explicit empty, loading, and error states:
  - **Inbox** (`/inbox`): tabs `Gmail` (`email_inbox`), `Cold Emails` (`email_outbox`), `Follow-ups` (`tier2.list_followup_reminders`), `Reply Drafts` (`email_outbox`), `Do-Not-Contact List` (`do_not_contact` + `POST /inbox/dnc/add`).
  - **Networking** (`/networking`): tabs `Referral & Outreach Drafts` (`tier2.networking_drafts`, `POST /networking/{id}/review`), `Contact History` (`tier2.list_contacts`, `interactions`).
- Added `tests/test_tier2_dashboard.py` and real-browser script `scripts/test_tier2_browser.py`.

### Unit Tests & Real Browser Results
- `$env:PYTHONPATH='src'; python -m pytest tests/test_tier2_dashboard.py tests/test_tier2.py -k "not dashboard" -q`: **11 passed, 4 deselected in 0.91s**.
- Real Playwright Chromium browser test (`python scripts/test_tier2_browser.py` against live `uvicorn` on `127.0.0.1:8768` backed by `data/job_agent.db`): **9/9 checks passed**, screenshots saved under `data/screenshots/`:
  - `/inbox` (`tier2_inbox_gmail.png`, `tier2_inbox_cold.png`, `tier2_inbox_followups.png`, `tier2_inbox_replies.png`, `tier2_inbox_dnc.png`)
  - `/networking` (`tier2_networking_drafts.png`, `tier2_networking_history.png`)
  - States (`tier2_loading.png`, `tier2_error.png`)


## Tier 3 Dashboard & Real Browser Verification (Antigravity, 2026-12-01)

### Implemented
- Added Tier 3 pages inside `src/job_agent/dashboard.py` (single FastAPI dashboard app, zero schema changes), with inner tabs and explicit empty, loading, and error states:
  - **Freelance** (`/freelance`): tabs `Projects` (manual listing import via `tier3.import_project`, `tier3.assess_project`, `tier3.create_proposal_draft`), `Proposals` (`proposals`), `Tracking`, `Revenue` (gross/fees/net in minor units).
  - **Career** (`/career`): tabs `Skill Gaps` (`tier3.skill_gap_report`), `Roadmap` (observed gap skills), `GitHub & Portfolio Review` (`tier3.analyze_public_github`).
- Added `tests/test_tier3_dashboard.py` and real-browser script `scripts/test_tier3_browser.py`.

### Unit Tests & Real Browser Results
- `$env:PYTHONPATH='src'; python -m pytest tests/test_tier3_dashboard.py tests/test_tier3_tier4.py -q`: **5 passed in 1.80s**.
- Real Playwright Chromium browser test (`python scripts/test_tier3_browser.py` against live `uvicorn` on `127.0.0.1:8769` backed by `data/job_agent.db`): **9/9 checks passed**, screenshots saved under `data/screenshots/`:
  - `/freelance` (`tier3_freelance_projects.png`, `tier3_freelance_proposals.png`, `tier3_freelance_tracking.png`, `tier3_freelance_revenue.png`)
  - `/career` (`tier3_career_gaps.png`, `tier3_career_roadmap.png`, `tier3_career_github.png`)
  - States (`tier3_loading.png`, `tier3_error.png`)


## Tier 4 Dashboard & Real Browser Verification (Antigravity, 2026-12-01)

### Implemented
- Added Tier 4 pages inside `src/job_agent/dashboard.py` (single FastAPI dashboard app, zero schema changes), with inner tabs and explicit empty, loading, and error states:
  - **Interviews** (`/interviews`): tabs `Briefings` (`interviews`), `Question Banks` (`tier4.interview_brief`), `Mock Interviews` (`mock_sessions` + `POST /interviews/mock`).
  - **Offers** (`/offers`): tabs `Offers` (`offers` + `POST /offers/import`), `Comparison` (`tier4.compare_offers`), `Negotiation Drafts` (`tier4.draft_offer_response` via `POST /offers/draft`, stored pending approval only).
- Added `tests/test_tier4_dashboard.py` and real-browser script `scripts/test_tier4_browser.py`.

### Unit Tests & Real Browser Results
- `$env:PYTHONPATH='src'; python -m pytest tests/test_tier4_dashboard.py tests/test_tier3_tier4.py -q`: **5 passed in 1.82s**.
- Real Playwright Chromium browser test (`python scripts/test_tier4_browser.py` against live `uvicorn` on `127.0.0.1:8770` backed by `data/job_agent.db`): **8/8 checks passed**, screenshots saved under `data/screenshots/`:
  - `/interviews` (`tier4_interviews_briefings.png`, `tier4_interviews_questions.png`, `tier4_interviews_mocks.png`)
  - `/offers` (`tier4_offers_offers.png`, `tier4_offers_compare.png`, `tier4_offers_drafts.png`)
  - States (`tier4_loading.png`, `tier4_error.png`)


## Tier 5 Dashboard & Real Browser Verification (Antigravity, 2026-12-01)

### Implemented
- Upgraded Tier 5 pages inside `src/job_agent/dashboard.py` (single FastAPI dashboard app, zero schema changes), with inner tabs and explicit empty, loading, and error states:
  - **Analytics & Reports** (`/analytics`): tabs `Funnel & Rates` (shows denominator and suppresses rate below minimum sample 5), `Exports` (CSV/XLSX/PDF links), `Model Usage & Cost` (`task_runs` + local Ollama `$0` status).
  - **Calendar & Notifications** (`/calendar`): tabs `Local Calendar` (events, conflicts, ICS download, add event form), `Notifications` (`tier5.notification_summary`). (`/notifications` remains intact for backward compatibility.)
  - **Settings** (`/settings`): tabs `Automation Controls` (daily caps, independent workflows, quiet hours, auto-submit off), `Integrations` (`tier5.integration_registry`), `Audit History` (`audit_log`), `System Health`, `Pause & Emergency Stop` (`POST /settings/emergency-stop`).
- Added `tests/test_tier5_dashboard.py` and real-browser script `scripts/test_tier5_browser.py`.

### Unit Tests & Real Browser Results
- `$env:PYTHONPATH='src'; python -m pytest tests/test_tier5_dashboard.py tests/test_tier5.py -q`: **8 passed in 3.84s**.
- Real Playwright Chromium browser test (`python scripts/test_tier5_browser.py` against live `uvicorn` on `127.0.0.1:8771` backed by `data/job_agent.db`): **17/17 checks passed** (all 10 page tabs + 5 export endpoints returning HTTP 200 + loading & error states), screenshots saved under `data/screenshots/`:
  - `/analytics` (`tier5_analytics_funnel.png`, `tier5_analytics_exports.png`, `tier5_analytics_usage.png`)
  - `/calendar` (`tier5_calendar_calendar.png`, `tier5_calendar_notifications.png`)
  - `/settings` (`tier5_settings_automation.png`, `tier5_settings_integrations.png`, `tier5_settings_audit.png`, `tier5_settings_health.png`, `tier5_settings_stop.png`)
  - States (`tier5_loading.png`, `tier5_error.png`)


## Tier 6 Dashboard & Real Browser Verification (Antigravity, 2026-12-01)

### Implemented
- Added `/healthz` endpoint (used by `Dockerfile` `HEALTHCHECK`) returning `tier6.health_report(audit=False)`.
- Upgraded **Settings** (`/settings`) inside `src/job_agent/dashboard.py` with Tier 6 controls and explicit empty, loading, and error states:
  - `System Health` tab: live `tier6.health_report()` (`status`, `PRAGMA quick_check`, `database_size_bytes`) + `tier6.TaskQueue` rows.
  - `Backups & Deployment` tab: DPAPI-encrypted + SHA-256 verified backups (`POST /settings/backup` via `tier6.backup_database`), `tier6.compare_monthly_cost()` hosting cost comparison calculator, and `tier6.cloud_worker_allowed()` policy status (showing cloud workers disabled and Assisted Fill local-only).
- Added `tests/test_tier6_dashboard.py` and real-browser script `scripts/test_tier6_browser.py`.

### Unit Tests & Real Browser Results
- `$env:PYTHONPATH='src'; python -m pytest tests/test_tier6_dashboard.py tests/test_tier5.py -q`: **8 passed in 3.18s**.
- Real Playwright Chromium browser test (`python scripts/test_tier6_browser.py` against live `uvicorn` on `127.0.0.1:8772` backed by `data/job_agent.db`): **8/8 checks passed**, screenshots saved under `data/screenshots/`:
  - `/healthz` (`healthy`, `ok`)
  - `/settings` (`tier6_settings_health.png`, `tier6_settings_deploy.png`, `tier6_settings_deploy_cost.png`, `tier6_settings_audit.png`, `tier6_settings_stop.png`)
  - States (`tier6_loading.png`, `tier6_error.png`)

## Repository Audit (Codex, 2026-12-01)

- `python -m compileall -q src migrations scripts`: passed.
- Test suite excluding tests whose names contain `dashboard`: **63 passed, 14 deselected**. All six tier dashboard modules: **6 passed**.
- Full `pytest -q`: stalled after five tests with no progress for 60 seconds; interrupted. A minimal `TestClient(FastAPI()).get('/')` reproduces the same stall, so this is in the installed Windows asyncio/TestClient runtime path rather than a failure localized to a project route. This does not establish the full suite as passing.
- `run.py --help` and `run.py daily --help`: passed.
- Live HTTP smoke: isolated DB initialization passed. First run exposed the missing `python-multipart` runtime dependency required to register dashboard form routes; added it to both dependency manifests. System Python then imported the dashboard successfully and registered 70 routes. The project virtual environment has not installed the added package, and loopback access returned Windows `WinError 10013` in this execution environment, so no HTTP request passed. Reinstall with `python -m pip install -e ".[test]"`, then re-run `.venv\Scripts\python.exe scripts\live_smoke.py` in a local environment that permits loopback binding; it uses a temporary empty DB and performs GETs only.
- `git diff --check`: passed with the existing README LF/CRLF warning.
- Added `scripts/live_smoke.py` and documented the test extra (`pip install -e ".[test]"`) so a fresh environment includes pytest. No schema or real user database was changed. No OAuth, inbox, external site, email, or application submission was used.

## Full Environment and Safety Audit (Codex, 2026-12-02)

### Environment and repository

- Python is **3.12.10**, within the `>=3.11,<3.13` project range. `py -0p` reports no registered launcher interpreters, but `python` works.
- A new virtual environment was created under the command's temporary directory. `pip install -r requirements.txt` failed before installing packages because DNS could not resolve PyPI (`getaddrinfo failed`). The existing `.venv` is incomplete: it lacks `pytest`, `python-multipart`, and `playwright`.
- Playwright version/browser installation could not be performed because Playwright is not installed and package downloads are blocked. No Playwright browsers were found in the expected local browser directory.
- Ollama is installed but no `ollama` process is running. The chosen Qwen3 8B manifest exists on disk; `ollama list` could not query the service because this environment denies loopback socket access. Model availability through a running server is unverified.
- `.env.example` exists, `.env` does not, and `.env` is ignored by Git. Added `inputs/` to `.gitignore` for future local resumes. The current resume PDF is already tracked in Git history; this audit did not delete or untrack it.
- A custom token-pattern scan found **0 matches** in scanned text files and **0 matches** in the two Git commits. `gitleaks`/`trufflehog` are not installed, and binary files (including the tracked resume) were excluded from token-pattern scanning.
- `HEAD` contains only `README.md`, two reference docs, and the resume. Application source, migrations, tests, and most project files are untracked. A fresh remote clone will therefore not contain this implementation. No commit was created because it would require committing the existing untracked application baseline, not just this audit's small changes; no push was attempted.

### Tests and execution

- Pytest collection: **80 tests**.
- Full suite: **interrupted / incomplete**. Five tests passed; test 6, `tests/test_custom_cv.py::test_custom_cv_dashboard_lists_families_and_fact_bank`, stalled. Traceback shows Windows asyncio `ProactorEventLoop._make_self_pipe()` waiting in a socket `accept()` fallback while Starlette `TestClient` starts its portal. The suite returned no final summary: **0 reported failures, 0 reported skips, 75 tests did not complete** (one was hanging). No test is being counted as skipped or passed because it was deselected.
- `pytest -q -k "not dashboard"`: **66 passed, 14 deselected**, 0 failed. Deselected tests are not skips.
- Tier 1–6 dashboard test modules: **6 passed**; these are isolated page-handler tests, not live browser tests.
- The fake Rust/Kubernetes job regression passed: both skills appear in the gap report and neither appears in the generated CV. The test uses an isolated in-memory database and fake test facts, not user records.
- Daily regression tests for dry-run network/Gmail suppression, stage-boundary pause rechecks, configured pauses, and nonzero failure exit: **4 passed**.
- Bare system `python run.py daily --dry-run` on a temporary DB: **exit 1**, `ModuleNotFoundError: No module named 'alembic'`.
- `.venv\Scripts\python.exe run.py daily --dry-run` on a fresh temporary empty database: **exit 0**. Fetch, cold-email draft, Gmail inbox, and follow-up stages were skipped with the dry-run guard. Dedupe, email report, empty-database analytics and local notification summary completed. Score, tailor, application preparation, auto-submit and LinkedIn drafting were reported skipped as missing workflows. No errors or warnings were printed; Alembic emitted INFO migration output. No emails or applications were sent/submitted. Output: `data/daily_summary_20261202_110747.md` and `data/logs/daily_20261202_110747.log`.
- Dashboard launch with the existing `.venv` failed at import with `RuntimeError: Form data requires "python-multipart" to be installed.` The dependency is declared in `requirements.txt`, but installation could not be completed offline. System Python imported the app and registered 70 routes, but the browser returned `ERR_CONNECTION_REFUSED`; no dashboard page was opened. The `start.ps1`, `stop.ps1`, and scheduler scripts passed PowerShell parser checks only; no task was registered.
- Schema: no changes. Created ignored test artifacts under `data/` (including `audit_dashboard.sqlite`, its dashboard stdout/stderr logs, and the daily summary/log listed above); they were retained as requested.

### Fixes in this audit

- `DailyRun.dry_run` previously changed only the summary text. It now suppresses source fetches and Gmail reads/draft creation. A regression test asserts none of those functions run during dry-run.
- Daily workflow settings were previously read only once at startup. They are now re-read before each controlled stage, so a pause/emergency-stop setting change prevents later stages from starting. This cannot interrupt an already-running blocking network/Gmail call; immediate cancellation is still unsupported.
- `daily_command` now returns a nonzero exit code if any stage fails instead of always returning success.
- Added `RUN.md`, `start.ps1`, and `stop.ps1`; updated the feature statuses to `working`/`partial`/`broken`/`missing`/`blocked` vocabulary. No status is marked `working` because no complete live workflow passed in this audit.

### Rule check

- Mock jobs/fake stats/simulated applications in production paths: **YES, none found**; fake records are confined to tests. The dry-run analytics zeros came from an empty isolated database.
- No send/submit without explicit user approval: **YES for current integrated workflows**. Daily auto-submit is always skipped; Gmail send is behind the approval action. Low-level ATS adapters accept an explicit `approved=True`, but have no daily-run caller.
- Email cap, duplicate prevention, do-not-contact: **YES in isolated unit tests**; no real email was sent.
- Audit log records every automated action: **NO**. Several modules audit individual actions and the daily runner has a file log, but not every source/stage/action is represented in the database audit log.
- Pause/emergency stop interrupts active work: **NO**. The new stage-boundary recheck stops later stages; an in-flight request is not preempted.
- LinkedIn Assisted Fill default OFF: **YES**, checked by unit test.
- Resume/inbox/contact data only sent to local Ollama, with no external API transmission: **NO**. No external LLM path for personal prompts was found (`OllamaClient` rejects personal prompts to non-loopback hosts), but Gmail draft operations send recipient addresses and draft text to Google, and an explicitly approved ATS submission sends profile data to the selected ATS. GitHub lookup sends only the public repository URL.
- Custom CV with Rust and Kubernetes requirements: **YES, blocked from CV and listed as gaps in the isolated regression test**.


## Live Full-Stack Browser, ATS & Assisted Fill Audit (Antigravity, 2026-12-02)

### Notes & Items for Codex
1. **`RUN.md` missing**: `RUN.md` was requested in the audit checklist but does not exist in the repository root; startup instructions currently live in `README.md` (`python run.py dashboard`, `scripts/live_smoke.py`).
2. **Real DB state (`data/job_agent.db`)**: `jobs = 0` and all 8 `profile_fields` remain `pending`, so live ATS/Assisted Fill tests used an explicit `VerifiedProfile` populated from the user's imported resume/DB values while keeping `data/job_agent.db` unmutated.
3. **UI & Adapter Bugs Fixed by Antigravity**:
   - `src/job_agent/dashboard.py`:
     - `/profile`: decoded `value_json` cleanly in edit inputs instead of showing raw JSON quotes, and encoded edits back as valid JSON while resetting `verification_state = 'pending'`.
     - `/cvs`: added `"No role families configured yet."` empty state when `role_families` has 0 rows, and added `Threshold` labels on generation inputs.
     - `/sources`: styled `error` health badges as `err` instead of `warn`, and wrapped long `Last Error` text (`max-width:260px`).
   - `src/job_agent/ats/base.py`: `detect_blocker()` previously matched `<script src="...recaptcha...">` and hidden (`0x0`) CAPTCHA elements on Greenhouse and Lever; updated to check visible challenge widgets/frames via `getBoundingClientRect()` (with HTML fallback for unit-test mocks).
   - `src/job_agent/ats/assisted.py` & `scripts/launch_assisted_chrome.bat`:
     - Port `127.0.0.1:9222` collided with Lenovo Vantage's local widget on this Windows machine (`https://vantage.csw.lenovo.com/v1/web/containerwidget/default/`); switched default Assisted Fill CDP port to `127.0.0.1:9333`.
     - Updated `AssistedFiller` to prefer active `http(s)://` tabs over internal Chrome/widget tabs.
4. **Known Lever Limitation (for Codex / future selector pass)**: On `jobs.lever.co/palantir/...`, `input[name='location']` updated a backing input while the visible `Current location` autocomplete UI remained empty (highlighted cleanly in Assisted Fill).

### Live Verification Results Table

| Page or Feature | Tested | Result | Evidence | Notes |
|---|---|---|---|---|
| Dashboard `/` (Today) | Yes (live Chromium + `uvicorn`) | Passed | `data/screenshots/audit_today.png` | HTTP 200, 3 tabs clicked, 0 console/JS errors, real DB counts (`Sources: 9`, `Jobs: 0`) |
| Dashboard `/jobs` | Yes (live Chromium + filter submit) | Passed | `data/screenshots/audit_jobs.png` | HTTP 200, 5 tabs clicked, `q=Python` filter submit verified, empty state shown |
| Dashboard `/sources` | Yes (live Chromium) | Passed | `data/screenshots/audit_sources.png` | HTTP 200, 4 tabs clicked, real 9 sources & error badges shown |
| Dashboard `/companies` | Yes (live Chromium) | Passed | `data/screenshots/audit_companies.png` | HTTP 200, 3 tabs clicked, empty states shown |
| Dashboard `/applications` | Yes (live Chromium) | Passed | `data/screenshots/audit_applications.png`, `full_live_applications_assisted.png` | HTTP 200, 4 tabs (`Tracker & Timelines`, `Preparation`, `Approvals`, `Assisted Fill`) clicked |
| Dashboard `/cvs` | Yes (live Chromium) | Passed | `data/screenshots/audit_cvs.png` | HTTP 200, 34 unverified `fact_bank` rows shown; empty role families fixed |
| Dashboard `/inbox` | Yes (live Chromium) | Passed | `data/screenshots/audit_inbox.png` | HTTP 200, 5 tabs clicked, empty states shown |
| Dashboard `/networking` | Yes (live Chromium) | Passed | `data/screenshots/audit_networking.png` | HTTP 200, 2 tabs clicked, empty states shown |
| Dashboard `/freelance` | Yes (live Chromium) | Passed | `data/screenshots/audit_freelance.png` | HTTP 200, 4 tabs clicked, empty states shown |
| Dashboard `/interviews` | Yes (live Chromium) | Passed | `data/screenshots/audit_interviews.png` | HTTP 200, 3 tabs clicked, empty states shown |
| Dashboard `/career` | Yes (live Chromium + form error) | Passed | `data/screenshots/audit_career.png` | HTTP 200, 3 tabs clicked, invalid GitHub URL triggers `.error-state` |
| Dashboard `/offers` | Yes (live Chromium) | Passed | `data/screenshots/audit_offers.png` | HTTP 200, 3 tabs clicked, empty states shown |
| Dashboard `/analytics` | Yes (live Chromium) | Passed | `data/screenshots/audit_analytics.png` | HTTP 200, 3 tabs clicked, denominator & min sample 5 shown |
| Dashboard `/calendar` | Yes (live Chromium) | Passed | `data/screenshots/audit_calendar.png` | HTTP 200, 2 tabs clicked, empty states shown |
| Dashboard `/settings` | Yes (live Chromium + cost form) | Passed | `data/screenshots/audit_settings.png` | HTTP 200, 6 tabs clicked, cost calc (`120.0 INR`) & `/healthz` verified |
| Dashboard `/approvals`, `/profile`, `/manual`, `/notifications` | Yes (live Chromium) | Passed | `audit_approvals.png`, `audit_profile.png`, `audit_manual.png`, `audit_notifications.png` | All HTTP 200, 0 console/JS errors, real DB values & empty states |
| Greenhouse Filler (Job 1: `anthropic/jobs/5456619008`) | Yes (live Playwright Chromium) | Passed | `data/screenshots/greenhouse_20261202T053725Z.png` | Filled `first_name`, `last_name`, `email`, `phone`, `resume`, `linkedin_url`; `NEEDS_ANSWER=18`; stopped before Submit (`ready_for_review`) |
| Greenhouse Filler (Job 2: `anthropic/jobs/4461450008`) | Yes (live Playwright Chromium) | Passed | `data/screenshots/greenhouse_20261202T053730Z.png` | Filled `first_name`, `last_name`, `email`, `phone`, `resume`, `linkedin_url`; `NEEDS_ANSWER=17`; stopped before Submit (`ready_for_review`) |
| Lever Filler (Job 1: `palantir/6ed76ce8-4156-4b60-b120-403538bd66cd`) | Yes (live Playwright Chromium) | Passed | `data/screenshots/lever_20261202T053734Z.png` | Filled `full_name`, `email`, `phone`, `location` (backing input), `resume`, `linkedin_url`, `github_url`; `NEEDS_ANSWER=51`; stopped before Submit (`ready_for_review`) |
| Lever Filler (Job 2: `palantir/ac978161-6f46-4f6b-ad9e-a258e642751c`) | Yes (live Playwright Chromium) | Passed | `data/screenshots/lever_20261202T053739Z.png` | Filled `full_name`, `email`, `phone`, `location` (backing input), `resume`, `linkedin_url`, `github_url`; `NEEDS_ANSWER=50`; stopped before Submit (`ready_for_review`) |
| Assisted Fill (Dedicated Chrome CDP `127.0.0.1:9333`) | Yes (live `chrome.exe` + `ChromeProfileTest`) | Passed | `data/screenshots/assisted_company_20261202T054037Z.png` | Filled `full_name`, `email`, `phone`, `linkedin_url`, `github_url`, `resume`; highlighted 9 empty fields; stopped before Submit (`ready_for_review`); 0 cookies/tokens read or stored |
| ATS & Dashboard Unit Tests (post-patch) | Yes (`pytest`) | Passed | `12 passed in 2.11s` | `test_phase5_ats.py`, `test_phase5b_assisted.py`, `test_tier1_dashboard.py`..`test_tier6_dashboard.py` |


## Post-Fix Verification & Repo Hygiene Audit (Antigravity, 2026-12-02)

### Repo & Hygiene Confirmation
- Confirmed working directory is `C:\Users\Abhishek Sharma\OneDrive\Desktop\Job Agent github\job-agent` (same checkout as Codex; includes Codex commits `e851add`, `0701a9c`, `6aef830` and `RUN.md` in repo root).
- Confirmed `.gitignore` excludes `data/`, `screenshots/`, `**/screenshots/`, `ChromeProfile*/`, `**/ChromeProfile*/`, `**/*ChromeProfile*/`, `inputs/`, `scripts/test_assisted_cdp_live.py`, and `scripts/test_live_ats_fillers.py`.
- Small commits created on `main`:
  - `c2ecea6` Fix Lever location autocomplete dropdown selection
  - `89fd651` Add post-submit challenge and error check without auto-retry
  - `4003590` Document Assisted Fill CDP port 9333 in README and RUN.md

### Updated Results Table

| Page or Feature | Tested | Result | Evidence | Notes |
|---|---|---|---|---|
| Lever Location Autocomplete (2 live Palantir pages) | Yes (live Playwright Chromium) | Passed | `data/screenshots/lever_20261202T073340Z.png`, `lever_20261202T073349Z.png` | Typed `Faridabad, Haryana, India`, selected first dropdown option (`Faridabad, Haryana, IND`), confirmed `checkValidity()`; stopped before Submit (`ready_for_review`) |
| Greenhouse Live Forms (2 live Anthropic pages) | Yes (live Playwright Chromium) | Passed | `data/screenshots/greenhouse_20261202T073333Z.png`, `greenhouse_20261202T073337Z.png` | Filled `first_name`, `last_name`, `email`, `phone`, `resume`, `linkedin_url`; stopped before Submit (`ready_for_review`) |
| Post-Submit Challenge / Error Check (Mock only) | Yes (`pytest`, mock `_FakePage`) | Passed | `tests/test_phase5_ats.py::test_post_submit_challenge_or_error_marks_manual_action_required` | Marks `"manual action required"` on post-submit CAPTCHA or error message and never retries automatically |
| Assisted Fill (Dedicated Chrome CDP `127.0.0.1:9333`) | Yes (live `chrome.exe` + `ChromeProfileTest`) | Passed | `data/screenshots/assisted_company_20261202T073437Z.png` | Filled `full_name`, `email`, `phone`, `linkedin_url`, `github_url`, `resume`; highlighted 9 empty fields; stopped before Submit; 0 cookies/tokens read or stored |
| Full Dashboard Live Audit (all 19 routes + tabs + forms) | Yes (live Chromium + `uvicorn` `127.0.0.1:8766`) | Passed | `scripts/live_audit_all_pages.py` | All 19 routes HTTP 200, all tabs active, `/jobs` filter + `/settings` cost compare + `/career` error state verified, 0 console/JS errors |
| Unit Tests (ATS + Assisted + Tier 1–6 Dashboard) | Yes (`pytest`) | Passed | `14 passed in 1.93s` | `test_phase5_ats.py`, `test_phase5b_assisted.py`, `test_tier1_dashboard.py`..`test_tier6_dashboard.py` |

## Job-source adapters (DeepSeek, 2026-12-02)

### Claimed task and branch
- Claimed the new job-source adapter task in `TASKS.md`.
- Branch: `agent/deepseek/source-adapters`, created from `main` (`65afa09`). No commit to `main`.

### Implemented
- `src/job_agent/source_adapters/base.py`: shared 15 s timeout, bounded retries (3) with exponential backoff for 429/5xx/network errors, `Retry-After` support, per-host 1 req/s throttle, JSON/XML parsing errors as `SourceError`, and `job_record` normalization (title + URL required; missing fields stay `None`).
- `remoteok.py`: official `https://remoteok.com/api` JSON feed; skips the legal-notice element; preserves `date` and the Remote OK job URL; 0 salary means unknown.
- `weworkremotely.py`: official `https://weworkremotely.com/remote-jobs.rss`; parses RSS, splits the feed's `Company: Role` title, preserves `pubDate`, region, type and link.
- `remotive.py`: official `https://remotive.com/api/remote-jobs`; preserves `publication_date`, candidate location, job type and Remotive URL; keeps salary text without inventing numeric salary.
- `himalayas.py`: official `https://himalayas.app/jobs/api` (browse) and `/jobs/api/search` (country/category); optional free key via `Authorization: Bearer`; preserves `guid` as source URL, `applicationLink` as apply URL, raw epoch plus ISO post date.
- `sources.fetch_aggregator` signature is unchanged; it delegates to the new files. CLI `fetch-source` now accepts `RemoteOK`, `WeWorkRemotely`, `Remotive`, `Himalayas`; `HIMALAYAS_API_KEY=` placeholder added to `.env.example`.
- `SOURCE_REGISTRY.md` and `KNOWN_PUBLIC_SOURCES` updated. The Muse is marked unsupported because its public jobs API returns HTTP 404 and closed in November 2026.

### Live results (2026-12-02, official endpoints only)
| Source | Method | Jobs returned | Sample | Limits / terms found |
|---|---:|---:|---|---|
| Remote OK | JSON API | 100 | Staff Data Scientist, HighLevel | No key; legal notice requires a follow link back to the Remote OK URL and mentioning Remote OK as the source; 1 req/s throttle |
| We Work Remotely | RSS | 100 | Process Trainer, Anovia (Asia Only) | No key; public feed asks for link attribution; feed TTL 60 s |
| Remotive | JSON API | 16 | Full-Stack Developer, Fluence International | No key; legal notice requires a link back/mention, jobs delayed 24 h, no republishing to third-party boards |
| Himalayas | JSON API | 20 browse; 20 India/software search | Junior Ubuntu Software Engineer, Canonical | No key with lower limits; free key 60 req/min and 10,000/day; use `applicationLink` and credit Himalayas |
| The Muse | — | 0 | — | Public jobs API returns HTTP 404; closed November 2026; not scraped |
| Adzuna / Jooble | existing API code | not run | — | Free key required; no key present in this checkout |

### Verification (run just now)
- `pytest tests/test_source_adapters.py tests/test_sources.py -q --timeout=60`: **26 passed in 0.41s** (exit 0).
- Full suite `pytest -q --timeout=60`: **119 passed, 1 skipped in 9.95s** (exit 0). The skip is the existing private-resume-fixture test.
- `python -m compileall -q run.py src tests`: exit 0.
- `python run.py --help` and `python run.py fetch-source --help`: exit 0; new choices listed.
- `git diff --check`: exit 0 (LF→CRLF warnings only).

### Live CLI run (temporary SQLite database, 2026-12-02)
- Set `DATABASE_URL` to a fresh file under `%TEMP%`; the real `data/` database was not opened.
- `python run.py fetch-source RemoteOK --country= --category=` → exit 0, **100 jobs**, 0 duplicates.
- `python run.py fetch-source WeWorkRemotely --country= --category=` → exit 0, **100 jobs**, 0 duplicates.
- `python run.py fetch-source Remotive --country= --category=` → exit 0, **16 jobs**, 0 duplicates.
- `python run.py fetch-source Himalayas --country in --category software` → exit 0, **20 jobs**, 0 duplicates.
- Database check: **236 total jobs**, all with a canonical URL, `posted_at`, and `location_json`; source rows were `healthy` and enabled.
- Repeat `RemoteOK` run: **100 duplicates**, total stayed at 236 (idempotent).
- `TheMuse`, `Adzuna`, and `Jooble` without keys now exit 2 with one-line messages instead of a traceback.
- No login, application, email, OAuth token, inbox read, or personal data access.

### Remaining
- Run `python run.py fetch-source <name>` against the real local database to persist the counts there; this verification used a temporary database.
- Country filters are conservative: unknown locations and worldwide/remote wording are kept, and two-letter codes are expanded (for example `in` → India). Category filters match the source's own title/tags/category fields.
- The Muse remains disabled until an official feed returns. Adzuna and Jooble remain untested until free keys are supplied.
- No adapter logs in, submits an application, or bypasses a CAPTCHA/rate limit.
