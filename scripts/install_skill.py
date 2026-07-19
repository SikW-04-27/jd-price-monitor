#!/usr/bin/env python3
"""Install the repository-owned Codex Skill into the user's Skill directory."""

import argparse
import shutil
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "skills" / "jd-cart-daily"


def main():
    parser = argparse.ArgumentParser(description="安装或更新 jd-cart-daily Codex Skill")
    parser.add_argument(
        "--target",
        type=Path,
        default=Path.home() / ".codex" / "skills" / "jd-cart-daily",
        help="Skill 安装目录",
    )
    parser.add_argument("--dry-run", action="store_true", help="只显示目标，不写入文件")
    args = parser.parse_args()
    target = args.target.expanduser().resolve()
    required = [SOURCE / "SKILL.md", SOURCE / "agents" / "openai.yaml", SOURCE / "scripts" / "run_daily.py"]
    if not all(path.is_file() for path in required):
        raise SystemExit("仓库内 Skill 文件不完整")
    if args.dry_run:
        print(f"将从 {SOURCE} 安装到 {target}")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SOURCE, target, dirs_exist_ok=True)
    print(f"已安装 Skill：{target}")
    print("仓库内 skills/jd-cart-daily 是源码；再次运行本脚本即可更新安装副本。")


if __name__ == "__main__":
    main()
