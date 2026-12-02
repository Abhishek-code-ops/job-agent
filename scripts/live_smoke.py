"""Run a read-only HTTP smoke check against an isolated temporary database."""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
PYTHON = sys.executable
ROUTES = (
    "/healthz",
    "/",
    "/jobs",
    "/sources",
    "/companies",
    "/applications",
    "/cvs",
    "/inbox",
    "/networking",
    "/freelance",
    "/career",
    "/interviews",
    "/offers",
    "/analytics",
    "/calendar",
    "/settings",
)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="job-agent-smoke-") as temp:
        db_path = (Path(temp) / "smoke.db").as_posix()
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        env["DATABASE_URL"] = f"sqlite:///{db_path}"
        init = subprocess.run(
            [PYTHON, str(ROOT / "run.py"), "init"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if init.returncode:
            print("FAIL isolated database initialization")
            print((init.stderr or init.stdout).strip())
            return 1
        print("PASS isolated database initialization")

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        server = subprocess.Popen(
            [PYTHON, "-m", "uvicorn", "job_agent.dashboard:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            health_error = "no response"
            for _ in range(50):
                if server.poll() is not None:
                    detail = server.stderr.read() if server.stderr else ""
                    print("FAIL dashboard startup")
                    print(detail.strip())
                    return 1
                try:
                    with urlopen(base + "/healthz", timeout=1) as response:
                        health = json.loads(response.read())
                    if health.get("status") == "healthy":
                        print("PASS GET /healthz -> healthy")
                        break
                except HTTPError as exc:
                    health_error = f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:500]}"
                except (OSError, URLError, json.JSONDecodeError) as exc:
                    health_error = f"{type(exc).__name__}: {exc}"
                    time.sleep(0.2)
            else:
                print(f"FAIL GET /healthz -> {health_error}")
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
                detail = server.stderr.read().strip() if server.stderr else ""
                if detail:
                    print("Dashboard server output:")
                    print(detail)
                return 1

            failures = 0
            for route in ROUTES[1:]:
                try:
                    with urlopen(base + route, timeout=5) as response:
                        status = response.status
                    if status != 200:
                        raise RuntimeError(f"HTTP {status}")
                    print(f"PASS GET {route} -> {status}")
                except Exception as exc:
                    failures += 1
                    print(f"FAIL GET {route} -> {type(exc).__name__}: {exc}")
            print(f"Result: {len(ROUTES) - 1 - failures}/{len(ROUTES) - 1} dashboard pages passed")
            return int(failures != 0)
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
