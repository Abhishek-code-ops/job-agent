"""Resilient daily orchestration for the local job assistant."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from . import email_agent
from .cli import initialize
from .config import ROOT
from .db import metadata
from .sources import fetch_aggregator, inspect_website, save_aggregator_run
from . import tier5

SUPPORTED_AGGREGATORS = {"jobicy": "Jobicy", "arbeitnow": "Arbeitnow", "hackernews who is hiring": "HackerNews", "adzuna": "Adzuna", "jooble": "Jooble", "the muse": "TheMuse"}


class DailyRun:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.started = datetime.now().astimezone()
        self.results: list[dict] = []
        self.log_path = ROOT / "data" / "logs" / f"daily_{self.started.strftime('%Y%m%d_%H%M%S')}.log"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.logger = logging.getLogger(f"job_agent.daily.{self.started.timestamp()}")
        self.logger.setLevel(logging.INFO)
        handler = logging.FileHandler(self.log_path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        self.logger.addHandler(handler)

    def stage(self, name, fn):
        self.logger.info("START %s", name)
        print(f"[START] {name}", flush=True)
        try:
            detail = fn()
            status = "skipped" if isinstance(detail, dict) and detail.get("status") == "skipped" else "completed"
            result = {"step": name, "status": status, "detail": detail}
            self.logger.info("DONE %s: %s", name, json.dumps(detail, default=str, ensure_ascii=False))
            print(f"[DONE] {name}: {detail}", flush=True)
        except Exception as exc:
            result = {"step": name, "status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
            self.logger.exception("FAILED %s", name)
            print(f"[FAILED] {name}: {type(exc).__name__}: {exc}", flush=True)
        self.results.append(result)
        return result

    def fetch(self):
        engine = initialize()
        source_table = metadata.tables["sources"]
        with engine.connect() as conn:
            sources = conn.execute(select(source_table).where(source_table.c.enabled.is_(True)).order_by(source_table.c.name)).mappings().all()
        if not sources:
            return {"sources_enabled": 0, "jobs_found": 0, "note": "No sources are enabled; add and approve a tested source first."}
        outcomes = []
        for row in sources:
            name = row["name"]
            try:
                aggregator = SUPPORTED_AGGREGATORS.get(name.lower())
                if aggregator:
                    api_key = os.getenv("ADZUNA_API_KEY", "") if aggregator == "Adzuna" else os.getenv("JOOBLE_API_KEY", "")
                    jobs = fetch_aggregator(aggregator, country="in", category="software engineer", app_id=os.getenv("ADZUNA_APP_ID", ""), api_key=api_key)
                    result = save_aggregator_run(engine, aggregator, jobs)
                elif row["method"] == "email alert" and name.lower() == "gmail job alerts":
                    from .sources import fetch_gmail_alerts, gmail_oauth_credentials, save_gmail_alerts
                    client_file = os.getenv("GMAIL_OAUTH_CLIENT_SECRETS", str(ROOT / "data" / "gmail_oauth_client.json"))
                    credentials = gmail_oauth_credentials(client_file)
                    jobs = fetch_gmail_alerts(credentials.token)
                    result = save_gmail_alerts(engine, jobs)
                else:
                    result = inspect_website(row["base_url"], activate=True, engine=engine)
                    result = {"source": name, "status": result["status"], "jobs_found": result["job_count"], "enabled": result["enabled"]}
                outcomes.append({"source": name, "status": "ok", **result})
                self.logger.info("SOURCE %s %s", name, json.dumps(result, default=str, ensure_ascii=False))
            except Exception as exc:
                outcomes.append({"source": name, "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
                self.logger.exception("SOURCE FAILED %s", name)
                print(f"[SOURCE FAILED] {name}: {type(exc).__name__}: {exc}", flush=True)
        return {"sources_enabled": len(sources), "sources_ok": sum(x["status"] == "ok" for x in outcomes), "sources_failed": sum(x["status"] == "failed" for x in outcomes), "sources": outcomes}

    @staticmethod
    def count_open_jobs():
        engine = initialize()
        jobs = metadata.tables["jobs"]
        with engine.connect() as conn:
            return conn.execute(select(jobs.c.id).where(jobs.c.status == "open")).all().__len__()

    @staticmethod
    def draft_cold_emails():
        engine = initialize()
        jobs, contacts, companies = (metadata.tables[name] for name in ("jobs", "contacts", "companies"))
        with engine.connect() as conn:
            pairs = conn.execute(select(jobs.c.id, contacts.c.id.label("contact_id"))
                .select_from(jobs.join(contacts, jobs.c.company_id == contacts.c.company_id))
                .where(jobs.c.status == "open", contacts.c.public_email.is_not(None), contacts.c.public_source_url.is_not(None))
                .order_by(jobs.c.id, contacts.c.id)).all()
        gmail = email_agent.GmailAPI()
        drafted, skipped, errors = [], 0, []
        for job_id, contact_id in pairs[:20]:
            try:
                drafted.append(email_agent.create_cold_email_draft(engine, job_id, contact_id, gmail))
            except email_agent.EmailPolicyError:
                skipped += 1
            except Exception as exc:
                errors.append(f"job {job_id}/contact {contact_id}: {type(exc).__name__}")
        return {"drafted": len(drafted), "draft_ids": drafted, "policy_skips": skipped, "errors": errors, "candidate_pairs": len(pairs)}

    def run(self):
        engine = initialize()
        def controlled(name, fn, *, external=False):
            if self.dry_run and external:
                return {"status": "skipped", "reason": "Dry run suppresses external network and Gmail actions."}
            settings = tier5.automation_settings(engine)
            if not settings.get(name, True):
                return {"status": "skipped", "reason": f"Workflow '{name}' is paused in local settings."}
            return fn()
        self.stage("fetch", lambda: controlled("fetch", self.fetch, external=True))
        self.stage("dedupe", lambda: {"note": "Source adapters deduplicate by source and external URL during ingestion.", "open_jobs": self.count_open_jobs()})
        self.stage("score", lambda: {"status": "skipped", "reason": "No scoring workflow is present in this checkout."})
        self.stage("tailor", lambda: {"status": "skipped", "reason": "No resume or cover-letter tailoring workflow is present in this checkout."})
        self.stage("prepare applications", lambda: {"status": "skipped", "reason": "No callable application preparation workflow is present; ATS fillers require per-job review."})
        self.stage("auto-submit", lambda: {"status": "skipped", "reason": "No approved auto-submit platform or explicit per-application approvals are configured; no application was submitted."})
        self.stage("draft cold emails", lambda: controlled("email_drafts", self.draft_cold_emails, external=True))
        self.stage("draft LinkedIn messages", lambda: {"status": "skipped", "reason": "LinkedIn message drafting is not implemented in this checkout."})
        def inbox():
            result = email_agent.sync_inbox(initialize(), gmail=email_agent.GmailAPI())
            return result
        self.stage("process inbox", lambda: controlled("inbox_processing", inbox, external=True))
        self.stage("draft follow-ups", lambda: controlled("followups", lambda: email_agent.create_due_followup_drafts(initialize(), gmail=email_agent.GmailAPI()), external=True))
        self.stage("write email report", lambda: email_agent.daily_email_report(initialize()))
        self.stage("analytics", lambda: controlled("analytics", lambda: tier5.analytics_report(initialize())))
        self.stage("local notification summary", lambda: controlled("notifications", lambda: tier5.notification_summary(initialize())))
        return self.write_summary()

    def write_summary(self):
        finished = datetime.now().astimezone()
        name = f"daily_summary_{self.started.strftime('%Y%m%d_%H%M%S')}.md"
        path = ROOT / "data" / name
        lines = ["# Daily job assistant summary", "", f"- Started: {self.started.isoformat(timespec='minutes')}", f"- Finished: {finished.isoformat(timespec='minutes')}", f"- Mode: {'dry run' if self.dry_run else 'normal'}", f"- Log: `{self.log_path.relative_to(ROOT)}`", "", "## Pipeline", ""]
        for item in self.results:
            detail = json.dumps(item["detail"], ensure_ascii=False, default=str)
            if len(detail) > 280:
                detail = detail[:277] + "..."
            lines.append(f"- **{item['step']}** - {item['status']}: {detail}")
        lines += ["", "## Safety", "", "- This runner never sends email. Gmail messages remain drafts pending dashboard approval.", "- No ATS application was submitted in this run.", "- Source failures are isolated and reported individually.", ""]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines), encoding="utf-8")
        print("\n" + "\n".join(lines), flush=True)
        print(f"Summary saved: {path}", flush=True)
        self.logger.info("SUMMARY %s", path)
        for handler in list(self.logger.handlers):
            handler.close()
            self.logger.removeHandler(handler)
        return {"summary": path, "log": self.log_path}


def daily_command(args):
    run = DailyRun(dry_run=args.dry_run)
    run.run()
    return 1 if any(item["status"] == "failed" for item in run.results) else 0
