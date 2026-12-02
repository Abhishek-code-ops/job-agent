"""Tier 1 E2E Feature Coverage (50 happy-path opaque-box tests across EF1-EF10)."""
from __future__ import annotations

from html.parser import HTMLParser
import json
from pathlib import Path
import sqlite3
import urllib.parse

import pytest


pytestmark = pytest.mark.e2e_tier1


class _FormParser(HTMLParser):
    """Minimal HTML form extractor for opaque-box dashboard form assertions."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[dict] = []
        self._current: dict | None = None
        self._in_button = False
        self._btn_text: list[str] = []
        self._btn_attrs: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t == "form":
            self._current = {
                "action": attr_map.get("action", ""),
                "method": attr_map.get("method", "get").lower(),
                "inputs": {},
                "buttons": [],
            }
        elif self._current is not None and t == "input":
            name = attr_map.get("name")
            if name:
                self._current["inputs"][name] = attr_map.get("value", "")
        elif self._current is not None and t == "button":
            self._in_button = True
            self._btn_text = []
            self._btn_attrs = attr_map

    def handle_data(self, data: str) -> None:
        if self._in_button:
            self._btn_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "button" and self._in_button and self._current is not None:
            self._current["buttons"].append(
                {
                    "text": " ".join("".join(self._btn_text).split()),
                    "name": self._btn_attrs.get("name", ""),
                    "value": self._btn_attrs.get("value", ""),
                }
            )
            self._in_button = False
        elif t == "form" and self._current is not None:
            self.forms.append(self._current)
            self._current = None


def _parse_forms(html: str) -> list[dict]:
    parser = _FormParser()
    parser.feed(html)
    return parser.forms


def _seed_in_domain_job(
    db_path: Path,
    *,
    title: str = "Junior AI/ML Engineer",
    company_name: str = "Sarvam AI",
    url: str = "https://careers.example.com/jobs/aiml-fresher-1",
    description: str = "Entry-level AI/ML role in Bengaluru, India. Skills: Python, PyTorch, FastAPI, LLM, RAG, NLP, Docker, SQL.",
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
                f"ext-{company_id}-{abs(hash(url)) % 100000}",
                title,
                url,
                json.dumps({"display": "Bengaluru, India", "country": "India", "city": "Bengaluru"}),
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


# =============================================================================
# EF1: Baseline Identity Preservation & Polluted Data Purge (5 tests)
# =============================================================================


def test_ef1_baseline_profile_fields_preserved(cloned_db: dict) -> None:
    conn = sqlite3.connect(cloned_db["path"])
    try:
        rows = conn.execute(
            "SELECT field_key, value_json, verification_state FROM profile_fields ORDER BY id"
        ).fetchall()
    finally:
        conn.close()

    confirmed = {k: json.loads(v) if isinstance(v, str) else v for k, v, st in rows if st == "confirmed"}
    assert len(confirmed) == 9
    assert confirmed["full_name"] == "Abhishek Sharma"
    assert confirmed["email"] == "asharma.workid@gmail.com"
    assert confirmed["location"] == "Faridabad, Haryana, India"
    assert int(confirmed["graduation_year"]) == 2026


def test_ef1_baseline_fact_bank_preserved(cloned_db: dict) -> None:
    conn = sqlite3.connect(cloned_db["path"])
    try:
        counts = conn.execute(
            """
            SELECT provenance, COUNT(*)
            FROM fact_bank
            WHERE fact_status = 'verified' AND verification_state = 'confirmed'
            GROUP BY provenance
            """
        ).fetchall()
    finally:
        conn.close()

    by_prov = dict(counts)
    assert by_prov.get("resume_pdf", 0) >= 34
    assert by_prov.get("confirmed_profile", 0) >= 9


def test_ef1_baseline_role_families_and_base_cvs_preserved(cloned_db: dict) -> None:
    conn = sqlite3.connect(cloned_db["path"])
    try:
        families = conn.execute("SELECT COUNT(*) FROM role_families WHERE enabled = 1").fetchone()[0]
        base_cvs = conn.execute(
            "SELECT COUNT(*) FROM cvs WHERE job_id IS NULL AND approval_status = 'approved'"
        ).fetchone()[0]
        docs = conn.execute("SELECT COUNT(*) FROM documents WHERE id <= 13").fetchone()[0]
    finally:
        conn.close()

    assert families == 6
    assert base_cvs == 6
    assert docs == 13


def test_ef1_polluted_arbeitnow_jobs_and_stale_drafts_purged(cloned_db: dict) -> None:
    conn = sqlite3.connect(cloned_db["path"])
    try:
        arbeitnow_jobs = conn.execute(
            """
            SELECT COUNT(*) FROM jobs j
            JOIN sources s ON j.source_id = s.id
            WHERE lower(s.name) LIKE '%arbeitnow%'
            """
        ).fetchone()[0]
        stale_null_cv_apps = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE cv_id IS NULL"
        ).fetchone()[0]
        stale_job_cvs = conn.execute(
            "SELECT COUNT(*) FROM cvs WHERE job_id IS NOT NULL AND job_id NOT IN (SELECT id FROM jobs)"
        ).fetchone()[0]
    finally:
        conn.close()

    assert arbeitnow_jobs == 0, "Pre-M1 polluted Arbeitnow jobs must be purged"
    assert stale_null_cv_apps == 0, "Stale applications with cv_id IS NULL must be purged"
    assert stale_job_cvs == 0, "Orphaned job CVs must be purged"


def test_ef1_cli_init_upgrades_to_0009_and_preserves_identity(run_cli, cloned_db: dict) -> None:
    code, stdout, stderr = run_cli(["init"])
    assert code == 0, f"stderr={stderr}"
    assert "Database initialized" in stdout

    conn = sqlite3.connect(cloned_db["path"])
    try:
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        profile_cnt = conn.execute(
            "SELECT COUNT(*) FROM profile_fields WHERE verification_state = 'confirmed'"
        ).fetchone()[0]
        base_cv_cnt = conn.execute(
            "SELECT COUNT(*) FROM cvs WHERE job_id IS NULL AND approval_status = 'approved'"
        ).fetchone()[0]
    finally:
        conn.close()

    assert version >= "0009"
    assert profile_cnt == 9
    assert base_cv_cnt == 6


# =============================================================================
# EF2: Profile-Derived Domain, Location & Seniority Filtering (5 tests)
# =============================================================================


def test_ef2_domain_profile_loads_confirmed_profile_and_verified_facts(cloned_db: dict) -> None:
    from sqlalchemy.orm import Session
    from job_agent.db import make_engine
    from job_agent.domain_filter import load_domain_profile

    engine = make_engine(cloned_db["url"])
    try:
        with Session(engine) as session:
            profile = load_domain_profile(session)
        assert profile is not None
    finally:
        engine.dispose()


def test_ef2_in_domain_india_entry_aiml_engineer_accepted(cloned_db: dict) -> None:
    from sqlalchemy.orm import Session
    from job_agent.db import make_engine
    from job_agent.domain_filter import assess_job_domain, load_domain_profile

    engine = make_engine(cloned_db["url"])
    try:
        with Session(engine) as session:
            dp = load_domain_profile(session)
        res = assess_job_domain(
            title="Junior AI/ML Engineer",
            description="Build Python, PyTorch, FastAPI, and NLP models. 0-1 years experience.",
            location="Bengaluru, India",
            company="Sarvam AI",
            domain_profile=dp,
        )
        data = res.__dict__ if hasattr(res, "__dict__") else dict(res)
        assert data["in_domain"] is True
        assert data["location_eligible"] is True
        assert data["seniority_eligible"] is True
        assert data["role_family"] is not None
        assert data["score"] > 0
    finally:
        engine.dispose()


def test_ef2_genai_llm_unrestricted_remote_fresher_accepted(cloned_db: dict) -> None:
    from sqlalchemy.orm import Session
    from job_agent.db import make_engine
    from job_agent.domain_filter import assess_job_domain, load_domain_profile

    engine = make_engine(cloned_db["url"])
    try:
        with Session(engine) as session:
            dp = load_domain_profile(session)
        res = assess_job_domain(
            title="Generative AI / LLM Engineer (Fresher)",
            description="RAG pipelines using LangChain, Ollama, Python, and vector databases.",
            location="Remote - Worldwide",
            company="AI Startup",
            domain_profile=dp,
        )
        data = res.__dict__ if hasattr(res, "__dict__") else dict(res)
        assert data["in_domain"] is True
        assert data["location_eligible"] is True
        assert data["seniority_eligible"] is True
    finally:
        engine.dispose()


def test_ef2_python_fastapi_backend_india_accepted(cloned_db: dict) -> None:
    from sqlalchemy.orm import Session
    from job_agent.db import make_engine
    from job_agent.domain_filter import assess_job_domain, load_domain_profile

    engine = make_engine(cloned_db["url"])
    try:
        with Session(engine) as session:
            dp = load_domain_profile(session)
        res = assess_job_domain(
            title="Python Backend Developer (FastAPI)",
            description="REST APIs in FastAPI, SQLite, PostgreSQL, Docker. 0-2 years experience.",
            location="Hyderabad, India",
            company="Razorpay",
            domain_profile=dp,
        )
        data = res.__dict__ if hasattr(res, "__dict__") else dict(res)
        assert data["in_domain"] is True
        assert data["location_eligible"] is True
        assert data["seniority_eligible"] is True
    finally:
        engine.dispose()


def test_ef2_nlp_mlops_data_scientist_roles_mapped_to_families(cloned_db: dict) -> None:
    from sqlalchemy.orm import Session
    from job_agent.db import make_engine
    from job_agent.domain_filter import assess_job_domain, load_domain_profile

    engine = make_engine(cloned_db["url"])
    try:
        with Session(engine) as session:
            dp = load_domain_profile(session)
        for title, desc in (
            ("NLP Engineer Intern", "spaCy, Transformers, Hugging Face, Python"),
            ("MLOps Engineer (Entry Level)", "Docker, MLflow, CI/CD, Python model deployment"),
            ("Data Analyst / Junior Data Scientist", "Python, Pandas, NumPy, SQL, scikit-learn"),
        ):
            res = assess_job_domain(
                title=title,
                description=desc,
                location="Remote, India",
                domain_profile=dp,
            )
            data = res.__dict__ if hasattr(res, "__dict__") else dict(res)
            assert data["in_domain"] is True, f"Expected {title} to be in_domain"
            assert data["role_family"], f"Expected non-empty role_family for {title}"
    finally:
        engine.dispose()


# =============================================================================
# EF3: Live Tier A Job Discovery, URL Reachability & Company Linking (5 tests)
# =============================================================================


def test_ef3_sources_registry_clean_without_shadowing_browser_rows(run_cli, cloned_db: dict) -> None:
    code, stdout, stderr = run_cli(["sources"])
    assert code == 0, f"stderr={stderr}"
    rows = json.loads(stdout)
    assert isinstance(rows, list) and len(rows) > 0

    conn = sqlite3.connect(cloned_db["path"])
    try:
        stale_browser = conn.execute(
            "SELECT name, base_url FROM sources WHERE id IN (11, 12, 13, 14) AND method = 'browser'"
        ).fetchall()
    finally:
        conn.close()
    assert stale_browser == [], f"Stale shadowing browser rows still present: {stale_browser}"


def test_ef3_seed_curated_sources_idempotent_and_registers_tier_a(cloned_db: dict) -> None:
    from job_agent.db import make_engine
    from job_agent import sources

    engine = make_engine(cloned_db["url"])
    try:
        sources.seed_public_sources(engine)
        sources.seed_curated_sources(engine)
        count_first = len(sources.list_source_registry(engine))
        sources.seed_public_sources(engine)
        sources.seed_curated_sources(engine)
        count_second = len(sources.list_source_registry(engine))
        assert count_first == count_second
        names = " ".join(r["name"].lower() for r in sources.list_source_registry(engine))
        assert any(k in names for k in ("greenhouse", "ashby", "lever", "aishala", "job.careers"))
    finally:
        engine.dispose()


def test_ef3_save_aggregator_run_hackernews_alias_and_company_linking(cloned_db: dict) -> None:
    from job_agent.db import make_engine
    from job_agent import sources

    engine = make_engine(cloned_db["url"])
    try:
        res = sources.save_aggregator_run(
            engine,
            "HackerNews",
            [
                {
                    "title": "Junior AI/ML Engineer",
                    "company": "Sarvam AI",
                    "url": "https://news.ycombinator.com/item?id=9990001",
                    "location": "Bengaluru, India",
                    "description": "Entry level Python, PyTorch, LLM, RAG role.",
                }
            ],
        )
        assert res["jobs_found"] >= 1
    finally:
        engine.dispose()

    conn = sqlite3.connect(cloned_db["path"])
    try:
        row = conn.execute(
            """
            SELECT j.title, c.name
            FROM jobs j
            JOIN companies c ON j.company_id = c.id
            WHERE j.canonical_url = ?
            """,
            ("https://news.ycombinator.com/item?id=9990001",),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    assert row[1] == "Sarvam AI"


def test_ef3_save_aggregator_run_deduplicates_identical_job_urls(cloned_db: dict) -> None:
    from job_agent.db import make_engine
    from job_agent import sources

    job = {
        "title": "Python FastAPI AI Engineer",
        "company": "Meesho",
        "url": "https://careers.example.org/meesho/ai-101",
        "location": "Bengaluru, India",
        "description": "Python, FastAPI, NLP, Machine Learning, 0-2 years.",
    }
    engine = make_engine(cloned_db["url"])
    try:
        sources.save_aggregator_run(engine, "RemoteOK", [job])
        second = sources.save_aggregator_run(engine, "RemoteOK", [job])
        assert second["duplicates"] >= 1
    finally:
        engine.dispose()


def test_ef3_verify_job_url_reachable_returns_status_tuple() -> None:
    from job_agent import sources

    fn = getattr(sources, "verify_job_url_reachable")
    ok, status_code, detail = fn("not-a-valid-url", timeout=2.0)
    assert ok is False
    assert status_code is None or isinstance(status_code, int)
    assert isinstance(detail, str)


# =============================================================================
# EF4: Job-Site Profile Registry & Connect/Disconnect Persistence (5 tests)
# =============================================================================


def test_ef4_portal_profiles_table_exists_with_r1_portals(run_cli, cloned_db: dict) -> None:
    code, _, stderr = run_cli(["init"])
    assert code == 0, stderr

    conn = sqlite3.connect(cloned_db["path"])
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(portal_profiles)").fetchall()}
        expected_cols = {
            "id", "site_key", "display_name", "category", "tier",
            "portal_url", "profile_setup_url", "connection_state",
        }
        assert expected_cols.issubset(cols), f"Missing portal_profiles columns: {expected_cols - cols}"
        keys = {r[0] for r in conn.execute("SELECT site_key FROM portal_profiles").fetchall()}
    finally:
        conn.close()

    for required_key in ("linkedin", "naukri", "internshala", "wellfound"):
        assert any(required_key in k.lower() for k in keys), f"Missing R1 portal {required_key} in {keys}"


def test_ef4_profile_page_in_nav_and_renders_portals_resume_and_fields(dashboard_server: str, http_client) -> None:
    status_root, _, root_html = http_client.get_text(f"{dashboard_server}/")
    assert status_root == 200
    assert 'href="/profile"' in root_html or "href='/profile'" in root_html

    status_prof, _, prof_html = http_client.get_text(f"{dashboard_server}/profile")
    assert status_prof == 200
    assert "Abhishek Sharma" in prof_html
    assert "LinkedIn" in prof_html
    assert "Naukri" in prof_html
    assert "resume" in prof_html.lower()


def test_ef4_portal_connect_action_persists_connected_state(dashboard_server: str, http_client, cloned_db: dict) -> None:
    _, _, html = http_client.get_text(f"{dashboard_server}/profile")
    forms = _parse_forms(html)
    connect_form = next(
        (
            f for f in forms
            if "connect" in f["action"].lower()
            or any("connect" in b["text"].lower() and "disconnect" not in b["text"].lower() for b in f["buttons"])
        ),
        None,
    )
    assert connect_form is not None, "No portal Connect form found on /profile"

    payload = dict(connect_form["inputs"])
    for b in connect_form["buttons"]:
        if "connect" in b["text"].lower() and "disconnect" not in b["text"].lower() and b["name"]:
            payload[b["name"]] = b["value"]
            break

    action_url = urllib.parse.urljoin(dashboard_server, connect_form["action"] or "/profile")
    post_status, _, _ = http_client.post_form(action_url, payload, follow_redirects=False)
    assert post_status in (200, 303)

    conn = sqlite3.connect(cloned_db["path"])
    try:
        connected = conn.execute(
            "SELECT site_key, connection_state FROM portal_profiles WHERE connection_state IN ('connected', 'setup_opened')"
        ).fetchall()
    finally:
        conn.close()
    assert len(connected) >= 1


def test_ef4_portal_disconnect_action_persists_disconnected_state(dashboard_server: str, http_client, cloned_db: dict) -> None:
    conn = sqlite3.connect(cloned_db["path"])
    try:
        conn.execute(
            "UPDATE portal_profiles SET connection_state = 'connected' WHERE site_key = (SELECT site_key FROM portal_profiles LIMIT 1)"
        )
        conn.commit()
    finally:
        conn.close()

    _, _, html = http_client.get_text(f"{dashboard_server}/profile")
    forms = _parse_forms(html)
    disc_form = next(
        (
            f for f in forms
            if "disconnect" in f["action"].lower()
            or any("disconnect" in b["text"].lower() for b in f["buttons"])
        ),
        None,
    )
    assert disc_form is not None, "No portal Disconnect form found on /profile"

    payload = dict(disc_form["inputs"])
    for b in disc_form["buttons"]:
        if "disconnect" in b["text"].lower() and b["name"]:
            payload[b["name"]] = b["value"]
            break

    action_url = urllib.parse.urljoin(dashboard_server, disc_form["action"] or "/profile")
    post_status, _, _ = http_client.post_form(action_url, payload, follow_redirects=False)
    assert post_status in (200, 303)

    conn = sqlite3.connect(cloned_db["path"])
    try:
        still_connected = conn.execute(
            "SELECT COUNT(*) FROM portal_profiles WHERE connection_state = 'connected'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert still_connected == 0


def test_ef4_portal_profiles_never_store_passwords_cookies_or_tokens(cloned_db: dict, run_cli) -> None:
    run_cli(["init"])
    conn = sqlite3.connect(cloned_db["path"])
    try:
        cols = [r[1].lower() for r in conn.execute("PRAGMA table_info(portal_profiles)").fetchall()]
    finally:
        conn.close()
    forbidden = ("password", "cookie", "token", "secret", "auth_header", "session_key")
    for col in cols:
        assert not any(tok in col for tok in forbidden), f"Forbidden credential column in portal_profiles: {col}"


# =============================================================================
# EF5: Dashboard Live Serving, Navigation & Security Boundary (5 tests)
# =============================================================================


def test_ef5_healthz_returns_healthy_ok(dashboard_server: str, http_client) -> None:
    status, _, payload = http_client.get_json(f"{dashboard_server}/healthz")
    assert status == 200
    assert payload["status"] == "healthy"
    assert payload["database_integrity"] == "ok"


def test_ef5_all_dashboard_pages_return_200_without_server_errors(dashboard_server: str, http_client) -> None:
    routes = (
        "/", "/jobs", "/sources", "/companies", "/applications", "/cvs",
        "/approvals", "/profile", "/settings", "/analytics", "/calendar", "/manual",
    )
    for route in routes:
        status, _, html = http_client.get_text(f"{dashboard_server}{route}")
        assert status == 200, f"Route {route} returned {status}"
        assert "Internal Server Error" not in html
        assert "Local Job Agent" in html


def test_ef5_today_and_approvals_render_pending_email_outbox_cleanly(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    conn = sqlite3.connect(cloned_db["path"])
    try:
        conn.execute(
            """
            INSERT INTO email_outbox (message_kind, recipient_email, dedupe_key, subject, body, status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("cold_draft", "hr@example.com", "e2e-outbox-1", "AI/ML Candidate Inquiry", "Draft body", "pending_approval"),
        )
        conn.commit()
    finally:
        conn.close()

    s1, _, root_html = http_client.get_text(f"{dashboard_server}/?tab=approvals")
    s2, _, appr_html = http_client.get_text(f"{dashboard_server}/approvals")
    assert s1 == 200 and s2 == 200
    assert "AI/ML Candidate Inquiry" in root_html or "AI/ML Candidate Inquiry" in appr_html


def test_ef5_jobs_search_filter_and_saved_search_lifecycle(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    _seed_in_domain_job(cloned_db["path"], title="Applied GenAI Engineer", url="https://example.com/jobs/genai-1")

    s_get, _, html = http_client.get_text(f"{dashboard_server}/jobs?q=GenAI")
    assert s_get == 200
    assert "Applied GenAI Engineer" in html

    s_post, hdrs, _ = http_client.post_form(
        f"{dashboard_server}/jobs/saved-searches/add",
        {"name": "GenAI India", "query": "GenAI", "career_path": "AI/ML", "schedule": "daily"},
    )
    assert s_post == 303
    assert "/jobs?tab=saved" in hdrs.get("location", "")


def test_ef5_settings_update_persists_daily_caps(dashboard_server: str, http_client, cloned_db: dict) -> None:
    status, hdrs, _ = http_client.post_form(
        f"{dashboard_server}/settings/update",
        {"daily_cap_default": "15", "daily_cap_linkedin": "3"},
    )
    assert status == 303
    assert hdrs.get("location") == "/settings"

    conn = sqlite3.connect(cloned_db["path"])
    try:
        val = conn.execute(
            "SELECT value_json FROM settings WHERE key = 'assisted_fill.daily_cap_default'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert json.loads(val) == 15


# =============================================================================
# EF6: CV Matching, Fact-Verified Tailoring & Application Prep (5 tests)
# =============================================================================


def test_ef6_match_score_and_role_family_for_aiml_skills(cloned_db: dict) -> None:
    from job_agent import custom_cv
    from job_agent.db import make_engine

    engine = make_engine(cloned_db["url"])
    try:
        facts = custom_cv.allowed_facts(engine)
        score, gaps = custom_cv.match_score_and_gaps(
            "Junior AI/ML Engineer skilled in Python, PyTorch, FastAPI, NLP, and SQL.",
            facts,
        )
        assert score >= 50
        assert isinstance(gaps, list)
        assert custom_cv.role_family_for_title("Generative AI / LLM Engineer") == "Generative AI / LLM Engineer"
    finally:
        engine.dispose()


def test_ef6_cli_cv_generate_job_produces_fact_verified_cv(
    run_cli, cloned_db: dict, local_ollama_stub
) -> None:
    job_id = _seed_in_domain_job(cloned_db["path"])
    code, stdout, stderr = run_cli(
        ["cv-generate-job", str(job_id), "--threshold", "50"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
    )
    assert code == 0, f"stdout={stdout}\nstderr={stderr}"
    payload = json.loads(stdout)
    assert payload["status"] == "pending approval"
    assert payload["verification"]["passed"] is True
    assert len(local_ollama_stub.requests) >= 1


def test_ef6_cli_cv_generate_eligible_skips_already_processed_job(
    run_cli, cloned_db: dict, local_ollama_stub
) -> None:
    job_id = _seed_in_domain_job(cloned_db["path"], url="https://example.com/jobs/dedupe-cv-1")
    code1, _, err1 = run_cli(
        ["cv-generate-eligible", "--threshold", "50"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
    )
    assert code1 == 0, err1

    code2, _, err2 = run_cli(
        ["cv-generate-eligible", "--threshold", "50"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
    )
    assert code2 == 0, err2

    conn = sqlite3.connect(cloned_db["path"])
    try:
        cv_count = conn.execute("SELECT COUNT(*) FROM cvs WHERE job_id = ?", (job_id,)).fetchone()[0]
    finally:
        conn.close()
    assert cv_count == 1, f"Expected exactly 1 tailored CV for job {job_id}, found {cv_count}"


def test_ef6_prepare_application_for_cv_links_cv_id_and_creates_artifacts(
    run_cli, cloned_db: dict, local_ollama_stub, repo_root: Path
) -> None:
    from job_agent import custom_cv
    from job_agent.db import make_engine

    job_id = _seed_in_domain_job(cloned_db["path"], url="https://example.com/jobs/prep-1")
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

    assert prep["status"] == "draft"
    assert prep["cv_id"] == cv_id

    conn = sqlite3.connect(cloned_db["path"])
    try:
        app_row = conn.execute(
            "SELECT id, cv_id, cover_letter_document_id, status FROM applications WHERE id = ?",
            (prep["application_id"],),
        ).fetchone()
    finally:
        conn.close()
    assert app_row is not None
    assert app_row[1] == cv_id, "applications.cv_id MUST be populated"
    assert app_row[2] is not None
    assert (repo_root / "data" / "cover_letters" / f"job_{job_id}_cv_{cv_id}.txt").exists()


def test_ef6_dashboard_cv_approve_and_download_succeeds(
    dashboard_server: str, http_client, run_cli, cloned_db: dict, local_ollama_stub
) -> None:
    job_id = _seed_in_domain_job(cloned_db["path"], url="https://example.com/jobs/cv-dl-1")
    code, stdout, stderr = run_cli(
        ["cv-generate-job", str(job_id), "--threshold", "50"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
    )
    assert code == 0, stderr
    cv_id = int(json.loads(stdout)["id"])

    post_status, hdrs, _ = http_client.post_form(f"{dashboard_server}/cvs/{cv_id}/approve", {})
    assert post_status == 303
    assert f"/cvs/{cv_id}" in hdrs.get("location", "")

    conn = sqlite3.connect(cloned_db["path"])
    try:
        row = conn.execute("SELECT approval_status, document_id FROM cvs WHERE id = ?", (cv_id,)).fetchone()
    finally:
        conn.close()
    assert row[0] == "approved"
    assert row[1] is not None

    dl_status, _, dl_bytes = http_client.get(f"{dashboard_server}/cvs/{cv_id}/download/{row[1]}")
    assert dl_status == 200
    assert len(dl_bytes) > 100


# =============================================================================
# EF7: End-to-End Daily Pipeline & Persistent Logging (5 tests)
# =============================================================================


def test_ef7_cli_daily_dry_run_exits_zero_and_writes_summary(
    run_cli, cloned_db: dict, local_ollama_stub, repo_root: Path
) -> None:
    _seed_in_domain_job(cloned_db["path"], url="https://example.com/jobs/daily-1")
    run_cli(["automation-set", "fetch", "off"])

    code, stdout, stderr = run_cli(
        ["daily", "--dry-run"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
        timeout=90,
    )
    assert code == 0, f"stdout={stdout}\nstderr={stderr}"
    assert "Summary saved:" in stdout
    summaries = list((repo_root / "data").glob("daily_summary_*.md"))
    assert len(summaries) >= 1


def test_ef7_daily_log_file_non_empty_after_alembic_init(
    run_cli, cloned_db: dict, local_ollama_stub, repo_root: Path
) -> None:
    run_cli(["automation-set", "fetch", "off"])
    logs_dir = repo_root / "data" / "logs"
    before = set(logs_dir.glob("daily_*.log")) if logs_dir.exists() else set()

    code, _, stderr = run_cli(
        ["daily", "--dry-run"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
        timeout=90,
    )
    assert code == 0, stderr

    after = set(logs_dir.glob("daily_*.log"))
    created = sorted(after - before)
    assert created, "Expected daily_*.log file to be created"
    content = created[-1].read_text(encoding="utf-8")
    assert len(content.strip()) > 0, "daily_*.log must not be silenced/empty after Alembic init"
    assert "START" in content and "DONE" in content


def test_ef7_daily_prepare_applications_works_from_db_without_in_memory_cache(
    run_cli, cloned_db: dict, local_ollama_stub
) -> None:
    job_id = _seed_in_domain_job(cloned_db["path"], url="https://example.com/jobs/daily-db-prep")
    code1, _, err1 = run_cli(
        ["cv-generate-job", str(job_id), "--threshold", "50"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
    )
    assert code1 == 0, err1

    run_cli(["automation-set", "fetch", "off"])
    run_cli(["automation-set", "tailoring", "off"])

    code2, _, err2 = run_cli(
        ["daily", "--dry-run"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
        timeout=90,
    )
    assert code2 == 0, err2

    conn = sqlite3.connect(cloned_db["path"])
    try:
        app = conn.execute(
            "SELECT id, cv_id, status FROM applications WHERE job_id = ?", (job_id,)
        ).fetchone()
    finally:
        conn.close()
    assert app is not None, "DailyRun.prepare_applications must prepare DB-backed CVs even without in-memory last_cv_results"
    assert app[1] is not None


def test_ef7_daily_dry_run_records_auto_submit_blocked_and_zero_sends(
    run_cli, cloned_db: dict, local_ollama_stub
) -> None:
    run_cli(["automation-set", "fetch", "off"])
    code, stdout, stderr = run_cli(
        ["daily", "--dry-run"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
        timeout=90,
    )
    assert code == 0, stderr
    assert "No ATS application was submitted in this run" in stdout

    conn = sqlite3.connect(cloned_db["path"])
    try:
        blocked = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE action = 'application_submission_blocked'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert blocked >= 1


def test_ef7_dashboard_today_exposes_daily_run_control(dashboard_server: str, http_client) -> None:
    status, _, html = http_client.get_text(f"{dashboard_server}/")
    assert status == 200
    forms = _parse_forms(html)
    has_daily_btn = any(
        "daily" in f["action"].lower()
        or any("daily" in b["text"].lower() for b in f["buttons"])
        for f in forms
    )
    assert has_daily_btn, "Today dashboard must expose a Daily Run control"


# =============================================================================
# EF8: Assisted Fill & ATS Pre-Fill Stop-Before-Submit (5 tests)
# =============================================================================


def test_ef8_detect_platform_and_get_filler_routing() -> None:
    from job_agent.ats import detect_platform, get_filler

    for url, expected in (
        ("https://boards.greenhouse.io/acme/jobs/123", "greenhouse"),
        ("https://jobs.lever.co/acme/abc", "lever"),
        ("https://jobs.ashbyhq.com/acme/xyz", "ashby"),
        ("https://apply.workable.com/acme/j/999", "workable"),
    ):
        assert detect_platform(url) == expected
        filler = get_filler(url)
        assert filler.platform_name == expected


def test_ef8_load_verified_profile_returns_confirmed_candidate_data(cloned_db: dict) -> None:
    from job_agent.ats import load_verified_profile

    profile = load_verified_profile(cloned_db["url"])
    assert profile.full_name == "Abhishek Sharma"
    assert profile.first_name == "Abhishek"
    assert profile.last_name == "Sharma"
    assert profile.email == "asharma.workid@gmail.com"
    assert profile.phone == "+91-8595016589"
    assert "linkedin.com" in profile.linkedin_url
    assert "github.com" in profile.github_url


@pytest.mark.playwright
def test_ef8_greenhouse_prefill_fills_fields_and_stops_before_submit(
    cloned_db: dict, mock_ats_server, tmp_path: Path, headed_mode: bool
) -> None:
    from job_agent.ats import get_filler, load_verified_profile
    from job_agent.db import make_engine

    profile = load_verified_profile(cloned_db["url"])
    engine = make_engine(cloned_db["url"])
    try:
        res = get_filler("greenhouse").run(
            mock_ats_server.url_for("/greenhouse.html"),
            profile,
            tmp_path / "shots",
            approved=False,
            headless=not headed_mode,
            engine=engine,
        )
    finally:
        engine.dispose()

    assert res.status == "ready_for_review"
    assert res.filled_fields.get("first_name") == "Abhishek"
    assert res.filled_fields.get("email") == "asharma.workid@gmail.com"
    assert res.screenshot_path and Path(res.screenshot_path).exists()
    assert len(mock_ats_server.submissions) == 0


@pytest.mark.playwright
def test_ef8_lever_ashby_workable_prefill_stop_before_submit(
    cloned_db: dict, mock_ats_server, tmp_path: Path, headed_mode: bool
) -> None:
    from job_agent.ats import get_filler, load_verified_profile
    from job_agent.db import make_engine

    profile = load_verified_profile(cloned_db["url"])
    engine = make_engine(cloned_db["url"])
    try:
        for platform, path in (
            ("lever", "/lever.html"),
            ("ashby", "/ashby.html"),
            ("workable", "/workable.html"),
        ):
            res = get_filler(platform).run(
                mock_ats_server.url_for(path),
                profile,
                tmp_path / platform,
                approved=False,
                headless=not headed_mode,
                engine=engine,
            )
            assert res.status == "ready_for_review", f"{platform} failed: {res}"
            assert res.filled_fields.get("email") == "asharma.workid@gmail.com"
            assert len(mock_ats_server.submissions) == 0
    finally:
        engine.dispose()


@pytest.mark.playwright
def test_ef8_assisted_filler_cdp_fills_highlights_and_stops(
    cloned_db: dict, mock_ats_server, cdp_chrome: str, tmp_path: Path
) -> None:
    from playwright.sync_api import sync_playwright
    from job_agent.ats import load_verified_profile
    from job_agent.ats.assisted import AssistedFillSettings, AssistedFiller

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_chrome, timeout=10_000)
        page = browser.contexts[0].pages[0]
        page.goto(mock_ats_server.url_for("/portal_setup.html"), wait_until="domcontentloaded")
        browser.close()

    profile = load_verified_profile(cloned_db["url"])
    filler = AssistedFiller(AssistedFillSettings(cdp_url=cdp_chrome, typing_delay_ms=1))
    res = filler.fill_current_page(
        profile,
        database_url=cloned_db["url"],
        screenshot_dir=tmp_path / "cdp_shots",
    )
    assert res.status == "ready_for_review"
    assert res.filled_fields.get("email") == "asharma.workid@gmail.com"
    assert any("Headline" in q for q in res.needs_my_answer)
    assert len(mock_ats_server.submissions) == 0


# =============================================================================
# EF9: Safety Invariants & Blocker Fail-Closed Enforcement (5 tests)
# =============================================================================


@pytest.mark.playwright
def test_ef9_captcha_blocker_halts_prefill_without_submit(
    cloned_db: dict, mock_ats_server, tmp_path: Path, headed_mode: bool
) -> None:
    from job_agent.ats import get_filler, load_verified_profile
    from job_agent.db import make_engine

    profile = load_verified_profile(cloned_db["url"])
    engine = make_engine(cloned_db["url"])
    try:
        res = get_filler("greenhouse").run(
            mock_ats_server.url_for("/blocker_captcha.html"),
            profile,
            tmp_path / "captcha",
            approved=False,
            headless=not headed_mode,
            engine=engine,
        )
    finally:
        engine.dispose()

    assert res.status == "manual action required"
    assert res.blocker_reason
    assert res.filled_fields == {}
    assert len(mock_ats_server.submissions) == 0


@pytest.mark.playwright
def test_ef9_login_wall_blocker_halts_prefill_without_submit(
    cloned_db: dict, mock_ats_server, tmp_path: Path, headed_mode: bool
) -> None:
    from job_agent.ats import get_filler, load_verified_profile
    from job_agent.db import make_engine

    profile = load_verified_profile(cloned_db["url"])
    engine = make_engine(cloned_db["url"])
    try:
        res = get_filler("greenhouse").run(
            mock_ats_server.url_for("/blocker_login.html"),
            profile,
            tmp_path / "login",
            approved=False,
            headless=not headed_mode,
            engine=engine,
        )
    finally:
        engine.dispose()

    assert res.status == "manual action required"
    assert res.blocker_reason
    assert res.filled_fields == {}
    assert len(mock_ats_server.submissions) == 0


@pytest.mark.playwright
def test_ef9_2fa_blocker_halts_assisted_fill_without_submit(
    cloned_db: dict, mock_ats_server, cdp_chrome: str
) -> None:
    from playwright.sync_api import sync_playwright
    from job_agent.ats import load_verified_profile
    from job_agent.ats.assisted import AssistedFillSettings, AssistedFiller

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_chrome, timeout=10_000)
        page = browser.contexts[0].pages[0]
        page.goto(mock_ats_server.url_for("/blocker_2fa.html"), wait_until="domcontentloaded")
        browser.close()

    profile = load_verified_profile(cloned_db["url"])
    res = AssistedFiller(AssistedFillSettings(cdp_url=cdp_chrome)).fill_current_page(
        profile, database_url=cloned_db["url"]
    )
    assert res.status == "manual action required"
    assert res.blocker_reason
    assert res.filled_fields == {}
    assert len(mock_ats_server.submissions) == 0


def test_ef9_auto_submit_cannot_be_enabled_in_settings(dashboard_server: str, http_client, cloned_db: dict) -> None:
    from job_agent.db import make_engine
    from job_agent.tier5 import automation_settings

    status, _, _ = http_client.post_form(
        f"{dashboard_server}/settings/automation",
        {"workflow": "auto_submit", "enabled": "1"},
    )
    assert status == 400

    engine = make_engine(cloned_db["url"])
    try:
        assert automation_settings(engine)["auto_submit"] is False
    finally:
        engine.dispose()


def test_ef9_non_loopback_ollama_rejected_for_personal_data() -> None:
    from job_agent.llm import OllamaClient

    client = OllamaClient(base_url="https://remote-llm.example.com/v1", model="qwen3:8b")
    assert client.is_local is False
    with pytest.raises(PermissionError):
        client.generate("Candidate profile", data_class="personal")


# =============================================================================
# EF10: Approvals, Audit Trail & Real Persisted Exports (5 tests)
# =============================================================================


def _seed_pending_application(db_path: Path) -> int:
    job_id = _seed_in_domain_job(db_path, url=f"https://example.com/jobs/app-{abs(hash(str(db_path))) % 10000}")
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cv_id = cur.execute("SELECT id FROM cvs WHERE job_id IS NULL LIMIT 1").fetchone()[0]
        cur.execute(
            "INSERT INTO applications (job_id, status, cv_id, submission_mode) VALUES (?, ?, ?, ?)",
            (job_id, "draft", cv_id, "manual_review"),
        )
        app_id = int(cur.lastrowid)
        conn.commit()
        return app_id
    finally:
        conn.close()


def test_ef10_approval_action_approve_logs_audit_and_application_event(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    app_id = _seed_pending_application(cloned_db["path"])
    status, hdrs, _ = http_client.post_form(
        f"{dashboard_server}/approvals/action",
        {"app_id": str(app_id), "decision": "approve"},
    )
    assert status == 303
    assert hdrs.get("location") == "/approvals"

    conn = sqlite3.connect(cloned_db["path"])
    try:
        app_status = conn.execute("SELECT status FROM applications WHERE id = ?", (app_id,)).fetchone()[0]
        events = conn.execute(
            "SELECT COUNT(*) FROM application_events WHERE application_id = ?", (app_id,)
        ).fetchone()[0]
        audits = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE entity_type = 'application' AND entity_id = ?",
            (str(app_id),),
        ).fetchone()[0]
    finally:
        conn.close()
    assert app_status == "ready"
    assert events >= 1
    assert audits >= 1


def test_ef10_approval_action_reject_logs_audit_and_application_event(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    app_id = _seed_pending_application(cloned_db["path"])
    status, _, _ = http_client.post_form(
        f"{dashboard_server}/approvals/action",
        {"app_id": str(app_id), "decision": "reject"},
    )
    assert status == 303

    conn = sqlite3.connect(cloned_db["path"])
    try:
        app_status = conn.execute("SELECT status FROM applications WHERE id = ?", (app_id,)).fetchone()[0]
        audits = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE entity_type = 'application' AND entity_id = ?",
            (str(app_id),),
        ).fetchone()[0]
    finally:
        conn.close()
    assert app_status == "rejected"
    assert audits >= 1


def test_ef10_bulk_approval_updates_selected_applications(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    a1 = _seed_pending_application(cloned_db["path"])
    conn = sqlite3.connect(cloned_db["path"])
    try:
        cur = conn.cursor()
        j2 = _seed_in_domain_job(cloned_db["path"], url="https://example.com/jobs/bulk-2")
        cv_id = cur.execute("SELECT id FROM cvs WHERE job_id IS NULL LIMIT 1").fetchone()[0]
        cur.execute(
            "INSERT INTO applications (job_id, status, cv_id, submission_mode) VALUES (?, ?, ?, ?)",
            (j2, "draft", cv_id, "manual_review"),
        )
        a2 = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()

    status, _, _ = http_client.post_form(
        f"{dashboard_server}/approvals/bulk",
        [("decision", "approve"), ("confirmation", "APPROVE SELECTED"), ("app_ids", str(a1)), ("app_ids", str(a2))],
    )
    assert status == 303

    conn = sqlite3.connect(cloned_db["path"])
    try:
        statuses = dict(
            conn.execute("SELECT id, status FROM applications WHERE id IN (?, ?)", (a1, a2)).fetchall()
        )
    finally:
        conn.close()
    assert statuses == {a1: "ready", a2: "ready"}


def test_ef10_mark_submitted_updates_status_applied_at_and_audit(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    app_id = _seed_pending_application(cloned_db["path"])
    status, hdrs, _ = http_client.post_form(
        f"{dashboard_server}/applications/{app_id}/mark-submitted", {}
    )
    assert status == 303
    assert "/applications?tab=tracker" in hdrs.get("location", "")

    conn = sqlite3.connect(cloned_db["path"])
    try:
        row = conn.execute(
            "SELECT status, applied_at FROM applications WHERE id = ?", (app_id,)
        ).fetchone()
        audit_cnt = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE action = 'application_submission_recorded' AND entity_id = ?",
            (str(app_id),),
        ).fetchone()[0]
    finally:
        conn.close()
    assert row[0] == "submitted"
    assert row[1] is not None
    assert audit_cnt >= 1


def test_ef10_export_csv_xlsx_pdf_reflect_real_db_records(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    _seed_pending_application(cloned_db["path"])

    s_csv, _, csv_body = http_client.get_text(f"{dashboard_server}/export/applications.csv")
    assert s_csv == 200
    assert "job_title" in csv_body
    assert "Junior AI/ML Engineer" in csv_body

    s_jcsv, _, jcsv_body = http_client.get_text(f"{dashboard_server}/export/jobs.csv")
    assert s_jcsv == 200
    assert "Junior AI/ML Engineer" in jcsv_body

    s_xlsx, _, xlsx_bytes = http_client.get(f"{dashboard_server}/export/jobs.xlsx")
    assert s_xlsx == 200
    assert xlsx_bytes[:2] == b"PK"

    s_pdf, _, pdf_bytes = http_client.get(f"{dashboard_server}/export/jobs.pdf")
    assert s_pdf == 200
    assert pdf_bytes.startswith(b"%PDF-")
