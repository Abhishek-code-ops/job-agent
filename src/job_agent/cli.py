import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import insert, select

from .config import ROOT, config
from .db import make_engine, metadata
from .llm import OllamaClient
from .resume import draft_facts, draft_profile, extract_pdf
from .sources import approve_discovery, fetch_aggregator, fetch_gmail_alerts, gmail_oauth_credentials, inspect_website, list_discoveries, list_source_registry, parse_alert_email, render_source_registry, save_aggregator_run, save_gmail_alerts, seed_public_sources
from . import email_agent
from . import custom_cv
from . import tier1
from . import tier2
from . import tier3, tier4
from . import tier5
from . import tier6, security


ANSWER_PROMPTS = (
    "What salary expectation should I use? Include currency and pay period.",
    "What notice period should I state?",
    "What availability or start date should I state?",
    "What relocation support or willingness should I state?",
    "What work authorization should I state? Include the country; do not infer eligibility.",
)


def seed_answer_prompts(engine):
    import hashlib
    table = metadata.tables["answer_bank"]
    with engine.begin() as conn:
        for question in ANSWER_PROMPTS:
            fingerprint = hashlib.sha256(question.strip().lower().encode()).hexdigest()
            exists = conn.execute(select(table.c.id).where(table.c.question_fingerprint == fingerprint)).first()
            if not exists:
                conn.execute(insert(table).values(question_fingerprint=fingerprint, question=question, answer=None, category="profile_required", fact_ids_json=[], verification_state="pending"))


def initialize():
    from alembic import command
    from alembic.config import Config as AlembicConfig
    engine = make_engine()
    migration = AlembicConfig(str(ROOT / "alembic.ini"))
    migration.set_main_option("script_location", str(ROOT / "migrations"))
    migration.set_main_option("sqlalchemy.url", config.database_url.replace("%", "%%"))
    command.upgrade(migration, "head")
    seed_answer_prompts(engine)
    seed_public_sources(engine)
    return engine


def import_resume(args):
    engine = initialize()
    text, checksum = extract_pdf(args.path)
    facts = draft_facts(text)
    fields = draft_profile(text)
    now = datetime.now(timezone.utc)
    with engine.begin() as conn:
        exists = conn.execute(select(metadata.tables["documents"].c.id).where(metadata.tables["documents"].c.checksum == checksum)).first()
        if exists:
            print(f"Resume already imported (document {exists[0]}). No duplicate facts added.")
            return 0
        resolved_path = Path(args.path).resolve()
        try:
            stored_path = resolved_path.relative_to(ROOT).as_posix()
        except ValueError:
            stored_path = resolved_path.name
        document_id = conn.execute(insert(metadata.tables["documents"]).values(kind="resume_source", filename=Path(args.path).name, mime_type="application/pdf", storage_path=stored_path, checksum=checksum, sensitivity="personal")).inserted_primary_key[0]
        conn.execute(insert(metadata.tables["fact_bank"]), [{**f, "evidence_document_id": document_id, "provenance": "resume_pdf", "source_page": None, "confidence": "unreviewed", "verification_state": "pending"} for f in facts])
        for item in fields:
            conn.execute(insert(metadata.tables["profile_fields"]).values(field_key=item["field_key"], value_json=item["value"], source="resume_pdf", source_page=item["source_page"], verification_state="pending"))
        conn.execute(insert(metadata.tables["settings"]).values(key="resume_imported_at", scope="local", value_json=now.isoformat()))
    print(json.dumps({"status": "imported_unconfirmed", "profile_fields": fields, "evidence_lines": len(facts)}, indent=2))
    print("Nothing imported is eligible for application use until you confirm it.")
    return 0


def show_profile(_args):
    engine = initialize()
    table = metadata.tables["profile_fields"]
    with engine.connect() as conn:
        rows = conn.execute(select(table.c.id, table.c.field_key, table.c.value_json, table.c.verification_state).order_by(table.c.id)).all()
    print(json.dumps([dict(id=r.id, field=r.field_key, value=r.value_json, state=r.verification_state) for r in rows], indent=2, ensure_ascii=False))
    return 0


def confirm_profile(args):
    from sqlalchemy import update
    engine = initialize()
    table = metadata.tables["profile_fields"]
    with engine.begin() as conn:
        result = conn.execute(update(table).where(table.c.id == args.id).values(verification_state="confirmed", verified_at=datetime.now(timezone.utc)))
    if result.rowcount != 1:
        raise SystemExit(f"No profile field with id {args.id}")
    return show_profile(args)


def set_profile(args):
    from sqlalchemy import update
    engine = initialize()
    table = metadata.tables["profile_fields"]
    with engine.begin() as conn:
        result = conn.execute(update(table).where(table.c.id == args.id).values(value_json=args.value, verification_state="pending", verified_at=None))
    if result.rowcount != 1:
        raise SystemExit(f"No profile field with id {args.id}")
    return show_profile(args)


def show_facts(_args):
    engine = initialize()
    table = metadata.tables["fact_bank"]
    with engine.connect() as conn:
        rows = conn.execute(select(table.c.id, table.c.statement, table.c.source_page, table.c.verification_state).order_by(table.c.id)).all()
    print(json.dumps([dict(id=r.id, statement=r.statement, page=r.source_page, state=r.verification_state) for r in rows], indent=2, ensure_ascii=False))
    return 0


def confirm_fact(args):
    from sqlalchemy import update
    engine = initialize()
    table = metadata.tables["fact_bank"]
    with engine.begin() as conn:
        result = conn.execute(update(table).where(table.c.id == args.id).values(verification_state="confirmed", fact_status="verified", verified_at=datetime.now(timezone.utc)))
    if result.rowcount != 1:
        raise SystemExit(f"No fact with id {args.id}")
    return show_facts(args)


def set_answer(args):
    import hashlib
    from sqlalchemy import update
    table = metadata.tables["answer_bank"]
    engine = initialize()
    fingerprint = hashlib.sha256(args.question.strip().lower().encode()).hexdigest()
    with engine.begin() as conn:
        values = dict(question=args.question, answer=args.answer, category="user_supplied", fact_ids_json=[], verification_state="confirmed", verified_at=datetime.now(timezone.utc))
        result = conn.execute(update(table).where(table.c.question_fingerprint == fingerprint).values(**values))
        if result.rowcount == 0:
            conn.execute(insert(table).values(question_fingerprint=fingerprint, **values))
    print("Saved as user-supplied and verified. Review the value with: python run.py answers")
    return 0


def show_answers(_args):
    engine = initialize()
    table = metadata.tables["answer_bank"]
    with engine.connect() as conn:
        rows = conn.execute(select(table.c.question, table.c.answer, table.c.verification_state).order_by(table.c.id)).all()
    print(json.dumps([dict(question=r.question, answer=r.answer, state=r.verification_state) for r in rows], indent=2, ensure_ascii=False))
    return 0


def models(_args):
    print(json.dumps(OllamaClient().list_models(), indent=2))
    return 0


def benchmark(args):
    client = OllamaClient()
    rows = []
    for model in args.model:
        for task, prompt in (("resume_parsing", 'From this fictional sentence: Candidate X built a FastAPI NLP service during a 2025 internship. Return only valid JSON with candidate, action, project, year. Use only these exact facts; no analysis or explanation.'), ("scoring", 'Junior ML role requirements: Python, ML fundamentals, API development. Fictional evidence: Candidate X reports Python, FastAPI, and two internships; ML fundamentals are not stated. Return only JSON with score 0-100, supported_strengths, missing_evidence, disqualifiers. Do not assume.'), ("email_writing", 'Write only a concise, honest cold email body under 70 words using this fictional fact: Candidate X built NLP apps during an internship. Do not add any other qualifications or claim a referral. No planning or explanation.')):
            started = datetime.now(timezone.utc)
            response = client.generate(prompt, model=model, temperature=0.6, presence_penalty=1.5, max_tokens=4096, think=True, response_format="json" if task in {"resume_parsing", "scoring"} else None, data_class="public")
            rows.append({"model": model, "task": task, "elapsed_seconds": (datetime.now(timezone.utc)-started).total_seconds(), "response": response.get("response", ""), "usage": response.get("usage", {})})
    out = Path("data/model_benchmark.json")
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"Saved raw benchmark results to {out}. Human review required; no winner is auto-selected.")
    return 0


def add_website(args):
    engine = initialize()
    result = inspect_website(args.url, activate=args.activate, engine=engine)
    result.pop("jobs", None)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def source_registry(args):
    engine = initialize()
    if args.markdown:
        print(render_source_registry(engine))
        return 0
    rows = list_source_registry(engine)
    fields = ("name", "base_url", "country_coverage_json", "job_categories_json", "method", "login_needed", "apply_support", "last_successful_search", "jobs_found", "relevant_jobs", "duplicates", "last_error", "health", "enabled", "discovery_status")
    print(json.dumps([{key: row.get(key) for key in fields} for row in rows], indent=2, ensure_ascii=False))
    return 0


def parse_alert(args):
    body = Path(args.file).read_text(encoding="utf-8")
    print(json.dumps(parse_alert_email(args.subject, body, args.source), indent=2, ensure_ascii=False))
    return 0


def gmail_alerts(args):
    client_file = os.getenv("GMAIL_OAUTH_CLIENT_SECRETS", str(ROOT / "data" / "gmail_oauth_client.json"))
    credentials = gmail_oauth_credentials(client_file)
    results = fetch_gmail_alerts(credentials.token, args.query)
    saved = save_gmail_alerts(initialize(), results)
    print(json.dumps({"result": saved, "jobs": results}, indent=2, ensure_ascii=False))
    return 0


def gmail_auth(_args):
    client_file = os.getenv("GMAIL_OAUTH_CLIENT_SECRETS", str(ROOT / "data" / "gmail_oauth_client.json"))
    gmail_oauth_credentials(client_file, interactive=True)
    print("Gmail OAuth complete. Refreshable token is stored only in the untracked .env as GMAIL_TOKEN_B64; scopes are gmail.readonly and gmail.compose.")
    return 0


def discovered(_args):
    print(json.dumps(list_discoveries(initialize()), indent=2, ensure_ascii=False))
    return 0


def approve_discovered(args):
    if not approve_discovery(initialize(), args.id):
        raise SystemExit("No pending discovery with that id")
    print(f"Discovery {args.id} approved for review as a source candidate; activation still requires Add Website test extraction.")
    return 0


def fetch_source(args):
    keys = {
        "Adzuna": os.getenv("ADZUNA_API_KEY", ""),
        "Jooble": os.getenv("JOOBLE_API_KEY", ""),
        "Himalayas": os.getenv("HIMALAYAS_API_KEY", ""),
    }
    key = keys.get(args.name, "")
    try:
        jobs = fetch_aggregator(args.name, country=args.country, category=args.category, app_id=os.getenv("ADZUNA_APP_ID", ""), api_key=key)
    except (ValueError, RuntimeError) as exc:
        print(f"Source not fetched: {exc}")
        return 2
    result = save_aggregator_run(initialize(), args.name, jobs)
    print(json.dumps({**result, "sample_titles": [j.get("title") for j in jobs[:5]]}, indent=2, ensure_ascii=False))
    return 0


def email_sync(args):
    engine = initialize()
    gmail = email_agent.GmailAPI()
    result = email_agent.sync_inbox(engine, gmail=gmail, query=args.query, limit=args.limit)
    result["followups"] = email_agent.create_due_followup_drafts(engine, gmail=gmail)
    print(json.dumps(result, indent=2))
    return 0


def cold_email_draft(args):
    row_id = email_agent.create_cold_email_draft(initialize(), args.job_id, args.contact_id, email_agent.GmailAPI())
    print(f"Created pending approval Gmail draft {row_id}; no message was sent.")
    return 0


def followup_drafts(_args):
    print(json.dumps(email_agent.create_due_followup_drafts(initialize()), indent=2))
    return 0


def add_dnc(args):
    email_agent.add_do_not_contact(initialize(), args.email, args.reason, args.evidence, email_agent.GmailAPI())
    print("Address added to do-not-contact list; pending drafts cancelled.")
    return 0


def list_dnc(_args):
    table = metadata.tables["do_not_contact"]
    with initialize().connect() as conn:
        rows = conn.execute(select(table.c.email, table.c.reason, table.c.created_at).order_by(table.c.created_at.desc())).all()
    print(json.dumps([dict(email=r.email, reason=r.reason, created_at=r.created_at.isoformat() if r.created_at else None) for r in rows], indent=2))
    return 0


def email_report(_args):
    result = email_agent.daily_email_report(initialize())
    out = ROOT / "data" / f"email_report_{result['date']}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("# Email report — " + result["date"] + "\n\n" + "\n".join(f"- {key.title()}: {value}" for key, value in result.items() if key != "date") + "\n", encoding="utf-8")
    print(f"Saved {out}")
    return 0


def email_dashboard(_args):
    from .email_dashboard import serve
    serve()
    return 0


def dashboard(_args):
    import uvicorn
    uvicorn.run("job_agent.dashboard:app", host="127.0.0.1", port=8766, log_level="warning")
    return 0


def daily(args):
    from .daily import daily_command
    return daily_command(args)


def cv_facts(_args):
    engine = initialize()
    custom_cv.sync_profile_facts(engine)
    print(json.dumps([{key: row.get(key) for key in ("id", "category", "source_text", "fact_status", "verification_state")} for row in custom_cv.list_facts(engine)], indent=2, ensure_ascii=False))
    return 0


def cv_families(_args):
    engine = initialize(); table = metadata.tables["role_families"]
    with engine.connect() as conn:
        rows = conn.execute(select(table).order_by(table.c.name)).mappings().all()
    print(json.dumps([dict(row) for row in rows], indent=2, ensure_ascii=False))
    return 0


def cv_family_add(args):
    engine = initialize(); custom_cv.seed_role_families(engine)
    print(json.dumps({"id": custom_cv.add_role_family(args.name, args.description, engine), "name": args.name}))
    return 0


def cv_family_remove(args):
    if not custom_cv.remove_role_family(args.id, initialize()):
        raise SystemExit("Role family not found")
    print(f"Disabled role family {args.id}; historical CVs are preserved.")
    return 0


def cv_generate_bases(_args):
    engine = initialize(); custom_cv.seed_role_families(engine); custom_cv.sync_profile_facts(engine)
    table = metadata.tables["role_families"]
    with engine.connect() as conn:
        rows = conn.execute(select(table.c.id, table.c.name).where(table.c.enabled.is_(True)).order_by(table.c.name)).all()
    results = []
    for row in rows:
        results.append(custom_cv.generate_base_cv(row.id, engine))
    print(json.dumps(results, indent=2, ensure_ascii=False, default=str))
    print("Base CVs are pending approval and cannot be used to generate job CVs until approved in the dashboard.")
    return 0


def cv_generate_job(args):
    result = custom_cv.generate_job_cv(args.job_id, threshold=args.threshold, engine=initialize())
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0


def cv_generate_eligible(args):
    print(json.dumps(custom_cv.generate_eligible_job_cvs(threshold=args.threshold, engine=initialize()), indent=2, ensure_ascii=False, default=str))
    return 0


def cv_approve(args):
    print(json.dumps(custom_cv.approve_cv(args.id, initialize()), indent=2, ensure_ascii=False, default=str))
    return 0


def cv_report(_args):
    engine = initialize(); custom_cv.seed_role_families(engine); custom_cv.sync_profile_facts(engine)
    facts = custom_cv.list_facts(engine)
    cvs = metadata.tables["cvs"]
    with engine.connect() as conn:
        rows = conn.execute(select(cvs.c.id, cvs.c.label, cvs.c.role_family, cvs.c.job_id, cvs.c.version, cvs.c.match_score, cvs.c.approval_status, cvs.c.fact_ids_json, cvs.c.verification_report_json).order_by(cvs.c.id.desc())).mappings().all()
    print(json.dumps({"facts": facts, "cvs": [dict(r) for r in rows]}, indent=2, ensure_ascii=False, default=str))
    return 0


def cv_fact_status(args):
    custom_cv.set_fact_status(args.id, args.status, initialize())
    print(f"Fact {args.id} status set to {args.status}.")
    return 0


def cv_attach(args):
    custom_cv.attach_cv_to_application(args.cv_id, args.application_id, initialize())
    print(f"Approved CV {args.cv_id} attached to application {args.application_id}.")
    return 0


def tier1_search(args):
    filters = json.loads(args.filters) if args.filters else {}
    print(json.dumps(tier1.search_jobs(args.query, filters, engine=initialize()), indent=2, ensure_ascii=False, default=str))
    return 0


def tier1_save_search(args):
    filters = json.loads(args.filters) if args.filters else {}
    search_id = tier1.save_search(args.name, args.query, filters, career_path=args.career_path, schedule=args.schedule, engine=initialize())
    print(json.dumps({"id": search_id, "name": args.name, "enabled": False, "note": "Manual run only; automatic scheduling is not implemented."}))
    return 0


def tier1_run_search(args):
    print(json.dumps(tier1.run_saved_search(args.id, engine=initialize()), indent=2, ensure_ascii=False, default=str))
    return 0


def tier1_snapshot(args):
    print(json.dumps(tier1.snapshot_job(args.job_id, engine=initialize()), indent=2))
    return 0


def tier1_company_evidence(args):
    if args.list:
        print(json.dumps(tier1.company_evidence(args.company_id, engine=initialize()), indent=2, ensure_ascii=False, default=str))
    else:
        evidence_id = tier1.record_company_evidence(args.company_id, args.url, args.claim, args.excerpt, engine=initialize())
        print(json.dumps({"id": evidence_id, "confidence": "unreviewed"}))
    return 0


def tier2_contacts(args):
    print(json.dumps(tier2.list_contacts(args.company_id, engine=initialize()), indent=2, ensure_ascii=False, default=str))
    return 0


def tier2_contact_add(args):
    result = tier2.record_public_contact(args.company_id, args.name, args.role, args.source_url, args.email, engine=initialize())
    print(json.dumps(result, indent=2))
    return 0


def tier2_contact_confirm(args):
    tier2.confirm_public_contact(args.id, engine=initialize())
    print(f"Contact {args.id} confirmed from its cited company domain.")
    return 0


def tier2_interaction_add(args):
    row_id = tier2.record_interaction(contact_id=args.contact_id, application_id=args.application_id, channel=args.channel,
        direction=args.direction, summary=args.summary, source_ref=args.source_ref, engine=initialize())
    print(json.dumps({"id": row_id, "status": "recorded"}))
    return 0


def tier2_interaction_history(args):
    print(json.dumps(tier2.interaction_history(contact_id=args.contact_id, application_id=args.application_id, engine=initialize()), indent=2, ensure_ascii=False, default=str))
    return 0


def tier2_networking_draft(args):
    draft_id = tier2.create_networking_draft(args.contact_id, job_id=args.job_id, channel=args.channel, engine=initialize())
    print(json.dumps({"id": draft_id, "status": "pending approval", "external_send": False}))
    return 0


def tier2_networking_drafts(_args):
    print(json.dumps(tier2.networking_drafts(engine=initialize()), indent=2, ensure_ascii=False, default=str))
    return 0


def tier2_networking_review(args):
    tier2.review_networking_draft(args.id, args.decision, engine=initialize())
    status = "approved for copying" if args.decision == "approve" else "rejected"
    print(f"Networking draft {args.id} marked {status}; nothing was sent.")
    return 0


def tier2_followup_schedule(args):
    row_id = tier2.schedule_followup(args.entity_type, args.entity_id, after_days=args.after_days, due_at=args.due_at, note=args.note, engine=initialize())
    print(json.dumps({"id": row_id, "status": "pending", "kind": "local reminder"}))
    return 0


def tier2_followups_due(_args):
    print(json.dumps(tier2.list_followup_reminders(engine=initialize(), due_only=True), indent=2, ensure_ascii=False, default=str))
    return 0


def tier2_followup_review(args):
    tier2.review_followup_reminder(args.id, args.decision, engine=initialize())
    print(f"Follow-up reminder {args.id} marked {args.decision}.")
    return 0


def interactive_mock(args):
    brief = tier4.interview_brief(args.job_id, engine=initialize())
    answers = []
    print("Text mock interview. Type /quit to stop early; transcript remains local.")
    for question in brief["questions"]:
        print(f"\nInterviewer: {question}")
        answer = input("You: ").strip()
        if answer == "/quit": break
        if answer: answers.append({"question": question, "answer": answer})
    if not answers:
        print("No answers saved.")
        return 0
    session_id, scores = tier4.save_mock_session(args.job_id, answers, engine=initialize())
    print(json.dumps({"session_id": session_id, "answer_count": len(scores), "rubric": "completeness proxy only; not employer evaluation"}, indent=2))
    return 0


def offer_compare(args):
    engine = initialize(); table = metadata.tables["offers"]
    with engine.connect() as conn:
        rows = conn.execute(select(table).where(table.c.application_id == args.application_id).order_by(table.c.id)).mappings().all()
    print(json.dumps(tier4.compare_offers([dict(x) for x in rows]), indent=2, ensure_ascii=False, default=str))
    return 0


def export_tier5_cli(args):
    engine = initialize()
    headers, rows = tier5.export_dataset(args.dataset, engine)
    if args.format == "csv":
        content = tier5.csv_text(headers, rows).encode("utf-8")
    elif args.format == "xlsx":
        content = tier5.xlsx_bytes(args.dataset, headers, rows)
    else:
        content = tier5.pdf_bytes(args.dataset.title(), headers, rows)
    destination = Path(args.output); destination.parent.mkdir(parents=True, exist_ok=True); destination.write_bytes(content)
    tier5._audit(engine, "data_export_created", args.dataset, None, details={"format": args.format, "row_count": len(rows)})
    print(json.dumps({"path": str(destination), "format": args.format, "rows": len(rows)}))
    return 0


def tier5_calendar_add(args):
    engine = initialize()
    print(json.dumps(tier5.add_calendar_event(args.title, args.starts_at, args.ends_at, args.timezone, args.kind, args.application_id, engine), indent=2, default=str))
    return 0


def tier5_notification_add(args):
    engine = initialize()
    print(json.dumps({"id": tier5.add_notification(args.kind, args.subject_type, args.subject_id, args.dedupe_key, json.loads(args.payload), datetime.fromisoformat(args.when) if args.when else None, engine), "channel": "local"}))
    return 0


def tier5_automation_set(args):
    enabled = tier5.set_automation(args.name, args.enabled == "on", initialize())
    print(json.dumps({"workflow": args.name, "enabled": enabled}))
    return 0


def auth_issue(args):
    result = security.issue_token(args.role, args.expires_days, engine=initialize())
    print(json.dumps(result, indent=2))
    print("Copy this token now; only its salted hash is stored. Use HTTP Basic username=token_id, password=token.")
    return 0


def task_enqueue(args):
    result = tier6.TaskQueue(initialize()).enqueue(args.task_type, json.loads(args.payload), args.idempotency_key)
    print(json.dumps(result)); return 0


def task_run_once(_args):
    engine = initialize(); queue = tier6.TaskQueue(engine)
    result = queue.run_once({"health_check": lambda _payload: tier6.health_report(engine), "backup_verify": lambda payload: tier6.verify_backup(payload["path"], engine)})
    print(json.dumps(result, indent=2, default=str)); return 0


def backup_create(args):
    print(json.dumps(tier6.backup_database(initialize(), args.output), indent=2)); return 0


def backup_verify(args):
    print(json.dumps(tier6.verify_backup(args.path, initialize()), indent=2)); return 0


def backup_restore(args):
    print(json.dumps(tier6.restore_backup(args.path, args.destination, initialize()), indent=2)); return 0


def main():
    parser = argparse.ArgumentParser(prog="run.py", description="Local-first job assistant")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Create the local SQLite schema").set_defaults(func=lambda _a: (initialize() and print("Database initialized.")) or 0)
    p = commands.add_parser("import-resume", help="Parse resume to unconfirmed local profile facts"); p.add_argument("--path", default=config.resume_path); p.set_defaults(func=import_resume)
    commands.add_parser("profile", help="Show profile fields and confirmation state").set_defaults(func=show_profile)
    p = commands.add_parser("confirm-profile", help="Confirm one profile field after review"); p.add_argument("id", type=int); p.set_defaults(func=confirm_profile)
    p = commands.add_parser("set-profile", help="Correct a profile value; it returns to pending until reconfirmed"); p.add_argument("id", type=int); p.add_argument("value"); p.set_defaults(func=set_profile)
    commands.add_parser("facts", help="List resume evidence lines and their confirmation state").set_defaults(func=show_facts)
    p = commands.add_parser("confirm-fact", help="Confirm one resume evidence line after review"); p.add_argument("id", type=int); p.set_defaults(func=confirm_fact)
    p = commands.add_parser("set-answer", help="Store an explicitly supplied answer"); p.add_argument("question"); p.add_argument("answer"); p.set_defaults(func=set_answer)
    commands.add_parser("answers", help="Show verified answer bank").set_defaults(func=show_answers)
    commands.add_parser("ollama-models", help="List models at the configured local Ollama endpoint").set_defaults(func=models)
    p = commands.add_parser("benchmark-models", help="Benchmark supplied Ollama model names on fixed synthetic prompts"); p.add_argument("--model", action="append", required=True); p.set_defaults(func=benchmark)
    p = commands.add_parser("add-website", help="Inspect a public careers/listing URL; activation requires a successful extraction"); p.add_argument("url"); p.add_argument("--activate", action="store_true", help="Enable only if test extraction returns at least one job"); p.set_defaults(func=add_website)
    p = commands.add_parser("sources", help="Print or export the local source registry"); p.add_argument("--markdown", action="store_true", help="Refresh SOURCE_REGISTRY.md"); p.set_defaults(func=source_registry)
    commands.add_parser("newly-discovered", help="List deduplicated domains and ATS links awaiting review").set_defaults(func=discovered)
    p = commands.add_parser("approve-discovery", help="Approve a discovered source candidate"); p.add_argument("id", type=int); p.set_defaults(func=approve_discovered)
    p = commands.add_parser("fetch-source", help="Fetch a reviewed public aggregator through its documented API"); p.add_argument("name", choices=["Jobicy", "Arbeitnow", "HackerNews", "Adzuna", "Jooble", "TheMuse", "RemoteOK", "WeWorkRemotely", "Remotive", "Himalayas"]); p.add_argument("--country", default="in"); p.add_argument("--category", default="software engineer"); p.set_defaults(func=fetch_source)
    p = commands.add_parser("parse-job-alert", help="Parse a saved sample job-alert email body"); p.add_argument("file"); p.add_argument("--subject", default=""); p.add_argument("--source"); p.set_defaults(func=parse_alert)
    p = commands.add_parser("gmail-alerts", help="Read matching job-alert links via Gmail API with a user-supplied OAuth access token"); p.add_argument("--query", default='newer_than:7d (job OR jobs OR career OR hiring)'); p.set_defaults(func=gmail_alerts)
    commands.add_parser("gmail-auth", help="Complete local installed-app OAuth for Gmail readonly plus compose scopes").set_defaults(func=gmail_auth)
    p = commands.add_parser("email-sync", help="Read new Gmail, classify locally, and queue due follow-ups as drafts only"); p.add_argument("--query", default="in:inbox newer_than:7d"); p.add_argument("--limit", type=int, default=100); p.set_defaults(func=email_sync)
    p = commands.add_parser("cold-email-draft", help="Create a pending approval draft for a verified public contact"); p.add_argument("--job-id", type=int, required=True); p.add_argument("--contact-id", type=int, required=True); p.set_defaults(func=cold_email_draft)
    commands.add_parser("email-followups", help="Create pending drafts for sent cold emails at least five days old without replies").set_defaults(func=followup_drafts)
    p = commands.add_parser("dnc-add", help="Add an address to the do-not-contact list"); p.add_argument("email"); p.add_argument("--reason", default="user_request"); p.add_argument("--evidence"); p.set_defaults(func=add_dnc)
    commands.add_parser("dnc-list", help="List suppressed email addresses and reasons").set_defaults(func=list_dnc)
    commands.add_parser("email-report", help="Write today's local email activity report").set_defaults(func=email_report)
    commands.add_parser("email-dashboard", help="Start loopback-only Gmail draft review dashboard on port 8765").set_defaults(func=email_dashboard)
    commands.add_parser("dashboard", help="Start loopback-only application/CV dashboard on port 8766").set_defaults(func=dashboard)
    p = commands.add_parser("daily", help="Run the daily pipeline; --dry-run never sends email or submits applications")
    p.add_argument("--dry-run", action="store_true", help="Run fetch and draft preparation, but do not send email or submit applications")
    p.set_defaults(func=daily)
    commands.add_parser("cv-facts", help="Sync confirmed profile facts and list CV fact-bank entries").set_defaults(func=cv_facts)
    commands.add_parser("cv-families", help="List configurable CV role families").set_defaults(func=cv_families)
    p = commands.add_parser("cv-family-add", help="Add a CV role family"); p.add_argument("name"); p.add_argument("--description", default=""); p.set_defaults(func=cv_family_add)
    p = commands.add_parser("cv-family-remove", help="Disable a role family and preserve its history"); p.add_argument("id", type=int); p.set_defaults(func=cv_family_remove)
    commands.add_parser("cv-generate-bases", help="Create pending-review base CVs using local Ollama only").set_defaults(func=cv_generate_bases)
    p = commands.add_parser("cv-generate-job", help="Generate a fact-verified CV from an approved family base"); p.add_argument("job_id", type=int); p.add_argument("--threshold", type=int, default=int(os.getenv("CV_MATCH_THRESHOLD", "65"))); p.set_defaults(func=cv_generate_job)
    p = commands.add_parser("cv-generate-eligible", help="Generate pending CV drafts for open jobs at or above the match threshold"); p.add_argument("--threshold", type=int, default=int(os.getenv("CV_MATCH_THRESHOLD", "65"))); p.set_defaults(func=cv_generate_eligible)
    p = commands.add_parser("cv-approve", help="Approve and export a fact-verified CV after review"); p.add_argument("id", type=int); p.set_defaults(func=cv_approve)
    commands.add_parser("cv-report", help="Show fact bank and CV approval/version states").set_defaults(func=cv_report)
    p = commands.add_parser("cv-fact-status", help="Set a confirmed fact to verified, self-reported, or unverified"); p.add_argument("id", type=int); p.add_argument("status", choices=["verified", "self-reported", "unverified"]); p.set_defaults(func=cv_fact_status)
    p = commands.add_parser("cv-attach", help="Attach an approved job CV to the matching application"); p.add_argument("cv_id", type=int); p.add_argument("application_id", type=int); p.set_defaults(func=cv_attach)
    p = commands.add_parser("job-search", help="Search locally stored jobs; filters are a JSON object"); p.add_argument("query", nargs="?", default=""); p.add_argument("--filters", default="{}"); p.set_defaults(func=tier1_search)
    p = commands.add_parser("saved-search-add", help="Save a local search definition for manual execution"); p.add_argument("name"); p.add_argument("query"); p.add_argument("--filters", default="{}"); p.add_argument("--career-path"); p.add_argument("--schedule", help="Stored schedule preference; no scheduler is currently active"); p.set_defaults(func=tier1_save_search)
    p = commands.add_parser("saved-search-run", help="Run one saved search locally"); p.add_argument("id", type=int); p.set_defaults(func=tier1_run_search)
    p = commands.add_parser("job-snapshot", help="Capture a local snapshot of a stored job"); p.add_argument("job_id", type=int); p.set_defaults(func=tier1_snapshot)
    p = commands.add_parser("company-evidence", help="Record user-reviewed company evidence or list saved evidence"); p.add_argument("company_id", type=int); p.add_argument("--list", action="store_true"); p.add_argument("--url", default=""); p.add_argument("--claim", default=""); p.add_argument("--excerpt", default=""); p.set_defaults(func=tier1_company_evidence)
    p = commands.add_parser("contacts", help="List recorded public contacts"); p.add_argument("--company-id", type=int); p.set_defaults(func=tier2_contacts)
    p = commands.add_parser("contact-add", help="Record a contact and its user-supplied public source for review"); p.add_argument("company_id", type=int); p.add_argument("source_url"); p.add_argument("--name", default=""); p.add_argument("--role", default=""); p.add_argument("--email", default=""); p.set_defaults(func=tier2_contact_add)
    p = commands.add_parser("contact-confirm", help="Confirm a manually reviewed contact source on the company domain"); p.add_argument("id", type=int); p.set_defaults(func=tier2_contact_confirm)
    p = commands.add_parser("interaction-add", help="Record a contact/application interaction"); g = p.add_mutually_exclusive_group(required=True); g.add_argument("--contact-id", type=int); g.add_argument("--application-id", type=int); p.add_argument("--channel", required=True); p.add_argument("--direction", choices=["inbound", "outbound", "note", "draft"], required=True); p.add_argument("--summary", required=True); p.add_argument("--source-ref"); p.set_defaults(func=tier2_interaction_add)
    p = commands.add_parser("interaction-history", help="List interaction history"); g = p.add_mutually_exclusive_group(required=True); g.add_argument("--contact-id", type=int); g.add_argument("--application-id", type=int); p.set_defaults(func=tier2_interaction_history)
    p = commands.add_parser("networking-draft", help="Create a local networking message for review; never sends"); p.add_argument("contact_id", type=int); p.add_argument("--job-id", type=int); p.add_argument("--channel", choices=["linkedin", "email"], default="linkedin"); p.set_defaults(func=tier2_networking_draft)
    commands.add_parser("networking-drafts", help="List pending local networking drafts").set_defaults(func=tier2_networking_drafts)
    p = commands.add_parser("networking-review", help="Approve a draft for copying or reject it; never sends"); p.add_argument("id", type=int); p.add_argument("decision", choices=["approve", "reject"]); p.set_defaults(func=tier2_networking_review)
    p = commands.add_parser("followup-schedule", help="Schedule a local reminder for an application/contact/proposal/interview/offer"); p.add_argument("entity_type", choices=["application", "contact", "proposal", "interview", "offer"]); p.add_argument("entity_id", type=int); p.add_argument("--after-days", type=int, default=5); p.add_argument("--due-at", help="ISO timestamp with timezone, for example 2026-12-10T09:00:00+05:30"); p.add_argument("--note", default="Check in"); p.set_defaults(func=tier2_followup_schedule)
    commands.add_parser("followups-due", help="List local follow-up reminders due now").set_defaults(func=tier2_followups_due)
    p = commands.add_parser("followup-review", help="Mark a local reminder complete or cancel it"); p.add_argument("id", type=int); p.add_argument("decision", choices=["complete", "cancel"]); p.set_defaults(func=tier2_followup_review)
    p = commands.add_parser("freelance-import", help="Manually import a public freelance listing; never fetch or contact"); p.add_argument("title"); p.add_argument("url"); p.add_argument("details_file"); p.add_argument("--skills", default="[]"); p.add_argument("--terms-evidence", required=True); p.set_defaults(func=lambda a: (print(json.dumps({"id": tier3.import_project(a.title, a.url, Path(a.details_file).read_text(encoding="utf-8"), json.loads(a.skills), a.terms_evidence), "network_fetch": False})), 0)[1])
    p = commands.add_parser("freelance-assess", help="Assess a stored project against confirmed facts"); p.add_argument("id", type=int); p.set_defaults(func=lambda a: (print(json.dumps(tier3.assess_project(a.id), indent=2)), 0)[1])
    p = commands.add_parser("freelance-github", help="Inspect public GitHub repository metadata (unauthenticated)"); p.add_argument("url"); p.set_defaults(func=lambda a: (print(json.dumps(tier3.analyze_public_github(a.url), indent=2)), 0)[1])
    p = commands.add_parser("freelance-proposal-draft", help="Prepare a fact-cited local draft; never submit"); p.add_argument("id", type=int); p.set_defaults(func=lambda a: (print(json.dumps({"id": tier3.create_proposal_draft(a.id)[0], "status": "pending approval", "submitted": False})), 0)[1])
    commands.add_parser("freelance-gaps", help="Compare actual stored listing requirements with confirmed facts").set_defaults(func=lambda a: (print(json.dumps(tier3.skill_gap_report(), indent=2)), 0)[1])
    p = commands.add_parser("interview-brief", help="Prepare a question bank for a stored job"); p.add_argument("job_id", type=int); p.set_defaults(func=lambda a: (print(json.dumps(tier4.interview_brief(a.job_id), indent=2, ensure_ascii=False)), 0)[1])
    p = commands.add_parser("interview-prep", help="Save fact-grounded prep for review"); p.add_argument("job_id", type=int); p.set_defaults(func=lambda a: (print(json.dumps(tier4.fact_grounded_prep(a.job_id), indent=2, ensure_ascii=False)), 0)[1])
    p = commands.add_parser("mock-session-save", help="Save a text mock transcript JSON file; rubric is a completeness proxy"); p.add_argument("job_id", type=int); p.add_argument("answers_file"); p.set_defaults(func=lambda a: (print(json.dumps({"id": tier4.save_mock_session(a.job_id, json.loads(Path(a.answers_file).read_text(encoding="utf-8")))[0], "external_model": False}, indent=2)), 0)[1])
    p = commands.add_parser("interview-mock", help="Run a local text mock with questions from the stored job; answers stay local"); p.add_argument("job_id", type=int); p.set_defaults(func=interactive_mock)
    p = commands.add_parser("offer-import-text", help="Save user-supplied offer text for local extraction and review"); p.add_argument("application_id", type=int); p.add_argument("file"); p.set_defaults(func=lambda a: (print(json.dumps({"id": tier4.save_offer(a.application_id, Path(a.file).read_text(encoding="utf-8"))[0], "status": "needs review"}, indent=2)), 0)[1])
    p = commands.add_parser("offer-compare", help="Compare stored offers for one application"); p.add_argument("application_id", type=int); p.set_defaults(func=offer_compare)
    p = commands.add_parser("offer-response-draft", help="Save a local negotiation or decision draft pending review; never sends"); p.add_argument("offer_id", type=int); p.add_argument("kind", choices=["negotiation", "decision"]); p.add_argument("text_file"); p.set_defaults(func=lambda a: (print(json.dumps({"document_id": tier4.draft_offer_response(a.offer_id, a.kind, Path(a.text_file).read_text(encoding="utf-8")), "status": "pending approval", "sent": False})), 0)[1])
    commands.add_parser("analytics-report", help="Show local funnel counts with minimum-sample suppression").set_defaults(func=lambda a: (print(json.dumps(tier5.analytics_report(initialize()), indent=2)), 0)[1])
    p = commands.add_parser("calendar-add", help="Add a local calendar event and report overlaps"); p.add_argument("title"); p.add_argument("starts_at"); p.add_argument("ends_at"); p.add_argument("--timezone", default="Asia/Kolkata"); p.add_argument("--kind", default="personal"); p.add_argument("--application-id", type=int); p.set_defaults(func=tier5_calendar_add)
    commands.add_parser("calendar-list", help="List local calendar events").set_defaults(func=lambda a: (print(json.dumps(tier5.calendar_events(initialize()), indent=2, default=str)), 0)[1])
    p = commands.add_parser("calendar-ics", help="Export local calendar events as an ICS file"); p.add_argument("--output", default="data/calendar.ics"); p.set_defaults(func=lambda a: (Path(a.output).parent.mkdir(parents=True, exist_ok=True), Path(a.output).write_text(tier5.calendar_ics_export(initialize()), encoding="utf-8"), print(a.output), 0)[-1])
    p = commands.add_parser("notification-add", help="Queue a deduplicated local notification; no email or push"); p.add_argument("kind"); p.add_argument("subject_type"); p.add_argument("subject_id"); p.add_argument("dedupe_key"); p.add_argument("--payload", default="{}"); p.add_argument("--when", help="Timezone-aware ISO timestamp"); p.set_defaults(func=tier5_notification_add)
    commands.add_parser("notifications-summary", help="Show local notification counts").set_defaults(func=lambda a: (print(json.dumps(tier5.notification_summary(initialize()), indent=2)), 0)[1])
    commands.add_parser("automation-settings", help="Show independent daily workflow settings").set_defaults(func=lambda a: (print(json.dumps(tier5.automation_settings(initialize()), indent=2)), 0)[1])
    p = commands.add_parser("automation-set", help="Pause or resume one independent daily workflow"); p.add_argument("name", choices=list(tier5.AUTOMATIONS)); p.add_argument("enabled", choices=["on", "off"]); p.set_defaults(func=tier5_automation_set)
    p = commands.add_parser("export-data", help="Export local jobs/applications as CSV, XLSX or PDF"); p.add_argument("dataset", choices=["jobs", "applications"]); p.add_argument("format", choices=["csv", "xlsx", "pdf"]); p.add_argument("--output", required=True); p.set_defaults(func=export_tier5_cli)
    p = commands.add_parser("cost-compare", help="Estimate monthly local electricity versus user-entered cloud costs"); p.add_argument("--local-kwh", type=float, required=True); p.add_argument("--electricity-rate", type=float, required=True); p.add_argument("--cloud-monthly", type=float, required=True); p.add_argument("--currency", required=True); p.set_defaults(func=lambda a: (print(json.dumps(tier6.compare_monthly_cost(a.local_kwh, a.electricity_rate, a.cloud_monthly, a.currency), indent=2)), 0)[1])
    p = commands.add_parser("db-backup", help="Create a consistent SQLite backup encrypted for this Windows user"); p.add_argument("--output"); p.set_defaults(func=backup_create)
    p = commands.add_parser("backup-verify", help="Verify backup checksum, decryptability and SQLite integrity"); p.add_argument("path"); p.set_defaults(func=backup_verify)
    p = commands.add_parser("backup-restore", help="Restore a verified backup to a new path; existing destinations are never overwritten"); p.add_argument("path"); p.add_argument("destination"); p.set_defaults(func=backup_restore)
    commands.add_parser("health-check", help="Check local DB integrity and task queue counts").set_defaults(func=lambda a: (print(json.dumps(tier6.health_report(initialize()), indent=2)), 0)[1])
    p = commands.add_parser("task-enqueue", help="Queue an idempotent local task"); p.add_argument("task_type"); p.add_argument("idempotency_key"); p.add_argument("--payload", default="{}"); p.set_defaults(func=task_enqueue)
    commands.add_parser("task-run-once", help="Run one queued built-in health_check task; unknown types fail closed").set_defaults(func=task_run_once)
    p = commands.add_parser("task-status", help="List task queue records"); p.add_argument("--id", type=int); p.set_defaults(func=lambda a: (print(json.dumps(tier6.TaskQueue(initialize()).status(a.id), indent=2, default=str)), 0)[1])
    p = commands.add_parser("task-cancel", help="Cancel a queued task before it starts"); p.add_argument("id", type=int); p.set_defaults(func=lambda a: (print(json.dumps({"cancelled": tier6.TaskQueue(initialize()).cancel(a.id)})), 0)[1])
    p = commands.add_parser("auth-issue", help="Create a local dashboard token, shown only once"); p.add_argument("--role", choices=sorted(security.ROLES), default="owner"); p.add_argument("--expires-days", type=int, default=30); p.set_defaults(func=auth_issue)
    p = commands.add_parser("auth-revoke", help="Revoke one dashboard token"); p.add_argument("token_id"); p.set_defaults(func=lambda a: (security.revoke_token(a.token_id, engine=initialize()), print("Token revoked."), 0)[-1])
    commands.add_parser("auth-list", help="List dashboard token IDs, roles and expiry states").set_defaults(func=lambda a: (print(json.dumps(security.list_tokens(), indent=2)), 0)[1])
    commands.add_parser("security-status", help="Show local dashboard auth, token and rate-limit policy").set_defaults(func=lambda a: (print(json.dumps(security.security_status(), indent=2)), 0)[1])
    p = commands.add_parser("cloud-policy-check", help="Check whether a cloud action is permitted; no worker is deployed"); p.add_argument("platform"); p.add_argument("action"); p.add_argument("--explicitly-approved", action="store_true"); p.add_argument("--cookies-present", action="store_true"); p.add_argument("--private-data", action="store_true"); p.set_defaults(func=lambda a: (print(json.dumps(tier6.cloud_worker_allowed(a.platform, a.action, explicitly_approved=a.explicitly_approved, cookies_present=a.cookies_present, private_data=a.private_data), indent=2)), 0)[1])
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
