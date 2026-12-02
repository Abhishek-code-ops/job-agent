"""Command entry point with an explicit supported-interpreter check."""
from __future__ import annotations

import sys
from pathlib import Path


def supported_python(version_info=None) -> bool:
    version_info = version_info or sys.version_info
    return (3, 11) <= tuple(version_info[:2]) < (3, 13)


def main() -> int:
    if not supported_python():
        print(
            "Unsupported Python version. Use Python 3.11 or 3.12; "
            "on Windows, create the environment with `py -3.12 -m venv .venv` "
            "and run `.venv\\Scripts\\python.exe run.py ...`.",
            file=sys.stderr,
        )
        return 2

    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
    from job_agent.cli import main as cli_main

    return cli_main()


if __name__ == "__main__":
    raise SystemExit(main())
