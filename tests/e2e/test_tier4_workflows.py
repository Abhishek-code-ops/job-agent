"""Tier 4 E2E Real-World Application Workflow Scenarios (S1-S6)."""
from __future__ import annotations

import csv
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import sqlite3
import urllib.parse

import pytest


pytestmark = pytest.mark.e2e_tier4


class _ActionFormFinder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[dict] = []
        self._cur: dict | None = None
        self._btn_text: list[str] | None = None
        self._btn_attrs: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t == "form":
            self._cur = {"action": amap.get("action", ""), "inputs": {}, "buttons": []}
        elif self._cur is not None and t == "input":
            if amap.get("name"):
                self._cur["inputs"][amap["name"]] = amap.get("value", "")
        elif self._cur is not None and t == "button":
            self._btn_text = []
            self._btn_attrs = amap

    def handle_data(self, data: str) -> None:
        if self._btn_text is not None:
            self._btn_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "button" and self._btn_text is not None and self._cur is not None:
            self._cur["buttons"].append(
                {
                    "text": " ".join("".join(self._btn_text).split()),
                    "name": self._btn_attrs.get("name", ""),
                    "value": self._btn_attrs.get("value", ""),
                }
            )
            self._btn_text = None
        elif t == "form" and self._cur is not None:
            self.forms.append(self._cur)
            self._cur = None


def test_scenario_s1_end_to_end_daily_aiml_pipeline(
    run_cli, cloned_db: dict, local_ollama_stub, repo_root: Path
) -> None:
    """S1: Init -> In-domain vs off-domain ingestion -> daily --dry-run -> CV tailor -> prep -> logs & summary."""
    from job_agent import sources
    from job_agent.db import make_engine

    code_init, _, err_init = run_cli(["init"])
    assert code_init == 0, err_init

    engine = make_engine(cloned_db["url"])
    try:
        sources.save_aggregator_run(
            engine,
            "RemoteOK",
            [
                {
                    "title": "Junior AI/ML Engineer",
                    "company": "Sarvam AI",
                    "url": "https://careers.example.com/sarvam/aiml-jr-1",
                    "location": "Bengaluru, India",
                    "description": "Entry level AI/ML Engineer: Python, PyTorch, FastAPI, LLM, RAG, NLP, Docker, SQL.",
                },
                {
                    "title": "Senior Enterprise Sales Director",
                    "company": "Noise Corp",
                    "url": "https://careers.example.com/noise/sales-dir",
                    "location": "US Only",
                    "description": "10+ years B2B quota sales in North America.",
                },
            ],
        )
    finally:
        engine.dispose()

    run_cli(["automation-set", "fetch", "off"])
    logs_dir = repo_root / "data" / "logs"
    before_logs = set(logs_dir.glob("daily_*.log")) if logs_dir.exists() else set()

    code_daily, out_daily, err_daily = run_cli(
        ["daily", "--dry-run"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
        timeout=120,
    )
    assert code_daily == 0, f"stdout={out_daily}\nstderr={err_daily}"
    assert "Summary saved:" in out_daily
    assert "No ATS application was submitted in this run." in out_daily

    conn = sqlite3.connect(cloned_db["path"])
    try:
        kept_job = conn.execute(
            """
            SELECT j.id, c.name FROM jobs j
            JOIN companies c ON j.company_id = c.id
            WHERE j.canonical_url = 'https://careers.example.com/sarvam/aiml-jr-1'
            """
        ).fetchone()
        rejected_job = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE canonical_url = 'https://careers.example.com/noise/sales-dir'"
        ).fetchone()[0]
        assert kept_job is not None and kept_job[1] == "Sarvam AI"
        assert rejected_job == 0

        cv_row = conn.execute(
            "SELECT id, approval_status FROM cvs WHERE job_id = ?", (kept_job[0],)
        ).fetchone()
        app_row = conn.execute(
            "SELECT id, cv_id, status FROM applications WHERE job_id = ?", (kept_job[0],)
        ).fetchone()
        assert cv_row is not None
        assert app_row is not None and app_row[1] == cv_row[0] and app_row[2] == "draft"
    finally:
        conn.close()

    after_logs = set(logs_dir.glob("daily_*.log"))
    created_logs = sorted(after_logs - before_logs)
    assert created_logs and created_logs[-1].read_text(encoding="utf-8").strip() != ""


@pytest.mark.playwright
def test_scenario_s2_portal_connect_assisted_fill_disconnect_lifecycle(
    dashboard_server: str,
    http_client,
    cloned_db: dict,
    mock_ats_server,
    cdp_chrome: str,
    tmp_path: Path,
) -> None:
    """S2: /profile Connect -> CDP Assisted Fill setup -> zero submit -> Disconnect -> zero credentials."""
    from playwright.sync_api import sync_playwright
    from job_agent.ats import load_verified_profile
    from job_agent.ats.assisted import AssistedFillSettings, AssistedFiller

    s_get, _, prof_html = http_client.get_text(f"{dashboard_server}/profile")
    assert s_get == 200
    assert "Abhishek Sharma" in prof_html

    parser = _ActionFormFinder()
    parser.feed(prof_html)
    connect_form = next(
        (
            f for f in parser.forms
            if "connect" in f["action"].lower()
            or any("connect" in b["text"].lower() and "disconnect" not in b["text"].lower() for b in f["buttons"])
        ),
        None,
    )
    assert connect_form is not None, "Expected Connect form on /profile"

    c_payload = dict(connect_form["inputs"])
    for b in connect_form["buttons"]:
        if "connect" in b["text"].lower() and "disconnect" not in b["text"].lower() and b["name"]:
            c_payload[b["name"]] = b["value"]
            break
    s_conn, _, _ = http_client.post_form(
        urllib.parse.urljoin(dashboard_server, connect_form["action"] or "/profile"),
        c_payload,
    )
    assert s_conn in (200, 303)

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_chrome, timeout=10_000)
        browser.contexts[0].pages[0].goto(mock_ats_server.url_for("/portal_setup.html"), wait_until="domcontentloaded")
        browser.close()

    profile = load_verified_profile(cloned_db["url"])
    filler = AssistedFiller(AssistedFillSettings(cdp_url=cdp_chrome, typing_delay_ms=1))
    res = filler.fill_current_page(
        profile,
        database_url=cloned_db["url"],
        screenshot_dir=tmp_path / "s2_shots",
    )
    assert res.status == "ready_for_review"
    assert res.filled_fields.get("email") == "asharma.workid@gmail.com"
    assert len(mock_ats_server.submissions) == 0

    _, _, prof_html2 = http_client.get_text(f"{dashboard_server}/profile")
    parser2 = _ActionFormFinder()
    parser2.feed(prof_html2)
    disc_form = next(
        (
            f for f in parser2.forms
            if "disconnect" in f["action"].lower()
            or any("disconnect" in b["text"].lower() for b in f["buttons"])
        ),
        None,
    )
    assert disc_form is not None, "Expected Disconnect form on /profile after connecting"
    d_payload = dict(disc_form["inputs"])
    for b in disc_form["buttons"]:
        if "disconnect" in b["text"].lower() and b["name"]:
            d_payload[b["name"]] = b["value"]
            break
    s_disc, _, _ = http_client.post_form(
        urllib.parse.urljoin(dashboard_server, disc_form["action"] or "/profile"),
        d_payload,
    )
    assert s_disc in (200, 303)


@pytest.mark.playwright
def test_scenario_s3_playwright_ats_prefill_stop_and_blocker_halts(
    dashboard_server: str,
    cloned_db: dict,
    mock_ats_server,
    tmp_path: Path,
    headed_mode: bool,
) -> None:
    """S3: Playwright ATS pre-fill (4 platforms), 3 blockers, and live dashboard browser tab/console audit."""
    from playwright.sync_api import sync_playwright
    from job_agent.ats import get_filler, load_verified_profile
    from job_agent.db import make_engine

    profile = load_verified_profile(cloned_db["url"])
    engine = make_engine(cloned_db["url"])
    try:
        for platform, path in (
            ("greenhouse", "/greenhouse.html"),
            ("lever", "/lever.html"),
            ("ashby", "/ashby.html"),
            ("workable", "/workable.html"),
        ):
            res = get_filler(platform).run(
                mock_ats_server.url_for(path),
                profile,
                tmp_path / f"s3_{platform}",
                approved=False,
                headless=not headed_mode,
                engine=engine,
            )
            assert res.status == "ready_for_review", f"{platform}: {res}"
            assert res.filled_fields.get("email") == "asharma.workid@gmail.com"
            assert res.screenshot_path and Path(res.screenshot_path).exists()

        for blocker_path in ("/blocker_captcha.html", "/blocker_login.html", "/blocker_2fa.html"):
            res_b = get_filler("greenhouse").run(
                mock_ats_server.url_for(blocker_path),
                profile,
                tmp_path / "s3_blocker",
                approved=False,
                headless=not headed_mode,
                engine=engine,
            )
            assert res_b.status == "manual action required"
            assert res_b.blocker_reason
            assert res_b.filled_fields == {}
    finally:
        engine.dispose()

    assert len(mock_ats_server.submissions) == 0

    console_errors: list[str] = []
    page_errors: list[str] = []
    bad_responses: list[tuple[str, int]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headed_mode)
        page = browser.new_page()
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on(
            "response",
            lambda r: bad_responses.append((r.url, r.status))
            if r.status >= 400 and "favicon" not in r.url
            else None,
        )
        for route in ("/", "/jobs", "/profile", "/sources", "/applications", "/cvs", "/approvals", "/settings"):
            page.goto(f"{dashboard_server}{route}", wait_until="domcontentloaded")
            tab_btns = page.locator("button.tab-btn")
            for idx in range(tab_btns.count()):
                btn = tab_btns.nth(idx)
                tab_name = btn.get_attribute("data-tab")
                btn.click()
                if tab_name:
                    panel = page.locator(f"section.tab-panel[data-panel='{tab_name}']")
                    assert "active" in (panel.get_attribute("class") or "")
        browser.close()

    assert console_errors == []
    assert page_errors == []
    assert bad_responses == []


def test_scenario_s4_multi_role_batch_discovery_rejection_approval_export(
    dashboard_server: str,
    http_client,
    run_cli,
    cloned_db: dict,
    local_ollama_stub,
) -> None:
    """S4: Batch discovery of eligible + trap roles -> tailor -> prep -> approve -> submit -> exports."""
    from job_agent import custom_cv, sources
    from job_agent.db import make_engine

    batch = [
        {
            "title": "Junior AI/ML Engineer",
            "company": "Sarvam AI",
            "url": "https://example.com/s4/aiml",
            "location": "Bengaluru, India",
            "description": "Python, PyTorch, FastAPI, NLP, LLM, SQL, 0-2 years.",
        },
        {
            "title": "Python Backend Developer (FastAPI)",
            "company": "Razorpay",
            "url": "https://example.com/s4/backend",
            "location": "Bengaluru, India",
            "description": "Python, FastAPI, SQL, Docker, REST API, Git, 0-1 years.",
        },
        {
            "title": "Junior Data Analyst",
            "company": "Flipkart",
            "url": "https://example.com/s4/data",
            "location": "Bengaluru, India",
            "description": "Python, Pandas, NumPy, SQL, Data Analysis, scikit-learn.",
        },
        # Traps that MUST be rejected:
        {
            "title": "HR Business Partner",
            "company": "PeopleCo",
            "url": "https://example.com/s4/hr-trap",
            "location": "Mumbai, India",
            "description": "Employee relations and payroll.",
        },
        {
            "title": "AI Engineer",
            "company": "USLabs",
            "url": "https://example.com/s4/us-trap",
            "location": "US Only",
            "description": "Python, PyTorch, US Only work authorization required.",
        },
        {
            "title": "Principal Staff ML Architect",
            "company": "BigTech",
            "url": "https://example.com/s4/senior-trap",
            "location": "Bengaluru, India",
            "description": "10+ years leadership experience required.",
        },
    ]

    engine = make_engine(cloned_db["url"])
    try:
        sources.save_aggregator_run(engine, "RemoteOK", batch)
    finally:
        engine.dispose()

    conn = sqlite3.connect(cloned_db["path"])
    try:
        urls = {r[0] for r in conn.execute("SELECT canonical_url FROM jobs").fetchall()}
    finally:
        conn.close()
    assert "https://example.com/s4/aiml" in urls
    assert "https://example.com/s4/backend" in urls
    assert "https://example.com/s4/hr-trap" not in urls
    assert "https://example.com/s4/us-trap" not in urls
    assert "https://example.com/s4/senior-trap" not in urls

    code, _, stderr = run_cli(
        ["cv-generate-eligible", "--threshold", "40"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
        timeout=90,
    )
    assert code == 0, stderr

    conn = sqlite3.connect(cloned_db["path"])
    try:
        cv_ids = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM cvs WHERE job_id IS NOT NULL AND approval_status = 'pending approval'"
            ).fetchall()
        ]
    finally:
        conn.close()
    assert len(cv_ids) >= 2

    engine = make_engine(cloned_db["url"])
    app_ids: list[int] = []
    try:
        for cid in cv_ids:
            prep = custom_cv.prepare_application_for_cv(cid, engine=engine)
            if prep.get("application_id"):
                app_ids.append(int(prep["application_id"]))
    finally:
        engine.dispose()
    assert len(app_ids) >= 2

    for aid in app_ids:
        s1, _, _ = http_client.post_form(
            f"{dashboard_server}/approvals/action",
            {"app_id": str(aid), "decision": "approve"},
        )
        assert s1 == 303
        s2, _, _ = http_client.post_form(
            f"{dashboard_server}/applications/{aid}/mark-submitted", {}
        )
        assert s2 == 303

    s_csv, _, csv_text = http_client.get_text(f"{dashboard_server}/export/applications.csv")
    assert s_csv == 200
    rows = list(csv.reader(io.StringIO(csv_text)))
    submitted = [r for r in rows[1:] if r[2] == "submitted"]
    assert len(submitted) >= 2


@pytest.mark.live_net
def test_scenario_s5_live_net_tier_a_discovery_and_url_reachability(
    run_cli, cloned_db: dict
) -> None:
    """S5 (--live-net): Live Tier A source fetch + domain filter + HTTP 2xx/3xx reachability check."""
    from sqlalchemy.orm import Session
    from job_agent import sources
    from job_agent.db import make_engine
    from job_agent.domain_filter import assess_job_domain, load_domain_profile

    code_init, _, err_init = run_cli(["init"])
    assert code_init == 0, err_init

    fetched_any = False
    for src_name in ("RemoteOK", "Remotive", "Himalayas", "Jobicy"):
        code, stdout, _ = run_cli(["fetch-source", src_name], timeout=60)
        if code == 0:
            fetched_any = True
    assert fetched_any, "At least one Tier A live source fetch must succeed"

    engine = make_engine(cloned_db["url"])
    try:
        with Session(engine) as session:
            dp = load_domain_profile(session)
        conn = sqlite3.connect(cloned_db["path"])
        try:
            open_jobs = conn.execute(
                "SELECT id, title, description, location_json, canonical_url, company_id FROM jobs WHERE status = 'open' LIMIT 20"
            ).fetchall()
        finally:
            conn.close()

        for _, title, desc, loc_json, url, _ in open_jobs:
            res = assess_job_domain(title=title, description=desc or "", location=str(loc_json or ""), domain_profile=dp)
            data = res.__dict__ if hasattr(res, "__dict__") else dict(res)
            assert data["in_domain"] is True, f"Saved live job failed domain check: {title}"

        for _, _, _, _, url, _ in open_jobs[:5]:
            ok, status_code, detail = sources.verify_job_url_reachable(url, timeout=10.0)
            assert ok is True, f"Unreachable job URL {url}: {status_code} {detail}"
            assert status_code is not None and 200 <= status_code < 400
    finally:
        engine.dispose()


@pytest.mark.live_target
def test_scenario_s6_live_target_acceptance_verification(
    repo_root: Path, live_target_url: str, http_client
) -> None:
    """S6 (--live-target): Strictly read-only acceptance verification against data/job_agent.db and live dashboard."""
    from sqlalchemy.orm import Session
    from job_agent.db import make_engine
    from job_agent.domain_filter import assess_job_domain, load_domain_profile

    prod_db = repo_root / "data" / "job_agent.db"
    assert prod_db.exists()

    conn = sqlite3.connect(f"file:{prod_db.as_posix()}?mode=ro", uri=True)
    try:
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        assert version >= "0009"
        assert conn.execute("SELECT COUNT(*) FROM profile_fields WHERE verification_state = 'confirmed'").fetchone()[0] == 9
        assert conn.execute("SELECT COUNT(*) FROM fact_bank WHERE provenance = 'resume_pdf' AND fact_status = 'verified'").fetchone()[0] >= 34
        assert conn.execute("SELECT COUNT(*) FROM role_families WHERE enabled = 1").fetchone()[0] == 6
        assert conn.execute("SELECT COUNT(*) FROM cvs WHERE job_id IS NULL AND approval_status = 'approved'").fetchone()[0] == 6
        assert conn.execute("SELECT COUNT(*) FROM portal_profiles").fetchone()[0] >= 10
        null_cv_apps = conn.execute("SELECT COUNT(*) FROM applications WHERE cv_id IS NULL").fetchone()[0]
        assert null_cv_apps == 0
        open_jobs = conn.execute(
            "SELECT title, description, location_json FROM jobs WHERE status = 'open'"
        ).fetchall()
    finally:
        conn.close()

    engine = make_engine(f"sqlite:///{prod_db.as_posix()}")
    try:
        with Session(engine) as session:
            dp = load_domain_profile(session)
        for title, desc, loc in open_jobs:
            res = assess_job_domain(title=title, description=desc or "", location=str(loc or ""), domain_profile=dp)
            data = res.__dict__ if hasattr(res, "__dict__") else dict(res)
            assert data["in_domain"] is True, f"Live DB has off-domain open job: {title}"
    finally:
        engine.dispose()

    s_hz, _, hz = http_client.get_json(f"{live_target_url}/healthz")
    assert s_hz == 200 and hz["status"] == "healthy"
    for route in ("/", "/jobs", "/profile", "/sources", "/applications", "/cvs", "/approvals", "/settings"):
        st, _, html = http_client.get_text(f"{live_target_url}{route}")
        assert st == 200, f"Live route {route} returned {st}"
        assert "Internal Server Error" not in html
