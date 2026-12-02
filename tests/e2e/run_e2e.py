"""Unified E2E runner for job-agent with Windows-safe --basetemp handling."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


TIER_TARGETS = {
    "harness": "tests/e2e/test_harness_selfcheck.py",
    "1": "tests/e2e/test_tier1_features.py",
    "2": "tests/e2e/test_tier2_boundaries.py",
    "3": "tests/e2e/test_tier3_combinations.py",
    "4": "tests/e2e/test_tier4_workflows.py",
    "all": "tests/e2e",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run job-agent opaque-box E2E test suite.")
    parser.add_argument(
        "--tier",
        choices=["harness", "1", "2", "3", "4", "all"],
        default="all",
        help="Which E2E tier to run (default: all).",
    )
    parser.add_argument("--live-net", action="store_true", help="Enable live internet source discovery tests.")
    parser.add_argument("--live-target", default=None, help="Live dashboard base URL for read-only acceptance tests.")
    parser.add_argument("--headed", action="store_true", help="Run Playwright browsers in visible headed mode.")
    parser.add_argument("--basetemp", default=None, help="Custom pytest --basetemp directory.")
    parser.add_argument("--junit-xml", default=None, help="Optional JUnit XML output path.")
    parser.add_argument("-k", dest="keyword", default=None, help="Optional pytest -k expression.")
    parser.add_argument("-q", "--quiet", action="store_true", help="Pass -q to pytest.")
    args, extra = parser.parse_known_args(argv)

    repo_root = Path(__file__).resolve().parents[2]
    venv_python = repo_root / ".venv" / "Scripts" / "python.exe"
    python_exe = str(venv_python if venv_python.exists() else Path(sys.executable))

    custom_basetemp = args.basetemp is not None
    if args.basetemp:
        basetemp = Path(args.basetemp).resolve()
    else:
        temp_root = Path(os.environ.get("TEMP") or tempfile.gettempdir()) / "job_agent_e2e_basetemp"
        temp_root.mkdir(parents=True, exist_ok=True)
        basetemp = (temp_root / f"run_{os.getpid()}_{int(time.time())}").resolve()

    basetemp.parent.mkdir(parents=True, exist_ok=True)
    if basetemp.exists():
        shutil.rmtree(basetemp, ignore_errors=True)

    target = TIER_TARGETS[args.tier]
    cmd = [python_exe, "-m", "pytest", target, f"--basetemp={basetemp}"]
    cmd.append("-q" if args.quiet else "-v")
    if args.live_net:
        cmd.append("--live-net")
    if args.live_target:
        cmd.extend(["--live-target", args.live_target])
    if args.headed:
        cmd.append("--headed")
    if args.junit_xml:
        cmd.extend(["--junitxml", args.junit_xml])
    if args.keyword:
        cmd.extend(["-k", args.keyword])
    cmd.extend(extra)

    print(f"[run_e2e] tier={args.tier} target={target}")
    print(f"[run_e2e] basetemp={basetemp}")
    print(f"[run_e2e] cmd={' '.join(cmd)}", flush=True)

    started = time.monotonic()
    try:
        proc = subprocess.run(cmd, cwd=str(repo_root))
        elapsed = time.monotonic() - started
        print(f"\n[run_e2e] SUMMARY: tier={args.tier} exit_code={proc.returncode} duration={elapsed:.2f}s")
        return int(proc.returncode)
    finally:
        if not custom_basetemp and basetemp.exists():
            shutil.rmtree(basetemp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
