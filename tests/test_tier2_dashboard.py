from __future__ import annotations

import importlib
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from job_agent import config as cfg_mod, dashboard as dash_mod


def _setup_tier2_db(db_file: Path) -> None:
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE email_inbox (
            id INTEGER PRIMARY KEY, provider_message_id TEXT, provider_thread_id TEXT,
            sender TEXT, recipients TEXT, subject TEXT, received_at TEXT, body_text TEXT,
            classification TEXT, classification_confidence TEXT, reply_draft_id TEXT
        );
        CREATE TABLE email_outbox (
            id INTEGER PRIMARY KEY, message_kind TEXT, job_id INTEGER, contact_id INTEGER,
            recipient_email TEXT, recipient_name TEXT, subject TEXT, body TEXT, status TEXT,
            sent_at TEXT, last_error TEXT
        );
        CREATE TABLE do_not_contact (
            id INTEGER PRIMARY KEY, email TEXT, reason TEXT, evidence TEXT, created_at TEXT
        );
        CREATE TABLE notifications (
            id INTEGER PRIMARY KEY, kind TEXT, subject_type TEXT, subject_id TEXT,
            scheduled_at TEXT, sent_at TEXT, channel TEXT, dedupe_key TEXT, status TEXT, payload_json TEXT
        );
        CREATE TABLE contacts (
            id INTEGER PRIMARY KEY, company_id INTEGER, name TEXT, role TEXT,
            public_source_url TEXT, public_email TEXT, verification_status TEXT, notes TEXT
        );
        CREATE TABLE interactions (
            id INTEGER PRIMARY KEY, contact_id INTEGER, application_id INTEGER,
            channel TEXT, direction TEXT, occurred_at TEXT, summary TEXT, source_ref TEXT
        );
        """
    )
    conn.commit()
    conn.close()


def test_tier2_pages_empty_loading_error_and_tabs(tmp_path, monkeypatch):
    db_file = tmp_path / "t2dash.db"
    _setup_tier2_db(db_file)
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(cfg_mod, "config", cfg_mod.Config(database_url=db_url))
    importlib.reload(dash_mod)

    inbox_html = dash_mod.page_inbox().body.decode()
    assert "No synced Gmail messages in the database yet." in inbox_html
    assert "No cold email drafts or sends recorded yet." in inbox_html
    assert "No pending follow-up reminders." in inbox_html
    assert "No reply drafts waiting in outbox." in inbox_html
    assert "Do-not-contact list is empty." in inbox_html

    net_html = dash_mod.page_networking().body.decode()
    assert "No networking drafts." in net_html
    assert "No contacts recorded in the database yet." in net_html
    assert "No contact interactions recorded yet." in net_html

    loading_html = dash_mod.page_inbox(state="loading").body.decode()
    assert "loading-state" in loading_html
    assert "hidden" not in loading_html.split('id="loading-banner"')[1].split(">")[0]

    error_html = dash_mod.page_networking(state="error").body.decode()
    assert 'class="error-state"' in error_html
