from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from job_agent.ats import (
    AshbyFiller,
    GreenhouseFiller,
    LeverFiller,
    WorkableFiller,
    detect_platform,
    get_filler,
    load_verified_profile,
)
from job_agent.ats.base import (
    FillResult,
    apply_post_submit_outcome,
    detect_blocker,
    detect_confirmation,
    is_sensitive_question,
)
from job_agent.ats.base import PlatformFiller
from job_agent.ats.profile import VerifiedProfile
from job_agent.db import metadata
from sqlalchemy import create_engine, select


def test_detect_platform_and_get_filler():
    assert detect_platform("https://boards.greenhouse.io/company/jobs/123") == "greenhouse"
    assert detect_platform("https://jobs.lever.co/company/uuid") == "lever"
    assert detect_platform("https://jobs.ashbyhq.com/company/uuid") == "ashby"
    assert detect_platform("https://apply.workable.com/company/j/ABC123/") == "workable"
    assert detect_platform("https://example.com/jobs/1") is None

    assert isinstance(get_filler("greenhouse"), GreenhouseFiller)
    assert isinstance(get_filler("lever"), LeverFiller)
    assert isinstance(get_filler("ashby"), AshbyFiller)
    assert isinstance(get_filler("workable"), WorkableFiller)


def test_load_verified_profile_only_reads_confirmed(tmp_path):
    db_file = tmp_path / "test.db"
    conn = sqlite3.connect(db_file)
    conn.execute(
        "CREATE TABLE profile_fields (id INTEGER PRIMARY KEY, field_key TEXT, value_json TEXT, verification_state TEXT)"
    )
    conn.execute(
        "CREATE TABLE answer_bank (id INTEGER PRIMARY KEY, question TEXT, answer TEXT, verification_state TEXT)"
    )
    conn.execute("CREATE TABLE documents (id INTEGER PRIMARY KEY, kind TEXT, storage_path TEXT)")
    conn.execute(
        "INSERT INTO profile_fields (field_key, value_json, verification_state) VALUES (?, ?, ?)",
        ("email", json.dumps("confirmed@example.com"), "confirmed"),
    )
    conn.execute(
        "INSERT INTO profile_fields (field_key, value_json, verification_state) VALUES (?, ?, ?)",
        ("phone", json.dumps("+1-555-0100"), "pending"),
    )
    conn.execute(
        "INSERT INTO answer_bank (question, answer, verification_state) VALUES (?, ?, ?)",
        ("Why us?", "Great mission", "confirmed"),
    )
    conn.execute(
        "INSERT INTO answer_bank (question, answer, verification_state) VALUES (?, ?, ?)",
        ("Salary?", "100k", "pending"),
    )
    conn.commit()
    conn.close()

    profile = load_verified_profile(f"sqlite:///{db_file.as_posix()}")
    assert profile.email == "confirmed@example.com"
    assert profile.phone == ""
    assert profile.answers == {"why us?": "Great mission"}


def test_sensitive_question_and_blocker_detection():
    assert is_sensitive_question("What is your expected salary?")
    assert is_sensitive_question("Are you legally authorized to work in the US?")
    assert is_sensitive_question("Gender / Veteran status")
    assert not is_sensitive_question("LinkedIn Profile URL")


class _FakeLocator:
    def __init__(self, count_val: int):
        self._count = count_val

    def count(self) -> int:
        return self._count


class _FakePage:
    def __init__(self, html: str, text: str, password_count: int = 0):
        self._html = html
        self._text = text
        self._password_count = password_count

    def content(self) -> str:
        return self._html

    def inner_text(self, selector: str) -> str:
        return self._text

    def locator(self, selector: str) -> _FakeLocator:
        if "password" in selector:
            return _FakeLocator(self._password_count)
        return _FakeLocator(0)


def test_detect_blocker_and_confirmation():
    captcha_page = _FakePage("<div class='g-recaptcha'></div>", "Apply now")
    assert detect_blocker(captcha_page) is not None

    login_page = _FakePage("<form></form>", "Sign in", password_count=1)
    assert detect_blocker(login_page) is not None

    clean_page = _FakePage("<form></form>", "Thank you for applying! Confirmation ID: APP-98765")
    assert detect_blocker(clean_page) is None
    confirmed, snippet, conf_id = detect_confirmation(clean_page)
    assert confirmed is True
    assert conf_id == "APP-98765"
    assert "thank you for applying" in snippet.lower()

    unconfirmed_page = _FakePage("<form></form>", "Something went wrong, please try again.")
    confirmed2, _, _ = detect_confirmation(unconfirmed_page)
    assert confirmed2 is False


def test_form_fill_and_explicit_submission_paths_are_audited(tmp_path, monkeypatch):
    import playwright.sync_api

    class Page(_FakePage):
        def set_default_timeout(self, _value): pass
        def set_default_navigation_timeout(self, _value): pass
        def goto(self, *_args, **_kwargs): pass
        def wait_for_timeout(self, _value): pass
        def evaluate(self, _script): return None
        def screenshot(self, path, **_kwargs): Path(path).write_bytes(b"test image")

    page = Page("<form></form>", "Application form")

    class Browser:
        def new_context(self): return SimpleNamespace(new_page=lambda: page)
        def close(self): pass

    class Filler(PlatformFiller):
        platform_name = "test"
        def fill_platform_form(self, _page, _profile, result): result.filled_fields["name"] = "Test Candidate"
        def submit_form(self, _page): page._text = "Thank you for applying!"

    class PlaywrightContext:
        def __enter__(self):
            return SimpleNamespace(chromium=SimpleNamespace(launch=lambda **_kwargs: Browser()))
        def __exit__(self, *_args): pass

    monkeypatch.setattr(playwright.sync_api, "sync_playwright", lambda: PlaywrightContext())
    engine = create_engine("sqlite:///:memory:", future=True)
    metadata.create_all(engine)
    result = Filler().run("https://jobs.example.com/apply", VerifiedProfile(), tmp_path,
                          approved=True, engine=engine)
    assert result.status == "applied"
    with engine.connect() as conn:
        actions = set(conn.execute(select(metadata.tables["audit_log"].c.action)).scalars())
    assert {"form_fill_started", "form_filled", "application_submission_started", "application_submitted"} <= actions



def test_post_submit_challenge_or_error_marks_manual_action_required():
    challenge_page = _FakePage("<div class='g-recaptcha'></div>", "Please verify you are human")
    res1 = apply_post_submit_outcome(challenge_page, FillResult(platform="greenhouse", url="https://example.com", status="error"))
    assert res1.status == "manual action required"
    assert res1.blocker_reason is not None

    error_page = _FakePage("<form></form>", "Error: CAPTCHA verification failed. Please try again.")
    res2 = apply_post_submit_outcome(error_page, FillResult(platform="lever", url="https://example.com", status="error"))
    assert res2.status == "manual action required"
    assert "captcha" in (res2.blocker_reason or "").lower()

    ok_page = _FakePage("<form></form>", "Thank you for applying! Confirmation ID: APP-12345")
    res3 = apply_post_submit_outcome(ok_page, FillResult(platform="lever", url="https://example.com", status="error"))
    assert res3.status == "applied"
    assert res3.confirmation_id == "APP-12345"
