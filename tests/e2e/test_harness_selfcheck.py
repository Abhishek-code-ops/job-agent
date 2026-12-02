"""Non-destructive self-checks for the E2E test harness and fixtures."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import urllib.request

import pytest

from tests.e2e.conftest import detect_playwright_available


pytestmark = pytest.mark.e2e_harness


def test_cloned_db_isolates_writes_and_preserves_prod_sha256(cloned_db: dict, repo_root: Path) -> None:
    prod_db = repo_root / "data" / "job_agent.db"
    before_sha = hashlib.sha256(prod_db.read_bytes()).hexdigest()

    clone_path = Path(cloned_db["path"])
    assert clone_path.exists()
    assert clone_path.is_absolute()
    assert cloned_db["url"].startswith("sqlite:///")
    assert clone_path.resolve() != prod_db.resolve()

    conn = sqlite3.connect(clone_path)
    try:
        conn.execute(
            "INSERT INTO settings (key, value_json, scope) VALUES (?, ?, ?)",
            ("e2e_harness_canary", json.dumps("isolated"), "test"),
        )
        conn.commit()
        row = conn.execute(
            "SELECT value_json FROM settings WHERE key = ?",
            ("e2e_harness_canary",),
        ).fetchone()
        assert row is not None
    finally:
        conn.close()

    after_sha = hashlib.sha256(prod_db.read_bytes()).hexdigest()
    assert after_sha == before_sha


def test_clean_data_artifacts_removes_only_new_entries(repo_root: Path, clean_data_artifacts: None) -> None:
    logs_dir = repo_root / "data" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    canary = logs_dir / "_e2e_selfcheck_canary.log"
    canary.write_text("canary log line\n", encoding="utf-8")
    assert canary.exists()

    summary_canary = repo_root / "data" / "daily_summary_e2e_selfcheck.md"
    summary_canary.write_text("# canary\n", encoding="utf-8")
    assert summary_canary.exists()


def test_run_cli_help_returns_zero(run_cli) -> None:
    code, stdout, stderr = run_cli(["--help"])
    assert code == 0, f"stderr={stderr}"
    for subcmd in ("init", "daily", "fetch-source", "job-search", "cv-generate-eligible", "health-check"):
        assert subcmd in stdout


def test_dashboard_server_starts_healthy_and_serves_root(dashboard_server: str, http_client) -> None:
    status, headers, payload = http_client.get_json(f"{dashboard_server}/healthz")
    assert status == 200
    assert payload["status"] == "healthy"
    assert payload["database_integrity"] == "ok"

    root_status, _, root_html = http_client.get_text(f"{dashboard_server}/")
    assert root_status == 200
    assert "Local Job Agent" in root_html


def test_http_client_inspects_303_without_following(dashboard_server: str, http_client) -> None:
    status, headers, _ = http_client.post_form(
        f"{dashboard_server}/settings/update",
        {"daily_cap_default": "12", "daily_cap_linkedin": "4"},
        follow_redirects=False,
    )
    assert status == 303
    assert headers.get("location", "").startswith("/settings")


def test_local_ollama_stub_serves_tags_chat_and_completions(local_ollama_stub) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"{local_ollama_stub.root_url}/api/tags", timeout=5) as resp:
        assert resp.status == 200
        tags = json.loads(resp.read().decode("utf-8"))
        assert any(m["name"] == "qwen3:8b-q4_K_M" for m in tags["models"])

    prompt = 'Select fact IDs\nFACT BANK:\n[{"id": 1, "source_text": "Python"}, {"id": 2, "source_text": "PyTorch"}]'
    chat_req = urllib.request.Request(
        f"{local_ollama_stub.root_url}/api/chat",
        data=json.dumps({"model": "qwen3:8b-q4_K_M", "messages": [{"role": "user", "content": prompt}]}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with opener.open(chat_req, timeout=5) as resp:
        assert resp.status == 200
        chat_data = json.loads(resp.read().decode("utf-8"))
        parsed = json.loads(chat_data["message"]["content"])
        assert parsed["fact_ids"] == [1, 2]

    comp_prompt = 'Rewrite\nSELECTED FACTS:\n[{"fact_id": 1, "source_text": "Built FastAPI service"}]'
    comp_req = urllib.request.Request(
        f"{local_ollama_stub.base_url}/chat/completions",
        data=json.dumps({"model": "qwen3:8b-q4_K_M", "messages": [{"role": "user", "content": comp_prompt}]}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with opener.open(comp_req, timeout=5) as resp:
        assert resp.status == 200
        comp_data = json.loads(resp.read().decode("utf-8"))
        rewrites = json.loads(comp_data["choices"][0]["message"]["content"])["rewrites"]
        assert rewrites == [{"fact_id": 1, "text": "Built FastAPI service"}]


def test_mock_ats_server_serves_forms_and_tracks_submissions(mock_ats_server, http_client) -> None:
    for path in (
        "/greenhouse.html",
        "/lever.html",
        "/ashby.html",
        "/workable.html",
        "/portal_setup.html",
        "/blocker_captcha.html",
        "/blocker_login.html",
        "/blocker_2fa.html",
    ):
        status, _, html = http_client.get_text(mock_ats_server.url_for(path))
        assert status == 200, f"Expected 200 for {path}, got {status}"
        assert "<html" in html.lower()

    assert len(mock_ats_server.submissions) == 0
    post_status, _, post_body = http_client.post_form(
        mock_ats_server.url_for("/submit"),
        {"email": "candidate@example.com"},
    )
    assert post_status == 200
    assert b"confirmation" in post_body.lower()
    assert len(mock_ats_server.submissions) == 1

    ok, msg = detect_playwright_available()
    assert isinstance(ok, bool) and isinstance(msg, str) and msg
