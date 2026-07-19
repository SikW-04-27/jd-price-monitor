#!/usr/bin/env python3
import json
import os
import ssl
import sys
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jd_monitor.config import load_dotenv


def main():
    load_dotenv(ROOT / ".env")
    body = {"serInfo": {"area": "1-2812-51125-0", "user-key": "", "version": "2"}, "cartExt": {"specialId": 1}, "pagingParam": {}}
    params = {"appid": "JDC_mall_cart", "functionId": "pcCart_YF_jc_getCurrentCart", "client": "pc", "clientVersion": "1.0.0", "t": str(int(time.time() * 1000)), "body": json.dumps(body, separators=(",", ":"))}
    url = "https://api.m.jd.com/api?" + urlencode(params)
    request = Request(url, data=b"", method="POST", headers={"Cookie": os.getenv("JD_COOKIE", ""), "Referer": "https://cart.jd.com/", "Origin": "https://cart.jd.com", "User-Agent": "Mozilla/5.0 Chrome/124 Safari/537.36", "Content-Type": "application/x-www-form-urlencoded"})
    context = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    with urlopen(request, timeout=20, context=context) as response:
        raw = response.read().decode("utf-8", errors="ignore")
    try:
        payload = json.loads(raw)
        print(json.dumps({"http_json": True, "top_keys": list(payload)[:20], "code": payload.get("code"), "success": payload.get("success"), "message": payload.get("message") or payload.get("msg"), "has_result": bool(payload.get("resultData") or payload.get("result"))}, ensure_ascii=False, indent=2))
    except json.JSONDecodeError:
        print(json.dumps({"http_json": False, "bytes": len(raw), "prefix": raw[:80]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
