#!/usr/bin/env python3
"""Thin Skill wrapper around the repository-owned deterministic runner."""

import argparse
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Run one JD cart snapshot and emit compact JSON")
    parser.add_argument("--project", required=True)
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--keep-server", action="store_true")
    args = parser.parse_args()
    project = Path(args.project).expanduser().resolve()
    runner = project / "scripts" / ("run_via_launch_agent.py" if sys.platform == "darwin" else "run_cart_daily.py")
    if not runner.is_file():
        print(f'{{"ok":false,"error_code":"invalid_project","error":"找不到 {runner}"}}')
        return 2
    command = [sys.executable, str(runner), "--project", str(project), "--timeout", str(args.timeout)]
    if args.keep_server and runner.name == "run_cart_daily.py":
        command.append("--keep-server")
    return subprocess.run(command, cwd=project).returncode


if __name__ == "__main__":
    raise SystemExit(main())
