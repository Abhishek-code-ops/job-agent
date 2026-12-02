from datetime import datetime, timezone, timedelta
import base64
import json

import pytest
from sqlalchemy import create_engine, insert, select

from job_agent.db import metadata
from job_agent.email_agent import (
    EmailPolicyError, _mark_bounce, _reconcile_reply, add_do_not_contact,
    approve_and_send, cancel_draft, classify_message, create_cold_email_draft,
    create_due_followup_drafts, create_reply_draft, is_bounce, is_opt_out,
    sync_inbox,
)


class FakeGmail:
    def __init__(self):
        self.created = []
        self.sent = []
        self.deleted = []
    def create_draft(self, recipient, subject, body, **kwargs):
        self.created.append((recipient, subject, body))
        return {"id": f"draft-{len(self.created)}", "message": {"threadId": "thread-1"}}
    def send_draft(self, draft_id):
        self.sent.append(draft_id)
        return {"id": "sent-message", "threadId": "thread-1"}
    def delete_draft(self, draft_id):
        self.deleted.append(draft_id)


def gmail_payload(message_id, *, sender="recruiter@example.com", subject="Recruiter", body="Hello", received=None):
    received = received or datetime.now(timezone.utc)
    return {
        "id": message_id,
        "threadId": f"thread-{message_id}",
        "internalDate": str(int(received.timestamp() * 1000)),
        "payload": {
            "headers": [
                {"name": "Subject", "value": subject},
                {"name": "From", "value": sender},
                {"name": "To", "value": "me@example.com"},
                {"name": "Message-ID", "value": f"<{message_id}@example.com>"},
            ],
            "mimeType": "text/plain",
            "body": {"data": base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")},
        },
    }


class FakeInboxGmail(FakeGmail):
    def __init__(self, messages):
        super().__init__()
        self.messages = {message["id"]: message for message in messages}
        self.list_calls = 0

    def list_messages(self, query, limit):
        self.list_calls += 1
        return [{"id": message_id} for message_id in self.messages]

    def get_message(self, message_id):
        return self.messages[message_id]


class FakeClassifier:
    def __init__(self, label="rejection", reply="Thanks, I am available."):
        self.label = label
        self.reply = reply
        self.calls = []

    def generate(self, prompt, **kwargs):
        self.calls.append(prompt)
        if "Classify this email" in prompt:
            return {"response": json.dumps({"label": self.label, "confidence": "high"})}
        return {"response": self.reply}


def database():
    engine = create_engine("sqlite:///:memory:")
    metadata.create_all(engine)
    return engine


def seed_outreach(engine, recipient="recruiter@example.com"):
    companies, jobs, contacts = (metadata.tables[name] for name in ("companies", "jobs", "contacts"))
    profile, facts = metadata.tables["profile_fields"], metadata.tables["fact_bank"]
    with engine.begin() as conn:
        company_id = conn.execute(insert(companies).values(name="Example Co", website="https://example.com", domain="example.com", verification_status="verified")).inserted_primary_key[0]
        job_id = conn.execute(insert(jobs).values(company_id=company_id, title="Junior ML Engineer", canonical_url="https://jobs.example.com/role/1", description="Python and machine learning")).inserted_primary_key[0]
        contact_id = conn.execute(insert(contacts).values(company_id=company_id, name="Riya Recruiter", role="Hiring Manager", public_source_url="https://example.com/team", public_email=recipient, verification_status="confirmed")).inserted_primary_key[0]
        conn.execute(insert(profile).values(field_key="full_name", value_json="Test Candidate", verification_state="confirmed"))
        conn.execute(insert(facts).values(category="experience", statement="Completed an AI/ML internship in 2025.", verification_state="confirmed"))
    return job_id, contact_id


def test_caps_block_dashboard_send_before_gmail_call():
    engine, gmail = database(), FakeGmail()
    outbox = metadata.tables["email_outbox"]
    now = datetime.now(timezone.utc)
    with engine.begin() as conn:
        conn.execute(insert(outbox).values(message_kind="cold", recipient_email="already@example.com", dedupe_key="sent1", subject="s", body="b", status="sent", gmail_draft_id="draft1", sent_at=now))
        draft_id = conn.execute(insert(outbox).values(message_kind="cold", recipient_email="next@example.com", dedupe_key="draft2", subject="s", body="b", status="pending approval", gmail_draft_id="draft2")).inserted_primary_key[0]
    with pytest.raises(EmailPolicyError, match="Daily email cap"):
        approve_and_send(engine, draft_id, gmail, daily_cap=1, now=now)
    assert gmail.sent == []


def test_cold_email_uses_confirmed_facts_and_blocks_duplicate_person_and_role():
    engine, gmail = database(), FakeGmail()
    job_id, contact_id = seed_outreach(engine)
    draft_id = create_cold_email_draft(engine, job_id, contact_id, gmail)
    outbox = metadata.tables["email_outbox"]
    with engine.connect() as conn:
        draft = conn.execute(select(outbox).where(outbox.c.id == draft_id)).mappings().one()
    assert draft["status"] == "pending approval"
    assert draft["word_count"] < 120
    assert "Completed an AI/ML internship in 2025." in draft["body"]
    assert "If you’d prefer not to receive another message" in draft["body"]
    assert not gmail.sent
    with engine.connect() as conn:
        assert conn.execute(select(metadata.tables["audit_log"].c.action).where(metadata.tables["audit_log"].c.action == "cold_email_drafted")).first()
    with pytest.raises(EmailPolicyError, match="already been drafted"):
        create_cold_email_draft(engine, job_id, contact_id, gmail)
    with engine.begin() as conn:
        company_id = conn.execute(select(metadata.tables["jobs"].c.company_id).where(metadata.tables["jobs"].c.id == job_id)).scalar_one()
        other_contact = conn.execute(insert(metadata.tables["contacts"]).values(company_id=company_id, name="Another Recruiter", role="Talent", public_source_url="https://example.com/team", public_email="other@example.com", verification_status="confirmed")).inserted_primary_key[0]
    with pytest.raises(EmailPolicyError, match="company and role"):
        create_cold_email_draft(engine, job_id, other_contact, gmail)


def test_approved_email_send_records_send_audit():
    engine, gmail = database(), FakeGmail()
    job_id, contact_id = seed_outreach(engine)
    draft_id = create_cold_email_draft(engine, job_id, contact_id, gmail)
    result = approve_and_send(engine, draft_id, gmail)
    assert result["status"] == "sent"
    with engine.connect() as conn:
        actions = set(conn.execute(select(metadata.tables["audit_log"].c.action)).scalars())
    assert {"cold_email_drafted", "email_send_approved", "email_sent"} <= actions


def test_do_not_contact_blocks_draft_and_send():
    engine, gmail = database(), FakeGmail()
    job_id, contact_id = seed_outreach(engine)
    add_do_not_contact(engine, "Recruiter <RECRUITER@example.com>", "user_request", "asked to stop")
    with pytest.raises(EmailPolicyError, match="do-not-contact"):
        create_cold_email_draft(engine, job_id, contact_id, gmail)
    assert gmail.created == []


def test_bounce_detection_suppresses_address_and_marks_outbox():
    engine = database()
    outbox = metadata.tables["email_outbox"]
    with engine.begin() as conn:
        conn.execute(insert(outbox).values(message_kind="cold", recipient_email="bad@example.com", dedupe_key="cold:bad", subject="s", body="b", status="sent", sent_at=datetime.now(timezone.utc)))
    assert is_bounce("mailer-daemon@gmail.com", "Delivery Status Notification (Failure)", "550 5.1.1 bad@example.com user unknown")
    assert _mark_bounce(engine, "mailer-daemon@gmail.com", "Delivery Status Notification (Failure)", "550 5.1.1 bad@example.com user unknown") == 1
    dnc = metadata.tables["do_not_contact"]
    with engine.connect() as conn:
        assert conn.execute(select(dnc.c.reason).where(dnc.c.email == "bad@example.com")).scalar_one() == "bounce"
        assert conn.execute(select(outbox.c.status).where(outbox.c.recipient_email == "bad@example.com")).scalar_one() == "bounced"


def test_opt_out_detector_and_local_only_label_classification():
    assert is_opt_out("Please remove me from your list and do not contact me again.")
    class LocalModel:
        def generate(self, prompt, **kwargs):
            assert kwargs["data_class"] == "personal"
            assert kwargs["response_format"] == "json"
            return {"response": json.dumps({"label": "interview invite", "confidence": "high"})}
    assert classify_message("Interview", "recruiter@example.com", "Are you available?", LocalModel()) == {"label": "interview invite", "confidence": "high"}


def test_single_followup_only_after_five_days_without_reply():
    engine, gmail = database(), FakeGmail()
    outbox = metadata.tables["email_outbox"]
    now = datetime.now(timezone.utc)
    with engine.begin() as conn:
        parent_id = conn.execute(insert(outbox).values(message_kind="cold", recipient_email="recruiter@example.com", recipient_name="Riya Recruiter", company_key="example.com", role_key="junior ml engineer", dedupe_key="cold:recruiter", subject="Question about the role", body="Initial", status="sent", gmail_thread_id="t", sent_at=now - timedelta(days=6))).inserted_primary_key[0]
        conn.execute(insert(metadata.tables["profile_fields"]).values(field_key="full_name", value_json="Test Candidate", verification_state="confirmed"))
    first = create_due_followup_drafts(engine, gmail, now=now)
    second = create_due_followup_drafts(engine, gmail, now=now)
    assert first["followups_drafted"] == 1
    assert second["followups_drafted"] == 0
    assert not gmail.sent
    assert "If you’d prefer no further messages" in gmail.created[0][2]
    assert parent_id > 0


def test_optout_cancels_pending_followup_and_suppresses_sender():
    engine, gmail = database(), FakeGmail()
    outbox = metadata.tables["email_outbox"]
    sent = datetime.now(timezone.utc) - timedelta(days=6)
    with engine.begin() as conn:
        parent_id = conn.execute(insert(outbox).values(message_kind="cold", recipient_email="recruiter@example.com", dedupe_key="cold:r", subject="s", body="b", status="sent", gmail_thread_id="thread-x", sent_at=sent)).inserted_primary_key[0]
        followup_id = conn.execute(insert(outbox).values(message_kind="followup", recipient_email="recruiter@example.com", dedupe_key="followup:r", subject="s", body="b", status="pending approval", gmail_draft_id="remote-draft", parent_email_id=parent_id)).inserted_primary_key[0]
    _reconcile_reply(engine, {"sender": "recruiter@example.com", "subject": "Stop", "body": "Please do not contact me again", "thread_id": "thread-x", "id": "m1", "received_at": datetime.now(timezone.utc)}, gmail)
    with engine.connect() as conn:
        assert conn.execute(select(outbox.c.status).where(outbox.c.id == followup_id)).scalar_one() == "cancelled"
        assert conn.execute(select(metadata.tables["do_not_contact"].c.reason).where(metadata.tables["do_not_contact"].c.email == "recruiter@example.com")).scalar_one() == "opt_out"
    assert gmail.deleted == ["remote-draft"]


def test_sync_inbox_pause_before_backfill_does_not_mutate_or_read():
    engine = database()
    inbox = metadata.tables["email_inbox"]
    with engine.begin() as conn:
        conn.execute(insert(inbox).values(provider_message_id="paused-1", subject="Hello", body_text="Body", classification="recruiter", received_at=datetime.now(timezone.utc)))

    class NoRead(FakeGmail):
        def list_messages(self, query, limit):
            raise AssertionError("Gmail must not be read while paused")

    result = sync_inbox(engine, NoRead(), continue_check=lambda: False)
    assert result["status"] == "paused"
    assert result["previously_stored_enriched"] == 0
    with engine.connect() as conn:
        assert conn.execute(select(metadata.tables["emails"].c.id)).first() is None


def test_sync_inbox_pause_midway_returns_paused_and_stops_reading():
    engine = database()
    gmail = FakeInboxGmail([gmail_payload("m1"), gmail_payload("m2")])
    checks = iter([True, True, True, False])
    result = sync_inbox(engine, gmail, llm=FakeClassifier(label="rejection"), continue_check=lambda: next(checks))
    assert result["status"] == "paused"
    assert result["new_messages"] == 1
    assert gmail.list_calls == 1
    with engine.connect() as conn:
        assert len(conn.execute(select(metadata.tables["email_inbox"].c.id)).all()) == 1


def test_reply_draft_requires_confirmed_name_and_honors_dnc():
    engine, gmail = database(), FakeGmail()
    inbox = metadata.tables["email_inbox"]
    with engine.begin() as conn:
        inbox_id = conn.execute(insert(inbox).values(
            provider_message_id="reply-1", provider_thread_id="thread-1", sender="recruiter@example.com",
            subject="Interview", body_text="Are you available?", classification="recruiter",
            received_at=datetime.now(timezone.utc), message_id_header="<reply-1@example.com>",
        )).inserted_primary_key[0]
    llm = FakeClassifier()
    with pytest.raises(EmailPolicyError, match="Confirm your name"):
        create_reply_draft(engine, inbox_id, gmail, llm)
    with engine.begin() as conn:
        conn.execute(insert(metadata.tables["profile_fields"]).values(field_key="full_name", value_json="Test Candidate", verification_state="confirmed"))
    add_do_not_contact(engine, "recruiter@example.com", "user_request", "test")
    with pytest.raises(EmailPolicyError, match="do-not-contact"):
        create_reply_draft(engine, inbox_id, gmail, llm)
    assert gmail.created == []


def test_reply_draft_rejects_optout_body():
    engine, gmail = database(), FakeGmail()
    inbox = metadata.tables["email_inbox"]
    with engine.begin() as conn:
        conn.execute(insert(metadata.tables["profile_fields"]).values(field_key="full_name", value_json="Test Candidate", verification_state="confirmed"))
        inbox_id = conn.execute(insert(inbox).values(
            provider_message_id="reply-2", provider_thread_id="thread-2", sender="recruiter@example.com",
            subject="Re: role", body_text="Please do not contact me again.", classification="recruiter",
            received_at=datetime.now(timezone.utc),
        )).inserted_primary_key[0]
    with pytest.raises(EmailPolicyError, match="opted out"):
        create_reply_draft(engine, inbox_id, gmail, FakeClassifier())
    assert gmail.created == []


def test_cancel_draft_audits_and_deletes_gmail_draft():
    engine, gmail = database(), FakeGmail()
    outbox = metadata.tables["email_outbox"]
    with engine.begin() as conn:
        draft_id = conn.execute(insert(outbox).values(
            message_kind="cold", recipient_email="recruiter@example.com", dedupe_key="cancel:1",
            subject="s", body="b", status="pending approval", gmail_draft_id="remote-draft",
        )).inserted_primary_key[0]
    assert cancel_draft(engine, draft_id, gmail) == {"id": draft_id, "status": "cancelled"}
    assert gmail.deleted == ["remote-draft"]
    with engine.connect() as conn:
        assert conn.execute(select(outbox.c.status).where(outbox.c.id == draft_id)).scalar_one() == "cancelled"
        assert "email_draft_cancelled" in set(conn.execute(select(metadata.tables["audit_log"].c.action)).scalars())
    with pytest.raises(EmailPolicyError, match="pending draft"):
        cancel_draft(engine, draft_id, gmail)


def test_followup_requires_confirmed_name():
    engine, gmail = database(), FakeGmail()
    outbox = metadata.tables["email_outbox"]
    now = datetime.now(timezone.utc)
    with engine.begin() as conn:
        conn.execute(insert(outbox).values(
            message_kind="cold", recipient_email="recruiter@example.com", dedupe_key="followup:no-name",
            subject="s", body="b", status="sent", gmail_thread_id="t", sent_at=now - timedelta(days=6),
        ))
    with pytest.raises(EmailPolicyError, match="Confirm your name"):
        create_due_followup_drafts(engine, gmail, now=now)
    assert gmail.created == []
