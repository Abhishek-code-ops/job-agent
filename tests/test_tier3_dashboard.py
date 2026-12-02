from __future__ import annotations

import importlib
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from job_agent import config as cfg_mod, dashboard as dash_mod


def _setup_tier3_db(db_file: Path) -> None:
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE sources (
            id INTEGER PRIMARY KEY, name TEXT, kind TEXT, base_url TEXT, method TEXT,
            login_needed INTEGER, apply_support TEXT, health TEXT, enabled INTEGER,
            discovery_status TEXT, evidence_json TEXT
        );
        CREATE TABLE freelance_projects (
            id INTEGER PRIMARY KEY, source_id INTEGER, external_id TEXT, client_company_id INTEGER,
            title TEXT, url TEXT, status TEXT, budget_min INTEGER, budget_max INTEGER,
            currency TEXT, suitability_score INTEGER, details_json TEXT
        );
        CREATE TABLE proposals (
            id INTEGER PRIMARY KEY, freelance_project_id INTEGER, status TEXT,
            draft_document_id INTEGER, submitted_at TEXT, milestone_json TEXT,
            revenue_minor INTEGER, fees_minor INTEGER, currency TEXT
        );
        CREATE TABLE fact_bank (
            id INTEGER PRIMARY KEY, category TEXT, statement TEXT, fact_status TEXT, verification_state TEXT
        );
        """
    )
    conn.commit()
    conn.close()


def test_tier3_pages_empty_loading_error_and_tabs(tmp_path, monkeypatch):
    db_file = tmp_path / "t3dash.db"
    _setup_tier3_db(db_file)
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(cfg_mod, "config", cfg_mod.Config(database_url=db_url))
    importlib.reload(dash_mod)

    fl_html = dash_mod.page_freelance().body.decode()
    assert "No freelance projects imported yet." in fl_html
    assert "No freelance proposals drafted yet." in fl_html
    assert "No proposal tracking history recorded yet." in fl_html
    assert "No freelance revenue or fee records yet." in fl_html

    ca_html = dash_mod.page_career().body.decode()
    assert "No skill demand or gap data available yet" in ca_html
    assert "No skill gaps identified for a roadmap yet." in ca_html
    assert "Enter a public GitHub repository URL to inspect metadata." in ca_html

    loading_html = dash_mod.page_freelance(state="loading").body.decode()
    assert "loading-state" in loading_html
    assert "hidden" not in loading_html.split('id="loading-banner"')[1].split(">")[0]

    error_html = dash_mod.page_career(github_url="https://example.com/not-github").body.decode()
    assert 'class="error-state"' in error_html
