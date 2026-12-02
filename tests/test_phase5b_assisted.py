from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from job_agent.ats.assisted import (
    DEFAULT_DAILY_CAP,
    LINKEDIN_DAILY_CAP,
    get_daily_assisted_count,
    load_assisted_settings,
    normalize_site_key,
    record_assisted_fill_event,
)


def test_normalize_site_key():
    assert normalize_site_key("https://www.naukri.com/job-listings-123") == "naukri"
    assert normalize_site_key("https://in.indeed.com/viewjob?jk=abc") == "indeed"
    assert normalize_site_key("https://www.foundit.in/job/123") == "foundit"
    assert normalize_site_key("https://wellfound.com/jobs/123") == "wellfound"
    assert normalize_site_key("https://internshala.com/internship/detail/123") == "internshala"
    assert normalize_site_key("https://www.linkedin.com/jobs/view/123") == "linkedin"
    assert normalize_site_key("https://careers.acme.com/apply") == "company"


def test_assisted_settings_defaults_and_daily_cap(tmp_path):
    db_file = tmp_path / "assisted.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE settings (id INTEGER PRIMARY KEY, key TEXT, value_json TEXT, scope TEXT)")
    conn.execute(
        "CREATE TABLE audit_log (id INTEGER PRIMARY KEY, actor TEXT, action TEXT, entity_type TEXT, entity_id TEXT, occurred_at TEXT, outcome TEXT, details_redacted_json TEXT)"
    )
    conn.commit()
    conn.close()

    db_url = f"sqlite:///{db_file.as_posix()}"
    settings = load_assisted_settings(db_url)
    assert settings.linkedin_enabled is False
    assert settings.daily_cap_default == DEFAULT_DAILY_CAP
    assert settings.daily_cap_linkedin == LINKEDIN_DAILY_CAP

    assert get_daily_assisted_count("naukri", db_url) == 0
    record_assisted_fill_event("naukri", "https://www.naukri.com/job-1", "ready_for_review", db_url)
    assert get_daily_assisted_count("naukri", db_url) == 1
