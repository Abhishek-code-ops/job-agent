from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import sys

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _create_empty_db(db_file: Path) -> None:
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE sources (id INTEGER PRIMARY KEY, name TEXT, kind TEXT, base_url TEXT, terms_url TEXT, method TEXT, login_needed INTEGER, apply_support TEXT, country_coverage_json TEXT, job_categories_json TEXT, last_successful_search TEXT, jobs_found INTEGER, relevant_jobs INTEGER, duplicates INTEGER, last_error TEXT, health TEXT, enabled INTEGER, discovery_status TEXT, evidence_json TEXT, adapter_key TEXT, last_checked_at TEXT);
        CREATE TABLE companies (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE jobs (id INTEGER PRIMARY KEY, source_id INTEGER, external_id TEXT, company_id INTEGER, title TEXT, canonical_url TEXT, location_json TEXT, salary_min INTEGER, salary_max INTEGER, salary_currency TEXT, salary_period TEXT, employment_type TEXT, remote_mode TEXT, description TEXT, posted_at TEXT, source_updated_at TEXT, status TEXT, content_hash TEXT);
        CREATE TABLE applications (id INTEGER PRIMARY KEY, job_id INTEGER, status TEXT, applied_at TEXT, cv_id INTEGER, cover_letter_document_id INTEGER, submission_mode TEXT, external_reference TEXT);
        CREATE TABLE interviews (id INTEGER PRIMARY KEY, application_id INTEGER, starts_at TEXT, ends_at TEXT, timezone TEXT, format TEXT, meeting_url TEXT, status TEXT);
        CREATE TABLE emails (id INTEGER PRIMARY KEY, sender TEXT, subject TEXT, classification TEXT);
        CREATE TABLE answer_bank (id INTEGER PRIMARY KEY, question TEXT, answer TEXT, verification_state TEXT);
        CREATE TABLE documents (id INTEGER PRIMARY KEY, kind TEXT, filename TEXT, storage_path TEXT);
        CREATE TABLE profile_fields (id INTEGER PRIMARY KEY, field_key TEXT, value_json TEXT, verification_state TEXT, verified_at TEXT);
        CREATE TABLE fact_bank (id INTEGER PRIMARY KEY, category TEXT, statement TEXT, verification_state TEXT);
        CREATE TABLE settings (id INTEGER PRIMARY KEY, key TEXT, value_json TEXT, scope TEXT);
        """
    )
    conn.commit()
    conn.close()


def test_dashboard_all_pages_empty_and_mutations(tmp_path, monkeypatch):
    db_file = tmp_path / "dash.db"
    _create_empty_db(db_file)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")

    # Reload config/dashboard to pick up monkeypatched DATABASE_URL
    import importlib
    import job_agent.config as cfg_mod
    import job_agent.dashboard as dash_mod

    monkeypatch.setattr(cfg_mod, "config", cfg_mod.Config(database_url=f"sqlite:///{db_file.as_posix()}"))
    importlib.reload(dash_mod)

    client = TestClient(dash_mod.app)
    for path in ["/", "/jobs", "/sources", "/approvals", "/manual", "/applications", "/profile", "/settings"]:
        resp = client.get(path)
        assert resp.status_code == 200, f"{path} failed with {resp.status_code}"

    # Verify empty states (no fake numbers)
    assert "No interview invites recorded in the database yet." in client.get("/").text
    assert "No jobs found in the database." in client.get("/jobs").text

    # Add a source and toggle it
    r_add = client.post("/sources/add", data={"name": "Greenhouse", "base_url": "https://boards.greenhouse.io", "kind": "ats"}, follow_redirects=False)
    assert r_add.status_code == 303
    assert "Greenhouse" in client.get("/sources").text

    # Update settings and verify auto_mode is OFF by default
    assert 'name="auto_mode" value="1" >' in client.get("/settings").text or "checked" not in client.get("/settings").text
    r_set = client.post("/settings/update", data={"daily_cap_default": "12", "daily_cap_linkedin": "4"}, follow_redirects=False)
    assert r_set.status_code == 303
    assert 'value="12"' in client.get("/settings").text

    # CSV exports
    assert client.get("/export/applications.csv").status_code == 200
    assert client.get("/export/jobs.csv").status_code == 200
