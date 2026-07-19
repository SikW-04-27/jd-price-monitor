#!/usr/bin/env python3
"""Install a macOS LaunchAgent that runs the deterministic extension pipeline."""
import argparse
import plistlib
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
LABEL = "local.jd-cart-price-monitor"


def main():
    parser = argparse.ArgumentParser(description="安装 macOS 每日购物车检查任务")
    parser.add_argument("--hour", type=int, default=9)
    parser.add_argument("--minute", type=int, default=0)
    args = parser.parse_args()
    if not 0 <= args.hour <= 23 or not 0 <= args.minute <= 59:
        parser.error("时间不正确")
    target_dir = Path.home() / "Library" / "LaunchAgents"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{LABEL}.plist"
    logs = ROOT / ".run"
    logs.mkdir(exist_ok=True)
    payload = {
        "Label": LABEL,
        "ProgramArguments": [
            sys.executable,
            str(ROOT / "scripts" / "run_cart_daily.py"),
            "--project",
            str(ROOT),
        ],
        "WorkingDirectory": str(ROOT),
        "StartCalendarInterval": {"Hour": args.hour, "Minute": args.minute},
        "StandardOutPath": str(logs / "daily.log"),
        "StandardErrorPath": str(logs / "daily-error.log"),
    }
    target.write_bytes(plistlib.dumps(payload))
    subprocess.run(["launchctl", "unload", str(target)], capture_output=True)
    subprocess.run(["launchctl", "load", str(target)], check=True)
    print(f"已安装：每天 {args.hour:02d}:{args.minute:02d} 执行")
    print(f"配置文件：{target}")
    print("该任务只生成确定性 JSON；如需 AI 建议，请使用仓库内 Codex Skill 创建 Codex 自动任务。")


if __name__ == "__main__":
    main()
