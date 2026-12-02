# Database schema (planning)

SQLAlchemy models with Alembic migrations; SQLite first, PostgreSQL-compatible types and constraints. IDs are UUID strings, timestamps UTC, currency ISO codes, money stored as decimal minor units plus currency, and JSON fields should be portable JSON. Keep raw email/document bodies out of logs. Every table includes `id`, `created_at`, and where relevant `updated_at`; foreign keys are indexed. `T` denotes the tier that introduces the table; `Core` is the initial pipeline.

| Table | Phase | Key columns |
|---|---|---|
| sources | Core | name, kind, base_url, terms_url, enabled, adapter_key, last_checked_at |
| jobs | Core | source_id, external_id, company_id, title, canonical_url, location fields, salary_min/max/currency/period, employment_type, remote_mode, description, posted_at, updated_at, status, content_hash |
| companies | Core | name, website, domain, country, verification_status |
| job_snapshots | T1 | job_id, captured_at, content_hash, changed_fields_json, snapshot_json |
| saved_searches | T1 | name, query_json, career_path, schedule, enabled, last_run_at |
| company_research | T1 | company_id, source_url, claim, evidence_excerpt, confidence, checked_at |
| contacts | T2 | company_id, name, role, public_source_url, public_email, verification_status, notes |
| interactions | T2 | contact_id, application_id, channel, direction, occurred_at, summary, source_ref |
| applications | Core | job_id, status, applied_at, cv_id, cover_letter_document_id, submission_mode, external_reference |
| application_events | Core | application_id, event_type, occurred_at, details_json, source |
| documents | Core | kind, filename, mime_type, storage_path, checksum, sensitivity, extracted_text_ref |
| cvs | Core / Custom CV | document_id, label, version, structured_content_json, source_cv_id, job_id, role_family, fact_ids_json, match_score, approval_status, verification_report_json, generated_at |
| role_families | Custom CV | name, description, enabled, base_cv_id |
| fact_bank | Phase 1 / Custom CV | category, statement, source_text, fact_status, evidence_document_id, confidence, provenance, source_page, verification_state, verified_at |
| answer_bank | Core | question_fingerprint, answer, category, fact_ids_json, verified_at |
| emails | T2 | integration_id, provider_id, thread_id, received_at, sender, subject, classification, extracted_json, application_id, body_document_id |
| interviews | T4 | application_id, starts_at, ends_at, timezone, format, meeting_url, status, source_email_id |
| mock_sessions | T4 | job_id, started_at, ended_at, mode, rubric_version, score_json, transcript_document_id |
| offers | T4 | application_id, received_at, expires_at, currency, compensation_json, take_home_assumptions_json, clause_flags_json, status, source_document_id, negotiation_draft_document_id, decision_draft_document_id |
| freelance_projects | T3 | source_id, external_id, client_company_id, title, url, status, budget_min/max/currency, suitability_score, details_json |
| proposals | T3 | freelance_project_id, status, draft_document_id, submitted_at, milestone_json, revenue_minor, fees_minor, currency |
| calendar_events | T5 | kind, application_id, starts_at, ends_at, timezone, title, external_id, reminder_json |
| notifications | T5 | kind, subject_type, subject_id, scheduled_at, sent_at, channel, dedupe_key, status, payload_json |
| integrations | T2/T5 | provider, scopes_json, status, credential_ref, last_sync_at; secrets stored outside DB |
| settings | Core/T5 | key, value_json, scope, updated_at |
| audit_log | Core/T6 | actor, action, entity_type, entity_id, occurred_at, outcome, details_redacted_json |
| task_runs | Core/T6 | task_type, status, started_at, finished_at, idempotency_key, input_json, result_json, error_code |
| profile_fields | Phase 1 | field_key, value_json, source, source_page, verification_state, verified_at |

The complete table layout is created in Phase 1 to avoid later schema rewrites. Data-producing workflows remain gated by their phase. T1 adds snapshots/search/research; T2 contacts/email; T3 freelance; T4 interview/offers; T5 calendar/notifications/integration expansion; T6 reliability/security evolution. Use nullable foreign keys for optional provenance, never cascade-delete audit history. Store files outside the relational DB with checksums and relative references; define retention/export/delete behavior before implementation. Use Alembic migrations for all schema changes.

Custom CV migration `0006_custom_cv_engine` adds exact fact source text/status fields and CV family, fact mapping, match score, approval, verification, and generation metadata. `role_families` stores editable families and the approved base CV pointer. `applications.cv_id` links the approved CV used for an application.

Tier 3 migration `0007_tier3_project_details` adds nullable `freelance_projects.details_json` for user-supplied listing text, required skills, terms evidence and assessment. Tier 4 migration `0008_tier4_offer_documents` adds nullable foreign keys from offers to source, negotiation draft and decision draft documents. SQLite uses Alembic batch migration to preserve constraints.
