from __future__ import annotations

import importlib
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from job_agent import config as cfg_mod, dashboard as dash_mod


def _setup_tier1_db(db_file: Path) -> None:
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE sources (
            id INTEGER PRIMARY KEY, name TEXT, kind TEXT, base_url TEXT, terms_url TEXT,
            enabled INTEGER, adapter_key TEXT, last_checked_at TEXT, method TEXT,
            login_needed INTEGER, last_successful_search TEXT, jobs_found INTEGER,
            relevant_jobs INTEGER, duplicates INTEGER, last_error TEXT, health TEXT
        );
        CREATE TABLE source_discoveries (
            id INTEGER PRIMARY KEY, url TEXT, domain TEXT, discovery_type TEXT,
            source_job_id INTEGER, approval_status TEXT, evidence_json TEXT, created_at TEXT
        );
        CREATE TABLE companies (
            id INTEGER PRIMARY KEY, name TEXT, website TEXT, domain TEXT, country TEXT, verification_status TEXT
        );
        CREATE TABLE company_research (
            id INTEGER PRIMARY KEY, company_id INTEGER, source_url TEXT, claim TEXT,
            evidence_excerpt TEXT, confidence TEXT, checked_at TEXT
        );
        CREATE TABLE contacts (
            id INTEGER PRIMARY KEY, company_id INTEGER, name TEXT, role TEXT,
            public_source_url TEXT, public_email TEXT, verification_status TEXT, notes TEXT
        );
        CREATE TABLE jobs (
            id INTEGER PRIMARY KEY, source_id INTEGER, external_id TEXT, company_id INTEGER,
            title TEXT, canonical_url TEXT, location_json TEXT, salary_min INTEGER,
            salary_max INTEGER, salary_currency TEXT, salary_period TEXT,
            employment_type TEXT, remote_mode TEXT, description TEXT, posted_at TEXT,
            source_updated_at TEXT, status TEXT, content_hash TEXT
        );
        CREATE TABLE job_snapshots (
            id INTEGER PRIMARY KEY, job_id INTEGER, captured_at TEXT, content_hash TEXT,
            changed_fields_json TEXT, snapshot_json TEXT
        );
        CREATE TABLE saved_searches (
            id INTEGER PRIMARY KEY, name TEXT, query_json TEXT, career_path TEXT,
            schedule TEXT, enabled INTEGER, last_run_at TEXT
        );
        CREATE TABLE applications (
            id INTEGER PRIMARY KEY, job_id INTEGER, status TEXT, applied_at TEXT,
            cv_id INTEGER, cover_letter_document_id INTEGER, submission_mode TEXT, external_reference TEXT
        );
        CREATE TABLE interviews (
            id INTEGER PRIMARY KEY, application_id INTEGER, starts_at TEXT, ends_at TEXT,
            timezone TEXT, format TEXT, meeting_url TEXT, status TEXT
        );
        CREATE TABLE emails (
            id INTEGER PRIMARY KEY, sender TEXT, subject TEXT, classification TEXT
        );
        CREATE TABLE profile_fields (
            id INTEGER PRIMARY KEY, field_key TEXT, value_json TEXT, verification_state TEXT, verified_at TEXT
        );
        """
    )
    conn.commit()
    conn.close()


def test_tier1_pages_empty_loading_error_and_tabs(tmp_path, monkeypatch):
    db_file = tmp_path / "t1dash.db"
    _setup_tier1_db(db_file)
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(cfg_mod, "config", cfg_mod.Config(database_url=db_url))
    importlib.reload(dash_mod)

    # Empty states on all 4 Tier 1 pages
    today_html = dash_mod.page_today().body.decode()
    assert "No interview invites recorded in the database yet." in today_html
    assert "No approvals waiting right now." in today_html

    jobs_html = dash_mod.page_jobs(q="", status="", remote_mode="", filters="{}").body.decode()
    assert "No jobs found in the database." in jobs_html
    assert "No saved searches in the database yet." in jobs_html
    assert "At least two saved jobs are needed for side-by-side comparison." in jobs_html

    sources_html = dash_mod.page_sources().body.decode()
    assert "No sources configured in the database yet." in sources_html
    assert "No newly discovered sources in the database yet." in sources_html
    assert "Free-Tier Tools Panel" in sources_html

    companies_html = dash_mod.page_companies().body.decode()
    assert "No company research evidence recorded yet." in companies_html
    assert "No companies stored in the database yet." in companies_html
    assert "No recruiter contacts recorded in the database yet." in companies_html

    # Loading and error states
    loading_html = dash_mod.page_today(state="loading").body.decode()
    assert "loading-state" in loading_html
    assert 'role="status" >' in loading_html or "hidden" not in loading_html.split('id="loading-banner"')[1].split(">")[0]

    error_html = dash_mod.page_companies(state="error").body.decode()
    assert 'class="error-state"' in error_html

    bad_json_jobs = dash_mod.page_jobs(q="", status="", remote_mode="", filters="{bad").body.decode()
    assert "Invalid filters JSON" in bad_json_jobs
