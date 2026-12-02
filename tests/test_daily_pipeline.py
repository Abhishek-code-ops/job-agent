from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import create_engine, insert, select

from job_agent import custom_cv, daily, tier5
from job_agent.db import metadata


def _engine():
    engine = create_engine("sqlite:///:memory:", future=True)
    metadata.create_all(engine)
    return engine


def _job(engine, title="Python FastAPI Developer"):
    companies, jobs, facts, fields, contacts = (metadata.tables[name] for name in ("companies", "jobs", "fact_bank", "profile_fields", "contacts"))
    with engine.begin() as conn:
        company_id = conn.execute(insert(companies).values(name="Example Co", website="https://example.com", domain="example.com")).inserted_primary_key[0]
        job_id = conn.execute(insert(jobs).values(company_id=company_id, title=title, description="Python FastAPI backend role", canonical_url=f"https://jobs.example.com/{title.replace(' ', '-')}", status="open")).inserted_primary_key[0]
        conn.execute(insert(facts).values(category="skill", statement="Python FastAPI", source_text="Python FastAPI", fact_status="verified", verification_state="confirmed"))
        if not conn.execute(select(fields.c.id).where(fields.c.field_key == "full_name")).first():
            conn.execute(insert(fields).values(field_key="full_name", value_json="Test Candidate", verification_state="confirmed"))
        conn.execute(insert(contacts).values(company_id=company_id, name="Hiring Contact", role="Recruiter", public_source_url="https://example.com/team", verification_status="confirmed"))
    return job_id


def _actions(engine):
    with engine.connect() as conn:
        return set(conn.execute(select(metadata.tables["audit_log"].c.action)).scalars())


def test_daily_fetch_score_and_linkedin_draft_write_audit(tmp_path, monkeypatch):
    engine = _engine()
    _job(engine)
    monkeypatch.setattr(daily, "ROOT", tmp_path)
    monkeypatch.setattr(daily, "initialize", lambda: engine)
    run = daily.DailyRun(dry_run=True)
    try:
        fetched = run.fetch()
        score = run.score_jobs()
        linkedin = run.draft_linkedin_messages()
        assert fetched["sources_enabled"] == 0
        assert score["scored"] == 1 and score["jobs"][0]["score"] == 100
        assert linkedin["drafted"] == 1
        assert {"jobs_fetch_started", "jobs_fetched", "job_scored", "jobs_scored",
                "networking_draft_created", "linkedin_message_drafted"} <= _actions(engine)
    finally:
        for handler in run.logger.handlers:
            handler.close()


def test_daily_fetch_reports_and_audits_inspection_transport_error(tmp_path, monkeypatch):
    engine = _engine()
    sources = metadata.tables["sources"]
    with engine.begin() as conn:
        conn.execute(insert(sources).values(name="Example board", base_url="https://jobs.example.com", method="browser", enabled=True))
    monkeypatch.setattr(daily, "ROOT", tmp_path)
    monkeypatch.setattr(daily, "initialize", lambda: engine)
    monkeypatch.setattr(daily, "inspect_website", lambda *_args, **_kwargs: {
        "status": "discovery only", "job_count": 0, "enabled": False,
        "errors": ["page fetch: URLError: DNS lookup failed"],
    })
    run = daily.DailyRun(dry_run=True)
    try:
        result = run.fetch()
        assert result["sources_failed"] == 1
        assert result["sources"][0]["errors"] == ["page fetch: URLError: DNS lookup failed"]
        assert "source_fetch_failed" in _actions(engine)
    finally:
        for handler in run.logger.handlers:
            handler.close()


def test_daily_fetch_uses_public_adapter_for_domain_named_source(tmp_path, monkeypatch):
    engine = _engine()
    sources = metadata.tables["sources"]
    with engine.begin() as conn:
        conn.execute(insert(sources).values(name="remoteok.com", base_url="https://remoteok.com/api", method="API", enabled=True))
    monkeypatch.setattr(daily, "ROOT", tmp_path)
    monkeypatch.setattr(daily, "initialize", lambda: engine)
    monkeypatch.setattr(daily, "fetch_aggregator", lambda name, **_kwargs: [
        {"title": "Junior ML Engineer", "url": "https://remoteok.com/remote-jobs/123"}
    ] if name == "RemoteOK" else [])
    run = daily.DailyRun(dry_run=True)
    try:
        result = run.fetch()
        with engine.connect() as conn:
            count = conn.execute(select(metadata.tables["jobs"].c.id)).all().__len__()
        assert result["sources_ok"] == 1
        assert result["jobs_found"] == 1
        assert result["sources"][0]["source"] == "Remote OK"
        assert count == 1
    finally:
        for handler in run.logger.handlers:
            handler.close()


def test_scoring_checks_pause_between_each_job(tmp_path, monkeypatch):
    engine = _engine()
    _job(engine, "Python FastAPI Developer")
    _job(engine, "Python FastAPI Engineer")
    monkeypatch.setattr(daily, "ROOT", tmp_path)
    monkeypatch.setattr(daily, "initialize", lambda: engine)
    original = custom_cv.match_score_and_gaps
    calls = 0

    def pause_after_one(text, facts):
        nonlocal calls
        calls += 1
        value = original(text, facts)
        if calls == 1:
            tier5.set_automation("scoring", False, engine)
        return value

    monkeypatch.setattr(custom_cv, "match_score_and_gaps", pause_after_one)
    run = daily.DailyRun(dry_run=True)
    try:
        result = run.score_jobs()
        assert result["scored"] == 1
        actions = _actions(engine)
        assert "automation_paused" in actions and "job_scored" in actions
        with engine.connect() as conn:
            assert conn.execute(select(metadata.tables["audit_log"].c.id).where(metadata.tables["audit_log"].c.action == "job_scored")).all().__len__() == 1
    finally:
        for handler in run.logger.handlers:
            handler.close()


def test_emergency_stop_records_pause_and_stop_actions(monkeypatch):
    engine = _engine()
    from job_agent import db, dashboard

    monkeypatch.setattr(db, "make_engine", lambda *_args, **_kwargs: engine)
    dashboard.settings_emergency_stop()
    actions = _actions(engine)
    assert "emergency_stop_triggered" in actions and "automation_paused" in actions
    with engine.connect() as conn:
        paused = {row.key: row.value_json for row in conn.execute(select(metadata.tables["settings"].c.key, metadata.tables["settings"].c.value_json))}
    assert paused["automation.scoring.enabled"] is False
    assert paused["automation.application_preparation.enabled"] is False
