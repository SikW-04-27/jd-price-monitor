#!/usr/bin/env python3
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jd_monitor.cart_service import CartService
from jd_monitor.config import load_dotenv
from jd_monitor.db import Database


def main():
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="生成购物车价格变化报表")
    parser.add_argument("--db", default=os.getenv("DATABASE_PATH", str(ROOT / "data" / "monitor.db")))
    parser.add_argument("--compact", action="store_true", help="只输出 AI 所需的逐件价格决策字段")
    parser.add_argument("--changes-only", action="store_true", help="兼容模式：只输出相对上次发生变化的商品")
    args = parser.parse_args()
    db = Database(args.db)
    db.initialize()
    service = CartService(db)
    if args.changes_only:
        value = service.compact_changes()
    elif args.compact:
        value = service.compact_price_table()
    else:
        value = service.report()
    print(json.dumps(value, ensure_ascii=False, indent=None if args.compact else 2))


if __name__ == "__main__":
    main()
