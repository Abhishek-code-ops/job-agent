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
from . import custom_cv, domain_filter, tier2, tier5

SUPPORTED_AGGREGATORS = {
    "jobicy": "Jobicy",
    "arbeitnow": "Arbeitnow",
    "hacker news who is hiring": "Hacker News Who is hiring",
    "hackernews": "Hacker News Who is hiring",
    "adzuna": "Adzuna",
    "jooble": "Jooble",
    "the muse": "TheMuse",
    "remote ok": "RemoteOK",
    "remoteok": "RemoteOK",
    "remoteok.com": "RemoteOK",
    "we work remotely": "WeWorkRemotely",
    "weworkremotely": "WeWorkRemotely",
    "weworkremotely.com": "WeWorkRemotely",
    "remotive": "Remotive",
    "remotive.com": "Remotive",
    "himalayas": "Himalayas",
    "himalayas.app": "Himalayas",
    "python.org jobs": "Python.org Jobs",
    "python.org": "Python.org Jobs",
    "hasjob": "Hasjob",
    "hasjob.co": "Hasjob",
    "working nomads": "Working Nomads",
    "workingnomads": "Working Nomads",
}


class DailyRun:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.started = datetime.now().astimezone()
        self.results: list[dict] = []
        self.last_scores: list[dict] = []
        self.last_cv_results: list[dict] = []
        self._pause_events: set[str] = set()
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
            self._audit_stage(name, status, detail)
            self.logger.info("DONE %s: %s", name, json.dumps(detail, default=str, ensure_ascii=False))
            print(f"[DONE] {name}: {detail}", flush=True)
        except Exception as exc:
            result = {"step": name, "status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
            self.logger.exception("FAILED %s", name)
            print(f"[FAILED] {name}: {type(exc).__name__}: {exc}", flush=True)
            try:
                self._audit_stage(name, "failed", {"error_type": type(exc).__name__})
            except Exception:
                self.logger.exception("AUDIT FAILED for stage %s", name)
        self.results.append(result)
        return result

    @staticmethod
    def _audit(engine, action, entity_type, entity_id=None, outcome="success", details=None):
        tier2._audit(engine, action, entity_type, entity_id, outcome=outcome, details=details or {})

    def _audit_stage(self, name, status, detail):
        self._audit(initialize(), "daily_stage_finished", "daily_stage", name, status,
                    {"detail_type": type(detail).__name__})

    def workflow_enabled(self, name, engine=None):
        engine = engine or initialize()
        enabled = tier5.automation_settings(engine).get(name, True)
        if not enabled and name not in self._pause_events:
            self._pause_events.add(name)
            self._audit(engine, "automation_paused", "automation", name, "paused", {"source": "daily_pipeline"})
        return enabled

    def fetch(self):
        engine = initialize()
        self._audit(engine, "jobs_fetch_started", "source", None, "started", {"dry_run": self.dry_run})
        source_table = metadata.tables["sources"]
        with engine.connect() as conn:
            sources = conn.execute(select(source_table).where(source_table.c.enabled.is_(True)).order_by(source_table.c.name)).mappings().all()
        if not sources:
            self._audit(engine, "jobs_fetched", "source", None, "success", {"sources": 0, "jobs_found": 0})
            return {"sources_enabled": 0, "jobs_found": 0, "note": "No sources are enabled; add and approve a tested source first."}
        outcomes = []
        for row in sources:
            name = row["name"]
            if not self.workflow_enabled("fetch", engine):
                outcomes.append({"source": name, "status": "paused"})
                break
            if self.dry_run and row["method"] == "email alert":
                outcomes.append({"source": name, "status": "skipped", "reason": "Dry run does not access Gmail alerts."})
                self._audit(engine, "source_fetch_skipped", "source", row["id"], "skipped", {"reason": "dry_run_email_alert"})
                continue
            try:
                aggregator = SUPPORTED_AGGREGATORS.get(name.lower())
                if aggregator:
                    api_key = os.getenv("ADZUNA_API_KEY", "") if aggregator == "Adzuna" else os.getenv("JOOBLE_API_KEY", "")
                    agg_country = "in" if aggregator in {"Adzuna", "Jooble"} else ""
                    agg_category = "machine learning python" if aggregator in {"Adzuna", "Jooble"} else ""
                    jobs = fetch_aggregator(aggregator, country=agg_country, category=agg_category, app_id=os.getenv("ADZUNA_APP_ID", ""), api_key=api_key)
                    result = save_aggregator_run(engine, aggregator, jobs)
                elif row["method"] == "email alert" and name.lower() == "gmail job alerts":
                    from .sources import fetch_gmail_alerts, gmail_oauth_credentials, save_gmail_alerts
                    client_file = os.getenv("GMAIL_OAUTH_CLIENT_SECRETS", str(ROOT / "data" / "gmail_oauth_client.json"))
                    credentials = gmail_oauth_credentials(client_file)
                    jobs = fetch_gmail_alerts(credentials.token)
                    result = save_gmail_alerts(engine, jobs)
                else:
                    inspection = inspect_website(row["base_url"], activate=True, engine=engine)
                    errors = inspection.get("errors", [])
                    status = "failed" if any(str(error).startswith("page fetch:") for error in errors) else "ok"
                    result = {
                        "source": name,
                        "status": status,
                        "discovery_status": inspection["status"],
                        "jobs_found": inspection["job_count"],
                        "enabled": inspection["enabled"],
                        "errors": errors,
                    }
                result.setdefault("status", "ok")
                outcomes.append({"source": name, **result})
                if result.get("status") == "failed":
                    self._audit(engine, "source_fetch_failed", "source", row["id"], "failed", {"error_count": len(result.get("errors", []))})
                else:
                    self._audit(engine, "source_fetched", "source", row["id"], "success", {"jobs_found": int(result.get("jobs_found", result.get("job_count", 0)) or 0)})
                self.logger.info("SOURCE %s %s", name, json.dumps(result, default=str, ensure_ascii=False))
            except Exception as exc:
                outcomes.append({"source": name, "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
                self._audit(engine, "source_fetch_failed", "source", row["id"], "failed", {"error_type": type(exc).__name__})
                self.logger.exception("SOURCE FAILED %s", name)
                print(f"[SOURCE FAILED] {name}: {type(exc).__name__}: {exc}", flush=True)
        total_found = sum(int(x.get("jobs_found", x.get("job_count", 0)) or 0) for x in outcomes if x.get("status") == "ok")
        self._audit(engine, "jobs_fetched", "source", None, "partial" if any(x["status"] == "failed" for x in outcomes) else "success", {"sources": len(sources), "jobs_found": total_found})
        return {"sources_enabled": len(sources), "sources_ok": sum(x["status"] == "ok" for x in outcomes), "sources_failed": sum(x["status"] == "failed" for x in outcomes), "jobs_found": total_found, "sources": outcomes}

    def score_jobs(self):
        engine = initialize()
        jobs = metadata.tables["jobs"]
        facts = custom_cv.allowed_facts(engine)
        with engine.connect() as conn:
            domain_profile = domain_filter.load_domain_profile(conn)
            enforce_domain = bool(domain_profile.location and domain_profile.enabled_role_families and domain_profile.verified_skills)
            rows = conn.execute(select(jobs.c.id, jobs.c.title, jobs.c.description, jobs.c.location_json)
                                .where(jobs.c.status == "open").order_by(jobs.c.id)).mappings().all()
        scored = []
        for row in rows:
            if not self.workflow_enabled("scoring", engine):
                break
            score, gaps = custom_cv.match_score_and_gaps(f"{row['title']}\n{row['description'] or ''}", facts)
            basis = "confirmed_fact_skill_overlap"
            if enforce_domain:
                assessment = domain_filter.assess_job_domain(
                    title=row["title"],
                    description=row["description"] or "",
                    location=row["location_json"],
                    domain_profile=domain_profile,
                )
                score = max(score, assessment.score) if assessment.in_domain else 0
                gaps = assessment.missing_skills or gaps
                basis = "domain_filter_and_confirmed_facts"
            scored.append({"job_id": int(row["id"]), "score": score, "gap_count": len(gaps)})
            self._audit(engine, "job_scored", "job", row["id"], "success", {"score": score, "gap_count": len(gaps), "basis": basis})
        self.last_scores = scored
        self._audit(engine, "jobs_scored", "job", None, "success", {"job_count": len(scored)})
        return {"scored": len(scored), "jobs": scored}

    def tailor_jobs(self):
        engine = initialize()
        results = custom_cv.generate_eligible_job_cvs(
            threshold=int(os.getenv("CV_MATCH_THRESHOLD", "65")), engine=engine,
            continue_check=lambda: self.workflow_enabled("tailoring", engine),
        )
        self.last_cv_results = results
        self._audit(engine, "cv_generation_stage_finished", "cv", None, "success", {"result_count": len(results), "generated": sum(x.get("status") == "pending approval" for x in results)})
        return {"generated": sum(x.get("status") == "pending approval" for x in results),
                "blocked_or_skipped": sum(x.get("status") != "pending approval" for x in results),
                "results": results}

    def prepare_applications(self):
        engine = initialize()
        prepared, skipped, errors = [], 0, []
        for result in self.last_cv_results:
            if not self.workflow_enabled("application_preparation", engine):
                break
            if result.get("status") != "pending approval" or not result.get("verification", {}).get("passed"):
                skipped += 1
                continue
            try:
                prepared.append(custom_cv.prepare_application_for_cv(int(result["id"]), engine))
            except Exception as exc:
                errors.append({"cv_id": result.get("id"), "error_type": type(exc).__name__})
                self._audit(engine, "application_preparation_failed", "cv", result.get("id"), "failed", {"error_type": type(exc).__name__})
        return {"prepared": sum(x.get("status") == "draft" for x in prepared), "skipped": skipped,
                "errors": errors, "applications": prepared}

    def draft_linkedin_messages(self):
        engine = initialize()
        jobs, contacts = metadata.tables["jobs"], metadata.tables["contacts"]
        with engine.connect() as conn:
            pairs = conn.execute(select(jobs.c.id, contacts.c.id.label("contact_id"))
                .select_from(jobs.join(contacts, jobs.c.company_id == contacts.c.company_id))
                .where(jobs.c.status == "open", contacts.c.verification_status == "confirmed",
                       contacts.c.public_source_url.is_not(None))
                .order_by(jobs.c.id, contacts.c.id)).all()
        drafted, errors = [], []
        for job_id, contact_id in pairs:
            if not self.workflow_enabled("linkedin_drafts", engine):
                break
            try:
                draft_id = tier2.create_networking_draft(contact_id, job_id=job_id, channel="linkedin", engine=engine)
                drafted.append(draft_id)
                self._audit(engine, "linkedin_message_drafted", "notification", draft_id, "pending approval", {"job_id": job_id})
            except Exception as exc:
                errors.append({"job_id": job_id, "contact_id": contact_id, "error_type": type(exc).__name__})
                self._audit(engine, "linkedin_message_draft_failed", "contact", contact_id, "failed", {"job_id": job_id, "error_type": type(exc).__name__})
        return {"drafted": len(drafted), "draft_ids": drafted, "errors": errors, "candidate_pairs": len(pairs)}

    @staticmethod
    def count_open_jobs():
        engine = initialize()
        jobs = metadata.tables["jobs"]
        with engine.connect() as conn:
            return conn.execute(select(jobs.c.id).where(jobs.c.status == "open")).all().__len__()

    def draft_cold_emails(self):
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
            if not self.workflow_enabled("email_drafts", engine):
                break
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
            if not self.workflow_enabled(name, engine):
                return {"status": "skipped", "reason": f"Workflow '{name}' is paused in local settings."}
            return fn()
        # Dry runs may perform read-only public GETs so real listings can flow into
        # the local review queue. Gmail and every external write remain suppressed.
        self.stage("fetch", lambda: controlled("fetch", self.fetch))
        def dedupe():
            count = self.count_open_jobs()
            self._audit(engine, "jobs_deduplicated", "job", None, "success", {"open_jobs": count})
            return {"note": "Source adapters deduplicate by source and external URL during ingestion.", "open_jobs": count}
        self.stage("dedupe", dedupe)
        self.stage("score", lambda: controlled("scoring", self.score_jobs))
        self.stage("tailor", lambda: controlled("tailoring", self.tailor_jobs))
        self.stage("prepare applications", lambda: controlled("application_preparation", self.prepare_applications))
        def auto_submit():
            self._audit(engine, "application_submission_blocked", "application", None, "unsupported", {"auto_submit_enabled": False})
            return {"status": "skipped", "reason": "Auto-submit is unsupported and remains disabled; no application was submitted."}
        self.stage("auto-submit", auto_submit)
        self.stage("draft cold emails", lambda: controlled("email_drafts", self.draft_cold_emails, external=True))
        self.stage("draft LinkedIn messages", lambda: controlled("linkedin_drafts", self.draft_linkedin_messages))
        def inbox():
            try:
                return email_agent.sync_inbox(initialize(), gmail=email_agent.GmailAPI(), continue_check=lambda: self.workflow_enabled("inbox_processing", engine))
            except RuntimeError as exc:
                if "Gmail OAuth is not authorized" in str(exc):
                    return {"status": "skipped", "reason": str(exc)}
                raise
        self.stage("process inbox", lambda: controlled("inbox_processing", inbox, external=True))
        self.stage("draft follow-ups", lambda: controlled("followups", lambda: email_agent.create_due_followup_drafts(initialize(), gmail=email_agent.GmailAPI(), continue_check=lambda: self.workflow_enabled("followups", engine)), external=True))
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
