# Local Job Assistant

A **Windows-first, local-first AI/ML job application assistant** built with **Python 3.11/3.12, FastAPI, SQLAlchemy + Alembic, SQLite, Playwright, and local Ollama**.

Designed around strict privacy and accuracy guarantees: **no paid third-party LLM APIs, no fabricated resume claims, no stored portal passwords or cookies, and no blind auto-submission.**

---

## Key Features

- **Strict Domain-Filtered Job Discovery**: Fetches open roles from public feeds (`Himalayas`, `Hacker News Who is hiring`, `Remotive`, `Remote OK`, `We Work Remotely`, `Working Nomads`, `Jobicy`, `Python.org Jobs`, `Hasjob`) and public company ATS boards (`Greenhouse`, `Lever`, `Ashby`), filtering against your confirmed profile, target role families, verified skills, and location eligibility (`domain_filter.py`).
- **Fact-Grounded Custom CV & Cover Letter Engine**: Generates tailored base and job-specific CVs via loopback Ollama (`127.0.0.1:11434`), verifies every claim against your confirmed `fact_bank`, reverts any non-verbatim LLM rewrites, and exports approved CVs to DOCX and PDF (`custom_cv.py`).
- **Job-Site Profiles (Connect / Disconnect)**: Tracks connection status across 56 India, AI/ML, remote, and company career portals (`/profile#job-site-profiles`) and launches visible Assisted Chrome setup without storing passwords, cookies, or tokens (`portal_registry.py`).
- **Assisted Fill (Chrome CDP `127.0.0.1:9333`)**: Launches a dedicated persistent Chrome profile (`scripts/launch_assisted_chrome.bat` on port `9333` to avoid `9222` collisions), fills verified profile fields, attaches your tailored PDF CV, highlights unanswered prompts, checks for post-submit challenges/errors, and pauses before final Submit (`ats/assisted.py`).
- **Local Review Dashboard (`http://127.0.0.1:8766/`)**: FastAPI web UI for reviewing jobs, sources, CVs, approvals, applications, networking drafts, analytics, and job-site profile connections (`dashboard.py`).
- **Daily Pipeline & Windows Scheduler**: Orchestrates `fetch → dedupe → score → tailor → prepare applications → analytics` (`run.py daily`) and supports scheduled runs via `scripts/register_daily_task.ps1`.
- **Optional Gmail Outreach & Inbox Tracking**: Official Google OAuth2 desktop client integration (`gmail.readonly` + `gmail.compose`) that keeps drafts local/pending approval and never auto-sends (`email_agent.py`).

---

## Quick Start

### 1. Environment & Dependencies

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[test]"
python -m playwright install chromium
Copy-Item .env.example .env
```

### 2. Initialize Database & Import Resume

```powershell
python -m alembic upgrade head
python run.py import-resume
```

Review and confirm your imported profile fields and resume facts in the dashboard or via CLI:

```powershell
python run.py profile
python run.py facts
```

### 3. Start the Dashboard & Assisted Chrome

```powershell
.\start.ps1
```

- **Dashboard**: `http://127.0.0.1:8766/` (stop with `.\stop.ps1`)
- **Assisted Chrome (CDP port `9333`)**: `.\scripts\launch_assisted_chrome.bat`

See [RUN.md](RUN.md) for full Windows PowerShell commands, daily Task Scheduler setup, and troubleshooting.

---

## Daily Automation

Run a dry run or full daily pipeline:

```powershell
.venv\Scripts\python.exe run.py daily --dry-run
.venv\Scripts\python.exe run.py daily
```

Register a daily run in Windows Task Scheduler (e.g. `08:00`):

```powershell
powershell -ExecutionPolicy Bypass -File scripts/register_daily_task.ps1 -Time 08:00
```

Logs and run summaries are saved locally to `data/logs/` and `data/daily_summary_*.md` (gitignored).

---

## Project Structure

```text
├── migrations/              # Alembic schema migrations (0001..0009)
├── scripts/
│   ├── launch_assisted_chrome.bat   # Launches dedicated Chrome on CDP port 9333
│   └── register_daily_task.ps1      # Registers daily Windows Task Scheduler job
├── src/job_agent/
│   ├── ats/                 # Greenhouse, Lever, Ashby, Workable & Assisted Fill
│   ├── source_adapters/     # Public job feed adapters (RemoteOK, Remotive, Himalayas, WWR)
│   ├── custom_cv.py         # Fact-verified CV generation & DOCX/PDF export
│   ├── daily.py             # Resilient daily pipeline runner
│   ├── dashboard.py         # Local FastAPI dashboard (127.0.0.1:8766)
│   ├── db.py                # SQLAlchemy schema & safe off-domain purge utilities
│   ├── domain_filter.py     # Deterministic domain, role, skill & location filter
│   ├── email_agent.py       # Official Gmail API draft & inbox classification
│   ├── portal_registry.py   # 56-portal connection registry & audit trail
│   └── sources.py           # Source Centre discovery, robots/terms checks & ingestion
├── tests/                   # Unit, integration & E2E test suite
├── run.py                   # CLI entrypoint
├── start.ps1 / stop.ps1     # Dashboard lifecycle scripts
├── ARCHITECTURE.md          # Module boundaries & safety policies
├── FEATURES.md              # Feature register & verification criteria
├── RUN.md                   # Windows quick-start & operational runbook
└── SCHEMA.md                # Database schema reference
```

---

## Privacy & Safety Guarantees

1. **Loopback-Only AI**: Personal profile data and resume facts are sent only to local Ollama (`127.0.0.1:11434`).
2. **No Credential Storage**: Portal passwords, session cookies, and auth tokens are never stored in SQLite or committed to Git.
3. **Human-in-the-Loop**: `auto-submit` is disabled; Assisted Fill prepares forms and pauses before final Submit, and Gmail drafts require explicit dashboard approval.
4. **No Anti-Bot / CAPTCHA Bypass**: Captchas, MFA, and login walls pause for manual user action.

---

## Running Tests

```powershell
.venv\Scripts\python.exe -m pytest tests\test_domain_filter.py tests\test_portal_profiles_db.py tests\test_custom_cv.py tests\test_daily_pipeline.py tests\test_source_adapters.py tests\test_sources.py -k "not dashboard and not real_ollama" -q --basetemp=data\pytest_tmp
```
