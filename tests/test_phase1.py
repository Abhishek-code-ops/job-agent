import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import inspect
from alembic import command
from alembic.config import Config

from job_agent.db import make_engine, metadata
from job_agent.llm import OllamaClient
from job_agent.resume import draft_facts, draft_profile, extract_pdf
from job_agent.cli import seed_answer_prompts


def test_schema_contains_core_and_future_tier_tables():
    engine = make_engine("sqlite:///:memory:")
    metadata.create_all(engine)
    names = set(inspect(engine).get_table_names())
    required = {
        "jobs", "job_snapshots", "sources", "companies", "company_research", "contacts",
        "interactions", "applications", "application_events", "documents", "cvs", "fact_bank",
        "answer_bank", "emails", "interviews", "mock_sessions", "offers", "freelance_projects",
        "proposals", "calendar_events", "notifications", "integrations", "saved_searches",
        "settings", "audit_log", "task_runs", "profile_fields", "role_families",
    }
    assert required <= names


def test_resume_parser_marks_extracted_data_as_unconfirmed():
    import pytest
    resume = Path(__file__).resolve().parents[1] / "inputs" / "resume.pdf"
    if not resume.exists():
        pytest.skip("Private resume fixture is not included in a clean clone")
    text, checksum = extract_pdf(resume)
    fields = draft_profile(text)
    facts = draft_facts(text)
    assert len(checksum) == 64
    assert any(field["field_key"] == "email" for field in fields)
    assert len(facts) > 0
    assert all(fact["verification_state"] == "pending" for fact in facts)


def test_alembic_initial_migration_creates_schema(tmp_path):
    database = tmp_path / "migration.db"
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    command.upgrade(cfg, "head")
    from sqlalchemy import create_engine
    names = set(inspect(create_engine(f"sqlite:///{database.as_posix()}")).get_table_names())
    assert "alembic_version" in names
    assert "profile_fields" in names
    assert "offers" in names
    assert "role_families" in names
    assert {"source_text", "fact_status"} <= {c["name"] for c in inspect(create_engine(f"sqlite:///{database.as_posix()}")).get_columns("fact_bank")}


def test_custom_cv_migration_backfills_legacy_fact_text_and_status(tmp_path):
    from sqlalchemy import create_engine, text
    database = tmp_path / "legacy_custom_cv.db"
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    command.upgrade(cfg, "0005_email_reply_headers")
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO fact_bank (category, statement, fact_status, verification_state) VALUES ('skill', 'Python exactly', 'unverified', 'confirmed')"))
        conn.execute(text("DROP TABLE role_families"))
        conn.execute(text("ALTER TABLE fact_bank DROP COLUMN source_text"))
        conn.execute(text("ALTER TABLE fact_bank DROP COLUMN fact_status"))
        for column in ("role_family", "fact_ids_json", "match_score", "approval_status", "verification_report_json", "generated_at"):
            conn.execute(text(f"ALTER TABLE cvs DROP COLUMN {column}"))
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        fact = conn.execute(text("SELECT source_text, fact_status FROM fact_bank WHERE statement = 'Python exactly'")).one()
    assert fact.source_text == "Python exactly" and fact.fact_status == "verified"
    assert "role_families" in inspect(engine).get_table_names()


def test_personal_prompt_is_blocked_for_nonlocal_llm_endpoint():
    client = OllamaClient("https://llm.example/v1", "test-model")
    try:
        client.generate("private resume data")
    except PermissionError:
        pass
    else:
        raise AssertionError("personal data must not go to a nonlocal model")


def test_required_answer_prompts_start_empty_and_pending():
    engine = make_engine("sqlite:///:memory:")
    metadata.create_all(engine)
    seed_answer_prompts(engine)
    table = metadata.tables["answer_bank"]
    with engine.connect() as conn:
        rows = conn.execute(table.select()).all()
    assert len(rows) == 5
    assert all(row.answer is None and row.verification_state == "pending" for row in rows)
