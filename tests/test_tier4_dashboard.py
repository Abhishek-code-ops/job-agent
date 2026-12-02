from __future__ import annotations

import importlib
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from job_agent import config as cfg_mod, dashboard as dash_mod


def _setup_tier4_db(db_file: Path) -> None:
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE jobs (
            id INTEGER PRIMARY KEY, title TEXT, description TEXT
        );
        CREATE TABLE interviews (
            id INTEGER PRIMARY KEY, application_id INTEGER, starts_at TEXT, ends_at TEXT,
            timezone TEXT, format TEXT, meeting_url TEXT, status TEXT
        );
        CREATE TABLE mock_sessions (
            id INTEGER PRIMARY KEY, job_id INTEGER, started_at TEXT, ended_at TEXT,
            mode TEXT, rubric_version TEXT, score_json TEXT, transcript_document_id INTEGER
        );
        CREATE TABLE offers (
            id INTEGER PRIMARY KEY, application_id INTEGER, received_at TEXT, expires_at TEXT,
            currency TEXT, compensation_json TEXT, take_home_assumptions_json TEXT,
            clause_flags_json TEXT, status TEXT, source_document_id INTEGER,
            negotiation_draft_document_id INTEGER, decision_draft_document_id INTEGER
        );
        """
    )
    conn.commit()
    conn.close()


def test_tier4_pages_empty_loading_error_and_tabs(tmp_path, monkeypatch):
    db_file = tmp_path / "t4dash.db"
    _setup_tier4_db(db_file)
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(cfg_mod, "config", cfg_mod.Config(database_url=db_url))
    importlib.reload(dash_mod)

    int_html = dash_mod.page_interviews().body.decode()
    assert "No scheduled interviews or briefings in the database yet." in int_html
    assert "No saved jobs available to generate a question bank." in int_html
    assert "No mock interview sessions recorded yet." in int_html

    off_html = dash_mod.page_offers().body.decode()
    assert "No offers recorded in the database yet." in off_html
    assert "At least two offers are required for side-by-side offer comparison." in off_html
    assert "No negotiation or decision drafts saved yet." in off_html

    loading_html = dash_mod.page_interviews(state="loading").body.decode()
    assert "loading-state" in loading_html
    assert "hidden" not in loading_html.split('id="loading-banner"')[1].split(">")[0]

    error_html = dash_mod.page_offers(state="error").body.decode()
    assert 'class="error-state"' in error_html
