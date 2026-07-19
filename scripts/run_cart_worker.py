#!/usr/bin/env python3
"""LaunchAgent entry point: run one capture and atomically publish compact JSON."""

import argparse
import json
import os
from pathlib import Path

try:
    from scripts.run_cart_daily import failure, run
except ModuleNotFoundError:
    from run_cart_daily import failure, run


ROOT = Path(__file__).resolve().parent.parent
RUN_DIR = ROOT / ".run"
REQUEST_PATH = RUN_DIR / "worker-request.json"
RESULT_PATH = RUN_DIR / "worker-result.json"


def write_json_atomic(path, value):
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temporary.replace(path)


def main():
    RUN_DIR.mkdir(exist_ok=True)
    try:
        request = json.loads(REQUEST_PATH.read_text(encoding="utf-8"))
        request_id = str(request["request_id"])
        args = argparse.Namespace(
            project=str(ROOT),
            timeout=int(request.get("timeout", 60)),
            startup_timeout=int(request.get("startup_timeout", 8)),
            keep_server=False,
        )
        result = run(args)
    except Exception as exc:
        request_id = locals().get("request_id", "unknown")
        result = failure(
            "worker_error", "worker", f"按需执行器异常：{exc}",
            "查看 .run/worker-error.log",
            {"server": "not_checked", "chrome": "not_opened", "snapshot": "not_received", "cleanup": "not_needed"},
        )
    write_json_atomic(RESULT_PATH, {"request_id": request_id, **result})
    return 0 if result.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
