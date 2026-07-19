#!/usr/bin/env python3
"""One token-efficient daily run: sync -> deterministic report -> optional AI."""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jd_monitor.ai import analyze_price_table
from jd_monitor.cart import JDCartClient
from jd_monitor.cart_service import CartService
from jd_monitor.config import load_dotenv
from jd_monitor.db import Database


def main():
    load_dotenv(ROOT / ".env")
    db = Database(os.getenv("DATABASE_PATH", str(ROOT / "data" / "monitor.db")))
    db.initialize()
    service = CartService(db)
    try:
        items = JDCartClient(os.getenv("JD_COOKIE", ""), os.getenv("JD_CART_URL", "https://cart.jd.com/cart_index")).fetch()
    except Exception as exc:
        service.record_failure(exc)
        print(f"同步失败：{exc}", file=sys.stderr)
        return 1
    try:
        report = service.sync(items)
    except Exception as exc:
        print(f"保存快照失败：{exc}", file=sys.stderr)
        return 1
    compact = service.compact_price_table(report["run_id"])
    output_dir = ROOT / "data"
    output_dir.mkdir(exist_ok=True)
    (output_dir / "latest-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    api_key = os.getenv("OPENAI_API_KEY", "")
    if api_key and compact["items"]:
        model = os.getenv("OPENAI_MODEL", "gpt-5.6-luna")
        content = analyze_price_table(compact, api_key, model)
        service.save_analysis(report["run_id"], model, len(compact["items"]), content)
        (output_dir / "latest-analysis.md").write_text(content + "\n", encoding="utf-8")
        print(content)
    else:
        summary = report["summary"]
        print(f"同步 {summary['total']} 件：降价 {summary['drops']}，涨价 {summary['rises']}，AI 未调用。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
