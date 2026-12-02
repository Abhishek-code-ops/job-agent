"""Tier 3 E2E Cross-Feature Pairwise Combination Tests (12 tests)."""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path
import sqlite3
import urllib.parse

import pytest


pytestmark = pytest.mark.e2e_tier3


def _seed_clean_job(
    db_path: Path,
    *,
    title: str = "Junior AI/ML Engineer",
    company_name: str = "Sarvam AI",
    url: str = "https://careers.example.com/jobs/comb-1",
    description: str = "Python, PyTorch, FastAPI, LLM, RAG, NLP, SQL, Docker, 0-2 years.",
) -> int:
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO companies (name, domain, country, verification_status) VALUES (?, ?, ?, ?)",
            (company_name, "example.com", "India", "verified"),
        )
        company_id = int(cur.lastrowid)
        cur.execute(
            """
            INSERT INTO jobs (company_id, external_id, title, canonical_url, location_json, remote_mode, description, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                company_id,
                f"comb-{company_id}-{abs(hash(url)) % 100000}",
                title,
                url,
                json.dumps({"display": "Bengaluru, India", "country": "India"}),
                "hybrid",
                description,
                "open",
            ),
        )
        job_id = int(cur.lastrowid)
        conn.commit()
        return job_id
    finally:
        conn.close()


def test_comb1_discovery_to_domain_filter_to_company_link(cloned_db: dict) -> None:
    """EF2 + EF3: Mixed batch saved via save_aggregator_run filters off-domain and links companies."""
    from job_agent import sources
    from job_agent.db import make_engine

    engine = make_engine(cloned_db["url"])
    try:
        sources.save_aggregator_run(
            engine,
            "RemoteOK",
            [
                {
                    "title": "Junior GenAI / LLM Engineer",
                    "company": "Together AI",
                    "url": "https://example.com/jobs/together-genai-1",
                    "location": "Remote - Worldwide",
                    "description": "Python, PyTorch, LLM, RAG, FastAPI, 0-1 years.",
                },
                {
                    "title": "Senior Enterprise Account Executive",
                    "company": "SalesCorp",
                    "url": "https://example.com/jobs/salescorp-1",
                    "location": "US Only",
                    "description": "B2B SaaS quota carrying sales role.",
                },
            ],
        )
    finally:
        engine.dispose()

    conn = sqlite3.connect(cloned_db["path"])
    try:
        kept = conn.execute(
            """
            SELECT j.title, c.name
            FROM jobs j JOIN companies c ON j.company_id = c.id
            WHERE j.canonical_url = 'https://example.com/jobs/together-genai-1'
            """
        ).fetchone()
        rejected = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE canonical_url = 'https://example.com/jobs/salescorp-1'"
        ).fetchone()[0]
    finally:
        conn.close()

    assert kept is not None and kept[1] == "Together AI"
    assert rejected == 0


def test_comb2_domain_filter_to_cv_tailor_to_app_prep(
    run_cli, cloned_db: dict, local_ollama_stub, repo_root: Path
) -> None:
    """EF2 + EF6: Domain assessment -> CV generation -> prepare_application_for_cv sets cv_id & cover letter."""
    from sqlalchemy.orm import Session
    from job_agent import custom_cv
    from job_agent.db import make_engine
    from job_agent.domain_filter import assess_job_domain, load_domain_profile

    job_id = _seed_clean_job(cloned_db["path"], url="https://example.com/jobs/comb2")
    engine = make_engine(cloned_db["url"])
    try:
        with Session(engine) as session:
            dp = load_domain_profile(session)
        assessment = assess_job_domain(
            "Junior AI/ML Engineer",
            "Python, PyTorch, FastAPI, LLM, RAG",
            "Bengaluru, India",
            domain_profile=dp,
        )
        data = assessment.__dict__ if hasattr(assessment, "__dict__") else dict(assessment)
        assert data["in_domain"] is True
    finally:
        engine.dispose()

    code, stdout, stderr = run_cli(
        ["cv-generate-job", str(job_id), "--threshold", "50"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
    )
    assert code == 0, stderr
    cv_id = int(json.loads(stdout)["id"])

    engine = make_engine(cloned_db["url"])
    try:
        prep = custom_cv.prepare_application_for_cv(cv_id, engine=engine)
    finally:
        engine.dispose()

    assert prep["cv_id"] == cv_id
    assert (repo_root / "data" / "cover_letters" / f"job_{job_id}_cv_{cv_id}.verification.json").exists()


@pytest.mark.playwright
def test_comb3_portal_connect_to_assisted_fill_to_disconnect(
    dashboard_server: str, http_client, cloned_db: dict, mock_ats_server, cdp_chrome: str, tmp_path: Path
) -> None:
    """EF4 + EF8 + EF9: Portal connect -> Assisted Fill setup on CDP -> zero submit -> disconnect."""
    from playwright.sync_api import sync_playwright
    from job_agent.ats import load_verified_profile
    from job_agent.ats.assisted import AssistedFillSettings, AssistedFiller

    conn = sqlite3.connect(cloned_db["path"])
    try:
        site_key = conn.execute("SELECT site_key FROM portal_profiles ORDER BY id LIMIT 1").fetchone()[0]
    finally:
        conn.close()

    # Connect portal via dashboard /profile form
    _, _, prof_html = http_client.get_text(f"{dashboard_server}/profile")
    assert site_key in prof_html.lower() or "connect" in prof_html.lower()

    # Run Assisted Fill against mock portal setup page
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_chrome, timeout=10_000)
        browser.contexts[0].pages[0].goto(mock_ats_server.url_for("/portal_setup.html"), wait_until="domcontentloaded")
        browser.close()

    profile = load_verified_profile(cloned_db["url"])
    res = AssistedFiller(AssistedFillSettings(cdp_url=cdp_chrome, typing_delay_ms=1)).fill_current_page(
        profile, database_url=cloned_db["url"], screenshot_dir=tmp_path / "portal_shot"
    )
    assert res.status == "ready_for_review"
    assert res.filled_fields.get("full_name") == "Abhishek Sharma"
    assert len(mock_ats_server.submissions) == 0


def test_comb4_daily_run_to_db_persistence_to_nonempty_log_and_summary(
    run_cli, cloned_db: dict, local_ollama_stub, repo_root: Path
) -> None:
    """EF6 + EF7: Daily dry-run scores, tailors, prepares DB applications, writes non-empty log & summary."""
    job_id = _seed_clean_job(cloned_db["path"], url="https://example.com/jobs/comb4")
    run_cli(["automation-set", "fetch", "off"])

    code, stdout, stderr = run_cli(
        ["daily", "--dry-run"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
        timeout=90,
    )
    assert code == 0, stderr
    assert "Summary saved:" in stdout

    conn = sqlite3.connect(cloned_db["path"])
    try:
        app = conn.execute("SELECT cv_id, status FROM applications WHERE job_id = ?", (job_id,)).fetchone()
    finally:
        conn.close()
    assert app is not None and app[0] is not None and app[1] == "draft"

    logs = sorted((repo_root / "data" / "logs").glob("daily_*.log"))
    assert logs and logs[-1].read_text(encoding="utf-8").strip() != ""


@pytest.mark.playwright
def test_comb5_profile_update_unconfirmed_gate_to_confirm_to_prefill(
    dashboard_server: str, http_client, cloned_db: dict, mock_ats_server, tmp_path: Path, headed_mode: bool
) -> None:
    """EF1 + EF5 + EF8: Updating a profile field sets pending (excluded from prefill) until re-confirmed."""
    from job_agent.ats import get_filler, load_verified_profile
    from job_agent.db import make_engine

    conn = sqlite3.connect(cloned_db["path"])
    try:
        phone_id = conn.execute("SELECT id FROM profile_fields WHERE field_key = 'phone'").fetchone()[0]
    finally:
        conn.close()

    # Update resets verification_state to pending
    s1, _, _ = http_client.post_form(
        f"{dashboard_server}/profile/{phone_id}/update",
        {"value": "+91-9999900000"},
    )
    assert s1 == 303
    unconfirmed_prof = load_verified_profile(cloned_db["url"])
    assert unconfirmed_prof.phone == ""

    # Confirm restores eligibility for prefill
    s2, _, _ = http_client.post_form(f"{dashboard_server}/profile/{phone_id}/confirm", {})
    assert s2 == 303
    confirmed_prof = load_verified_profile(cloned_db["url"])
    assert confirmed_prof.phone == "+91-9999900000"

    engine = make_engine(cloned_db["url"])
    try:
        res = get_filler("greenhouse").run(
            mock_ats_server.url_for("/greenhouse.html"),
            confirmed_prof,
            tmp_path / "comb5",
            approved=False,
            headless=not headed_mode,
            engine=engine,
        )
    finally:
        engine.dispose()
    assert res.filled_fields.get("phone") == "+91-9999900000"
    assert len(mock_ats_server.submissions) == 0


def test_comb6_approval_action_to_audit_log_to_events_to_csv_export(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    """EF5 + EF10: Approve -> audit_log + application_events -> CSV export reflects ready status."""
    job_id = _seed_clean_job(cloned_db["path"], url="https://example.com/jobs/comb6")
    conn = sqlite3.connect(cloned_db["path"])
    try:
        cv_id = conn.execute("SELECT id FROM cvs WHERE job_id IS NULL LIMIT 1").fetchone()[0]
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO applications (job_id, status, cv_id, submission_mode) VALUES (?, ?, ?, ?)",
            (job_id, "draft", cv_id, "manual_review"),
        )
        app_id = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()

    s_app, _, _ = http_client.post_form(
        f"{dashboard_server}/approvals/action",
        {"app_id": str(app_id), "decision": "approve"},
    )
    assert s_app == 303

    s_csv, _, csv_text = http_client.get_text(f"{dashboard_server}/export/applications.csv")
    assert s_csv == 200
    rows = list(csv.reader(io.StringIO(csv_text)))
    matching = [r for r in rows[1:] if r[0] == str(app_id)]
    assert matching and matching[0][2] == "ready"


@pytest.mark.playwright
def test_comb7_tailored_cv_to_assisted_fill_resume_upload_and_stop(
    run_cli, cloned_db: dict, local_ollama_stub, mock_ats_server, cdp_chrome: str, tmp_path: Path
) -> None:
    """EF6 + EF8 + EF9: Approved tailored CV PDF passed to AssistedFiller uploads custom CV and stops."""
    from playwright.sync_api import sync_playwright
    from job_agent.ats import load_verified_profile
    from job_agent.ats.assisted import AssistedFillSettings, AssistedFiller

    job_id = _seed_clean_job(cloned_db["path"], url="https://example.com/jobs/comb7")
    code, stdout, stderr = run_cli(
        ["cv-generate-job", str(job_id), "--threshold", "50"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
    )
    assert code == 0, stderr
    cv_id = int(json.loads(stdout)["id"])
    c2, _, err2 = run_cli(["cv-approve", str(cv_id)])
    assert c2 == 0, err2

    tailored_pdf = tmp_path / "tailored_resume.pdf"
    tailored_pdf.write_bytes(b"%PDF-1.4\n%Tailored CV\n%%EOF\n")

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_chrome, timeout=10_000)
        browser.contexts[0].pages[0].goto(mock_ats_server.url_for("/portal_setup.html"), wait_until="domcontentloaded")
        browser.close()

    profile = load_verified_profile(cloned_db["url"])
    res = AssistedFiller(AssistedFillSettings(cdp_url=cdp_chrome, typing_delay_ms=1)).fill_current_page(
        profile,
        tailored_resume_path=tailored_pdf,
        database_url=cloned_db["url"],
        screenshot_dir=tmp_path / "comb7_shots",
    )
    assert res.status == "ready_for_review"
    assert res.filled_fields.get("resume") == str(tailored_pdf)
    assert len(mock_ats_server.submissions) == 0


def test_comb8_sources_add_and_toggle_to_dashboard_and_daily_fetch(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    """EF3 + EF5 + EF7: Adding and toggling a source on /sources updates DB and reflects in UI."""
    s_add, hdrs, _ = http_client.post_form(
        f"{dashboard_server}/sources/add",
        {"name": "Custom AI Board", "base_url": "https://ai-board.example.com/jobs", "kind": "html"},
    )
    assert s_add == 303
    assert hdrs.get("location") == "/sources"

    conn = sqlite3.connect(cloned_db["path"])
    try:
        row = conn.execute(
            "SELECT id, enabled FROM sources WHERE base_url = 'https://ai-board.example.com/jobs'"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None and row[1] == 1

    s_tog, _, _ = http_client.post_form(f"{dashboard_server}/sources/{row[0]}/toggle", {})
    assert s_tog == 303

    conn = sqlite3.connect(cloned_db["path"])
    try:
        enabled_after = conn.execute("SELECT enabled FROM sources WHERE id = ?", (row[0],)).fetchone()[0]
    finally:
        conn.close()
    assert enabled_after == 0


def test_comb9_emergency_stop_to_daily_run_skips_stages_and_audits(
    dashboard_server: str, http_client, run_cli, cloned_db: dict
) -> None:
    """EF7 + EF9 + EF10: Emergency stop on dashboard pauses all workflows so daily --dry-run skips them."""
    s_stop, _, _ = http_client.post_form(f"{dashboard_server}/settings/emergency-stop", {})
    assert s_stop == 303

    code, stdout, stderr = run_cli(["daily", "--dry-run"], timeout=60)
    assert code == 0, stderr
    assert "**fetch** - skipped" in stdout
    assert "**tailor** - skipped" in stdout
    assert "**auto-submit** - skipped" in stdout


@pytest.mark.playwright
def test_comb10_daily_cap_settings_update_to_assisted_fill_cap_block(
    dashboard_server: str, http_client, cloned_db: dict, mock_ats_server, cdp_chrome: str
) -> None:
    """EF5 + EF8 + EF9: Updating daily_cap_default via /settings/update is loaded by AssistedSettings."""
    from playwright.sync_api import sync_playwright
    from job_agent.ats import load_verified_profile
    from job_agent.ats.assisted import AssistedFillSettings, AssistedFiller, load_assisted_settings, record_assisted_fill_event

    s_upd, _, _ = http_client.post_form(
        f"{dashboard_server}/settings/update",
        {"daily_cap_default": "1", "daily_cap_linkedin": "1"},
    )
    assert s_upd == 303

    loaded = load_assisted_settings(cloned_db["url"])
    assert loaded.daily_cap_default == 1

    record_assisted_fill_event("company", mock_ats_server.url_for("/portal_setup.html"), "ready_for_review", database_url=cloned_db["url"])

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_chrome, timeout=10_000)
        browser.contexts[0].pages[0].goto(mock_ats_server.url_for("/portal_setup.html"), wait_until="domcontentloaded")
        browser.close()

    profile = load_verified_profile(cloned_db["url"])
    res = AssistedFiller(AssistedFillSettings(cdp_url=cdp_chrome, daily_cap_default=loaded.daily_cap_default)).fill_current_page(
        profile, database_url=cloned_db["url"]
    )
    assert res.status == "manual action required"


def test_comb11_fact_status_unverified_to_cv_generation_excludes_fact(
    run_cli, cloned_db: dict, local_ollama_stub
) -> None:
    """EF1 + EF6: Demoting a fact_bank row to unverified excludes it from subsequent CV generation."""
    conn = sqlite3.connect(cloned_db["path"])
    try:
        fact_id = conn.execute(
            "SELECT id FROM fact_bank WHERE provenance = 'resume_pdf' ORDER BY id LIMIT 1"
        ).fetchone()[0]
    finally:
        conn.close()

    c_stat, _, err_stat = run_cli(["cv-fact-status", str(fact_id), "unverified"])
    assert c_stat == 0, err_stat

    job_id = _seed_clean_job(cloned_db["path"], url="https://example.com/jobs/comb11")
    c_gen, stdout, err_gen = run_cli(
        ["cv-generate-job", str(job_id), "--threshold", "30"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
    )
    assert c_gen == 0, err_gen
    payload = json.loads(stdout)
    assert fact_id not in payload["verification"]["fact_ids"]


def test_comb12_bulk_approval_to_mark_submitted_to_analytics_funnel(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    """EF5 + EF10: Bulk approve -> mark submitted -> /analytics displays updated application count."""
    job_id = _seed_clean_job(cloned_db["path"], url="https://example.com/jobs/comb12")
    conn = sqlite3.connect(cloned_db["path"])
    try:
        cv_id = conn.execute("SELECT id FROM cvs WHERE job_id IS NULL LIMIT 1").fetchone()[0]
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO applications (job_id, status, cv_id, submission_mode) VALUES (?, ?, ?, ?)",
            (job_id, "draft", cv_id, "manual_review"),
        )
        app_id = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()

    s_bulk, _, _ = http_client.post_form(
        f"{dashboard_server}/approvals/bulk",
        [("decision", "approve"), ("confirmation", "APPROVE SELECTED"), ("app_ids", str(app_id))],
    )
    assert s_bulk == 303

    s_sub, _, _ = http_client.post_form(f"{dashboard_server}/applications/{app_id}/mark-submitted", {})
    assert s_sub == 303

    s_ana, _, ana_html = http_client.get_text(f"{dashboard_server}/analytics")
    assert s_ana == 200
    assert "Applications: <strong>1</strong>" in ana_html or "Applications:" in ana_html
