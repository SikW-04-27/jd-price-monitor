#!/usr/bin/env python3
"""Capture JD's signed cart API through an isolated headless Chrome session."""
import argparse
import base64
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote, unquote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jd_monitor.cart import CartAuthError, CartError, parse_cart_json
from jd_monitor.cart_service import CartService
from jd_monitor.config import load_dotenv
from jd_monitor.db import Database


CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
TARGET_FUNCTION = "pcCart_jc_getCurrentCart"


def decode_payload(raw):
    text = raw.strip()
    if not text:
        raise CartError("京东购物车接口返回空响应")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                pass
        raise CartError(f"京东购物车响应不是可识别的 JSON（长度 {len(text)}）")


def read_response_stream(cdp, request_id):
    result = cdp.command("Fetch.takeResponseBodyAsStream", {"requestId": request_id})
    handle = result.get("stream")
    if not handle:
        raise CartError("京东购物车接口没有可读取的响应流")
    chunks = []
    try:
        while True:
            part = cdp.command("IO.read", {"handle": handle, "size": 65536})
            data = part.get("data", "")
            chunks.append(base64.b64decode(data) if part.get("base64Encoded") else data.encode("utf-8"))
            if part.get("eof"):
                break
    finally:
        cdp.command("IO.close", {"handle": handle})
    return b"".join(chunks).decode("utf-8", errors="ignore")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def http_json(url, method="GET"):
    request = Request(url, method=method)
    with urlopen(request, timeout=3) as response:
        return json.loads(response.read().decode("utf-8"))


def parse_cookie_header(header):
    cookies = []
    for part in header.split(";"):
        if "=" not in part:
            continue
        name, value = part.strip().split("=", 1)
        if name:
            cookies.append({
                "name": name, "value": value, "domain": ".jd.com", "path": "/",
                "secure": True, "httpOnly": False,
            })
    return cookies


def replay_signed_request(request_data, cookie):
    headers = {}
    for key, value in request_data.get("headers", {}).items():
        if not key.startswith(":") and key.lower() not in {"host", "content-length", "cookie", "accept-encoding"}:
            headers[key] = value.strip()
    headers["Cookie"] = cookie
    headers["Accept-Encoding"] = "identity"
    post_data = request_data.get("postData", "").encode("utf-8")
    request = Request(request_data["url"], data=post_data, method="POST", headers=headers)
    context = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    with urlopen(request, timeout=20, context=context) as response:
        return decode_payload(response.read().decode("utf-8", errors="ignore"))


class CDP:
    def __init__(self, url):
        try:
            import websocket
        except ImportError as exc:
            raise CartError("缺少 websocket-client，无法连接本地 Chrome") from exc
        self.websocket = websocket
        os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
        self.ws = websocket.create_connection(
            url, timeout=10, suppress_origin=True,
            http_proxy_host=None, http_proxy_port=None,
        )
        self.next_id = 1
        self.events = []

    def close(self):
        self.ws.close()

    def command(self, method, params=None):
        command_id = self.next_id
        self.next_id += 1
        self.ws.send(json.dumps({"id": command_id, "method": method, "params": params or {}}))
        while True:
            message = json.loads(self.ws.recv())
            if message.get("id") == command_id:
                if "error" in message:
                    raise CartError(f"Chrome 调试命令失败：{message['error'].get('message', 'unknown')}")
                return message.get("result", {})
            if "method" in message:
                self.events.append(message)

    def receive(self):
        if self.events:
            return self.events.pop(0)
        try:
            return json.loads(self.ws.recv())
        except self.websocket.WebSocketTimeoutException:
            return {}


def capture(cookie, timeout=60):
    if not cookie:
        raise CartAuthError("未配置 JD_COOKIE")
    if not CHROME.is_file():
        raise CartError("没有找到 Google Chrome")
    port = free_port()
    run_dir = ROOT / ".run"
    run_dir.mkdir(exist_ok=True)
    profile_context = tempfile.TemporaryDirectory(prefix="headless-chrome-", dir=run_dir)
    profile = Path(profile_context.name)
    process = subprocess.Popen([
        str(CHROME), "--headless=new", f"--remote-debugging-port={port}",
        f"--user-data-dir={profile}", "--remote-allow-origins=*", "--no-first-run",
        "--disable-background-networking", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cdp = None
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(40):
            try:
                targets = http_json(base + "/json/list")
                if targets:
                    break
            except Exception:
                pass
            time.sleep(0.25)
        else:
            raise CartError("无界面 Chrome 启动失败")
        page = next((target for target in targets if target.get("type") == "page"), targets[0])
        cdp = CDP(page["webSocketDebuggerUrl"])
        cdp.command("Network.enable")
        cdp.command("Network.setCookies", {"cookies": parse_cookie_header(cookie)})
        cdp.command("Page.enable")
        capture_script = r"""
        (() => {
          window.__JD_CART_CAPTURE__ = null;
          const target = 'pcCart_jc_getCurrentCart';
          const publish = value => { if (value && typeof value === 'object') window.__JD_CART_CAPTURE__ = value; };
          const originalFetch = window.fetch;
          window.fetch = async function(...args) {
            const response = await originalFetch.apply(this, args);
            const input = args[0];
            const url = String((input && input.url) || input || '');
            if (url.includes(target)) response.clone().json().then(publish).catch(() => {});
            return response;
          };
          const originalOpen = XMLHttpRequest.prototype.open;
          const originalSend = XMLHttpRequest.prototype.send;
          XMLHttpRequest.prototype.open = function(method, url, ...rest) {
            this.__jdCartCaptureUrl = String(url || '');
            return originalOpen.call(this, method, url, ...rest);
          };
          XMLHttpRequest.prototype.send = function(...args) {
            if (this.__jdCartCaptureUrl && this.__jdCartCaptureUrl.includes(target)) {
              this.addEventListener('load', () => {
                try { publish(JSON.parse(this.responseText)); } catch (_) {}
              }, {once: true});
            }
            return originalSend.apply(this, args);
          };
        })();
        """
        cdp.command("Page.addScriptToEvaluateOnNewDocument", {"source": capture_script})
        cdp.command("Page.navigate", {"url": "https://cart.jd.com/cart_index"})
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = cdp.command("Runtime.evaluate", {
                "expression": "JSON.stringify(window.__JD_CART_CAPTURE__ || null)",
                "returnByValue": True,
            })
            value = result.get("result", {}).get("value", "null")
            if value and value != "null":
                payload = json.loads(value)
                if str(payload.get("code", "0")) not in {"0", "200"} and not payload.get("success"):
                    raise CartError(f"京东购物车接口返回错误码 {payload.get('code')}")
                return parse_cart_json(payload)
            time.sleep(0.5)
        state = cdp.command("Runtime.evaluate", {"expression": "JSON.stringify({url:location.href,title:document.title,login:/登录/.test(document.body.innerText),verify:/验证|验证码/.test(document.body.innerText)})", "returnByValue": True})
        value = state.get("result", {}).get("value", "{}")
        raise CartError(f"等待京东购物车接口超时；页面状态={value}")
    finally:
        if cdp:
            try:
                cdp.command("Browser.close")
            except Exception:
                pass
            cdp.close()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
        profile_context.cleanup()


def main():
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="通过无界面 Chrome 同步京东购物车")
    parser.add_argument("--db", default=os.getenv("DATABASE_PATH", str(ROOT / "data" / "monitor.db")))
    parser.add_argument("--timeout", type=int, default=60)
    args = parser.parse_args()
    db = Database(args.db)
    db.initialize()
    service = CartService(db)
    try:
        items = capture(os.getenv("JD_COOKIE", ""), args.timeout)
        report = service.sync(items)
        print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
    except Exception as exc:
        service.record_failure(exc)
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
