"""Tier 2 contact, networking-draft, reminder, and email-enrichment workflows."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from sqlalchemy import insert, select, update, or_

from .db import make_engine, metadata


class Tier2PolicyError(ValueError):
    pass


def _audit(engine, action, entity_type, entity_id, outcome="success", details=None):
    table = metadata.tables["audit_log"]
    with engine.begin() as conn:
        conn.execute(insert(table).values(actor="local_user", action=action, entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            occurred_at=datetime.now(timezone.utc), outcome=outcome, details_redacted_json=details or {}))


def _host(value):
    raw = str(value or "").strip()
    parsed = urlsplit(raw if "://" in raw else "https://" + raw)
    return (parsed.hostname or "").lower().removeprefix("www.")


def record_public_contact(company_id: int, name: str, role: str, source_url: str, public_email: str | None = None, *, engine=None) -> dict:
    """Record user-observed public contact data as pending until explicitly confirmed."""
    engine = engine or make_engine()
    contacts, companies = metadata.tables["contacts"], metadata.tables["companies"]
    parsed = urlsplit(source_url or "")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise Tier2PolicyError("Contact source must be a public HTTP(S) URL")
    if public_email:
        email = public_email.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            raise Tier2PolicyError("Public email is not a valid address")
    else:
        email = None
    with engine.begin() as conn:
        company = conn.execute(select(companies).where(companies.c.id == company_id)).mappings().first()
        if not company:
            raise Tier2PolicyError("Company not found")
        q = select(contacts.c.id).where(contacts.c.company_id == company_id)
        if email:
            q = q.where(contacts.c.public_email == email)
        else:
            q = q.where(contacts.c.name == name.strip(), contacts.c.public_source_url == source_url.strip())
        existing = conn.execute(q).scalar_one_or_none()
        if existing:
            return {"id": existing, "status": "existing"}
        contact_id = conn.execute(insert(contacts).values(company_id=company_id, name=name.strip() or None,
            role=role.strip() or None, public_source_url=source_url.strip(), public_email=email,
            verification_status="pending review", notes=None)).inserted_primary_key[0]
    _audit(engine, "public_contact_recorded", "contact", contact_id, details={"company_id": company_id, "source_host": parsed.hostname.lower()})
    return {"id": contact_id, "status": "pending review"}


def confirm_public_contact(contact_id: int, *, engine=None) -> bool:
    """Confirm a contact only when its cited page host belongs to the recorded company domain."""
    engine = engine or make_engine()
    contacts, companies = metadata.tables["contacts"], metadata.tables["companies"]
    with engine.begin() as conn:
        contact = conn.execute(select(contacts).where(contacts.c.id == contact_id)).mappings().first()
        if not contact:
            raise Tier2PolicyError("Contact not found")
        company = conn.execute(select(companies.c.website, companies.c.domain).where(companies.c.id == contact["company_id"])).first()
        source = urlsplit(contact["public_source_url"] or "")
        source_host = (source.hostname or "").lower().removeprefix("www.")
        company_host = _host(company.website or company.domain) if company else ""
        if not source_host or source.scheme not in {"http", "https"} or not company_host or not (source_host == company_host or source_host.endswith("." + company_host)):
            raise Tier2PolicyError("Cited source host does not match the recorded official company domain")
        conn.execute(update(contacts).where(contacts.c.id == contact_id).values(verification_status="confirmed"))
    _audit(engine, "public_contact_confirmed", "contact", contact_id, details={"company_id": contact["company_id"], "source_host": source_host})
    return True


def list_contacts(company_id: int | None = None, *, engine=None):
    engine = engine or make_engine()
    contacts = metadata.tables["contacts"]
    query = select(contacts).order_by(contacts.c.company_id, contacts.c.name, contacts.c.id)
    if company_id is not None:
        query = query.where(contacts.c.company_id == company_id)
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]


def record_interaction(*, contact_id: int | None = None, application_id: int | None = None, channel: str, direction: str, summary: str, source_ref: str | None = None, occurred_at=None, engine=None):
    if not contact_id and not application_id:
        raise Tier2PolicyError("Interaction must reference a contact or application")
    if direction not in {"inbound", "outbound", "note", "draft"}:
        raise Tier2PolicyError("Direction must be inbound, outbound, note, or draft")
    engine = engine or make_engine()
    table = metadata.tables["interactions"]
    with engine.begin() as conn:
        interaction_id = conn.execute(insert(table).values(contact_id=contact_id, application_id=application_id,
            channel=channel, direction=direction, summary=summary.strip(), source_ref=source_ref,
            occurred_at=occurred_at or datetime.now(timezone.utc))).inserted_primary_key[0]
    _audit(engine, "interaction_recorded", "interaction", interaction_id, details={"contact_id": contact_id, "application_id": application_id, "channel": channel, "direction": direction})
    return interaction_id


def interaction_history(*, contact_id=None, application_id=None, engine=None):
    table = metadata.tables["interactions"]
    if contact_id is None and application_id is None:
        raise Tier2PolicyError("Provide a contact or application id")
    query = select(table).where(or_(table.c.contact_id == contact_id, table.c.application_id == application_id) if contact_id and application_id else table.c.contact_id == contact_id if contact_id else table.c.application_id == application_id).order_by(table.c.occurred_at.desc(), table.c.id.desc())
    with (engine or make_engine()).connect() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]


def create_networking_draft(contact_id: int, *, job_id: int | None = None, channel="linkedin", engine=None, now=None) -> int:
    """Create a local, approval-pending outreach draft; never sends or creates a Gmail draft."""
    if channel not in {"linkedin", "email"}:
        raise Tier2PolicyError("Networking draft channel must be linkedin or email")
    engine = engine or make_engine()
    contacts, companies = metadata.tables["contacts"], metadata.tables["companies"]
    fields, facts, jobs = metadata.tables["profile_fields"], metadata.tables["fact_bank"], metadata.tables["jobs"]
    with engine.connect() as conn:
        contact = conn.execute(select(contacts).where(contacts.c.id == contact_id)).mappings().first()
        if not contact or contact["verification_status"] != "confirmed" or not contact["public_source_url"]:
            raise Tier2PolicyError("Networking drafts require a confirmed contact with a public source")
        company = conn.execute(select(companies.c.name).where(companies.c.id == contact["company_id"])).scalar_one_or_none()
        name = conn.execute(select(fields.c.value_json).where(fields.c.field_key.in_(("full_name", "name")), fields.c.verification_state == "confirmed").order_by(fields.c.id).limit(1)).scalar_one_or_none()
        fact = conn.execute(select(facts.c.id, facts.c.source_text, facts.c.statement).where(facts.c.fact_status.in_(("verified", "self-reported")), facts.c.verification_state == "confirmed").order_by(facts.c.id).limit(1)).first()
        job = conn.execute(select(jobs.c.id, jobs.c.title).where(jobs.c.id == job_id)).first() if job_id else None
    if not name or not fact:
        raise Tier2PolicyError("Confirm a profile name and at least one eligible fact before drafting")
    if job_id and not job:
        raise Tier2PolicyError("Job not found")
    name = str(name)
    target = job.title if job else "your team"
    recipient = (contact["name"] or "").strip().split()
    greeting = recipient[0] if recipient else "there"
    evidence = str(fact.source_text or fact.statement).strip()
    body = (f"Hello {greeting}, I’m {name}. I’m reaching out with a question about {target} at {company or 'your company'}. "
            f"One relevant point from my confirmed profile is: {evidence} "
            "Would you be open to sharing any advice about the role or team? No worries if you’re busy or prefer not to hear from me.")
    subject = f"Question about {target} at {company}" if channel == "email" else ""
    dedupe = f"networking:{channel}:{contact_id}:{job_id or 'general'}"
    notifications = metadata.tables["notifications"]
    with engine.begin() as conn:
        existing = conn.execute(select(notifications.c.id).where(notifications.c.dedupe_key == dedupe, notifications.c.status.in_(("pending approval", "approved for copy")))).scalar_one_or_none()
        if existing:
            return existing
        notification_id = conn.execute(insert(notifications).values(kind="networking_draft", subject_type="contact", subject_id=str(contact_id),
            scheduled_at=now or datetime.now(timezone.utc), channel=channel, dedupe_key=dedupe, status="pending approval",
            payload_json={"subject": subject, "body": body, "job_id": job_id, "fact_id": int(fact.id), "source_url": contact["public_source_url"], "company_name": company, "recipient_name": contact["name"]})).inserted_primary_key[0]
    _audit(engine, "networking_draft_created", "notification", notification_id, details={"contact_id": contact_id, "channel": channel, "job_id": job_id})
    return notification_id


def review_networking_draft(draft_id: int, decision: str, *, engine=None) -> bool:
    if decision not in {"approve", "reject"}:
        raise Tier2PolicyError("Decision must be approve or reject")
    engine = engine or make_engine()
    table = metadata.tables["notifications"]
    status = "approved for copy" if decision == "approve" else "rejected"
    with engine.begin() as conn:
        row = conn.execute(select(table.c.id).where(table.c.id == draft_id, table.c.kind == "networking_draft", table.c.status == "pending approval")).first()
        if not row:
            raise Tier2PolicyError("Pending networking draft not found")
        conn.execute(update(table).where(table.c.id == draft_id).values(status=status))
    _audit(engine, "networking_draft_reviewed", "notification", draft_id, details={"decision": decision})
    return True


def networking_drafts(*, engine=None, status="pending approval"):
    table = metadata.tables["notifications"]
    query = select(table).where(table.c.kind == "networking_draft")
    if status:
        query = query.where(table.c.status == status)
    query = query.order_by(table.c.scheduled_at.desc(), table.c.id.desc())
    with (engine or make_engine()).connect() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]


FOLLOWUP_ENTITIES = {"application": "applications", "contact": "contacts", "proposal": "proposals", "interview": "interviews", "offer": "offers"}
TERMINAL_STATES = {
    "application": {"rejected", "withdrawn", "closed", "offer accepted", "replied", "responded"},
    "contact": {"do not contact", "inactive", "declined", "replied", "responded"},
    "proposal": {"rejected", "withdrawn", "closed", "completed", "replied", "responded", "response received"},
    "interview": {"cancelled", "canceled", "completed", "replied", "responded"},
    "offer": {"accepted", "declined", "expired", "withdrawn", "replied", "responded"},
}


def _followup_entity(entity_type: str, entity_id: int, engine):
    table_name = FOLLOWUP_ENTITIES.get(entity_type)
    if not table_name:
        raise Tier2PolicyError(f"Unsupported follow-up entity: {entity_type}")
    table = metadata.tables[table_name]
    with engine.connect() as conn:
        row = conn.execute(select(table).where(table.c.id == entity_id)).mappings().first()
    if not row:
        raise Tier2PolicyError(f"{entity_type.title()} not found")
    return dict(row)


def schedule_followup(entity_type: str, entity_id: int, *, after_days=5, due_at=None, note="Check in", engine=None, now=None) -> int:
    """Create a local reminder. It never drafts or sends a message."""
    if after_days < 0 or after_days > 365:
        raise Tier2PolicyError("Follow-up delay must be from 0 to 365 days")
    engine = engine or make_engine()
    entity = _followup_entity(entity_type, entity_id, engine)
    now = now or datetime.now(timezone.utc)
    if due_at is None:
        due_at = now + timedelta(days=after_days)
    elif isinstance(due_at, str):
        due_at = datetime.fromisoformat(due_at)
    if due_at.tzinfo is None:
        raise Tier2PolicyError("Due time must include a timezone offset")
    from .tier5 import _get_setting, allowed_notification_time
    with engine.connect() as conn:
        preferences = _get_setting(conn, "notifications.preferences", {}) or {}
    due_at = allowed_notification_time(due_at, preferences)
    dedupe = f"followup-reminder:{entity_type}:{entity_id}:{due_at.astimezone(timezone.utc).isoformat()}"
    notifications = metadata.tables["notifications"]
    with engine.begin() as conn:
        existing = conn.execute(select(notifications.c.id).where(notifications.c.dedupe_key == dedupe)).scalar_one_or_none()
        if existing:
            return existing
        reminder_id = conn.execute(insert(notifications).values(kind="followup_reminder", subject_type=entity_type,
            subject_id=str(entity_id), scheduled_at=due_at.astimezone(timezone.utc), channel="local", dedupe_key=dedupe,
            status="pending", payload_json={"note": note, "after_days": after_days, "created_at": now.isoformat(), "stop_on_reply": True})).inserted_primary_key[0]
    _audit(engine, "followup_reminder_scheduled", "notification", reminder_id, details={"entity_type": entity_type, "entity_id": entity_id, "after_days": after_days})
    return reminder_id


def _has_inbound_since(engine, entity_type, entity_id, created_at):
    interactions = metadata.tables["interactions"]
    if entity_type == "contact":
        criterion = interactions.c.contact_id == entity_id
    elif entity_type in {"application", "interview", "offer"}:
        if entity_type == "application":
            application_id = entity_id
        else:
            table = metadata.tables["interviews" if entity_type == "interview" else "offers"]
            with engine.connect() as conn:
                application_id = conn.execute(select(table.c.application_id).where(table.c.id == entity_id)).scalar_one_or_none()
        if not application_id:
            return False
        criterion = interactions.c.application_id == application_id
    else:
        return False
    with engine.connect() as conn:
        inbound = conn.execute(select(interactions.c.id).where(criterion, interactions.c.direction == "inbound", interactions.c.occurred_at >= created_at).limit(1)).first()
        if inbound:
            return True
        if entity_type == "contact":
            contact = metadata.tables["contacts"]
            sender = conn.execute(select(contact.c.public_email).where(contact.c.id == entity_id)).scalar_one_or_none()
            if sender:
                inbox = metadata.tables["email_inbox"]
                if conn.execute(select(inbox.c.id).where(inbox.c.sender == sender, inbox.c.received_at >= created_at).limit(1)).first():
                    return True
        if entity_type in {"application", "interview", "offer"}:
            emails = metadata.tables["emails"]
            return conn.execute(select(emails.c.id).where(emails.c.application_id == application_id, emails.c.received_at >= created_at).limit(1)).first() is not None
    return False


def list_followup_reminders(*, engine=None, now=None, due_only=False):
    engine = engine or make_engine()
    now = now or datetime.now(timezone.utc)
    notifications = metadata.tables["notifications"]
    query = select(notifications).where(notifications.c.kind == "followup_reminder", notifications.c.status == "pending")
    if due_only:
        query = query.where(notifications.c.scheduled_at <= now)
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(query.order_by(notifications.c.scheduled_at, notifications.c.id)).mappings()]
    results = []
    for row in rows:
        entity_type = row["subject_type"]
        entity_id = int(row["subject_id"])
        entity = _followup_entity(entity_type, entity_id, engine)
        state = str(entity.get("status") or "").casefold()
        created_at = (row["payload_json"] or {}).get("created_at") or row["created_at"].isoformat()
        if isinstance(created_at, str):
            created_at = datetime.fromisoformat(created_at)
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        resolved = state in TERMINAL_STATES.get(entity_type, set()) or _has_inbound_since(engine, entity_type, entity_id, created_at)
        if resolved:
            with engine.begin() as conn:
                conn.execute(update(notifications).where(notifications.c.id == row["id"], notifications.c.status == "pending").values(status="cancelled"))
            _audit(engine, "followup_reminder_cancelled", "notification", row["id"], outcome="resolved", details={"entity_type": entity_type})
            continue
        results.append(row)
    return results


def review_followup_reminder(reminder_id: int, decision: str, *, engine=None):
    if decision not in {"complete", "cancel"}:
        raise Tier2PolicyError("Decision must be complete or cancel")
    engine = engine or make_engine()
    table = metadata.tables["notifications"]
    status = "completed" if decision == "complete" else "cancelled"
    with engine.begin() as conn:
        row = conn.execute(select(table.c.id).where(table.c.id == reminder_id, table.c.kind == "followup_reminder", table.c.status == "pending")).first()
        if not row:
            raise Tier2PolicyError("Pending follow-up reminder not found")
        conn.execute(update(table).where(table.c.id == reminder_id).values(status=status))
    _audit(engine, "followup_reminder_reviewed", "notification", reminder_id, details={"decision": decision})
