from pathlib import Path
import sys
from datetime import datetime, timedelta, timezone
import base64
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest
from sqlalchemy import create_engine, insert, select

from job_agent import tier2
from job_agent import email_agent
from job_agent.db import metadata


def _engine():
    engine = create_engine("sqlite:///:memory:", future=True)
    metadata.create_all(engine)
    return engine


def _company(engine):
    with engine.begin() as conn:
        return conn.execute(insert(metadata.tables["companies"]).values(name="Example Co", website="https://example.com", domain="example.com")).inserted_primary_key[0]


def test_public_contact_pending_confirmation_dedup_and_history():
    engine = _engine()
    company_id = _company(engine)
    first = tier2.record_public_contact(company_id, "A. Recruiter", "Talent", "https://careers.example.com/team", "hiring@example.com", engine=engine)
    duplicate = tier2.record_public_contact(company_id, "A. Recruiter", "Talent", "https://careers.example.com/team", "hiring@example.com", engine=engine)
    assert first == {"id": first["id"], "status": "pending review"}
    assert duplicate == {"id": first["id"], "status": "existing"}
    assert tier2.confirm_public_contact(first["id"], engine=engine)
    assert tier2.list_contacts(company_id, engine=engine)[0]["verification_status"] == "confirmed"
    interaction = tier2.record_interaction(contact_id=first["id"], channel="email", direction="note", summary="Public contact listed on careers page", source_ref="https://careers.example.com/team", engine=engine)
    assert tier2.interaction_history(contact_id=first["id"], engine=engine)[0]["id"] == interaction
    audit = metadata.tables["audit_log"]
    with engine.connect() as conn:
        actions = set(conn.execute(select(audit.c.action)).scalars())
    assert {"public_contact_recorded", "public_contact_confirmed", "interaction_recorded"}.issubset(actions)


def test_contact_confirmation_rejects_unrelated_domain_and_bad_email():
    engine = _engine()
    company_id = _company(engine)
    contact = tier2.record_public_contact(company_id, "Recruiter", "HR", "https://example.com.attacker.invalid/team", "person@example.com", engine=engine)
    with pytest.raises(tier2.Tier2PolicyError, match="does not match"):
        tier2.confirm_public_contact(contact["id"], engine=engine)
    with pytest.raises(tier2.Tier2PolicyError, match="valid address"):
        tier2.record_public_contact(company_id, "Other", "HR", "https://example.com/team", "hr at example dot com", engine=engine)


def test_networking_draft_uses_only_confirmed_context_and_waits_for_review():
    engine = _engine()
    company_id = _company(engine)
    contact = tier2.record_public_contact(company_id, "Recruiter One", "Talent", "https://careers.example.com/team", "recruiter@example.com", engine=engine)
    tier2.confirm_public_contact(contact["id"], engine=engine)
    fields, facts, jobs = (metadata.tables[k] for k in ("profile_fields", "fact_bank", "jobs"))
    with engine.begin() as conn:
        conn.execute(insert(fields).values(field_key="full_name", value_json="A Candidate", source="user_supplied", verification_state="confirmed"))
        conn.execute(insert(facts).values(category="project", statement="Built a Python API", source_text="Built a Python API", fact_status="self-reported", verification_state="confirmed"))
        job_id = conn.execute(insert(jobs).values(company_id=company_id, title="Backend Engineer", status="open")).inserted_primary_key[0]
    draft_id = tier2.create_networking_draft(contact["id"], job_id=job_id, engine=engine)
    draft = tier2.networking_drafts(engine=engine)[0]
    assert draft["id"] == draft_id and draft["status"] == "pending approval"
    assert draft["payload_json"]["fact_id"] == 1
    assert "Built a Python API" in draft["payload_json"]["body"]
    assert tier2.create_networking_draft(contact["id"], job_id=job_id, engine=engine) == draft_id
    tier2.review_networking_draft(draft_id, "approve", engine=engine)
    assert tier2.networking_drafts(engine=engine, status="approved for copy")[0]["id"] == draft_id
    with pytest.raises(tier2.Tier2PolicyError, match="Pending networking draft"):
        tier2.review_networking_draft(draft_id, "approve", engine=engine)


def test_networking_draft_requires_confirmed_contact_name_and_fact():
    engine = _engine()
    company_id = _company(engine)
    contact = tier2.record_public_contact(company_id, "Recruiter", "Talent", "https://careers.example.com/team", engine=engine)
    with pytest.raises(tier2.Tier2PolicyError, match="confirmed contact"):
        tier2.create_networking_draft(contact["id"], engine=engine)


def test_networking_dashboard_requires_explicit_review(tmp_path, monkeypatch):
    import importlib
    from fastapi.testclient import TestClient
    import job_agent.config as config_module
    import job_agent.dashboard as dashboard_module

    database = tmp_path / "networking.db"
    engine = create_engine(f"sqlite:///{database.as_posix()}", future=True)
    metadata.create_all(engine)
    company_id = _company(engine)
    contact = tier2.record_public_contact(company_id, "Recruiter", "Talent", "https://careers.example.com/team", engine=engine)
    tier2.confirm_public_contact(contact["id"], engine=engine)
    with engine.begin() as conn:
        conn.execute(insert(metadata.tables["profile_fields"]).values(field_key="full_name", value_json="A Candidate", source="user_supplied", verification_state="confirmed"))
        conn.execute(insert(metadata.tables["fact_bank"]).values(category="skill", statement="Python", source_text="Python", fact_status="verified", verification_state="confirmed"))
    draft_id = tier2.create_networking_draft(contact["id"], engine=engine)
    monkeypatch.setattr(config_module, "config", config_module.Config(database_url=f"sqlite:///{database.as_posix()}"))
    importlib.reload(dashboard_module)
    client = TestClient(dashboard_module.app)
    page = client.get("/networking")
    assert page.status_code == 200 and "Approve for copying" in page.text
    result = client.post(f"/networking/{draft_id}/review", data={"decision": "approve"}, follow_redirects=False)
    assert result.status_code == 303
    page = client.get("/networking")
    assert "approved for copy" in page.text and "Approve for copying" not in page.text


def test_followup_schedules_are_configurable_and_idempotent():
    engine = _engine()
    company_id = _company(engine)
    jobs, apps = metadata.tables["jobs"], metadata.tables["applications"]
    with engine.begin() as conn:
        job_id = conn.execute(insert(jobs).values(company_id=company_id, title="Engineer", status="open")).inserted_primary_key[0]
        app_id = conn.execute(insert(apps).values(job_id=job_id, status="applied")).inserted_primary_key[0]
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    reminder_id = tier2.schedule_followup("application", app_id, after_days=3, engine=engine, now=now)
    assert tier2.schedule_followup("application", app_id, after_days=3, engine=engine, now=now) == reminder_id
    assert tier2.list_followup_reminders(engine=engine, now=now + timedelta(days=2), due_only=True) == []
    due = tier2.list_followup_reminders(engine=engine, now=now + timedelta(days=3), due_only=True)
    assert len(due) == 1 and due[0]["id"] == reminder_id and due[0]["payload_json"]["after_days"] == 3
    tier2.review_followup_reminder(reminder_id, "complete", engine=engine)
    assert tier2.list_followup_reminders(engine=engine, now=now + timedelta(days=4)) == []


def test_followup_auto_cancels_on_reply_or_withdrawal():
    engine = _engine()
    company_id = _company(engine)
    jobs, apps = metadata.tables["jobs"], metadata.tables["applications"]
    with engine.begin() as conn:
        job_id = conn.execute(insert(jobs).values(company_id=company_id, title="Engineer", status="open")).inserted_primary_key[0]
        app_id = conn.execute(insert(apps).values(job_id=job_id, status="applied")).inserted_primary_key[0]
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    reply_id = tier2.schedule_followup("application", app_id, after_days=0, engine=engine, now=now)
    tier2.record_interaction(application_id=app_id, channel="email", direction="inbound", summary="Recruiter replied", occurred_at=now + timedelta(minutes=1), engine=engine)
    assert tier2.list_followup_reminders(engine=engine, now=now + timedelta(days=1), due_only=True) == []
    notifications = metadata.tables["notifications"]
    with engine.begin() as conn:
        assert conn.execute(select(notifications.c.status).where(notifications.c.id == reply_id)).scalar_one() == "cancelled"
        conn.execute(apps.update().where(apps.c.id == app_id).values(status="withdrawn"))
    closed_id = tier2.schedule_followup("application", app_id, after_days=0, engine=engine, now=now + timedelta(days=2))
    assert tier2.list_followup_reminders(engine=engine, now=now + timedelta(days=2), due_only=True) == []
    with engine.connect() as conn:
        assert conn.execute(select(notifications.c.status).where(notifications.c.id == closed_id)).scalar_one() == "cancelled"


def test_contact_followup_cancels_after_inbox_reply():
    engine = _engine()
    company_id = _company(engine)
    contact = tier2.record_public_contact(company_id, "Recruiter", "Talent", "https://careers.example.com/team", "recruiter@example.com", engine=engine)
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    reminder_id = tier2.schedule_followup("contact", contact["id"], after_days=0, engine=engine, now=now)
    with engine.begin() as conn:
        conn.execute(insert(metadata.tables["email_inbox"]).values(provider_message_id="reply-1", sender="recruiter@example.com", subject="Re", received_at=now + timedelta(minutes=1), body_text="Thanks", classification="recruiter"))
    assert tier2.list_followup_reminders(engine=engine, now=now + timedelta(hours=1), due_only=True) == []
    with engine.connect() as conn:
        assert conn.execute(select(metadata.tables["notifications"].c.status).where(metadata.tables["notifications"].c.id == reminder_id)).scalar_one() == "cancelled"


def test_followup_schedule_accepts_each_tier2_entity_type():
    engine = _engine()
    company_id = _company(engine)
    jobs, apps, contacts = (metadata.tables[k] for k in ("jobs", "applications", "contacts"))
    with engine.begin() as conn:
        job_id = conn.execute(insert(jobs).values(company_id=company_id, title="Engineer", status="open")).inserted_primary_key[0]
        app_id = conn.execute(insert(apps).values(job_id=job_id, status="applied")).inserted_primary_key[0]
        contact_id = conn.execute(insert(contacts).values(company_id=company_id, name="Recruiter", verification_status="pending review")).inserted_primary_key[0]
        project_id = conn.execute(insert(metadata.tables["freelance_projects"]).values(title="Contract", status="open")).inserted_primary_key[0]
        proposal_id = conn.execute(insert(metadata.tables["proposals"]).values(freelance_project_id=project_id, status="submitted")).inserted_primary_key[0]
        interview_id = conn.execute(insert(metadata.tables["interviews"]).values(application_id=app_id, status="scheduled")).inserted_primary_key[0]
        offer_id = conn.execute(insert(metadata.tables["offers"]).values(application_id=app_id, status="received")).inserted_primary_key[0]
    records = [("application", app_id), ("contact", contact_id), ("proposal", proposal_id), ("interview", interview_id), ("offer", offer_id)]
    ids = [tier2.schedule_followup(kind, record_id, after_days=7, engine=engine) for kind, record_id in records]
    assert len(set(ids)) == len(records)


def test_followup_dashboard_schedule_and_review_controls(tmp_path, monkeypatch):
    import importlib
    from fastapi.testclient import TestClient
    import job_agent.config as config_module
    import job_agent.dashboard as dashboard_module

    database = tmp_path / "followups.db"
    engine = create_engine(f"sqlite:///{database.as_posix()}", future=True)
    metadata.create_all(engine)
    company_id = _company(engine)
    with engine.begin() as conn:
        job_id = conn.execute(insert(metadata.tables["jobs"]).values(company_id=company_id, title="Engineer", status="open")).inserted_primary_key[0]
        app_id = conn.execute(insert(metadata.tables["applications"]).values(job_id=job_id, status="applied")).inserted_primary_key[0]
    monkeypatch.setattr(config_module, "config", config_module.Config(database_url=f"sqlite:///{database.as_posix()}"))
    importlib.reload(dashboard_module)
    client = TestClient(dashboard_module.app)
    result = client.post("/followups/schedule", data={"entity_type": "application", "entity_id": app_id, "after_days": 2, "note": "Review status"}, follow_redirects=False)
    assert result.status_code == 303
    page = client.get("/followups")
    assert page.status_code == 200 and "Review status" in page.text
    with engine.connect() as conn:
        reminder_id = conn.execute(select(metadata.tables["notifications"].c.id)).scalar_one()
    result = client.post(f"/followups/{reminder_id}/review", data={"decision": "complete"}, follow_redirects=False)
    assert result.status_code == 303
    assert "No pending reminders" in client.get("/followups").text


class _InboxGmail:
    def __init__(self, message_id, payload):
        self.message_id, self.payload, self.created = message_id, payload, []
    def list_messages(self, query, limit):
        return [{"id": self.message_id}]
    def get_message(self, message_id):
        return {"payload": self.payload}
    def create_draft(self, recipient, subject, body, **kwargs):
        self.created.append((recipient, subject, body))
        return {"id": f"reply-draft-{len(self.created)}", "message": {"threadId": "thread-1"}}


class _LocalInboxModel:
    is_local = True
    def generate(self, prompt, **kwargs):
        assert kwargs.get("data_class") == "personal"
        if prompt.startswith("Classify"):
            return {"response": json.dumps({"label": "interview invite", "confidence": "high"})}
        return {"response": "Thanks for the update. I appreciate the invitation and would be glad to discuss the role."}


def test_gmail_sync_extracts_job_link_matches_application_and_drafts_reply_locally():
    engine = _engine()
    company_id = _company(engine)
    with engine.begin() as conn:
        job_id = conn.execute(insert(metadata.tables["jobs"]).values(company_id=company_id, title="Junior ML Engineer", canonical_url="https://jobs.example.com/role/1", status="open")).inserted_primary_key[0]
        application_id = conn.execute(insert(metadata.tables["applications"]).values(job_id=job_id, status="applied")).inserted_primary_key[0]
        conn.execute(insert(metadata.tables["profile_fields"]).values(field_key="full_name", value_json="A Candidate", source="user_supplied", verification_state="confirmed"))
    body = "Your application for Junior ML Engineer. Interview link: https://jobs.example.com/role/1"
    payload = {"id": "message-1", "threadId": "thread-1", "internalDate": "1790000000000",
        "headers": [{"name": "From", "value": "Recruiter <recruiter@example.com>"}, {"name": "Subject", "value": "Interview: Junior ML Engineer"}, {"name": "Message-ID", "value": "<m1@example.com>"}],
        "mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")}}
    gmail = _InboxGmail("message-1", payload)
    model = _LocalInboxModel()
    result = email_agent.sync_inbox(engine, gmail=gmail, llm=model)
    assert result["classified"] == 1 and result["application_matches"] == 1
    emails = metadata.tables["emails"]
    with engine.connect() as conn:
        row = conn.execute(select(emails).where(emails.c.provider_id == "message-1")).mappings().one()
        assert row["application_id"] == application_id
        assert row["extracted_json"]["job_links"] == ["https://jobs.example.com/role/1"]
        assert row["extracted_json"]["match_status"] == "exact_job_link"
        assert conn.execute(select(metadata.tables["email_inbox"].c.classification)).scalar_one() == "interview invite"
        assert conn.execute(select(metadata.tables["email_outbox"].c.status)).scalar_one() == "pending approval"
        audit_rows = conn.execute(select(metadata.tables["audit_log"].c.action, metadata.tables["audit_log"].c.details_redacted_json)).all()
    audit_text = json.dumps([r.details_redacted_json for r in audit_rows])
    assert {r.action for r in audit_rows} >= {"gmail_message_processed", "gmail_reply_draft_created"}
    assert "recruiter@example.com" not in audit_text and body not in audit_text
    assert len(gmail.created) == 1
    assert email_agent.sync_inbox(engine, gmail=gmail, llm=model)["duplicates_skipped"] == 1


def test_email_job_matching_leaves_ambiguous_title_unlinked_and_extracts_html_anchor():
    engine = _engine()
    company_id = _company(engine)
    with engine.begin() as conn:
        for slug in ("role/1", "role/2"):
            job_id = conn.execute(insert(metadata.tables["jobs"]).values(company_id=company_id, title="Backend Engineer", canonical_url=f"https://jobs.example.com/{slug}", status="open")).inserted_primary_key[0]
            conn.execute(insert(metadata.tables["applications"]).values(job_id=job_id, status="applied"))
    ambiguous = email_agent.extract_job_context(engine, "Application update", "There is a Backend Engineer opening")
    assert ambiguous["match_status"] == "ambiguous" and ambiguous["application_id"] is None
    html_body = '<a href="https://jobs.example.com/role/1">Backend Engineer</a>'
    payload = {"headers": [], "mimeType": "text/html", "body": {"data": base64.urlsafe_b64encode(html_body.encode()).decode().rstrip("=")}}
    unpacked = email_agent.unpack_gmail_message(payload)
    assert "https://jobs.example.com/role/1" in unpacked["body"]


def test_email_dashboard_shows_extracted_job_match(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import job_agent.email_dashboard as email_dashboard

    engine = create_engine(f"sqlite:///{(tmp_path / 'mail-dashboard.db').as_posix()}", future=True)
    metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(insert(metadata.tables["email_inbox"]).values(provider_message_id="m-match", sender="recruiter@example.com", subject="Interview", body_text="See role", classification="interview invite", received_at=datetime.now(timezone.utc)))
        conn.execute(insert(metadata.tables["emails"]).values(provider_id="m-match", application_id=17, extracted_json={"match_status": "exact_job_link", "job_links": ["https://jobs.example.com/role/1"]}))
    monkeypatch.setattr(email_dashboard, "make_engine", lambda: engine)
    response = TestClient(email_dashboard.app).get("/email")
    assert response.status_code == 200
    assert "exact_job_link" in response.text and "Application #17" in response.text


def test_email_enrichment_backfills_existing_phase7_inbox_records():
    engine = _engine()
    company_id = _company(engine)
    with engine.begin() as conn:
        job_id = conn.execute(insert(metadata.tables["jobs"]).values(company_id=company_id, title="Data Analyst", canonical_url="https://example.com/jobs/data-analyst", status="open")).inserted_primary_key[0]
        application_id = conn.execute(insert(metadata.tables["applications"]).values(job_id=job_id, status="applied")).inserted_primary_key[0]
        conn.execute(insert(metadata.tables["email_inbox"]).values(provider_message_id="legacy-message", sender="recruiter@example.com", subject="Interview for Data Analyst", body_text="See https://example.com/jobs/data-analyst", classification="interview invite"))
    assert email_agent.enrich_stored_inbox(engine) == 1
    assert email_agent.enrich_stored_inbox(engine) == 0
    with engine.connect() as conn:
        row = conn.execute(select(metadata.tables["emails"]).where(metadata.tables["emails"].c.provider_id == "legacy-message")).mappings().one()
    assert row["application_id"] == application_id and row["extracted_json"]["match_status"] == "exact_job_link"
