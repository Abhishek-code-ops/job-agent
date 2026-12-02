"""Shared fixtures, isolation guards, local stub servers, and markers for E2E tests."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import http.server
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socket
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

import pytest


# Ensure `src/` is importable for public-contract checks without installing editable package.
_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--live-net",
        action="store_true",
        default=False,
        help="Enable opt-in live internet Tier A source discovery and HTTP reachability tests.",
    )
    parser.addoption(
        "--live-target",
        action="store",
        default=None,
        help="Base URL of live running dashboard for read-only acceptance tests (e.g. http://127.0.0.1:8766).",
    )
    parser.addoption(
        "--headed",
        action="store_true",
        default=False,
        help="Run Playwright/Chromium browser sessions in visible headed mode.",
    )


def pytest_configure(config: pytest.Config) -> None:
    markers = [
        "e2e_harness: E2E harness isolation and fixture self-verification tests",
        "e2e_tier1: Tier 1 isolated happy-path feature tests",
        "e2e_tier2: Tier 2 boundary, negative, and corner-case tests",
        "e2e_tier3: Tier 3 pairwise cross-feature combination tests",
        "e2e_tier4: Tier 4 real-world end-to-end application workflow scenarios",
        "live_net: Opt-in live network discovery and HTTP 2xx/3xx reachability tests",
        "live_target: Opt-in read-only acceptance checks against live DB and http://127.0.0.1:8766/",
        "playwright: Tests executing real Chromium browser interactions via Playwright",
    ]
    for marker in markers:
        config.addinivalue_line("markers", marker)


def _live_e2e_env_enabled() -> bool:
    return os.getenv("JOB_AGENT_LIVE_E2E", "").strip() == "1"


def _resolve_live_target(config: pytest.Config) -> str | None:
    cli_val = config.getoption("--live-target")
    if cli_val:
        return str(cli_val).rstrip("/")
    env_target = os.getenv("JOB_AGENT_LIVE_TARGET", "").strip()
    if env_target:
        return env_target.rstrip("/")
    if _live_e2e_env_enabled():
        return "http://127.0.0.1:8766"
    return None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    live_net_enabled = bool(config.getoption("--live-net")) or _live_e2e_env_enabled()
    live_target = _resolve_live_target(config)

    skip_net = pytest.mark.skip(reason="Requires --live-net or JOB_AGENT_LIVE_E2E=1")
    skip_target = pytest.mark.skip(reason="Requires --live-target, JOB_AGENT_LIVE_TARGET, or JOB_AGENT_LIVE_E2E=1")

    for item in items:
        if "live_net" in item.keywords and not live_net_enabled:
            item.add_marker(skip_net)
        if "live_target" in item.keywords and not live_target:
            item.add_marker(skip_target)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _find_chrome_executable() -> Path | None:
    candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    ]
    local_app = os.getenv("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe")
        pw_root = Path(local_app) / "ms-playwright"
        if pw_root.exists():
            for child in sorted(pw_root.glob("chromium-*/chrome-win*/chrome.exe"), reverse=True):
                candidates.append(child)
            for child in sorted(pw_root.glob("chromium_headless_shell-*/chrome-headless-shell-win*/chrome-headless-shell.exe"), reverse=True):
                candidates.append(child)
    for cand in candidates:
        if cand.exists():
            return cand
    return None


def detect_playwright_available() -> tuple[bool, str]:
    """Detect whether Playwright package and local browser binaries are available without hanging."""
    if importlib.util.find_spec("playwright") is None:
        return False, "playwright package is not installed"
    chrome = _find_chrome_executable()
    if chrome is None:
        return False, "No local Chrome/Playwright Chromium executable found"
    return True, f"playwright available with browser: {chrome}"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass
class HttpClient:
    """Lightweight stdlib HTTP client preserving 303 redirect responses and headers."""

    timeout: float = 20.0

    def _request(
        self,
        method: str,
        url: str,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        follow_redirects: bool = False,
        timeout: float | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        handlers: list[Any] = [urllib.request.ProxyHandler({})]
        if not follow_redirects:
            handlers.append(_NoRedirectHandler())
        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
        try:
            with opener.open(req, timeout=timeout or self.timeout) as resp:
                return int(resp.status), {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as exc:
            body = exc.read() if exc.fp else b""
            return int(exc.code), {k.lower(): v for k, v in exc.headers.items()}, body

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        follow_redirects: bool = False,
        timeout: float | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        return self._request("GET", url, headers=headers, follow_redirects=follow_redirects, timeout=timeout)

    def get_text(self, url: str, **kwargs: Any) -> tuple[int, dict[str, str], str]:
        status, headers, body = self.get(url, **kwargs)
        return status, headers, body.decode("utf-8", errors="replace")

    def get_json(self, url: str, **kwargs: Any) -> tuple[int, dict[str, str], Any]:
        status, headers, text = self.get_text(url, **kwargs)
        return status, headers, json.loads(text)

    def post_form(
        self,
        url: str,
        data: dict[str, Any] | list[tuple[str, Any]] | None = None,
        *,
        headers: dict[str, str] | None = None,
        follow_redirects: bool = False,
        timeout: float | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        encoded = urllib.parse.urlencode(data or {}, doseq=True).encode("utf-8")
        req_headers = {"Content-Type": "application/x-www-form-urlencoded", **(headers or {})}
        return self._request(
            "POST",
            url,
            data=encoded,
            headers=req_headers,
            follow_redirects=follow_redirects,
            timeout=timeout,
        )


@dataclass
class OllamaStubHandle:
    base_url: str
    root_url: str
    requests: list[dict[str, Any]] = field(default_factory=list)
    mode: str = "valid"  # valid | fabricated


@dataclass
class MockAtsServerHandle:
    base_url: str
    submissions: list[dict[str, Any]] = field(default_factory=list)

    def url_for(self, path: str) -> str:
        clean = path if path.startswith("/") else f"/{path}"
        return f"{self.base_url}{clean}"


class _ReusableThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return _REPO_ROOT


@pytest.fixture(scope="session")
def venv_python(repo_root: Path) -> Path:
    exe = repo_root / ".venv" / "Scripts" / "python.exe"
    assert exe.exists(), f"Expected virtualenv Python at {exe}"
    return exe


@pytest.fixture(scope="session")
def headed_mode(request: pytest.FixtureRequest) -> bool:
    return bool(request.config.getoption("--headed"))


@pytest.fixture(scope="session")
def live_target_url(request: pytest.FixtureRequest) -> str | None:
    return _resolve_live_target(request.config)


@pytest.fixture()
def cloned_db(tmp_path: Path, repo_root: Path) -> dict[str, Any]:
    prod_db = repo_root / "data" / "job_agent.db"
    assert prod_db.exists(), f"Production DB missing at {prod_db}"
    before_sha = _sha256_file(prod_db)

    dest = (tmp_path / "e2e_job_agent.db").resolve()
    src_conn = sqlite3.connect(f"file:{prod_db.as_posix()}?mode=ro", uri=True)
    dst_conn = sqlite3.connect(dest)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    try:
        yield {"path": dest, "url": f"sqlite:///{dest.as_posix()}"}
    finally:
        after_sha = _sha256_file(prod_db)
        assert after_sha == before_sha, (
            f"Production DB {prod_db} was modified during isolated test! "
            f"before={before_sha} after={after_sha}"
        )


def _snapshot_tree(root: Path) -> set[Path]:
    if not root.exists():
        return set()
    entries: set[Path] = set()
    for item in root.rglob("*"):
        entries.add(item.resolve())
    return entries


@pytest.fixture()
def clean_data_artifacts(repo_root: Path):
    data_dir = repo_root / "data"
    tracked_dirs = [
        data_dir / "logs",
        data_dir / "cover_letters",
        data_dir / "custom_cvs",
        data_dir / "screenshots",
        data_dir / "backups",
    ]
    pre_dirs = {d: d.exists() for d in tracked_dirs}
    pre_entries: set[Path] = set()
    for d in tracked_dirs:
        pre_entries |= _snapshot_tree(d)

    pre_summaries: set[Path] = set()
    if data_dir.exists():
        for pattern in ("daily_summary_*.md", "email_report_*.md", "model_benchmark.json"):
            pre_summaries.update(p.resolve() for p in data_dir.glob(pattern))

    try:
        yield
    finally:
        if data_dir.exists():
            for pattern in ("daily_summary_*.md", "email_report_*.md", "model_benchmark.json"):
                for p in data_dir.glob(pattern):
                    if p.resolve() not in pre_summaries and p.is_file():
                        p.unlink(missing_ok=True)

        for d in tracked_dirs:
            if not d.exists():
                continue
            current = sorted(_snapshot_tree(d), key=lambda p: len(p.parts), reverse=True)
            for item in current:
                if item in pre_entries:
                    continue
                if item.is_file() or item.is_symlink():
                    item.unlink(missing_ok=True)
                elif item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
            if not pre_dirs[d] and d.exists():
                try:
                    if not any(d.iterdir()):
                        d.rmdir()
                except OSError:
                    pass


@pytest.fixture()
def run_cli(repo_root: Path, venv_python: Path, cloned_db: dict[str, Any], clean_data_artifacts: None):
    def _runner(
        args: list[str],
        *,
        extra_env: dict[str, str] | None = None,
        timeout: int = 60,
        db_url: str | None = None,
    ) -> tuple[int, str, str]:
        env = os.environ.copy()
        env["DATABASE_URL"] = db_url or cloned_db["url"]
        env["PYTHONUTF8"] = "1"
        if extra_env:
            env.update(extra_env)
        proc = subprocess.run(
            [str(venv_python), "run.py", *args],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout, proc.stderr

    return _runner


@pytest.fixture()
def http_client() -> HttpClient:
    return HttpClient()


@pytest.fixture()
def dashboard_server(
    repo_root: Path,
    venv_python: Path,
    cloned_db: dict[str, Any],
    clean_data_artifacts: None,
    http_client: HttpClient,
):
    port = _free_loopback_port()
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["DATABASE_URL"] = cloned_db["url"]
    env["PYTHONUTF8"] = "1"

    proc = subprocess.Popen(
        [
            str(venv_python),
            "-m",
            "uvicorn",
            "job_agent.dashboard:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(repo_root),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    deadline = time.monotonic() + 25.0
    last_err: str | None = None
    ready = False
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate(timeout=3)
            raise RuntimeError(
                f"uvicorn exited prematurely (code={proc.returncode}):\nSTDOUT:\n{out}\nSTDERR:\n{err}"
            )
        try:
            status, _, payload = http_client.get_json(f"{base_url}/healthz", timeout=2.0)
            if status == 200 and isinstance(payload, dict) and payload.get("status") == "healthy":
                ready = True
                break
            last_err = f"status={status}, payload={payload}"
        except Exception as exc:
            last_err = repr(exc)
        time.sleep(0.2)

    if not ready:
        proc.terminate()
        try:
            out, err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
        raise RuntimeError(f"dashboard_server failed readiness poll ({last_err}):\nSTDOUT:\n{out}\nSTDERR:\n{err}")

    try:
        yield base_url
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


@pytest.fixture()
def local_ollama_stub():
    port = _free_loopback_port()
    handle = OllamaStubHandle(
        base_url=f"http://127.0.0.1:{port}/v1",
        root_url=f"http://127.0.0.1:{port}",
    )

    def _build_content(prompt: str) -> str:
        if "FACT BANK:" in prompt:
            raw_json = prompt.split("FACT BANK:", 1)[1].strip()
            try:
                catalog = json.loads(raw_json)
                ids = [int(item["id"]) for item in catalog if "id" in item]
            except Exception:
                ids = []
            return json.dumps({"fact_ids": ids})
        if "SELECTED FACTS:" in prompt:
            raw_json = prompt.split("SELECTED FACTS:", 1)[1].strip()
            try:
                selected = json.loads(raw_json)
            except Exception:
                selected = []
            if handle.mode == "fabricated":
                rewrites = [
                    {
                        "fact_id": int(item["fact_id"]),
                        "text": f"{item.get('source_text', '')} plus fabricated 999% Kubernetes QuantumBoost",
                    }
                    for item in selected
                    if "fact_id" in item
                ]
            else:
                rewrites = [
                    {
                        "fact_id": int(item["fact_id"]),
                        "text": str(item.get("source_text", "")),
                    }
                    for item in selected
                    if "fact_id" in item
                ]
            return json.dumps({"rewrites": rewrites}, ensure_ascii=False)
        return json.dumps({"ok": True})

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/api/tags":
                body = json.dumps({"models": [{"name": "qwen3:8b-q4_K_M"}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw_body = self.rfile.read(length)
            payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            messages = payload.get("messages") or []
            prompt = str(messages[-1].get("content", "")) if messages else ""
            handle.requests.append({"path": self.path, "model": payload.get("model"), "prompt_len": len(prompt)})

            content = _build_content(prompt)
            if self.path == "/api/chat":
                resp = {
                    "model": payload.get("model", "qwen3:8b-q4_K_M"),
                    "message": {"role": "assistant", "content": content},
                    "done": True,
                    "prompt_eval_count": 25,
                    "eval_count": 25,
                }
            elif self.path in ("/v1/chat/completions", "/chat/completions"):
                resp = {
                    "id": "chatcmpl-stub",
                    "object": "chat.completion",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
                    "usage": {"prompt_tokens": 25, "completion_tokens": 25, "total_tokens": 50},
                }
            else:
                self.send_response(404)
                self.end_headers()
                return

            body = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = _ReusableThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield handle
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


_ATS_HTML_PAGES: dict[str, str] = {
    "/greenhouse.html": """<!doctype html>
<html><head><title>Greenhouse AI/ML Application</title></head>
<body>
  <h1>AI/ML Engineer — Greenhouse Demo</h1>
  <form id="application_form" action="/submit" method="post" enctype="multipart/form-data">
    <div class="field"><label for="first_name">First Name</label><input id="first_name" name="first_name" type="text"></div>
    <div class="field"><label for="last_name">Last Name</label><input id="last_name" name="last_name" type="text"></div>
    <div class="field"><label for="email">Email</label><input id="email" name="email" type="email"></div>
    <div class="field"><label for="phone">Phone</label><input id="phone" name="phone" type="tel"></div>
    <div class="field"><label for="resume">Resume/CV</label><input id="resume" name="resume" type="file"></div>
    <div class="field"><label for="linkedin">LinkedIn Profile</label><input id="linkedin" name="linkedin" type="text"></div>
    <div class="field"><label for="github">GitHub Profile</label><input id="github" name="github" type="text"></div>
    <div class="field"><label for="website">Website</label><input id="website" name="website" type="text"></div>
    <div class="field"><label for="why_join">Why do you want to join our AI team?</label><input id="why_join" name="why_join" type="text" required></div>
    <button type="submit">Submit Application</button>
  </form>
</body></html>""",
    "/lever.html": """<!doctype html>
<html><head><title>Lever GenAI Application</title></head>
<body>
  <h1>Generative AI Engineer — Lever Demo</h1>
  <form action="/submit" method="post" enctype="multipart/form-data">
    <label>Full Name <input name="name" type="text"></label>
    <label>Email <input name="email" type="email"></label>
    <label>Phone <input name="phone" type="tel"></label>
    <label>Location
      <input id="location-input" name="location" type="text" autocomplete="off">
      <div class="dropdown-results" style="display:none;"></div>
    </label>
    <label>Resume <input name="resume" type="file"></label>
    <label>LinkedIn <input name="urls[LinkedIn]" type="text"></label>
    <label>GitHub <input name="urls[GitHub]" type="text"></label>
    <label>Portfolio <input name="urls[Portfolio]" type="text"></label>
    <div class="application-question"><label class="application-label">What notice period applies?</label><input name="notice" type="text"></div>
    <button type="submit">Submit</button>
  </form>
  <script>
    const locInput = document.getElementById('location-input');
    const dd = document.querySelector('.dropdown-results');
    locInput.addEventListener('input', function() {
      dd.style.display = 'block';
      dd.innerHTML = '<div id="location-0" class="dropdown-location">' + (locInput.value || 'India') + '</div>';
      document.getElementById('location-0').onclick = function() {
        locInput.value = this.innerText;
        locInput.setCustomValidity('');
        dd.style.display = 'none';
      };
    });
  </script>
</body></html>""",
    "/ashby.html": """<!doctype html>
<html><head><title>Ashby NLP Application</title></head>
<body>
  <h1>NLP Engineer — Ashby Demo</h1>
  <form action="/submit" method="post" enctype="multipart/form-data">
    <div class="ashby-application-form-field"><label>Name</label><input name="_systemfield_name" type="text"></div>
    <div class="ashby-application-form-field"><label>Email</label><input name="_systemfield_email" type="email"></div>
    <div class="ashby-application-form-field"><label>Phone</label><input type="tel" name="phone"></div>
    <div class="ashby-application-form-field"><label>Resume</label><input type="file" name="resume"></div>
    <div class="ashby-application-form-field"><label>LinkedIn</label><input aria-label="LinkedIn" name="linkedin" type="text"></div>
    <div class="ashby-application-form-field"><label>GitHub</label><input aria-label="GitHub" name="github" type="text"></div>
    <div class="ashby-application-form-field"><label>Do you require visa sponsorship?</label><input name="visa" type="text"></div>
    <button type="submit">Submit</button>
  </form>
</body></html>""",
    "/workable.html": """<!doctype html>
<html><head><title>Workable MLOps Application</title></head>
<body>
  <h1>MLOps Engineer — Workable Demo</h1>
  <form action="/submit" method="post" enctype="multipart/form-data">
    <div data-ui="question"><label>First Name</label><input name="firstname" data-ui="firstname" type="text"></div>
    <div data-ui="question"><label>Last Name</label><input name="lastname" data-ui="lastname" type="text"></div>
    <div data-ui="question"><label>Email</label><input name="email" data-ui="email" type="email"></div>
    <div data-ui="question"><label>Phone</label><input name="phone" data-ui="phone" type="tel"></div>
    <div data-ui="question"><label>Resume</label><input type="file" data-ui="resume" name="resume"></div>
    <div data-ui="question"><label>LinkedIn</label><input name="linkedin" aria-label="LinkedIn" type="text"></div>
    <div data-ui="question"><label>Expected CTC in INR</label><input name="salary" type="text"></div>
    <button type="submit">Submit</button>
  </form>
</body></html>""",
    "/portal_setup.html": """<!doctype html>
<html><head><title>Job Portal Profile Setup</title></head>
<body>
  <h1>Candidate Profile Setup</h1>
  <form action="/submit" method="post" enctype="multipart/form-data">
    <label>Full Name <input name="full_name" type="text"></label><br>
    <label>Email <input name="email" type="email"></label><br>
    <label>Phone <input name="phone" type="tel"></label><br>
    <label>Location <input name="location" type="text"></label><br>
    <label>LinkedIn <input name="linkedin_url" type="text"></label><br>
    <label>GitHub <input name="github_url" type="text"></label><br>
    <label>Resume <input name="resume" type="file"></label><br>
    <label>Headline <input name="headline" aria-label="Headline" type="text" required></label><br>
    <button type="submit">Save Profile</button>
  </form>
</body></html>""",
    "/blocker_captcha.html": """<!doctype html>
<html><head><title>CAPTCHA Gate</title></head>
<body>
  <h1>Security Verification</h1>
  <p>Please verify you are human to continue.</p>
  <div class="g-recaptcha" style="width:300px;height:80px;display:block;border:1px solid #ccc;">reCAPTCHA</div>
  <form action="/submit" method="post">
    <input name="email" type="email">
    <button type="submit">Submit</button>
  </form>
</body></html>""",
    "/blocker_login.html": """<!doctype html>
<html><head><title>Login Wall</title></head>
<body>
  <h1>Sign in to continue</h1>
  <form action="/submit" method="post">
    <input name="email" type="email">
    <input name="password" type="password">
    <button type="submit">Log In</button>
  </form>
</body></html>""",
    "/blocker_2fa.html": """<!doctype html>
<html><head><title>2FA Challenge</title></head>
<body>
  <h1>Two-Factor Authentication</h1>
  <p>Enter your two-factor verification code from your authenticator app.</p>
  <form action="/submit" method="post">
    <input name="otp" type="text">
    <button type="submit">Verify</button>
  </form>
</body></html>""",
}


@pytest.fixture()
def mock_ats_server():
    port = _free_loopback_port()
    handle = MockAtsServerHandle(base_url=f"http://127.0.0.1:{port}")

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            path = urllib.parse.urlsplit(self.path).path
            if path in _ATS_HTML_PAGES:
                body = _ATS_HTML_PAGES[path].encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw_body = self.rfile.read(length)
            handle.submissions.append(
                {
                    "path": self.path,
                    "content_type": self.headers.get("Content-Type", ""),
                    "body": raw_body.decode("utf-8", errors="replace"),
                }
            )
            body = b"Thank you for applying. Application confirmation ID: TEST-12345"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = _ReusableThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield handle
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.fixture()
def cdp_chrome(tmp_path: Path, headed_mode: bool):
    chrome_exe = _find_chrome_executable()
    if chrome_exe is None:
        raise RuntimeError("No local Chrome/Chromium executable available for cdp_chrome fixture")

    port = _free_loopback_port()
    user_data_dir = tmp_path / "chrome_cdp_profile"
    user_data_dir.mkdir(parents=True, exist_ok=True)
    args = [
        str(chrome_exe),
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-gpu",
    ]
    if not headed_mode:
        args.append("--headless=new")
    args.append("about:blank")

    proc = subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    cdp_url = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + 15.0
    ready = False
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Chrome CDP exited early with code {proc.returncode}")
        try:
            with opener.open(f"{cdp_url}/json/version", timeout=1.5) as resp:
                if resp.status == 200:
                    ready = True
                    break
        except Exception:
            time.sleep(0.2)

    if not ready:
        proc.terminate()
        proc.wait(timeout=5)
        raise RuntimeError(f"Chrome CDP did not become ready on {cdp_url}")

    try:
        yield cdp_url
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
