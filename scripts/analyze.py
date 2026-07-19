#!/usr/bin/env python3
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jd_monitor.ai import analyze_price_table
from jd_monitor.cart_service import CartService
from jd_monitor.config import load_dotenv
from jd_monitor.db import Database


def main():
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="只把变化摘要交给 AI 生成购物建议")
    parser.add_argument("--db", default=os.getenv("DATABASE_PATH", str(ROOT / "data" / "monitor.db")))
    parser.add_argument("--model", default=os.getenv("OPENAI_MODEL", "gpt-5.6-luna"))
    args = parser.parse_args()
    key = os.getenv("OPENAI_API_KEY", "")
    if not key:
        print("未配置 OPENAI_API_KEY，跳过 AI 分析。价格同步和报表不受影响。")
        return
    db = Database(args.db)
    db.initialize()
    service = CartService(db)
    compact = service.compact_price_table()
    content = analyze_price_table(compact, key, args.model)
    if compact["items"] and service.latest_run_id():
        service.save_analysis(service.latest_run_id(), args.model, len(compact["items"]), content)
    print(content)


if __name__ == "__main__":
    main()
