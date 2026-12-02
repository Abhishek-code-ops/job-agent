# Windows run guide

This project serves its backend and dashboard from one local FastAPI process on `127.0.0.1:8766`. It stores data in `data/`; keep `.env` local and never commit OAuth tokens or profile data.

**Clone prerequisite:** the audit found that `src/`, `tests/`, migrations, and most project files are currently untracked in Git. A fresh clone of the configured remote will not contain this working implementation until those files are reviewed, committed, and pushed. This guide is therefore ready for a published checkout, but a remote fresh-clone run is currently blocked.

## Fresh checkout and prerequisites

Open PowerShell and run:

```powershell
$repoUrl = git remote get-url origin
git clone $repoUrl job-agent
Set-Location .\job-agent
python --version
```

Use Python 3.11 or 3.12 (the project requires `>=3.11,<3.13`), Git, and Ollama for local model work. Install Ollama from its official installer, start the Ollama app, then verify it responds:

```powershell
ollama list
ollama pull qwen3:8b-q4_K_M
ollama list
```

The pull command needs internet access and sufficient disk space. The selected model is configured in `.env.example`.

## Install and configure

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m playwright install chromium
Copy-Item .env.example .env
notepad .env
```

Keep `LLM_BASE_URL=http://127.0.0.1:11434/v1`. Leave Gmail and aggregator credentials blank unless you deliberately configure those integrations. `.env` is ignored by Git. Do not put tokens in commands, logs, or source files.

## Migrate and check

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe run.py --help
.\.venv\Scripts\python.exe run.py ollama-models
```

If you want to import a resume, place it in the ignored `inputs/` directory and run `run.py import-resume`; review and confirm extracted facts yourself. This step is optional.

## First dry run

```powershell
.\.venv\Scripts\python.exe run.py daily --dry-run
```

Dry-run suppresses public source requests and Gmail reads/draft creation. It can still migrate the configured local database and writes a run log and summary under `data/`. Scoring, tailoring, application preparation, and LinkedIn drafting currently report as skipped because those daily workflows are not implemented. No application is submitted and the runner has no email-send step.

## Start the backend and dashboard

```powershell
.\start.ps1
```

This launches the local API/dashboard process and opens `http://127.0.0.1:8766/`. The UI pages include `/`, `/jobs`, `/sources`, `/companies`, `/applications`, `/approvals`, `/manual`, `/profile`, `/cvs`, `/inbox`, `/networking`, `/followups`, `/freelance`, `/career`, `/interviews`, `/offers`, `/analytics`, `/calendar`, `/notifications`, and `/settings`. Health is at `/healthz`.

## Normal run

Only run this after reviewing/enabling the sources you intend to fetch and configuring any Gmail OAuth integration you intend to use:

```powershell
.\.venv\Scripts\python.exe run.py daily
```

This may fetch enabled public sources and access Gmail if configured. It does not send email or submit applications. Gmail drafts require individual approval in the email dashboard. The daily workflow remains incomplete until the skipped steps above are implemented.

## Optional Windows Task Scheduler

The task runs as your interactive user while logged in and does not wake a sleeping laptop. Review the script and choose a time before registering it:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\register_daily_task.ps1 -Time 08:00
```

Remove the task with:

```powershell
Unregister-ScheduledTask -TaskName 'Local Job Assistant Daily' -Confirm:$false
```

## Stop

Stop the dashboard started by `start.ps1`:

```powershell
.\stop.ps1
```

If you started `run.py dashboard` in a foreground terminal, press `Ctrl+C` in that terminal instead.
