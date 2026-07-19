import json
import mimetypes
import os
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .db import Database
from .jd import JDProviderError
from .service import MonitorService
from .cart import CartError, CartItem, JDCartClient
from .cart_service import CartService
from .config import load_dotenv
from . import __version__


ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
SERVICE_NAME = "jd-price-monitor"


class ApiHandler(BaseHTTPRequestHandler):
    service = None
    cart_service = None
    collector_status_lock = threading.Lock()
    collector_status = {"sequence": 0, "stages": {}, "maxima": {}, "last": None}

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")

    def add_cors_headers(self):
        origin = self.headers.get("Origin", "")
        if origin == "https://cart.jd.com" or origin.startswith("chrome-extension://"):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def send_json(self, value, status=200):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.add_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.add_cors_headers()
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Cart-Collector, X-Cart-Snapshot-Id")
        self.end_headers()

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > 1_000_000:
            raise ValueError("请求内容过大")
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError as exc:
            raise ValueError("JSON 格式不正确") from exc

    def route(self):
        return urlparse(self.path).path.rstrip("/") or "/"

    def do_GET(self):
        path = self.route()
        try:
            if path == "/api/health":
                return self.send_json({
                    "ok": True,
                    "service": SERVICE_NAME,
                    "version": __version__,
                    "pid": os.getpid(),
                })
            if path == "/api/products":
                return self.send_json(self.service.list_products())
            if path == "/api/alerts":
                return self.send_json(self.service.alerts())
            if path == "/api/cart/dashboard":
                return self.send_json(self.cart_service.dashboard())
            if path == "/api/cart/status":
                with self.collector_status_lock:
                    return self.send_json(self.collector_status)
            match = self._match(path, "/api/products/{id}/history")
            if match:
                query = parse_qs(urlparse(self.path).query)
                return self.send_json(self.service.history(match, query.get("limit", [100])[0]))
            return self.serve_static(path)
        except Exception as exc:
            self.handle_error(exc)

    def do_POST(self):
        path = self.route()
        try:
            if path == "/api/products":
                payload = self.read_json()
                return self.send_json(
                    self.service.add_product(payload.get("url", ""), payload.get("target_price", "")), 201
                )
            if path == "/api/check-all":
                return self.send_json(self.service.check_all())
            if path == "/api/cart/sync":
                try:
                    items = JDCartClient(
                        os.getenv("JD_COOKIE", ""),
                        os.getenv("JD_CART_URL", "https://cart.jd.com/cart_index"),
                    ).fetch()
                except Exception as exc:
                    self.cart_service.record_failure(exc)
                    raise
                return self.send_json(self.cart_service.sync(items))
            if path == "/api/cart/status":
                if self.headers.get("X-Cart-Collector") != "jd-local-v1":
                    return self.send_json({"error": "无效的采集器请求"}, 403)
                payload = self.read_json()
                allowed_stages = {
                    "relay_loaded", "capture_loaded", "request_matched", "response_parsed",
                    "response_read_failed", "response_parse_failed", "normalized",
                    "snapshot_submit_started", "snapshot_submit_succeeded", "snapshot_submit_failed",
                }
                stage = str(payload.get("stage", ""))
                if stage not in allowed_stages:
                    raise ValueError("采集状态不正确")
                numeric = ("objects_visited", "sku_fields", "name_fields", "price_show_fields", "paired_items")
                event = {
                    "stage": stage,
                    "version": str(payload.get("version", ""))[:20],
                    "matcher": str(payload.get("matcher", ""))[:30],
                    "error": str(payload.get("error", ""))[:40],
                    "received_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                }
                for key in numeric:
                    event[key] = max(0, min(1_000_000, int(payload.get(key, 0) or 0)))
                with self.collector_status_lock:
                    current = self.collector_status
                    current["sequence"] += 1
                    current["stages"][stage] = current["stages"].get(stage, 0) + 1
                    for key in numeric:
                        current["maxima"][key] = max(current["maxima"].get(key, 0), event[key])
                    current["last"] = event
                    sequence = current["sequence"]
                print("COLLECTOR_STATUS " + json.dumps({"sequence": sequence, **event}, ensure_ascii=False))
                return self.send_json({"ok": True, "sequence": sequence})
            if path == "/api/cart/import":
                if self.headers.get("X-Cart-Collector") != "jd-local-v1":
                    return self.send_json({"error": "无效的采集器请求"}, 403)
                payload = self.read_json()
                raw_items = payload.get("items", [])
                if not isinstance(raw_items, list) or not raw_items:
                    raise ValueError("采集器没有提交商品")
                items = []
                for raw in raw_items[:500]:
                    sku = str(raw.get("sku", ""))
                    name = str(raw.get("name", "")).strip()
                    price_cents = int(raw.get("price_cents", 0))
                    if not sku.isdigit() or not name or price_cents <= 0:
                        continue
                    items.append(CartItem(
                        sku=sku, name=name[:500], price_cents=price_cents,
                        quantity=max(1, int(raw.get("quantity", 1))),
                        url=f"https://item.jd.com/{sku}.html",
                        image_url=raw.get("image_url"),
                    ))
                if not items:
                    raise ValueError("采集数据中没有有效商品")
                source_id = self.headers.get("X-Cart-Snapshot-Id", "").strip() or None
                if source_id and (len(source_id) != 64 or any(ch not in "0123456789abcdef" for ch in source_id)):
                    raise ValueError("快照标识不正确")
                report = self.cart_service.sync(items, source_id=source_id)
                return self.send_json({"ok": True, "run_id": report["run_id"], "count": len(items)})
            product_id = self._match(path, "/api/products/{id}/check")
            if product_id:
                return self.send_json(self.service.check_product(product_id))
            alert_id = self._match(path, "/api/alerts/{id}/read")
            if alert_id:
                self.service.mark_alert_read(alert_id)
                return self.send_json({"ok": True})
            self.send_json({"error": "接口不存在"}, 404)
        except Exception as exc:
            self.handle_error(exc)

    def do_PATCH(self):
        try:
            product_id = self._match(self.route(), "/api/products/{id}")
            if not product_id:
                return self.send_json({"error": "接口不存在"}, 404)
            self.send_json(self.service.update_product(product_id, self.read_json()))
        except Exception as exc:
            self.handle_error(exc)

    def do_DELETE(self):
        try:
            product_id = self._match(self.route(), "/api/products/{id}")
            if not product_id:
                return self.send_json({"error": "接口不存在"}, 404)
            self.service.delete_product(product_id)
            self.send_json({"ok": True})
        except Exception as exc:
            self.handle_error(exc)

    @staticmethod
    def _match(path, template):
        before, after = template.split("{id}")
        if path.startswith(before) and path.endswith(after):
            middle = path[len(before): len(path) - len(after) if after else None]
            if middle.isdigit():
                return int(middle)
        return None

    def serve_static(self, path):
        relative = "index.html" if path == "/" else path.lstrip("/")
        candidate = (STATIC / relative).resolve()
        if STATIC.resolve() not in candidate.parents or not candidate.is_file():
            candidate = STATIC / "index.html"
        body = candidate.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(candidate)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_error(self, exc):
        if isinstance(exc, LookupError):
            status = 404
        elif isinstance(exc, (ValueError, JDProviderError, CartError)):
            status = 400 if isinstance(exc, ValueError) else 502
        else:
            print(f"Unhandled error: {exc!r}")
            status = 500
        self.send_json({"error": str(exc) if status != 500 else "服务器内部错误"}, status)


def start_scheduler(service, interval_seconds):
    def loop():
        while True:
            threading.Event().wait(interval_seconds)
            service.check_all()
    thread = threading.Thread(target=loop, daemon=True, name="price-checker")
    thread.start()
    return thread


def create_server(host=None, port=None, db_path=None):
    load_dotenv(ROOT / ".env")
    host = host or os.getenv("HOST", "127.0.0.1")
    port = int(port or os.getenv("PORT", "8787"))
    db = Database(db_path or os.getenv("DATABASE_PATH", str(ROOT / "data" / "monitor.db")))
    db.initialize()
    ApiHandler.service = MonitorService(db)
    ApiHandler.cart_service = CartService(db)
    ApiHandler.collector_status = {"sequence": 0, "stages": {}, "maxima": {}, "last": None}
    server = ThreadingHTTPServer((host, port), ApiHandler)
    return server


def main():
    server = create_server()
    print(f"京东价格监控已启动：http://{server.server_address[0]}:{server.server_address[1]}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
