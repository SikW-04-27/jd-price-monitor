#!/usr/bin/env python3
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jd_monitor.cart import JDCartClient, parse_cart_html, parse_cart_json
from jd_monitor.cart_service import CartService
from jd_monitor.config import load_dotenv
from jd_monitor.db import Database


def main():
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="同步京东购物车并保存价格快照")
    parser.add_argument("--db", default=os.getenv("DATABASE_PATH", str(ROOT / "data" / "monitor.db")))
    parser.add_argument("--fixture", help="从本地 HTML/JSON 文件读取，用于测试解析器")
    args = parser.parse_args()
    db = Database(args.db)
    db.initialize()
    service = CartService(db)
    try:
        if args.fixture:
            raw = Path(args.fixture).read_text(encoding="utf-8")
            items = parse_cart_json(json.loads(raw)) if raw.lstrip().startswith(("{", "[")) else parse_cart_html(raw)
        else:
            items = JDCartClient(
                os.getenv("JD_COOKIE", ""), os.getenv("JD_CART_URL", "https://cart.jd.com/cart_index")
            ).fetch()
    except Exception as exc:
        service.record_failure(exc)
        print(f"同步失败：{exc}", file=sys.stderr)
        raise SystemExit(1)
    try:
        report = service.sync(items)
        print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
    except Exception as exc:
        print(f"保存快照失败：{exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
