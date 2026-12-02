# Local job assistant

Windows-first, local-first job application assistant. Implemented features are partial until their real workflow is verified; see [FEATURES.md](FEATURES.md) and [HANDOFF.md](HANDOFF.md) for current evidence and blockers. Python 3.11 or 3.12, FastAPI, SQLAlchemy/Alembic, SQLite, Playwright and local Ollama are the stack. No paid service is enabled.

## Local setup

1. Install Python 3.11 and create a virtual environment.
2. Run `python -m pip install -e ".[test]"` to install the app and its test runner.
3. Copy `.env.example` to `.env` and adjust local settings if needed.
4. Initialize/migrate with `python -m alembic upgrade head`, then run `python run.py import-resume`.
5. Review profile fields with `python run.py profile` and resume evidence with `python run.py facts`. Correct with `python run.py set-profile <id> "correct value"`; confirm fields/facts one at a time using `python run.py confirm-profile <id>` and `python run.py confirm-fact <id>`.
6. Review the blank prompts using `python run.py answers`. Add answers only when you supply and approve them: `python run.py set-answer "Exact question shown" "Your exact answer"`.

The database and derived profile stay in ignored `data/`. Resume facts remain pending until explicitly confirmed. `python run.py ollama-models` lists locally installed models.

## Source Centre (Phase 2)

- `python run.py add-website https://company.example/careers` probes a public careers URL. Add `--activate` only after you review its evidence; extraction, robots allowance and a terms-page check are required before it enables the source.
- `python run.py sources` lists registered sources; `python run.py sources --markdown` refreshes [SOURCE_REGISTRY.md](SOURCE_REGISTRY.md).
- `python run.py newly-discovered` lists deduplicated domains and ATS links awaiting review; approve an item with `python run.py approve-discovery <id>`. Approval does not bypass the Add Website test.
- `python run.py parse-job-alert sample.txt --subject "Job alert"` parses an exported alert. Gmail fetch uses the official API and installed-app OAuth: put Google's desktop OAuth client JSON at `data/gmail_oauth_client.json`, run `python run.py gmail-auth` and approve the `gmail.readonly` and `gmail.compose` scopes, then use `python run.py gmail-alerts`. Refreshable OAuth credentials are stored only in ignored `.env` as `GMAIL_TOKEN_B64`, never in SQLite.
- `python run.py fetch-source Jobicy`, `Arbeitnow`, or `HackerNews` calls their documented public APIs and stores returned listings; Adzuna and Jooble require free API registration keys (`ADZUNA_APP_ID`, `ADZUNA_API_KEY`, `JOOBLE_API_KEY`). The Muse requires app credentials and is not fetched until configured.
- Playwright page rendering needs `python -m playwright install chromium`. No login, search-engine scraping, or apply action is performed by Source Centre.

## Gmail (Phase 7)

1. Create a Google OAuth desktop client JSON for the Gmail API and save it as `data/gmail_oauth_client.json` (or set `GMAIL_OAUTH_CLIENT_SECRETS`).
2. Run `python run.py gmail-auth` and approve the `gmail.readonly` and `gmail.compose` scopes. Refreshable credentials are stored only in the ignored `.env` as `GMAIL_TOKEN_B64`.
3. Run `python run.py email-sync` to read the previous seven days of inbox messages without marking them read. Classification and reply drafting use local Ollama only. Job reply, cold outreach and due follow-up drafts are saved to Gmail and the local outbox as `pending approval`.
4. Run `python run.py email-dashboard` and open `http://127.0.0.1:8765/email`. Sending requires the individual “Approve and send” action. No command sends mail directly.
5. Create cold outreach with `python run.py cold-email-draft --job-id <id> --contact-id <id>`; the contact must be confirmed and its email source must be an official company page or the job post. Run `python run.py email-followups` to queue one follow-up draft after five days without reply. Suppress an address with `python run.py dnc-add person@example.com` and review counts with `python run.py email-report`.

The default daily send cap is `COLD_EMAIL_DAILY_CAP=20`. Inbox messages, drafts, classifications and tokens remain local; Gmail is accessed only through its official API. Replies and cold emails are never auto-sent.

See [TASKS.md](TASKS.md), [TEST_STATUS.md](TEST_STATUS.md), [FEATURES.md](FEATURES.md), [SCHEMA.md](SCHEMA.md), and [ARCHITECTURE.md](ARCHITECTURE.md).

For a live, read-only dashboard smoke test, run `.venv\Scripts\python.exe scripts\live_smoke.py`. It creates a temporary empty database, starts the dashboard on loopback, checks its health and pages, then removes the temporary database. It needs permission to bind a local TCP port.

## Custom CVs (Core C03)

- Run `python run.py cv-facts` to sync and inspect facts. Imported facts remain unverified until confirmed with `python run.py confirm-fact <id>`. Set an explicitly confirmed fact's status with `python run.py cv-fact-status <id> verified|self-reported|unverified`.
- Role families are listed with `python run.py cv-families`; add or disable one with `cv-family-add` / `cv-family-remove`.
- Open the local dashboard with `python run.py dashboard` and go to `http://127.0.0.1:8766/cvs`. Base CVs and job CVs appear as pending review. Edit the structured CV, inspect its fact mapping and master-resume diff, then approve it to export DOCX and PDF.
- `python run.py cv-generate-bases` creates drafts for enabled families using only loopback Ollama. Job CVs require an approved base and meet `CV_MATCH_THRESHOLD` (default 65); use `cv-generate-eligible` for all open jobs or `cv-generate-job <job_id>` for one. Skill gaps are reported separately. Only approved CVs can be downloaded or attached with `cv-attach <cv_id> <application_id>`.
- The current local profile database has no confirmed facts or open jobs. No real personal CV was generated; tests use isolated test-only facts and job descriptions. PDF text outside Windows-1252 is replaced in the PDF export; DOCX retains Unicode.

## Tier 1 search and evidence

- `python run.py job-search 'Python AND FastAPI' --filters '{"country":"India","remote_mode":"remote","required_skills":["Python"]}'` searches stored jobs. Missing source fields remain unknown; unsupported filters do not establish eligibility.
- Save and manually rerun a query with `python run.py saved-search-add "Backend" "Python" --career-path "backend developer"` and `python run.py saved-search-run <id>`. Schedule is stored for reference; no automatic search scheduler is active.
- Capture a local change snapshot with `python run.py job-snapshot <job-id>`. This does not fetch the site or check whether the URL is still live.
- Record user-reviewed company evidence with `python run.py company-evidence <company-id> --url https://... --claim "..." --excerpt "..."`; evidence starts as `unreviewed`.
- Tier 1 is in development. Semantic search, periodic monitoring, live link checks, automated company research and scheduled searches are not implemented.

## Tier 2 contacts, networking and follow-ups

- Record public contact information you have checked on a company page: `python run.py contact-add <company-id> https://careers.example.com/team --name "Name" --role "Recruiter" --email person@example.com`. Then run `python run.py contact-confirm <contact-id>` after checking the page. The command does not fetch or scrape the page, and it will reject a source hostname outside the company's recorded domain.
- Review contact history with `python run.py contacts --company-id <id>` and `python run.py interaction-history --contact-id <id>`. Add a note with `interaction-add --contact-id <id> --channel email --direction note --summary "..."`.
- Create a local networking note with `python run.py networking-draft <contact-id> --job-id <job-id> --channel linkedin`; review it in `/networking` or with `networking-drafts`. Approval means ready for you to copy; there is no send function.
- Schedule and review local reminders with `python run.py followup-schedule application <id> --after-days 5 --note "Check application status"`, `python run.py followups-due`, and `python run.py followup-review <reminder-id> complete|cancel`. `/followups` provides the same local controls. No message is generated or sent.
- `python run.py email-sync` uses the existing official Gmail API flow and enriches previously stored Phase 7 inbox records once. Classification stays on local Ollama. Visible links/job titles and conservative application matches are stored locally; ambiguous messages remain unlinked. Eligible reply drafts stay pending approval in the existing email dashboard. A real inbox run requires Gmail OAuth credentials and was not performed in this checkout.
- Tier 2 remains in development. Automated public contact discovery, direct referral asks, general follow-up messaging, and real Gmail workflow verification are not implemented.

## Daily pipeline (Phase 8)

- Run `.venv\Scripts\python.exe run.py daily --dry-run` first. The runner logs each step to `data/logs/` and writes a concise summary to `data/daily_summary_*.md`.
- Run `.venv\Scripts\python.exe run.py daily` for the normal run. The runner does not send email; drafts stay pending dashboard approval. No ATS application is auto-submitted unless a future reviewed implementation adds explicit platform and per-application approval gates.
- Register a daily Windows task at a time you choose with `powershell -ExecutionPolicy Bypass -File scripts/register_daily_task.ps1 -Time 08:00`. Replace `08:00` with local 24-hour time. The task requires your user session and will not wake the laptop. Remove it with `Unregister-ScheduledTask -TaskName 'Local Job Assistant Daily' -Confirm:$false`.
- Scoring, tailoring, LinkedIn message drafting and automated application preparation are not available as callable workflows in this checkout; the run summary marks these steps skipped. Install project dependencies in `.venv` before Gmail inbox processing.


## Assisted Fill (local Chrome CDP)

- Launch a dedicated Chrome profile bound to loopback port `9333` (avoiding `9222` collisions with local vendor widgets):
  ```powershell
  .\scripts\launch_assisted_chrome.bat
  ```
- Log in to the job site manually in that Chrome window, open the application form tab, then open `http://127.0.0.1:8766/applications?tab=assisted` and click **Fill this form**. Assisted Fill never stores cookies/passwords and always stops before Submit.
