#!/usr/bin/env python3
"""Control the on-demand macOS worker used by the Codex daily task."""

import os
import subprocess
import sys


LABEL = "local.jd-cart-price-worker"


def launch_target():
    return f"gui/{os.getuid()}/{LABEL}"


def run_launchctl(*arguments):
    return subprocess.run(
        ["launchctl", *arguments],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def is_installed():
    if sys.platform != "darwin":
        return False
    return run_launchctl("print", launch_target()).returncode == 0


def start_worker():
    """Start the full deterministic workflow outside the Codex app sandbox."""
    if not is_installed():
        return False, "not_installed"
    result = run_launchctl("kickstart", "-k", launch_target())
    if result.returncode == 0:
        return True, "started"
    detail = (result.stderr or result.stdout).strip().replace("\n", " ")
    return False, detail[:200] or f"launchctl_exit_{result.returncode}"
