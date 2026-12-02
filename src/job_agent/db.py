from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.orm import DeclarativeBase

from .config import ROOT, config

metadata = MetaData()
id_col = lambda: Column("id", Integer, primary_key=True)
created = lambda: Column("created_at", DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False)
updated = lambda: Column("updated_at", DateTime(timezone=True), server_default=func.current_timestamp(), onupdate=func.current_timestamp())


def table(name, *columns, unique=()):
    Table(name, metadata, id_col(), created(), updated(), *columns, *[UniqueConstraint(*fields) for fields in unique])


table("sources", Column("name", String(120), nullable=False), Column("kind", String(40)), Column("base_url", Text), Column("terms_url", Text), Column("country_coverage_json", JSON), Column("job_categories_json", JSON), Column("method", String(40)), Column("login_needed", Boolean, default=False), Column("apply_support", String(30), default="none"), Column("last_successful_search", DateTime(timezone=True)), Column("jobs_found", Integer), Column("relevant_jobs", Integer), Column("duplicates", Integer), Column("last_error", Text), Column("health", String(30), default="unknown"), Column("enabled", Boolean, default=False), Column("discovery_status", String(40), default="untested"), Column("evidence_json", JSON), Column("adapter_key", String(120)), Column("last_checked_at", DateTime(timezone=True)), unique=(("base_url",),))
table("source_discoveries", Column("url", Text, nullable=False), Column("domain", String(240)), Column("discovery_type", String(40)), Column("source_job_id", ForeignKey("jobs.id")), Column("approval_status", String(30), nullable=False, default="pending"), Column("evidence_json", JSON), unique=(("url",),))
table("email_outbox", Column("message_kind", String(30), nullable=False), Column("job_id", ForeignKey("jobs.id")), Column("contact_id", ForeignKey("contacts.id")), Column("recipient_email", String(320), nullable=False), Column("recipient_name", String(240)), Column("company_key", String(240)), Column("role_key", String(500)), Column("company_role_key", String(800), unique=True), Column("dedupe_key", String(700), nullable=False, unique=True), Column("subject", Text, nullable=False), Column("body", Text, nullable=False), Column("status", String(40), nullable=False), Column("gmail_draft_id", String(240)), Column("gmail_message_id", String(240)), Column("gmail_thread_id", String(240)), Column("parent_email_id", ForeignKey("email_outbox.id")), Column("source_contact_url", Text), Column("follow_up_due_at", DateTime(timezone=True)), Column("approved_at", DateTime(timezone=True)), Column("sent_at", DateTime(timezone=True)), Column("bounced_at", DateTime(timezone=True)), Column("replied_at", DateTime(timezone=True)), Column("word_count", Integer), Column("provenance_json", JSON), Column("last_error", Text))
table("do_not_contact", Column("email", String(320), nullable=False), Column("reason", String(80), nullable=False), Column("evidence", Text), unique=(("email",),))
table("email_inbox", Column("provider_message_id", String(240), nullable=False, unique=True), Column("provider_thread_id", String(240)), Column("message_id_header", Text), Column("references_header", Text), Column("sender", String(320)), Column("recipients", JSON), Column("subject", Text), Column("received_at", DateTime(timezone=True)), Column("body_text", Text), Column("classification", String(40)), Column("classification_confidence", String(30)), Column("reply_draft_id", ForeignKey("email_outbox.id")), Column("processed_at", DateTime(timezone=True)))
table("companies", Column("name", String(240), nullable=False), Column("website", Text), Column("domain", String(240)), Column("country", String(80)), Column("verification_status", String(40)))
table("jobs", Column("source_id", ForeignKey("sources.id")), Column("external_id", String(240)), Column("company_id", ForeignKey("companies.id")), Column("title", String(500), nullable=False), Column("canonical_url", Text), Column("location_json", JSON), Column("salary_min", Integer), Column("salary_max", Integer), Column("salary_currency", String(3)), Column("salary_period", String(20)), Column("employment_type", String(60)), Column("remote_mode", String(30)), Column("description", Text), Column("posted_at", DateTime(timezone=True)), Column("source_updated_at", DateTime(timezone=True)), Column("status", String(30)), Column("content_hash", String(64)), unique=(("source_id", "external_id"),))
table("job_snapshots", Column("job_id", ForeignKey("jobs.id"), nullable=False), Column("captured_at", DateTime(timezone=True)), Column("content_hash", String(64)), Column("changed_fields_json", JSON), Column("snapshot_json", JSON))
table("saved_searches", Column("name", String(240), nullable=False), Column("query_json", JSON), Column("career_path", String(120)), Column("schedule", String(120)), Column("enabled", Boolean, default=False), Column("last_run_at", DateTime(timezone=True)))
table("company_research", Column("company_id", ForeignKey("companies.id")), Column("source_url", Text), Column("claim", Text), Column("evidence_excerpt", Text), Column("confidence", String(30)), Column("checked_at", DateTime(timezone=True)))
table("contacts", Column("company_id", ForeignKey("companies.id")), Column("name", String(240)), Column("role", String(240)), Column("public_source_url", Text), Column("public_email", String(320)), Column("verification_status", String(40)), Column("notes", Text))
table("applications", Column("job_id", ForeignKey("jobs.id")), Column("status", String(40), nullable=False), Column("applied_at", DateTime(timezone=True)), Column("cv_id", ForeignKey("cvs.id")), Column("cover_letter_document_id", ForeignKey("documents.id")), Column("submission_mode", String(40)), Column("external_reference", String(240)), unique=(("job_id",),))
table("interactions", Column("contact_id", ForeignKey("contacts.id")), Column("application_id", ForeignKey("applications.id")), Column("channel", String(40)), Column("direction", String(20)), Column("occurred_at", DateTime(timezone=True)), Column("summary", Text), Column("source_ref", Text))
table("application_events", Column("application_id", ForeignKey("applications.id"), nullable=False), Column("event_type", String(80)), Column("occurred_at", DateTime(timezone=True)), Column("details_json", JSON), Column("source", String(80)))
table("documents", Column("kind", String(40)), Column("filename", String(300)), Column("mime_type", String(120)), Column("storage_path", Text), Column("checksum", String(64)), Column("sensitivity", String(30)), Column("extracted_text_ref", Text))
table("cvs", Column("document_id", ForeignKey("documents.id")), Column("label", String(240)), Column("version", Integer), Column("structured_content_json", JSON), Column("source_cv_id", ForeignKey("cvs.id")), Column("job_id", ForeignKey("jobs.id")), Column("role_family", String(160)), Column("fact_ids_json", JSON), Column("match_score", Integer), Column("approval_status", String(40), nullable=False, default="pending approval"), Column("verification_report_json", JSON), Column("generated_at", DateTime(timezone=True)))
table("role_families", Column("name", String(160), nullable=False), Column("description", Text), Column("enabled", Boolean, nullable=False, default=True), Column("base_cv_id", ForeignKey("cvs.id")), unique=(("name",),))
table("fact_bank", Column("category", String(120), nullable=False), Column("statement", Text, nullable=False), Column("source_text", Text), Column("fact_status", String(30), nullable=False, default="unverified"), Column("evidence_document_id", ForeignKey("documents.id")), Column("confidence", String(30)), Column("provenance", String(60)), Column("source_page", Integer), Column("verified_at", DateTime(timezone=True)), Column("verification_state", String(30), nullable=False, default="pending"))
table("answer_bank", Column("question_fingerprint", String(64), nullable=False), Column("question", Text, nullable=False), Column("answer", Text), Column("category", String(120)), Column("fact_ids_json", JSON), Column("verified_at", DateTime(timezone=True)), Column("verification_state", String(30), nullable=False, default="pending"), unique=(("question_fingerprint",),))
table("emails", Column("integration_id", ForeignKey("integrations.id")), Column("provider_id", String(240)), Column("thread_id", String(240)), Column("received_at", DateTime(timezone=True)), Column("sender", String(320)), Column("subject", Text), Column("classification", String(80)), Column("extracted_json", JSON), Column("application_id", ForeignKey("applications.id")), Column("body_document_id", ForeignKey("documents.id")))
table("interviews", Column("application_id", ForeignKey("applications.id")), Column("starts_at", DateTime(timezone=True)), Column("ends_at", DateTime(timezone=True)), Column("timezone", String(100)), Column("format", String(60)), Column("meeting_url", Text), Column("status", String(40)))
table("mock_sessions", Column("job_id", ForeignKey("jobs.id")), Column("started_at", DateTime(timezone=True)), Column("ended_at", DateTime(timezone=True)), Column("mode", String(40)), Column("rubric_version", String(40)), Column("score_json", JSON), Column("transcript_document_id", ForeignKey("documents.id")))
table("offers", Column("application_id", ForeignKey("applications.id")), Column("received_at", DateTime(timezone=True)), Column("expires_at", DateTime(timezone=True)), Column("currency", String(3)), Column("compensation_json", JSON), Column("take_home_assumptions_json", JSON), Column("clause_flags_json", JSON), Column("status", String(40)), Column("source_document_id", ForeignKey("documents.id")), Column("negotiation_draft_document_id", ForeignKey("documents.id")), Column("decision_draft_document_id", ForeignKey("documents.id")))
table("freelance_projects", Column("source_id", ForeignKey("sources.id")), Column("external_id", String(240)), Column("client_company_id", ForeignKey("companies.id")), Column("title", String(500)), Column("url", Text), Column("status", String(40)), Column("budget_min", Integer), Column("budget_max", Integer), Column("currency", String(3)), Column("suitability_score", Integer), Column("details_json", JSON), unique=(("source_id", "external_id"),))
table("proposals", Column("freelance_project_id", ForeignKey("freelance_projects.id")), Column("status", String(40)), Column("draft_document_id", ForeignKey("documents.id")), Column("submitted_at", DateTime(timezone=True)), Column("milestone_json", JSON), Column("revenue_minor", Integer), Column("fees_minor", Integer), Column("currency", String(3)))
table("calendar_events", Column("kind", String(60)), Column("application_id", ForeignKey("applications.id")), Column("starts_at", DateTime(timezone=True)), Column("ends_at", DateTime(timezone=True)), Column("timezone", String(100)), Column("title", String(500)), Column("external_id", String(240)), Column("reminder_json", JSON))
table("notifications", Column("kind", String(60)), Column("subject_type", String(80)), Column("subject_id", String(100)), Column("scheduled_at", DateTime(timezone=True)), Column("sent_at", DateTime(timezone=True)), Column("channel", String(30)), Column("dedupe_key", String(240)), Column("status", String(30)), Column("payload_json", JSON))
table("integrations", Column("provider", String(80), nullable=False), Column("scopes_json", JSON), Column("status", String(30)), Column("credential_ref", Text), Column("last_sync_at", DateTime(timezone=True)))
table("settings", Column("key", String(160), nullable=False), Column("value_json", JSON), Column("scope", String(80)), unique=(("key", "scope"),))
table("audit_log", Column("actor", String(120)), Column("action", String(120), nullable=False), Column("entity_type", String(120)), Column("entity_id", String(120)), Column("occurred_at", DateTime(timezone=True)), Column("outcome", String(40)), Column("details_redacted_json", JSON))
table("task_runs", Column("task_type", String(120), nullable=False), Column("status", String(40)), Column("started_at", DateTime(timezone=True)), Column("finished_at", DateTime(timezone=True)), Column("idempotency_key", String(240)), Column("input_json", JSON), Column("result_json", JSON), Column("error_code", String(120)))
table("profile_fields", Column("field_key", String(160), nullable=False), Column("value_json", JSON), Column("source", String(40)), Column("source_page", Integer), Column("verification_state", String(30), nullable=False, default="pending"), Column("verified_at", DateTime(timezone=True)), unique=(("field_key",),))
table(
    "portal_profiles",
    Column("site_key", String(120), nullable=False),
    Column("display_name", String(200), nullable=False),
    Column("category", String(40), nullable=False),
    Column("tier", String(10), nullable=False),
    Column("portal_url", Text, nullable=False),
    Column("profile_setup_url", Text, nullable=False),
    Column("connection_state", String(30), nullable=False, default="disconnected", server_default="disconnected"),
    Column("supports_assisted_fill", Boolean, nullable=False, default=False, server_default="0"),
    Column("resume_document_id", ForeignKey("documents.id"), nullable=True),
    Column("profile_snapshot_hash", String(64), nullable=True),
    Column("connected_at", DateTime(timezone=True), nullable=True),
    Column("disconnected_at", DateTime(timezone=True), nullable=True),
    Column("last_verified_at", DateTime(timezone=True), nullable=True),
    Column("notes", Text, nullable=True),
    unique=(("site_key",),),
)


class Base(DeclarativeBase):
    metadata = metadata


class PortalProfile(Base):
    __table__ = metadata.tables["portal_profiles"]


def make_engine(url=None):
    target = url or config.database_url
    if target == "sqlite:///:memory:":
        return create_engine(target, future=True)
    if target.startswith("sqlite:///"):
        path = Path(target.removeprefix("sqlite:///"))
        if not path.is_absolute():
            path = Path.cwd() / path
        path.parent.mkdir(parents=True, exist_ok=True)
        target = f"sqlite:///{path.as_posix()}"
    return create_engine(target, future=True)


_STALE_BROWSER_URLS = frozenset(
    {
        "https://remoteok.com/api",
        "https://weworkremotely.com/remote-jobs.rss",
        "https://remotive.com/api/remote-jobs",
        "https://himalayas.app/jobs/api",
        "https://boards.greenhouse.io/airbnb",
        "https://www.greenhouse.com/",
    }
)


def _extract_export_doc_ids(structured_content: Any) -> set[int]:
    if isinstance(structured_content, str):
        try:
            structured_content = json.loads(structured_content)
        except ValueError:
            return set()
    if not isinstance(structured_content, dict):
        return set()
    exports = structured_content.get("_exports")
    if not isinstance(exports, dict):
        return set()
    doc_ids: set[int] = set()
    for key in ("docx_document_id", "pdf_document_id"):
        val = exports.get(key)
        if isinstance(val, int):
            doc_ids.add(val)
    return doc_ids


def purge_unverified_and_offdomain_data(
    engine=None,
    *,
    root_dir: Path | None = None,
    delete_files: bool = True,
) -> dict[str, Any]:
    """Safely purge unverified/off-domain jobs, stale drafts, cover letters, and stale browser sources.

    Preserves confirmed profile_fields, verified fact_bank, role_families, base CVs,
    source/base CV documents, answer_bank, settings, custom_cvs/, and inputs/.
    """
    from . import domain_filter

    engine = engine or make_engine()
    base_root = Path(root_dir or ROOT).resolve()

    sources_t = metadata.tables["sources"]
    jobs_t = metadata.tables["jobs"]
    companies_t = metadata.tables["companies"]
    cvs_t = metadata.tables["cvs"]
    role_families_t = metadata.tables["role_families"]
    fact_bank_t = metadata.tables["fact_bank"]
    profile_fields_t = metadata.tables["profile_fields"]
    documents_t = metadata.tables["documents"]
    applications_t = metadata.tables["applications"]
    app_events_t = metadata.tables["application_events"]
    interactions_t = metadata.tables["interactions"]
    emails_t = metadata.tables["emails"]
    interviews_t = metadata.tables["interviews"]
    offers_t = metadata.tables["offers"]
    calendar_events_t = metadata.tables["calendar_events"]
    job_snapshots_t = metadata.tables["job_snapshots"]
    source_discoveries_t = metadata.tables["source_discoveries"]
    email_outbox_t = metadata.tables["email_outbox"]
    email_inbox_t = metadata.tables["email_inbox"]
    mock_sessions_t = metadata.tables["mock_sessions"]
    freelance_t = metadata.tables["freelance_projects"]
    answer_bank_t = metadata.tables["answer_bank"]
    settings_t = metadata.tables["settings"]
    audit_log_t = metadata.tables["audit_log"]

    candidate_file_paths: list[str] = []

    with engine.begin() as conn:
        # 1. Protected IDs (invariant guards)
        rf_base_cv_ids = {
            row[0]
            for row in conn.execute(
                select(role_families_t.c.base_cv_id).where(role_families_t.c.base_cv_id.is_not(None))
            ).all()
        }
        all_cv_rows = conn.execute(
            select(
                cvs_t.c.id,
                cvs_t.c.job_id,
                cvs_t.c.document_id,
                cvs_t.c.structured_content_json,
                cvs_t.c.source_cv_id,
            )
        ).mappings().all()

        protected_cv_ids: set[int] = set(rf_base_cv_ids)
        for row in all_cv_rows:
            if row["job_id"] is None:
                protected_cv_ids.add(row["id"])

        protected_doc_ids: set[int] = {
            row[0]
            for row in conn.execute(
                select(documents_t.c.id).where(documents_t.c.kind == "resume_source")
            ).all()
        }
        protected_doc_ids.update(
            row[0]
            for row in conn.execute(
                select(fact_bank_t.c.evidence_document_id).where(fact_bank_t.c.evidence_document_id.is_not(None))
            ).all()
        )
        for row in all_cv_rows:
            if row["id"] in protected_cv_ids:
                if row["document_id"] is not None:
                    protected_doc_ids.add(row["document_id"])
                protected_doc_ids.update(_extract_export_doc_ids(row["structured_content_json"]))

        # 2. Stale / polluted sources
        source_rows = conn.execute(
            select(
                sources_t.c.id,
                sources_t.c.name,
                sources_t.c.kind,
                sources_t.c.base_url,
                sources_t.c.enabled,
                sources_t.c.health,
                sources_t.c.jobs_found,
            )
        ).mappings().all()

        arbeitnow_ids: set[int] = set()
        arbeitnow_needs_disable: set[int] = set()
        stale_browser_ids: set[int] = set()
        for src in source_rows:
            base_url = (src["base_url"] or "").strip()
            name_lower = (src["name"] or "").strip().lower()
            if base_url == "https://www.arbeitnow.com/api/job-board-api" or name_lower == "arbeitnow":
                arbeitnow_ids.add(src["id"])
                if src["enabled"] or src["health"] != "untested" or src["jobs_found"] is not None:
                    arbeitnow_needs_disable.add(src["id"])
            elif src["kind"] == "browser":
                if (
                    (src["enabled"] is False)
                    or (src["health"] == "error")
                    or (src["jobs_found"] == 0)
                    or (base_url in _STALE_BROWSER_URLS)
                ):
                    stale_browser_ids.add(src["id"])

        # 3. Identify jobs to purge
        company_names = {
            row["id"]: row["name"]
            for row in conn.execute(select(companies_t.c.id, companies_t.c.name)).mappings().all()
        }
        domain_profile = domain_filter.load_domain_profile(conn)
        has_domain_truth = bool(
            (domain_profile.confirmed_profile or domain_profile.verified_facts)
            and domain_profile.enabled_role_families
        )

        job_rows = conn.execute(
            select(
                jobs_t.c.id,
                jobs_t.c.source_id,
                jobs_t.c.company_id,
                jobs_t.c.title,
                jobs_t.c.description,
                jobs_t.c.location_json,
            )
        ).mappings().all()

        all_job_ids = {row["id"] for row in job_rows}
        polluted_source_ids = arbeitnow_ids | stale_browser_ids
        purge_job_ids: set[int] = set()
        for job in job_rows:
            if job["source_id"] is None or job["source_id"] in polluted_source_ids:
                purge_job_ids.add(job["id"])
                continue
            if has_domain_truth:
                company_name = company_names.get(job["company_id"], "") if job["company_id"] is not None else ""
                assessment = domain_filter.assess_job_domain(
                    job["title"] or "",
                    job["description"] or "",
                    job["location_json"] or "",
                    company_name,
                    domain_profile=domain_profile,
                )
                if not assessment.in_domain:
                    purge_job_ids.add(job["id"])

        kept_job_ids = all_job_ids - purge_job_ids

        # 4. Identify job-tailored CVs to purge (never protected base CVs)
        purge_cv_ids: set[int] = set()
        for cv in all_cv_rows:
            if cv["id"] in protected_cv_ids:
                continue
            if cv["job_id"] is not None and (cv["job_id"] in purge_job_ids or cv["job_id"] not in kept_job_ids):
                purge_cv_ids.add(cv["id"])

        # 5. Identify applications to purge
        app_rows = conn.execute(
            select(
                applications_t.c.id,
                applications_t.c.job_id,
                applications_t.c.cv_id,
                applications_t.c.status,
                applications_t.c.cover_letter_document_id,
            )
        ).mappings().all()

        purge_app_ids: set[int] = set()
        for app in app_rows:
            if (
                app["job_id"] is None
                or app["job_id"] in purge_job_ids
                or (app["cv_id"] is not None and app["cv_id"] in purge_cv_ids)
                or (app["cv_id"] is None and app["status"] in ("draft", "ready", "rejected"))
            ):
                purge_app_ids.add(app["id"])

        kept_app_doc_ids = {
            app["cover_letter_document_id"]
            for app in app_rows
            if app["id"] not in purge_app_ids and app["cover_letter_document_id"] is not None
        }
        purge_app_cover_doc_ids = {
            app["cover_letter_document_id"]
            for app in app_rows
            if app["id"] in purge_app_ids and app["cover_letter_document_id"] is not None
        }
        kept_cv_doc_ids: set[int] = set(protected_doc_ids)
        purge_cv_doc_ids: set[int] = set()
        for cv in all_cv_rows:
            if cv["id"] in purge_cv_ids:
                if cv["document_id"] is not None:
                    purge_cv_doc_ids.add(cv["document_id"])
            else:
                if cv["document_id"] is not None:
                    kept_cv_doc_ids.add(cv["document_id"])
                kept_cv_doc_ids.update(_extract_export_doc_ids(cv["structured_content_json"]))

        # 6. Identify documents to purge & cover letter files to unlink
        doc_rows = conn.execute(
            select(
                documents_t.c.id,
                documents_t.c.kind,
                documents_t.c.storage_path,
                documents_t.c.extracted_text_ref,
            )
        ).mappings().all()

        purge_doc_ids: set[int] = set()
        for doc in doc_rows:
            doc_id = doc["id"]
            if doc_id in protected_doc_ids or doc_id in kept_cv_doc_ids:
                continue
            if (
                doc_id in purge_app_cover_doc_ids
                or (doc["kind"] == "cover_letter" and doc_id not in kept_app_doc_ids)
                or doc_id in purge_cv_doc_ids
            ):
                purge_doc_ids.add(doc_id)
                for ref in (doc["storage_path"], doc["extracted_text_ref"]):
                    if isinstance(ref, str) and ref.strip():
                        candidate_file_paths.append(ref.strip())

        # 7. Delete in strict FK child-before-parent order
        app_events_deleted = 0
        apps_deleted = 0
        if purge_app_ids:
            app_events_deleted = conn.execute(
                delete(app_events_t).where(app_events_t.c.application_id.in_(purge_app_ids))
            ).rowcount or 0
            for child_table in (interactions_t, emails_t, interviews_t, offers_t, calendar_events_t):
                conn.execute(delete(child_table).where(child_table.c.application_id.in_(purge_app_ids)))
            apps_deleted = conn.execute(
                delete(applications_t).where(applications_t.c.id.in_(purge_app_ids))
            ).rowcount or 0

        cvs_deleted = 0
        if purge_cv_ids:
            conn.execute(
                update(cvs_t)
                .where(cvs_t.c.source_cv_id.in_(purge_cv_ids))
                .values(source_cv_id=None)
            )
            conn.execute(
                update(cvs_t)
                .where(cvs_t.c.id.in_(purge_cv_ids))
                .values(source_cv_id=None)
            )
            cvs_deleted = conn.execute(
                delete(cvs_t).where(cvs_t.c.id.in_(purge_cv_ids))
            ).rowcount or 0

        jobs_deleted = 0
        if purge_job_ids:
            conn.execute(delete(job_snapshots_t).where(job_snapshots_t.c.job_id.in_(purge_job_ids)))
            conn.execute(delete(source_discoveries_t).where(source_discoveries_t.c.source_job_id.in_(purge_job_ids)))
            outbox_ids = {
                row[0]
                for row in conn.execute(
                    select(email_outbox_t.c.id).where(email_outbox_t.c.job_id.in_(purge_job_ids))
                ).all()
            }
            if outbox_ids:
                conn.execute(
                    update(email_inbox_t)
                    .where(email_inbox_t.c.reply_draft_id.in_(outbox_ids))
                    .values(reply_draft_id=None)
                )
                conn.execute(
                    update(email_outbox_t)
                    .where(email_outbox_t.c.parent_email_id.in_(outbox_ids))
                    .values(parent_email_id=None)
                )
                conn.execute(delete(email_outbox_t).where(email_outbox_t.c.id.in_(outbox_ids)))
            conn.execute(delete(mock_sessions_t).where(mock_sessions_t.c.job_id.in_(purge_job_ids)))
            jobs_deleted = conn.execute(
                delete(jobs_t).where(jobs_t.c.id.in_(purge_job_ids))
            ).rowcount or 0

        docs_deleted = 0
        if purge_doc_ids:
            docs_deleted = conn.execute(
                delete(documents_t).where(documents_t.c.id.in_(purge_doc_ids))
            ).rowcount or 0

        sources_disabled = 0
        if arbeitnow_needs_disable:
            sources_disabled = conn.execute(
                update(sources_t)
                .where(sources_t.c.id.in_(arbeitnow_needs_disable))
                .values(
                    enabled=False,
                    health="untested",
                    jobs_found=None,
                    relevant_jobs=None,
                    duplicates=None,
                    last_successful_search=None,
                    last_checked_at=None,
                    last_error=None,
                    discovery_status="free public API; disabled after off-domain purge",
                    evidence_json=None,
                )
            ).rowcount or 0

        sources_deleted = 0
        if stale_browser_ids:
            referenced_sources = {
                row[0]
                for row in conn.execute(
                    select(jobs_t.c.source_id).where(jobs_t.c.source_id.is_not(None)).distinct()
                ).all()
            } | {
                row[0]
                for row in conn.execute(
                    select(freelance_t.c.source_id).where(freelance_t.c.source_id.is_not(None)).distinct()
                ).all()
            }
            deletable_sources = stale_browser_ids - referenced_sources
            if deletable_sources:
                sources_deleted = conn.execute(
                    delete(sources_t).where(sources_t.c.id.in_(deletable_sources))
                ).rowcount or 0

        preserved = {
            "profile_fields": conn.execute(select(func.count()).select_from(profile_fields_t)).scalar_one(),
            "fact_bank": conn.execute(select(func.count()).select_from(fact_bank_t)).scalar_one(),
            "role_families": conn.execute(select(func.count()).select_from(role_families_t)).scalar_one(),
            "cvs": conn.execute(select(func.count()).select_from(cvs_t)).scalar_one(),
            "documents": conn.execute(select(func.count()).select_from(documents_t)).scalar_one(),
            "answer_bank": conn.execute(select(func.count()).select_from(answer_bank_t)).scalar_one(),
            "settings": conn.execute(select(func.count()).select_from(settings_t)).scalar_one(),
        }

        summary_counts = {
            "jobs_deleted": jobs_deleted,
            "cvs_deleted": cvs_deleted,
            "applications_deleted": apps_deleted,
            "application_events_deleted": app_events_deleted,
            "documents_deleted": docs_deleted,
            "sources_disabled": sources_disabled,
            "sources_deleted": sources_deleted,
        }
        conn.execute(
            insert(audit_log_t).values(
                actor="local_user",
                action="db_purged_unverified_offdomain",
                entity_type="database",
                entity_id=None,
                occurred_at=datetime.now(timezone.utc),
                outcome="success",
                details_redacted_json={**summary_counts, "preserved": preserved},
            )
        )

    files_deleted = 0
    if delete_files and candidate_file_paths:
        cover_dir = (base_root / "data" / "cover_letters").resolve()
        seen_paths: set[Path] = set()
        for rel_or_abs in candidate_file_paths:
            path = Path(rel_or_abs)
            if not path.is_absolute():
                path = base_root / path
            resolved = path.resolve()
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            if resolved.is_relative_to(cover_dir) and resolved.is_file():
                resolved.unlink()
                files_deleted += 1

    return {
        "jobs_deleted": jobs_deleted,
        "cvs_deleted": cvs_deleted,
        "applications_deleted": apps_deleted,
        "application_events_deleted": app_events_deleted,
        "documents_deleted": docs_deleted,
        "files_deleted": files_deleted,
        "sources_disabled": sources_disabled,
        "sources_deleted": sources_deleted,
        "preserved": preserved,
    }
