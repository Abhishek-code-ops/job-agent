# Architecture

## Module layout

Python 3.11, FastAPI, SQLAlchemy/Alembic and SQLite locally. `src/job_agent/api` is the local API; `domain` owns normalized records and deterministic rules; `db` owns models/repositories/migrations; `adapters/sources` fetch permitted public jobs; `adapters/browser` is the visible Playwright form layer; `services` contains resume, scoring, email and career workflows; `tasks` provides scheduled work; `llm` isolates local model calls; `integrations` handles explicit Gmail/calendar access; `security` owns secrets, audit and policy. `run.py daily` is the sole daily orchestration entry point. Keep source parsing and UI out of domain rules.

## Interfaces

Each source adapter declares its stable ID, terms/access method and implements `search(criteria, cursor)`, `fetch(job_ref)` and optional `healthcheck()`. Return normalized records with source URL, observation time and confidence; preserve unknowns. Rate-limit, remain within permitted public access, and be independently disableable. Dedupe keeps source provenance and history.

Services use a `TaskRunner` interface (`enqueue`, `run_once`, `status`, `cancel`). Start with a plain Python runner and SQLite idempotency keys; keep it replaceable by a worker/queue later. Retries must not duplicate applications or emails.

All LLM calls pass through one provider-neutral client with a configurable OpenAI-compatible base URL. For local Ollama-only controls such as its separate thinking channel and JSON mode, the same client may use Ollama's local chat endpoint. Ollama at localhost is the default for personal data; the client rejects personal data sent to any non-loopback URL and bypasses proxies for personal calls. Public job text may use a separately enabled free endpoint only. Validate structured outputs and provenance. Never generate unsupported personal claims or let a model make irreversible decisions. Eligibility and hard disqualifiers use explicit deterministic rules.

## Configuration, secrets and runtime boundary

Use environment variables loaded from an untracked `.env`; commit `.env.example` only. No hardcoded machine paths. Exclude local SQLite, resume extracts, credentials and browser profiles from Git. Store only credential references in the DB and redact personal data/secrets from logs.

Daily execution is local and schedulable with Windows Task Scheduler. Assisted Fill is a visible local companion using the user's dedicated Chrome profile and a debugging endpoint bound to `127.0.0.1`; it never stores cookies/passwords and never clicks Submit. A future cloud dashboard/discovery worker cannot control that local browser. Cloud execution costs are outside the current $0/₹0 budget; no cloud service is enabled. Do not expose debug ports publicly.

## Browser policy

Use Playwright with normal Chromium or installed Chrome. No stealth, fingerprint spoofing, CAPTCHA bypass, proxies to hide automation, private-profile scraping, or automation through third-party job tools. Stop on CAPTCHA, MFA or anti-bot checks. ATS submission requires an explicit user approval until an individually enabled auto mode; confirmation requires a confirmation page, ID or email.

## Local reliability and security boundary

Tier 6 uses the existing `task_runs` table for queued work. A database-adjacent OS file lock serializes idempotency checks and task claims; task handlers are registered in process and unknown task types fail closed. The current CLI worker has only health-check and backup-verification handlers. It does not submit applications or send messages. A health check reports SQLite `quick_check` and queue counts.

SQLite backups use the SQLite online backup API, then Windows DPAPI current-user protection. The SHA-256 manifest detects accidental corruption; it is not a signature against an attacker who can replace both files. Restore verifies the checksum and SQLite integrity, writes only to a new destination, and does not overwrite. DPAPI backups are tied to the Windows user profile and generally cannot be restored by another user or machine; preserve the account/profile and keep an additional recovery plan.

The dashboard binds to loopback in the normal CLI. It also rejects non-loopback peers. Local token authentication is opt-in: `auth-issue` turns it on, outputs a secret once, and stores only a salted scrypt hash with role and expiry in ignored `data/security_tokens.json`. HTTP Basic username is the token ID and password is the token. `viewer` is read-only; `operator` cannot mutate approvals/settings; `owner` can perform local dashboard mutations. Revoke by token ID; a local CLI user can issue a replacement if all tokens expire. Request limits are in-process and reset on restart. Audit rows contain token IDs/role/path, never token secrets.

The Dockerfile packages the local dashboard as a non-root process with a health check. Docker is optional; publish its port only on host loopback and configure auth before exposing any port. Image build and host access were not validated in this checkout. No cloud worker or remote auto-submit execution is enabled; Assisted Fill remains a local browser workflow.
