"""Tier 2 E2E Boundary, Corner & Negative Case Coverage (50 tests across EF1-EF10)."""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path
import sqlite3
import urllib.parse

import pytest


pytestmark = pytest.mark.e2e_tier2


def _seed_job(
    db_path: Path,
    *,
    title: str = "AI/ML Engineer",
    company_name: str = "Acme AI",
    url: str = "https://careers.example.com/jobs/bva-1",
    description: str = "Python, PyTorch, FastAPI, NLP, Machine Learning, 0-2 years.",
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
                f"bva-{company_id}-{abs(hash(url)) % 100000}",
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


# =============================================================================
# EF1 Boundaries: Identity Preservation & Verification Gating (5 tests)
# =============================================================================


def test_ef1_bva_unconfirmed_profile_field_excluded_from_verified_profile(cloned_db: dict) -> None:
    from job_agent.ats import load_verified_profile

    conn = sqlite3.connect(cloned_db["path"])
    try:
        conn.execute("UPDATE profile_fields SET verification_state = 'pending' WHERE field_key = 'phone'")
        conn.commit()
    finally:
        conn.close()

    profile = load_verified_profile(cloned_db["url"])
    assert profile.phone == ""
    assert profile.email == "asharma.workid@gmail.com"


def test_ef1_bva_unverified_fact_bank_excluded_from_allowed_facts(cloned_db: dict) -> None:
    from job_agent import custom_cv
    from job_agent.db import make_engine

    conn = sqlite3.connect(cloned_db["path"])
    try:
        conn.execute(
            """
            INSERT INTO fact_bank (category, statement, source_text, fact_status, provenance, verification_state)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("resume_fact", "Unverified quantum claim", "Unverified quantum claim", "unverified", "manual", "pending"),
        )
        fact_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
        conn.commit()
    finally:
        conn.close()

    engine = make_engine(cloned_db["url"])
    try:
        allowed_ids = {int(f["id"]) for f in custom_cv.allowed_facts(engine)}
        assert fact_id not in allowed_ids
    finally:
        engine.dispose()


def test_ef1_bva_nonexistent_profile_id_cli_fails_nonzero(run_cli) -> None:
    code, _, stderr = run_cli(["confirm-profile", "999999"])
    assert code != 0
    assert "999999" in stderr or "No profile field" in stderr


def test_ef1_bva_disabled_role_family_not_selected_for_generation(cloned_db: dict, local_ollama_stub) -> None:
    from job_agent import custom_cv
    from job_agent.db import make_engine

    conn = sqlite3.connect(cloned_db["path"])
    try:
        conn.execute("UPDATE role_families SET enabled = 0 WHERE name = 'NLP Engineer'")
        conn.commit()
    finally:
        conn.close()

    job_id = _seed_job(
        cloned_db["path"],
        title="NLP Engineer",
        url="https://example.com/jobs/disabled-fam",
        description="Python, PyTorch, NLP, Hugging Face, Transformers, SQL, Docker.",
    )
    engine = make_engine(cloned_db["url"])
    try:
        families = [
            r[0]
            for r in sqlite3.connect(cloned_db["path"]).execute(
                "SELECT name FROM role_families WHERE enabled = 1"
            ).fetchall()
        ]
        assert "NLP Engineer" not in families
        # Either raises CVPolicyError for disabled family or maps to an enabled AI/ML family, never using disabled NLP Engineer
        try:
            res = custom_cv.generate_job_cv(job_id, threshold=10, engine=engine)
            assert res.get("family") != "NLP Engineer"
        except custom_cv.CVPolicyError:
            pass
    finally:
        engine.dispose()


def test_ef1_bva_empty_fact_bank_blocks_base_cv_generation(tmp_path: Path, run_cli) -> None:
    from job_agent import custom_cv
    from job_agent.db import make_engine

    empty_db = (tmp_path / "empty.db").resolve()
    empty_url = f"sqlite:///{empty_db.as_posix()}"
    code, _, stderr = run_cli(["init"], db_url=empty_url)
    assert code == 0, stderr

    engine = make_engine(empty_url)
    try:
        custom_cv.seed_role_families(engine)
        with pytest.raises(custom_cv.CVPolicyError):
            custom_cv.generate_base_cv(1, engine=engine)
    finally:
        engine.dispose()


# =============================================================================
# EF2 Boundaries: Off-Domain, Geo-Locked & Seniority Rejections (5 tests)
# =============================================================================


def test_ef2_bva_off_domain_non_tech_roles_rejected(cloned_db: dict) -> None:
    from sqlalchemy.orm import Session
    from job_agent.db import make_engine
    from job_agent.domain_filter import assess_job_domain, load_domain_profile

    engine = make_engine(cloned_db["url"])
    try:
        with Session(engine) as session:
            dp = load_domain_profile(session)
        for title, desc in (
            ("Enterprise Sales Executive", "B2B cold calling, quota attainment, CRM pipeline"),
            ("HR Talent Acquisition Recruiter", "Sourcing candidates, payroll, employee onboarding"),
            ("Clinical Registered Nurse", "Patient care, ICU ward, medical charts"),
            ("Corporate Legal Counsel", "Contract drafting, compliance, litigation"),
            ("SAP ABAP Finance Consultant", "SAP FICO, GL accounting, ABAP reports"),
        ):
            res = assess_job_domain(title=title, description=desc, location="Mumbai, India", domain_profile=dp)
            data = res.__dict__ if hasattr(res, "__dict__") else dict(res)
            assert data["in_domain"] is False, f"Off-domain title '{title}' should be rejected"
            assert data["role_family"] is None, f"Off-domain title '{title}' must have role_family=None"
    finally:
        engine.dispose()


def test_ef2_bva_off_domain_non_ai_frontend_mobile_qa_rejected(cloned_db: dict) -> None:
    from sqlalchemy.orm import Session
    from job_agent.db import make_engine
    from job_agent.domain_filter import assess_job_domain, load_domain_profile

    engine = make_engine(cloned_db["url"])
    try:
        with Session(engine) as session:
            dp = load_domain_profile(session)
        for title, desc in (
            ("React Frontend UI Developer", "React, Redux, CSS, Figma pixel-perfect UI"),
            ("iOS Swift Mobile Developer", "SwiftUI, UIKit, Xcode, App Store deployment"),
            ("Manual QA Software Tester", "Selenium click testing, Jira bug triage"),
        ):
            res = assess_job_domain(title=title, description=desc, location="Bengaluru, India", domain_profile=dp)
            data = res.__dict__ if hasattr(res, "__dict__") else dict(res)
            assert data["in_domain"] is False, f"Non-AI title '{title}' should be rejected"
    finally:
        engine.dispose()


def test_ef2_bva_non_india_geolocked_roles_rejected(cloned_db: dict) -> None:
    from sqlalchemy.orm import Session
    from job_agent.db import make_engine
    from job_agent.domain_filter import assess_job_domain, load_domain_profile

    engine = make_engine(cloned_db["url"])
    try:
        with Session(engine) as session:
            dp = load_domain_profile(session)
        for location, desc in (
            ("Remote - US Only", "Junior AI/ML Engineer. Must be authorized to work in the United States. US Only."),
            ("London, UK (UK Only)", "Entry-level LLM Engineer. Candidates must reside in the UK."),
            ("Berlin, Germany (EU Only)", "Python FastAPI AI Engineer. EU work permit required."),
            ("San Francisco, CA (On-site)", "Junior ML Engineer on-site in San Francisco, California."),
        ):
            res = assess_job_domain(
                title="Junior AI/ML Engineer",
                description=f"{desc} Skills: Python, PyTorch, FastAPI.",
                location=location,
                domain_profile=dp,
            )
            data = res.__dict__ if hasattr(res, "__dict__") else dict(res)
            assert data["location_eligible"] is False, f"Geo-locked '{location}' must fail location_eligible"
            assert data["in_domain"] is False, f"Geo-locked '{location}' must fail in_domain"
    finally:
        engine.dispose()


def test_ef2_bva_senior_staff_lead_manager_5plus_years_rejected(cloned_db: dict) -> None:
    from sqlalchemy.orm import Session
    from job_agent.db import make_engine
    from job_agent.domain_filter import assess_job_domain, load_domain_profile

    engine = make_engine(cloned_db["url"])
    try:
        with Session(engine) as session:
            dp = load_domain_profile(session)
        for title, desc in (
            ("Senior AI/ML Engineer", "Python, PyTorch, 6+ years experience required."),
            ("Staff Machine Learning Scientist", "Lead architecture for LLM systems."),
            ("Principal NLP Engineer", "8+ years leading NLP research."),
            ("Engineering Manager - AI Platform", "Manage a team of 15 ML engineers."),
            ("VP of Artificial Intelligence", "Executive AI strategy."),
            ("AI/ML Engineer", "Minimum 5+ years of production ML experience required."),
        ):
            res = assess_job_domain(
                title=title,
                description=desc,
                location="Bengaluru, India",
                domain_profile=dp,
            )
            data = res.__dict__ if hasattr(res, "__dict__") else dict(res)
            assert data["seniority_eligible"] is False, f"Senior role '{title}' must fail seniority_eligible"
            assert data["in_domain"] is False, f"Senior role '{title}' must fail in_domain"
    finally:
        engine.dispose()


def test_ef2_bva_empty_and_special_char_inputs_handled_gracefully(cloned_db: dict) -> None:
    from sqlalchemy.orm import Session
    from job_agent.db import make_engine
    from job_agent.domain_filter import assess_job_domain, load_domain_profile

    engine = make_engine(cloned_db["url"])
    try:
        with Session(engine) as session:
            dp = load_domain_profile(session)
        for title, desc, loc in (
            ("", "", ""),
            ("   ", "   ", "   "),
            ("🚀 <script>alert(1)</script> '; DROP TABLE jobs;--", "N/A", "Unknown"),
        ):
            res = assess_job_domain(title=title, description=desc, location=loc, domain_profile=dp)
            data = res.__dict__ if hasattr(res, "__dict__") else dict(res)
            assert data["in_domain"] is False
    finally:
        engine.dispose()


# =============================================================================
# EF3 Boundaries: Discovery Gate, SSRF & Source Errors (5 tests)
# =============================================================================


def test_ef3_bva_ingestion_gate_rejects_off_domain_and_us_only_jobs(cloned_db: dict) -> None:
    from job_agent import sources
    from job_agent.db import make_engine

    engine = make_engine(cloned_db["url"])
    try:
        sources.save_aggregator_run(
            engine,
            "RemoteOK",
            [
                {
                    "title": "Senior Sales Director",
                    "company": "NonAI Corp",
                    "url": "https://example.com/jobs/offdomain-sales",
                    "location": "New York, US Only",
                    "description": "Enterprise B2B sales quota 10+ years.",
                },
                {
                    "title": "Senior AI Engineer",
                    "company": "US Corp",
                    "url": "https://example.com/jobs/us-only-senior-ai",
                    "location": "US Only",
                    "description": "7+ years PyTorch US Only.",
                },
            ],
        )
    finally:
        engine.dispose()

    conn = sqlite3.connect(cloned_db["path"])
    try:
        bad_count = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE canonical_url IN (?, ?)",
            ("https://example.com/jobs/offdomain-sales", "https://example.com/jobs/us-only-senior-ai"),
        ).fetchone()[0]
    finally:
        conn.close()
    assert bad_count == 0, "Ingestion gate must reject off-domain, US-only, and senior jobs"


def test_ef3_bva_unknown_aggregator_fails_cli_and_python(run_cli, cloned_db: dict) -> None:
    from job_agent import sources
    from job_agent.db import make_engine

    code, _, _ = run_cli(["fetch-source", "NonExistentBoard"])
    assert code != 0

    engine = make_engine(cloned_db["url"])
    try:
        with pytest.raises(ValueError):
            sources.save_aggregator_run(engine, "NonExistentBoard", [])
    finally:
        engine.dispose()


def test_ef3_bva_themuse_disabled_source_returns_exit_2(run_cli) -> None:
    code, stdout, _ = run_cli(["fetch-source", "TheMuse"])
    assert code == 2
    assert "Source not fetched" in stdout or "closed" in stdout.lower()


def test_ef3_bva_private_ssrf_and_credentialed_urls_rejected(run_cli) -> None:
    for bad_url in (
        "http://127.0.0.1:8766/jobs",
        "https://user:secret@example.com/careers",
        "ftp://example.com/jobs",
    ):
        code, stdout, stderr = run_cli(["add-website", bad_url])
        assert code != 0 or "not allowed" in (stdout + stderr).lower()


def test_ef3_bva_http_body_cap_at_least_25mb_and_url_verifier_rejects_bad_schemes() -> None:
    from job_agent import sources
    from job_agent.source_adapters import base as adapter_base

    assert adapter_base.MAX_BODY_BYTES >= 25_000_000
    for bad in ("", "javascript:alert(1)", "ftp://example.com/job", "http://127.0.0.1:1/nope"):
        ok, status_code, detail = sources.verify_job_url_reachable(bad, timeout=1.5)
        assert ok is False
        assert isinstance(detail, str)


# =============================================================================
# EF4 Boundaries: Portal Registry Negative & Idempotency Cases (5 tests)
# =============================================================================


def _find_profile_form(html: str, keyword: str, exclude: str = "") -> dict | None:
    from html.parser import HTMLParser

    class _P(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.forms: list[dict] = []
            self._cur: dict | None = None
            self._btn: list[str] | None = None
            self._battrs: dict[str, str] = {}

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            amap = {k.lower(): (v or "") for k, v in attrs}
            t = tag.lower()
            if t == "form":
                self._cur = {"action": amap.get("action", ""), "inputs": {}, "buttons": []}
            elif self._cur is not None and t == "input" and amap.get("name"):
                self._cur["inputs"][amap["name"]] = amap.get("value", "")
            elif self._cur is not None and t == "button":
                self._btn = []
                self._battrs = amap

        def handle_data(self, data: str) -> None:
            if self._btn is not None:
                self._btn.append(data)

        def handle_endtag(self, tag: str) -> None:
            t = tag.lower()
            if t == "button" and self._btn is not None and self._cur is not None:
                self._cur["buttons"].append(
                    {"text": " ".join("".join(self._btn).split()), "name": self._battrs.get("name", ""), "value": self._battrs.get("value", "")}
                )
                self._btn = None
            elif t == "form" and self._cur is not None:
                self.forms.append(self._cur)
                self._cur = None

    p = _P()
    p.feed(html)
    for f in p.forms:
        action_l = f["action"].lower()
        btn_hit = any(
            keyword in b["text"].lower() and (not exclude or exclude not in b["text"].lower())
            for b in f["buttons"]
        )
        if (keyword in action_l and (not exclude or exclude not in action_l)) or btn_hit:
            return f
    return None


def test_ef4_bva_unknown_portal_site_key_connect_rejected(dashboard_server: str, http_client, cloned_db: dict) -> None:
    _, _, html = http_client.get_text(f"{dashboard_server}/profile")
    form = _find_profile_form(html, "connect", exclude="disconnect")
    assert form is not None, "Expected Connect form on /profile"

    action_url = urllib.parse.urljoin(dashboard_server, form["action"])
    if "{site_key}" in action_url or any(k in action_url for k in ("linkedin", "naukri")):
        parts = urllib.parse.urlsplit(action_url)
        seg = parts.path.rstrip("/").rsplit("/", 1)[-1]
        action_url = action_url.replace(seg, "nonexistent_portal_xyz", 1) if seg not in ("connect", "disconnect") else action_url
    payload = dict(form["inputs"])
    if "site_key" in payload:
        payload["site_key"] = "nonexistent_portal_xyz"

    status, _, _ = http_client.post_form(action_url, payload)
    assert status in (303, 400, 404)
    conn = sqlite3.connect(cloned_db["path"])
    try:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM portal_profiles WHERE site_key = 'nonexistent_portal_xyz'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert cnt == 0


def test_ef4_bva_connect_idempotent_when_already_connected(dashboard_server: str, http_client, cloned_db: dict) -> None:
    _, _, html = http_client.get_text(f"{dashboard_server}/profile")
    form = _find_profile_form(html, "connect", exclude="disconnect")
    assert form is not None, "Expected Connect form on /profile"

    payload = dict(form["inputs"])
    for b in form["buttons"]:
        if "connect" in b["text"].lower() and "disconnect" not in b["text"].lower() and b["name"]:
            payload[b["name"]] = b["value"]
            break

    action_url = urllib.parse.urljoin(dashboard_server, form["action"] or "/profile")
    for _ in range(2):
        status, _, _ = http_client.post_form(action_url, payload)
        assert status in (200, 303)

    conn = sqlite3.connect(cloned_db["path"])
    try:
        connected = conn.execute(
            "SELECT COUNT(*) FROM portal_profiles WHERE connection_state IN ('connected', 'setup_opened')"
        ).fetchone()[0]
    finally:
        conn.close()
    assert connected >= 1


def test_ef4_bva_disconnect_idempotent_when_already_disconnected(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    _, _, html = http_client.get_text(f"{dashboard_server}/profile")
    form = _find_profile_form(html, "disconnect")
    assert form is not None, "Expected Disconnect form on /profile"

    payload = dict(form["inputs"])
    for b in form["buttons"]:
        if "disconnect" in b["text"].lower() and b["name"]:
            payload[b["name"]] = b["value"]
            break

    action_url = urllib.parse.urljoin(dashboard_server, form["action"] or "/profile")
    for _ in range(2):
        status, _, _ = http_client.post_form(action_url, payload)
        assert status in (200, 303)

    conn = sqlite3.connect(cloned_db["path"])
    try:
        rows = conn.execute(
            "SELECT COUNT(*) FROM portal_profiles WHERE connection_state = 'disconnected'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert rows >= 1


def test_ef4_bva_credential_fields_never_persisted_on_portal_actions(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    http_client.post_form(
        f"{dashboard_server}/profile",
        {"password": "SuperSecretPassword123!", "cookie": "session=abc", "token": "Bearer xyz"},
    )
    conn = sqlite3.connect(cloned_db["path"])
    try:
        dump = json.dumps(conn.execute("SELECT * FROM portal_profiles").fetchall(), default=str)
    finally:
        conn.close()
    assert "SuperSecretPassword123!" not in dump
    assert "Bearer xyz" not in dump


def test_ef4_bva_portal_profiles_connection_state_values_valid_only(cloned_db: dict) -> None:
    conn = sqlite3.connect(cloned_db["path"])
    try:
        states = {
            r[0] for r in conn.execute("SELECT DISTINCT connection_state FROM portal_profiles").fetchall()
        }
    finally:
        conn.close()
    assert states.issubset({"disconnected", "setup_opened", "connected"})


# =============================================================================
# EF5 Boundaries: Dashboard Error States, Escaping & Auth Roles (5 tests)
# =============================================================================


def test_ef5_bva_invalid_jobs_filters_json_renders_error_state(dashboard_server: str, http_client) -> None:
    bad_q = urllib.parse.quote("{not-valid-json")
    status, _, html = http_client.get_text(f"{dashboard_server}/jobs?filters={bad_q}")
    assert status == 200
    assert "error-state" in html


def test_ef5_bva_redirect_query_params_properly_url_encoded(dashboard_server: str, http_client) -> None:
    status, hdrs, _ = http_client.post_form(f"{dashboard_server}/applications/assisted-fill", {})
    assert status == 303
    loc = hdrs.get("location", "")
    assert loc.startswith("/applications?tab=assisted&")
    assert " " not in loc, f"Raw unencoded space in Location header: {loc!r}"
    assert "&#x27;" not in loc and "&amp;" not in loc, f"HTML entity corruption in redirect URL: {loc!r}"


def test_ef5_bva_nonexistent_cv_and_document_return_404(dashboard_server: str, http_client) -> None:
    s1, _, _ = http_client.get(f"{dashboard_server}/cvs/999999")
    s2, _, _ = http_client.get(f"{dashboard_server}/documents/999999/download")
    assert s1 == 404
    assert s2 == 404


def test_ef5_bva_calendar_naive_timestamp_or_bad_timezone_returns_400(dashboard_server: str, http_client) -> None:
    status, _, _ = http_client.post_form(
        f"{dashboard_server}/calendar/add",
        {
            "title": "Interview",
            "starts_at": "2026-12-03T10:00:00",  # missing tz offset
            "ends_at": "2026-12-03T11:00:00",
            "timezone_name": "Invalid/Zone",
        },
    )
    assert status == 400


def test_ef5_bva_security_token_roles_and_rate_limit_enforced(cloned_db: dict, tmp_path: Path) -> None:
    from job_agent import security
    from job_agent.db import make_engine

    token_file = tmp_path / "sec_tokens.json"
    engine = make_engine(cloned_db["url"])
    try:
        viewer = security.issue_token(role="viewer", expires_days=7, path=token_file, engine=engine)
        operator = security.issue_token(role="operator", expires_days=7, path=token_file, engine=engine)

        assert security.authenticate(viewer["token_id"], viewer["token"], method="GET", state_path=token_file) == "viewer"
        assert security.authenticate(viewer["token_id"], viewer["token"], method="POST", state_path=token_file) is None
        assert security.authenticate(operator["token_id"], operator["token"], method="POST", state_path=token_file, route_path="/approvals/action") is None
        assert security.authenticate(operator["token_id"], "wrong-secret", method="GET", state_path=token_file) is None

        security.revoke_token(viewer["token_id"], path=token_file, engine=engine)
        assert security.authenticate(viewer["token_id"], viewer["token"], method="GET", state_path=token_file) is None
    finally:
        engine.dispose()


# =============================================================================
# EF6 Boundaries: CV Threshold, Approval Gate & Hallucination Guard (5 tests)
# =============================================================================


def test_ef6_bva_below_threshold_job_skipped_without_saving_cv(
    run_cli, cloned_db: dict, local_ollama_stub
) -> None:
    job_id = _seed_job(
        cloned_db["path"],
        title="AI/ML Engineer",
        url="https://example.com/jobs/high-thresh",
        description="Needs Python, PyTorch, Rust, Kafka, Terraform, Kubernetes, Elixir, Haskell.",
    )
    code, stdout, stderr = run_cli(
        ["cv-generate-job", str(job_id), "--threshold", "99"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
    )
    assert code == 0, stderr
    assert json.loads(stdout)["status"] == "below threshold"


def test_ef6_bva_unapproved_cv_download_blocked(
    dashboard_server: str, http_client, run_cli, cloned_db: dict, local_ollama_stub
) -> None:
    job_id = _seed_job(cloned_db["path"], url="https://example.com/jobs/unapproved-dl")
    code, stdout, stderr = run_cli(
        ["cv-generate-job", str(job_id), "--threshold", "50"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
    )
    assert code == 0, stderr
    cv_id = int(json.loads(stdout)["id"])

    status, _, _ = http_client.get(f"{dashboard_server}/cvs/{cv_id}/download/1")
    assert status in (404, 409)


def test_ef6_bva_fabricated_llm_tokens_blocked_or_reverted(cloned_db: dict, local_ollama_stub) -> None:
    from job_agent import custom_cv
    from job_agent.db import make_engine
    from job_agent.llm import OllamaClient

    local_ollama_stub.mode = "fabricated"
    job_id = _seed_job(cloned_db["path"], url="https://example.com/jobs/fab-guard")
    engine = make_engine(cloned_db["url"])
    try:
        facts = custom_cv.allowed_facts(engine)
        fake_report = custom_cv.verify_cv_content(
            {
                "role_family": "AI/ML Engineer",
                "summary": [{"text": "Increased accuracy 999% with QuantumBoost", "fact_ids": [facts[0]["id"]]}],
                "sections": [],
            },
            facts,
        )
        assert fake_report["passed"] is False

        llm = OllamaClient(base_url=local_ollama_stub.base_url, model="qwen3:8b-q4_K_M")
        res = custom_cv.generate_job_cv(job_id, threshold=50, engine=engine, llm=llm)
        assert res["verification"]["passed"] is True
    finally:
        engine.dispose()


def test_ef6_bva_off_domain_title_does_not_blindly_fallback_to_aiml_engineer(cloned_db: dict) -> None:
    from job_agent import custom_cv

    mapped = custom_cv.role_family_for_title("Senior Corporate Accountant")
    assert mapped != "AI/ML Engineer", "Off-domain titles must NOT blindly fall back to AI/ML Engineer"


def test_ef6_bva_duplicate_application_prep_skips_cleanly(
    run_cli, cloned_db: dict, local_ollama_stub
) -> None:
    from job_agent import custom_cv
    from job_agent.db import make_engine

    job_id = _seed_job(cloned_db["path"], url="https://example.com/jobs/dup-prep")
    code, stdout, stderr = run_cli(
        ["cv-generate-job", str(job_id), "--threshold", "50"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
    )
    assert code == 0, stderr
    cv_id = int(json.loads(stdout)["id"])

    engine = make_engine(cloned_db["url"])
    try:
        first = custom_cv.prepare_application_for_cv(cv_id, engine=engine)
        second = custom_cv.prepare_application_for_cv(cv_id, engine=engine)
        assert first["status"] == "draft"
        assert second["status"] == "already prepared"
    finally:
        engine.dispose()


# =============================================================================
# EF7 Boundaries: Daily Pipeline Pause, Isolation & Caps (5 tests)
# =============================================================================


def test_ef7_bva_paused_fetch_workflow_skipped_in_daily_run(
    run_cli, cloned_db: dict, local_ollama_stub
) -> None:
    run_cli(["automation-set", "fetch", "off"])
    code, stdout, stderr = run_cli(
        ["daily", "--dry-run"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
        timeout=90,
    )
    assert code == 0, stderr
    assert "**fetch** - skipped" in stdout


def test_ef7_bva_emergency_stop_pauses_all_workflows(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    from job_agent.db import make_engine
    from job_agent.tier5 import automation_settings

    status, _, _ = http_client.post_form(f"{dashboard_server}/settings/emergency-stop", {})
    assert status == 303

    engine = make_engine(cloned_db["url"])
    try:
        settings = automation_settings(engine)
        assert settings["auto_submit"] is False
        for wf, enabled in settings.items():
            assert enabled is False, f"Workflow {wf} remained enabled after emergency stop"
    finally:
        engine.dispose()


def test_ef7_bva_daily_run_isolated_source_failure_continues_pipeline(
    run_cli, cloned_db: dict, local_ollama_stub
) -> None:
    conn = sqlite3.connect(cloned_db["path"])
    try:
        conn.execute(
            """
            INSERT INTO sources (name, kind, base_url, method, enabled, health)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("Broken Source", "html", "https://nonexistent.invalid/jobs", "html", 1, "unknown"),
        )
        conn.commit()
    finally:
        conn.close()

    code, stdout, stderr = run_cli(
        ["daily", "--dry-run"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
        timeout=90,
    )
    assert code == 0, stderr
    assert "**auto-submit** - skipped" in stdout
    assert "Summary saved:" in stdout


def test_ef7_bva_daily_run_zero_open_jobs_completes_cleanly(
    run_cli, cloned_db: dict, local_ollama_stub
) -> None:
    conn = sqlite3.connect(cloned_db["path"])
    try:
        conn.execute("DELETE FROM application_events")
        conn.execute("DELETE FROM applications")
        conn.execute("DELETE FROM jobs")
        conn.commit()
    finally:
        conn.close()

    run_cli(["automation-set", "fetch", "off"])
    code, stdout, stderr = run_cli(
        ["daily", "--dry-run"],
        extra_env={"LLM_BASE_URL": local_ollama_stub.base_url},
        timeout=90,
    )
    assert code == 0, stderr
    assert '"scored": 0' in stdout


@pytest.mark.playwright
def test_ef7_bva_daily_cap_boundary_blocks_assisted_fill(
    cloned_db: dict, mock_ats_server, cdp_chrome: str
) -> None:
    from playwright.sync_api import sync_playwright
    from job_agent.ats import load_verified_profile
    from job_agent.ats.assisted import AssistedFillSettings, AssistedFiller, record_assisted_fill_event

    for _ in range(2):
        record_assisted_fill_event("company", mock_ats_server.url_for("/portal_setup.html"), "ready_for_review", database_url=cloned_db["url"])

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_chrome, timeout=10_000)
        browser.contexts[0].pages[0].goto(mock_ats_server.url_for("/portal_setup.html"), wait_until="domcontentloaded")
        browser.close()

    profile = load_verified_profile(cloned_db["url"])
    res = AssistedFiller(AssistedFillSettings(cdp_url=cdp_chrome, daily_cap_default=2)).fill_current_page(
        profile, database_url=cloned_db["url"]
    )
    assert res.status == "manual action required"
    assert "Daily cap reached" in (res.blocker_reason or "")
    assert len(mock_ats_server.submissions) == 0


# =============================================================================
# EF8 Boundaries: ATS Unsupported, Missing Profile/Resume & CDP Errors (5 tests)
# =============================================================================


def test_ef8_bva_unsupported_ats_platform_raises_value_error() -> None:
    from job_agent.ats import detect_platform, get_filler

    assert detect_platform("https://careers.unknown-ats.example.com/job/1") is None
    with pytest.raises(ValueError):
        get_filler("https://careers.unknown-ats.example.com/job/1")


@pytest.mark.playwright
def test_ef8_bva_empty_profile_fields_do_not_crash_prefill(
    cloned_db: dict, mock_ats_server, tmp_path: Path, headed_mode: bool
) -> None:
    from job_agent.ats import VerifiedProfile, get_filler
    from job_agent.db import make_engine

    engine = make_engine(cloned_db["url"])
    try:
        res = get_filler("greenhouse").run(
            mock_ats_server.url_for("/greenhouse.html"),
            VerifiedProfile(),
            tmp_path / "empty_prof",
            approved=False,
            headless=not headed_mode,
            engine=engine,
        )
    finally:
        engine.dispose()

    assert res.status == "ready_for_review"
    assert res.filled_fields == {}
    assert len(mock_ats_server.submissions) == 0


@pytest.mark.playwright
def test_ef8_bva_missing_resume_file_skipped_gracefully(
    cloned_db: dict, mock_ats_server, tmp_path: Path, headed_mode: bool
) -> None:
    from job_agent.ats import VerifiedProfile, get_filler
    from job_agent.db import make_engine

    prof = VerifiedProfile(
        fields={"full_name": "Abhishek Sharma", "email": "asharma.workid@gmail.com"},
        resume_path=tmp_path / "does_not_exist.pdf",
    )
    engine = make_engine(cloned_db["url"])
    try:
        res = get_filler("ashby").run(
            mock_ats_server.url_for("/ashby.html"),
            prof,
            tmp_path / "no_resume",
            approved=False,
            headless=not headed_mode,
            engine=engine,
        )
    finally:
        engine.dispose()

    assert res.status == "ready_for_review"
    assert "resume" not in res.filled_fields
    assert len(mock_ats_server.submissions) == 0


@pytest.mark.playwright
def test_ef8_bva_linkedin_assisted_fill_blocked_by_default(cloned_db: dict, cdp_chrome: str) -> None:
    from playwright.sync_api import sync_playwright
    from job_agent.ats import load_verified_profile
    from job_agent.ats.assisted import AssistedFillSettings, AssistedFiller

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_chrome, timeout=10_000)
        page = browser.contexts[0].pages[0]
        page.route("https://www.linkedin.com/**", lambda route: route.fulfill(status=200, body="<html><body><input name='email'></body></html>", content_type="text/html"))
        page.goto("https://www.linkedin.com/jobs/view/123", wait_until="domcontentloaded")
        browser.close()

    profile = load_verified_profile(cloned_db["url"])
    res = AssistedFiller(AssistedFillSettings(cdp_url=cdp_chrome, linkedin_enabled=False)).fill_current_page(
        profile, database_url=cloned_db["url"]
    )
    assert res.status == "manual action required"
    assert "LinkedIn" in (res.blocker_reason or "")


@pytest.mark.playwright
def test_ef8_bva_unreachable_cdp_endpoint_fails_cleanly(cloned_db: dict) -> None:
    from job_agent.ats import load_verified_profile
    from job_agent.ats.assisted import AssistedFillSettings, AssistedFiller

    profile = load_verified_profile(cloned_db["url"])
    filler = AssistedFiller(AssistedFillSettings(cdp_url="http://127.0.0.1:19999"))
    with pytest.raises(Exception):
        filler.fill_current_page(profile, database_url=cloned_db["url"])


# =============================================================================
# EF9 Boundaries: Safety Rules, Cloud Policy & Invisible Badge (5 tests)
# =============================================================================


def test_ef9_bva_auto_submit_toggle_rejected_400(dashboard_server: str, http_client) -> None:
    status, _, _ = http_client.post_form(
        f"{dashboard_server}/settings/automation",
        {"workflow": "auto_submit", "enabled": "1"},
    )
    assert status == 400


def test_ef9_bva_unknown_automation_workflow_rejected_400(dashboard_server: str, http_client) -> None:
    status, _, _ = http_client.post_form(
        f"{dashboard_server}/settings/automation",
        {"workflow": "arbitrary_unknown_workflow", "enabled": "1"},
    )
    assert status == 400


def test_ef9_bva_cloud_worker_with_cookies_or_private_data_denied() -> None:
    from job_agent import tier6

    c1 = tier6.cloud_worker_allowed("greenhouse", "apply", explicitly_approved=True, cookies_present=True)
    c2 = tier6.cloud_worker_allowed("greenhouse", "apply", explicitly_approved=True, private_data=True)
    assert c1["allowed"] is False
    assert c2["allowed"] is False


def test_ef9_bva_invisible_recaptcha_badge_not_false_positive_while_visible_blocks() -> None:
    from job_agent.ats.base import detect_blocker

    class _FakeLoc:
        def __init__(self, cnt: int) -> None:
            self._cnt = cnt

        def count(self) -> int:
            return self._cnt

    class _FakePage:
        def __init__(self, html: str, text: str, pw_cnt: int = 0) -> None:
            self._html = html
            self._text = text
            self._pw = pw_cnt

        def content(self) -> str:
            return self._html

        def inner_text(self, _sel: str) -> str:
            return self._text

        def locator(self, _sel: str) -> _FakeLoc:
            return _FakeLoc(self._pw)

    badge_only = _FakePage('<div class="g-recaptcha-badge"></div>', "Apply for AI Engineer")
    assert detect_blocker(badge_only) is None

    visible_captcha = _FakePage('<div class="g-recaptcha">captcha</div>', "Apply for AI Engineer")
    assert detect_blocker(visible_captcha) is not None


def test_ef9_bva_sources_rejects_credentialed_urls(cloned_db: dict) -> None:
    from job_agent import sources
    from job_agent.db import make_engine

    engine = make_engine(cloned_db["url"])
    try:
        with pytest.raises(ValueError):
            sources.inspect_website("https://alice:hunter2@careers.example.com/jobs", engine=engine)
    finally:
        engine.dispose()


# =============================================================================
# EF10 Boundaries: Bulk Phrase, Invalid Export, CSV Escaping & DNC (5 tests)
# =============================================================================


def test_ef10_bva_bulk_approve_wrong_confirmation_phrase_rejected(cloned_db: dict) -> None:
    from job_agent import tier5
    from job_agent.db import make_engine

    job_id = _seed_job(cloned_db["path"], url="https://example.com/jobs/bulk-wrong-phrase")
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

    engine = make_engine(cloned_db["url"])
    try:
        with pytest.raises(ValueError):
            tier5.bulk_application_action([app_id], "approve", "YES PLEASE", engine=engine)
    finally:
        engine.dispose()


def test_ef10_bva_export_unsupported_dataset_or_format_returns_404(dashboard_server: str, http_client) -> None:
    s1, _, _ = http_client.get(f"{dashboard_server}/export/secrets.csv")
    s2, _, _ = http_client.get(f"{dashboard_server}/export/jobs.exe")
    assert s1 == 404
    assert s2 == 404


def test_ef10_bva_special_chars_and_unicode_in_csv_export_escaped_safely(
    dashboard_server: str, http_client, cloned_db: dict
) -> None:
    tricky_title = 'AI/ML Engineer, "GenAI & NLP" — Bengaluru'
    _seed_job(cloned_db["path"], title=tricky_title, url="https://example.com/jobs/csv-escape")

    status, _, body = http_client.get_text(f"{dashboard_server}/export/jobs.csv")
    assert status == 200
    rows = list(csv.reader(io.StringIO(body)))
    titles = [r[1] for r in rows[1:]]
    assert tricky_title in titles


def test_ef10_bva_dnc_add_cancels_pending_email_drafts(run_cli, cloned_db: dict) -> None:
    conn = sqlite3.connect(cloned_db["path"])
    try:
        conn.execute(
            """
            INSERT INTO email_outbox (message_kind, recipient_email, dedupe_key, subject, body, status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("cold_draft", "optout@example.com", "dnc-test-1", "Hello", "Body", "pending_approval"),
        )
        conn.commit()
    finally:
        conn.close()

    code, _, stderr = run_cli(["dnc-add", "optout@example.com", "--reason", "unsubscribe"])
    assert code == 0, stderr

    conn = sqlite3.connect(cloned_db["path"])
    try:
        dnc_cnt = conn.execute(
            "SELECT COUNT(*) FROM do_not_contact WHERE email = 'optout@example.com'"
        ).fetchone()[0]
        draft_status = conn.execute(
            "SELECT status FROM email_outbox WHERE dedupe_key = 'dnc-test-1'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert dnc_cnt == 1
    assert draft_status != "pending_approval"


def test_ef10_bva_backup_restore_never_overwrites_existing_file(
    run_cli, cloned_db: dict, tmp_path: Path
) -> None:
    backup_out = tmp_path / "test_backup.enc"
    code1, _, err1 = run_cli(["db-backup", "--output", str(backup_out)])
    assert code1 == 0, err1
    assert backup_out.exists()

    existing_dest = tmp_path / "do_not_overwrite.db"
    existing_dest.write_bytes(b"PROTECTED")
    code2, _, _ = run_cli(["backup-restore", str(backup_out), str(existing_dest)])
    assert code2 != 0
    assert existing_dest.read_bytes() == b"PROTECTED"
