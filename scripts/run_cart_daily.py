#!/usr/bin/env python3
"""Run one supervised Chrome-extension cart capture and emit compact JSON."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


SERVICE_URL = "http://127.0.0.1:8787"
SERVICE_NAME = "jd-price-monitor"
CART_URL = "https://cart.jd.com/cart_index"


def read_json(path, timeout=3):
    try:
        with urlopen(f"{SERVICE_URL}{path}", timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None


def chrome_command():
    if sys.platform == "darwin":
        return ["open", "-a", "Google Chrome", CART_URL]
    if sys.platform.startswith("win"):
        return ["cmd", "/c", "start", "", "chrome", CART_URL]
    executable = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    return [executable, CART_URL] if executable else None


def stop_process(process, timeout=5):
    if process.poll() is not None:
        return "already_exited"
    process.terminate()
    try:
        process.wait(timeout=timeout)
        return "terminated"
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=timeout)
        return "killed"


def compact_success(dashboard, monitor):
    def compact_name(value, limit=60):
        value = str(value or "")
        return value if len(value) <= limit else value[:limit - 1] + "…"

    return {
        "ok": True,
        "run_id": dashboard.get("run_id"),
        "captured_at": dashboard.get("captured_at"),
        "summary": dashboard.get("summary", {}),
        "items": [
            {
                "sku": item.get("sku"),
                "name": compact_name(item.get("name")),
                "current_price_cents": item.get("price_cents"),
                "historical_low_cents": item.get("historical_low_cents"),
                "week_ago_price_cents": item.get("week_ago_price_cents"),
                "week_change_percent": item.get("week_change_percent"),
                "above_historical_low_percent": item.get("above_historical_low_percent"),
                "at_historical_low": item.get("at_historical_low"),
                "sample_count": item.get("sample_count"),
            }
            for item in dashboard.get("items", [])
        ],
        "monitor": monitor,
    }


def failure(code, stage, error, next_action, monitor):
    return {
        "ok": False,
        "error_code": code,
        "stage": stage,
        "error": error,
        "next_action": next_action,
        "monitor": monitor,
    }


def collector_failure(status, monitor):
    status = status or {"sequence": 0, "stages": {}, "maxima": {}, "last": None}
    monitor["collector"] = status
    stages = status.get("stages") or {}
    maxima = status.get("maxima") or {}
    if not stages.get("relay_loaded"):
        return failure(
            "collector_not_loaded", "capture_page", "购物车页面没有加载采集扩展",
            "在 chrome://extensions 确认京东购物车价格采集器已启用并重新加载", monitor,
        )
    if not stages.get("request_matched"):
        return failure(
            "cart_request_not_seen", "capture_request", "扩展已加载，但没有命中京东购物车接口",
            "查看 .run/skill-server.log 中的 COLLECTOR_STATUS，并更新接口匹配规则", monitor,
        )
    if not stages.get("response_parsed"):
        return failure(
            "cart_response_parse_failed", "parse_response", "已命中京东接口，但响应无法解析",
            "查看采集状态中的 response_read_failed 或 response_parse_failed", monitor,
        )
    if not maxima.get("price_show_fields"):
        return failure(
            "price_show_not_found", "filter_price", "接口响应中没有发现 PriceShow 字段",
            "根据字段计数确认京东是否调整了购物车价格字段", monitor,
        )
    if not maxima.get("paired_items"):
        return failure(
            "cart_items_not_paired", "filter_items", "发现 PriceShow，但无法与商品 SKU 和名称关联",
            "根据 sku_fields、name_fields 和 price_show_fields 更新商品子树映射", monitor,
        )
    if stages.get("snapshot_submit_failed"):
        return failure(
            "snapshot_submit_failed", "submit_snapshot", "扩展生成了商品快照，但提交本地服务失败",
            "查看 .run/skill-server.log 中的导入接口状态", monitor,
        )
    return failure(
        "snapshot_timeout", "wait_snapshot", "扩展完成部分采集阶段，但没有生成新的价格快照",
        "查看 monitor.collector 的阶段计数定位最后成功步骤", monitor,
    )


def run(args):
    started_at = time.monotonic()
    project = Path(args.project).expanduser().resolve()
    monitor = {
        "server": "not_checked",
        "chrome": "not_opened",
        "snapshot": "not_received",
        "cleanup": "not_needed",
    }
    owned_server = None
    log_handle = None
    result = None

    try:
        required = [project / "run.py", project / "scripts" / "report.py", project / "chrome-extension" / "manifest.json"]
        if not all(path.is_file() for path in required):
            result = failure(
                "invalid_project", "validate_project", "项目目录缺少运行文件",
                f"确认项目路径正确：{project}", monitor,
            )
            return result

        health = read_json("/api/health")
        before = read_json("/api/cart/dashboard")
        if health and health.get("service") != SERVICE_NAME:
            result = failure(
                "port_conflict", "probe_server", "8787 端口被其他服务占用",
                "停止占用 127.0.0.1:8787 的进程后重试", monitor,
            )
            return result
        if health and before is None:
            result = failure(
                "server_unhealthy", "probe_server", "本地服务健康检查成功，但购物车接口不可用",
                "查看 .run/skill-server.log", monitor,
            )
            return result

        if before is not None:
            monitor["server"] = "reused" if health else "reused_legacy"
        else:
            run_dir = project / ".run"
            run_dir.mkdir(exist_ok=True)
            log_handle = (run_dir / "skill-server.log").open("ab")
            child_env = os.environ.copy()
            child_env["PYTHONUNBUFFERED"] = "1"
            owned_server = subprocess.Popen(
                [sys.executable, str(project / "run.py")],
                cwd=project,
                env=child_env,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
            )
            monitor["server"] = "starting"
            deadline = time.monotonic() + max(1, args.startup_timeout)
            while time.monotonic() < deadline:
                if owned_server is not None and owned_server.poll() is not None:
                    break
                health = read_json("/api/health", timeout=1)
                before = read_json("/api/cart/dashboard", timeout=1)
                if health and health.get("service") == SERVICE_NAME and before is not None:
                    monitor["server"] = "started"
                    break
                time.sleep(0.25)
            else:
                health = None
            if monitor["server"] != "started":
                result = failure(
                    "server_start_failed", "start_server", "本地接收服务启动失败",
                    "查看 .run/skill-server.log", monitor,
                )
                return result

        before_id = (before or {}).get("run_id")
        before_last_id = ((before or {}).get("last_run") or {}).get("id")
        before_collector = read_json("/api/cart/status") or {}
        before_collector_sequence = int(before_collector.get("sequence", 0) or 0)
        command = chrome_command()
        if not command:
            result = failure(
                "chrome_not_found", "open_chrome", "没有找到可用的 Chrome 命令",
                "安装 Google Chrome，或手动打开京东购物车后重试", monitor,
            )
            return result
        opened = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if opened.returncode != 0:
            result = failure(
                "chrome_open_failed", "open_chrome", "无法打开 Chrome 购物车页面",
                "确认 Chrome 已安装且可以正常启动", monitor,
            )
            return result
        monitor["chrome"] = "opened"

        deadline = time.monotonic() + max(10, args.timeout)
        unavailable_checks = 0
        while time.monotonic() < deadline:
            time.sleep(1)
            latest = read_json("/api/cart/dashboard")
            if latest is None:
                unavailable_checks += 1
                if unavailable_checks >= 3:
                    result = failure(
                        "server_lost", "wait_snapshot", "等待快照时本地服务连续不可用",
                        "查看 .run/skill-server.log", monitor,
                    )
                    return result
                continue
            unavailable_checks = 0
            last_run = latest.get("last_run") or {}
            if last_run.get("id") != before_last_id and last_run.get("status") == "failed":
                monitor["snapshot"] = "rejected"
                result = failure(
                    "snapshot_rejected", "store_snapshot", last_run.get("error") or "购物车快照保存失败",
                    "查看本地服务日志并检查接口字段是否变化", monitor,
                )
                return result
            if latest.get("run_id") is not None and latest.get("run_id") != before_id:
                monitor["snapshot"] = "received"
                result = compact_success(latest, monitor)
                return result

        collector = read_json("/api/cart/status") or {}
        if int(collector.get("sequence", 0) or 0) <= before_collector_sequence:
            collector = None
        result = collector_failure(collector, monitor)
        return result
    except Exception as exc:
        result = failure(
            "runner_error", "run", f"执行器异常：{exc}",
            "查看 .run/skill-server.log", monitor,
        )
        return result
    finally:
        if owned_server is not None:
            if args.keep_server:
                monitor["cleanup"] = "kept_by_option"
            else:
                monitor["cleanup"] = stop_process(owned_server)
        elif monitor["server"] in {"reused", "reused_legacy"}:
            monitor["cleanup"] = "not_owned"
        if log_handle is not None:
            log_handle.close()
        monitor["elapsed_ms"] = round((time.monotonic() - started_at) * 1000)


def main():
    parser = argparse.ArgumentParser(description="执行一次受监护的京东购物车价格采集")
    parser.add_argument("--project", default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--timeout", type=int, default=60, help="等待购物车快照的秒数")
    parser.add_argument("--startup-timeout", type=int, default=8, help="等待本地服务启动的秒数")
    parser.add_argument("--keep-server", action="store_true", help="任务完成后保留本次启动的本地服务")
    args = parser.parse_args()
    result = run(args)
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0 if result.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
