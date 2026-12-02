from __future__ import annotations

import importlib
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from job_agent import config as cfg_mod, dashboard as dash_mod


def _setup_tier5_db(db_file: Path) -> None:
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE jobs (id INTEGER PRIMARY KEY, source_id INTEGER, title TEXT, canonical_url TEXT, remote_mode TEXT, status TEXT, posted_at TEXT);
        CREATE TABLE applications (id INTEGER PRIMARY KEY, job_id INTEGER, status TEXT, submission_mode TEXT, applied_at TEXT, external_reference TEXT);
        CREATE TABLE calendar_events (id INTEGER PRIMARY KEY, kind TEXT, application_id INTEGER, starts_at TEXT, ends_at TEXT, timezone TEXT, title TEXT, external_id TEXT, reminder_json TEXT);
        CREATE TABLE notifications (id INTEGER PRIMARY KEY, kind TEXT, subject_type TEXT, subject_id TEXT, scheduled_at TEXT, sent_at TEXT, channel TEXT, dedupe_key TEXT, status TEXT, payload_json TEXT);
        CREATE TABLE settings (id INTEGER PRIMARY KEY, key TEXT, value_json TEXT, scope TEXT);
        CREATE TABLE integrations (id INTEGER PRIMARY KEY, provider TEXT, scopes_json TEXT, status TEXT, credential_ref TEXT, last_sync_at TEXT);
        CREATE TABLE audit_log (id INTEGER PRIMARY KEY, actor TEXT, action TEXT, entity_type TEXT, entity_id TEXT, occurred_at TEXT, outcome TEXT, details_redacted_json TEXT);
        CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_type TEXT, status TEXT, started_at TEXT, finished_at TEXT, idempotency_key TEXT, input_json TEXT, result_json TEXT, error_code TEXT);
        """
    )
    conn.commit()
    conn.close()


def test_tier5_pages_empty_loading_error_and_tabs(tmp_path, monkeypatch):
    db_file = tmp_path / "t5dash.db"
    _setup_tier5_db(db_file)
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(cfg_mod, "config", cfg_mod.Config(database_url=db_url))
    importlib.reload(dash_mod)

    an_html = dash_mod.page_analytics().body.decode()
    assert "Denominator:" in an_html
    assert "No source analytics data recorded yet." in an_html
    assert "No model or pipeline task runs recorded yet." in an_html

    cal_html = dash_mod.page_calendar().body.decode()
    assert "No calendar events yet." in cal_html
    assert "No notifications recorded." in cal_html

    set_html = dash_mod.page_settings().body.decode()
    assert "No audit log events recorded yet." in set_html
    assert "Emergency Stop All Workflows" in set_html

    loading_html = dash_mod.page_analytics(state="loading").body.decode()
    assert "loading-state" in loading_html
    assert "hidden" not in loading_html.split('id="loading-banner"')[1].split(">")[0]

    error_html = dash_mod.page_settings(state="error").body.decode()
    assert 'class="error-state"' in error_html
