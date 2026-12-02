from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import create_engine, insert, select

from job_agent import tier1
from job_agent.db import metadata


def _engine():
    engine = create_engine("sqlite:///:memory:", future=True)
    metadata.create_all(engine)
    return engine


def _job(engine, **values):
    defaults = {"title": "Python Backend Developer", "description": "Python FastAPI SQL; entry level", "location_json": {"country": "India", "city": "Pune"}, "employment_type": "full-time", "remote_mode": "hybrid", "status": "open"}
    defaults.update(values)
    with engine.begin() as conn:
        return conn.execute(insert(metadata.tables["jobs"]).values(**defaults)).inserted_primary_key[0]


def test_structured_filters_and_unknowns():
    job = {"title": "Python Backend Developer", "description": "Python FastAPI SQL", "location_json": {"country": "India"}, "remote_mode": "remote", "employment_type": "full-time"}
    matched, report = tier1.matches_filters(job, {"title": "Python Developer", "country": "India", "required_skills": ["Python", "FastAPI"], "visa": "sponsorship"})
    assert matched and report["unknown"] == ["visa"]
    matched, report = tier1.matches_filters(job, {"country": "Canada", "salary_min": 50000})
    assert not matched and set(report["rejected"]) == {"country"}
    assert "salary" in report["unknown"]


def test_query_search_and_boolean_terms():
    engine = _engine()
    _job(engine)
    _job(engine, title="Data Analyst", description="SQL pandas dashboards")
    assert len(tier1.search_jobs('"FastAPI" AND Python', engine=engine)) == 1
    assert len(tier1.search_jobs("Rust OR pandas", engine=engine)) == 1
    assert len(tier1.search_jobs("Python NOT Kubernetes", engine=engine)) == 1


def test_dashboard_applies_json_location_filters(tmp_path, monkeypatch):
    import importlib
    from fastapi.testclient import TestClient
    import job_agent.config as config_module
    import job_agent.dashboard as dashboard_module

    database = tmp_path / "tier1-dashboard.db"
    engine = create_engine(f"sqlite:///{database.as_posix()}", future=True)
    metadata.create_all(engine)
    _job(engine)
    monkeypatch.setattr(config_module, "config", config_module.Config(database_url=f"sqlite:///{database.as_posix()}"))
    importlib.reload(dashboard_module)
    response = TestClient(dashboard_module.app).get("/jobs?q=FastAPI&filters=%7B%22country%22%3A%22India%22%7D")
    assert response.status_code == 200
    assert "Python Backend Developer" in response.text
    response = TestClient(dashboard_module.app).get("/jobs?filters=%7B%22country%22%3A%22Canada%22%7D")
    assert "No jobs found" in response.text


def test_saved_search_roundtrip_updates_last_run():
    engine = _engine()
    _job(engine)
    search_id = tier1.save_search("backend roles", "Python", {"remote_mode": "hybrid"}, career_path="Backend", enabled=False, engine=engine)
    results = tier1.run_saved_search(search_id, engine=engine)
    assert len(results) == 1
    with engine.connect() as conn:
        row = conn.execute(select(metadata.tables["saved_searches"])).mappings().one()
    assert row["last_run_at"] is not None and row["enabled"] is False


def test_eligibility_preserves_unknown_and_only_matches_confirmed_input():
    job = {"location_json": {"country": "India"}}
    assert tier1.assess_eligibility(job)["status"] == "unknown"
    assert tier1.assess_eligibility(job, {"work_authorized_countries": ["India"]})["status"] == "eligible"
    assert tier1.assess_eligibility(job, {"work_authorized_countries": ["Canada"]})["status"] == "not established"


def test_snapshot_detects_changes():
    engine = _engine()
    job_id = _job(engine)
    first = tier1.snapshot_job(job_id, engine=engine)
    assert first["first_snapshot"] and first["changed_fields"] == []
    jobs = metadata.tables["jobs"]
    with engine.begin() as conn:
        conn.execute(jobs.update().where(jobs.c.id == job_id).values(title="Senior Python Backend Developer"))
    second = tier1.snapshot_job(job_id, engine=engine)
    assert second["changed_fields"] == ["title"]


def test_company_research_requires_evidence_and_records_it():
    engine = _engine()
    companies = metadata.tables["companies"]
    with engine.begin() as conn:
        company_id = conn.execute(insert(companies).values(name="Example Ltd")).inserted_primary_key[0]
    try:
        tier1.record_company_evidence(company_id, "", "claim", "excerpt", engine=engine)
    except ValueError:
        pass
    else:
        raise AssertionError("evidence URL is required")
    evidence_id = tier1.record_company_evidence(company_id, "https://example.invalid/about", "Company operates in India", "Published company office: Pune", engine=engine)
    rows = tier1.company_evidence(company_id, engine=engine)
    assert rows[0]["id"] == evidence_id and rows[0]["confidence"] == "unreviewed"
