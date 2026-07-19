#!/usr/bin/env python3
"""Sandbox-safe bridge to the on-demand macOS cart worker."""

import argparse
import json
import os
import time
import uuid
from pathlib import Path

try:
    from scripts.macos_worker import start_worker
except ModuleNotFoundError:
    from macos_worker import start_worker


def emit(value):
    print(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def write_json_atomic(path, value):
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description="通过 macOS 按需执行器采集一次京东购物车")
    parser.add_argument("--project", required=True)
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--startup-timeout", type=int, default=8)
    args = parser.parse_args()
    project = Path(args.project).expanduser().resolve()
    run_dir = project / ".run"
    run_dir.mkdir(exist_ok=True)
    request_path = run_dir / "worker-request.json"
    result_path = run_dir / "worker-result.json"
    request_id = uuid.uuid4().hex
    write_json_atomic(request_path, {
        "request_id": request_id,
        "timeout": max(10, args.timeout),
        "startup_timeout": max(1, args.startup_timeout),
    })

    started, detail = start_worker()
    if not started:
        emit({
            "ok": False, "error_code": "worker_start_failed", "stage": "start_worker",
            "error": f"无法启动 macOS 按需执行器：{detail}",
            "next_action": "运行 python3 scripts/install_macos_worker.py",
        })
        return 2

    deadline = time.monotonic() + max(10, args.timeout) + max(1, args.startup_timeout) + 15
    while time.monotonic() < deadline:
        time.sleep(0.25)
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            continue
        if result.get("request_id") == request_id:
            result.pop("request_id", None)
            emit(result)
            return 0 if result.get("ok") else 2

    emit({
        "ok": False, "error_code": "worker_timeout", "stage": "wait_worker",
        "error": "按需执行器没有在限定时间内返回结果",
        "next_action": "查看 .run/worker-error.log 和 .run/worker.log",
    })
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
