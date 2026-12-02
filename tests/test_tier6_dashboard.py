from __future__ import annotations

import importlib
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from job_agent import config as cfg_mod, dashboard as dash_mod
from job_agent import tier5
from job_agent.db import make_engine


def _setup_tier6_db(db_file: Path) -> None:
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE settings (id INTEGER PRIMARY KEY, key TEXT, value_json TEXT, scope TEXT);
        CREATE TABLE integrations (id INTEGER PRIMARY KEY, provider TEXT, scopes_json TEXT, status TEXT, credential_ref TEXT, last_sync_at TEXT);
        CREATE TABLE audit_log (id INTEGER PRIMARY KEY, actor TEXT, action TEXT, entity_type TEXT, entity_id TEXT, occurred_at TEXT, outcome TEXT, details_redacted_json TEXT);
        CREATE TABLE task_runs (id INTEGER PRIMARY KEY, created_at TEXT, updated_at TEXT, task_type TEXT, status TEXT, started_at TEXT, finished_at TEXT, idempotency_key TEXT, input_json TEXT, result_json TEXT, error_code TEXT);
        """
    )
    conn.commit()
    conn.close()


def test_tier6_healthz_and_settings_tabs_empty_loading_error(tmp_path, monkeypatch):
    db_file = tmp_path / "t6dash.db"
    _setup_tier6_db(db_file)
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(cfg_mod, "config", cfg_mod.Config(database_url=db_url))
    importlib.reload(dash_mod)

    hz = dash_mod.healthz()
    assert hz["status"] == "healthy"
    assert hz["database_integrity"] == "ok"

    html = dash_mod.page_settings(tab="deploy", local_kwh="10", electricity_rate="8", cloud_monthly="500", currency="INR").body.decode()
    assert "No queued or completed tasks in task_runs yet." in html
    assert "Verified Backups (Windows DPAPI + SHA-256)" in html
    assert "80.0 INR" in html
    assert "Cloud execution is disabled" in html

    loading_html = dash_mod.page_settings(state="loading").body.decode()
    assert "hidden" not in loading_html.split('id="loading-banner"')[1].split(">")[0]

    error_html = dash_mod.page_settings(state="error").body.decode()
    assert 'class="error-state"' in error_html

    result = dash_mod.settings_emergency_stop()
    assert result.status_code == 303
    assert all(value is False for name, value in tier5.automation_settings(make_engine(db_url)).items() if name != "auto_submit")
