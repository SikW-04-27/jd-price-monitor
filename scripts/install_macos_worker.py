#!/usr/bin/env python3
"""Install the dormant LaunchAgent that runs the full deterministic workflow."""

import argparse
import os
import plistlib
import subprocess
import sys
from pathlib import Path

try:
    from scripts.macos_worker import LABEL, launch_target
except ModuleNotFoundError:
    from macos_worker import LABEL, launch_target


ROOT = Path(__file__).resolve().parent.parent
LEGACY_LABEL = "local.jd-cart-price-receiver"


def payload(python_executable=None):
    run_dir = ROOT / ".run"
    return {
        "Label": LABEL,
        "ProgramArguments": [python_executable or sys.executable, str(ROOT / "scripts" / "run_cart_worker.py")],
        "WorkingDirectory": str(ROOT),
        "ProcessType": "Background",
        "ThrottleInterval": 5,
        "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"},
        "StandardOutPath": str(run_dir / "worker.log"),
        "StandardErrorPath": str(run_dir / "worker-error.log"),
    }


def launchctl(*arguments, check=False):
    return subprocess.run(
        ["launchctl", *arguments], check=check,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


def main():
    parser = argparse.ArgumentParser(description="安装按需运行的京东购物车确定性执行器")
    parser.add_argument("--uninstall", action="store_true", help="停止并移除执行器")
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("该安装器只支持 macOS")

    target_dir = Path.home() / "Library" / "LaunchAgents"
    target = target_dir / f"{LABEL}.plist"
    domain = f"gui/{os.getuid()}"

    if args.uninstall:
        launchctl("bootout", launch_target())
        if target.exists():
            target.unlink()
        print(f"已移除：{LABEL}")
        return 0

    target_dir.mkdir(parents=True, exist_ok=True)
    (ROOT / ".run").mkdir(exist_ok=True)
    target.write_bytes(plistlib.dumps(payload(), sort_keys=True))
    launchctl("bootout", launch_target())
    launchctl("bootstrap", domain, str(target), check=True)
    launchctl("enable", launch_target(), check=True)

    legacy_target = target_dir / f"{LEGACY_LABEL}.plist"
    launchctl("bootout", f"{domain}/{LEGACY_LABEL}")
    if legacy_target.exists():
        legacy_target.unlink()

    print(f"已安装按需执行器：{LABEL}")
    print(f"配置文件：{target}")
    print("执行器不会常驻；Codex 唤醒它完成采集，服务随任务自动关闭。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
