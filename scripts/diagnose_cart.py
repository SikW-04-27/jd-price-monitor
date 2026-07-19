#!/usr/bin/env python3
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jd_monitor.cart import JDCartClient
from jd_monitor.config import load_dotenv


def main():
    load_dotenv(ROOT / ".env")
    client = JDCartClient(os.getenv("JD_COOKIE", ""), os.getenv("JD_CART_URL", "https://cart.jd.com/cart_index"))
    raw, content_type, final_url = client.request_raw()
    text = raw.decode("utf-8", errors="ignore")
    title = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    result = {
        "final_host": re.sub(r"^(https?://[^/]+).*$", r"\1", final_url),
        "content_type": content_type.split(";", 1)[0],
        "bytes": len(raw),
        "title": re.sub(r"\s+", " ", title.group(1)).strip()[:100] if title else None,
        "markers": {
            "data_sku": len(re.findall(r"data-sku", text, re.I)),
            "item_jd_links": len(re.findall(r"item\.jd\.com/\d+", text, re.I)),
            "sku_ids": len(set(re.findall(r'(?i)(?:skuId|sku_id|wareId)["\']?\s*[:=]\s*["\']?(\d{5,20})', text))),
            "login": bool(re.search(r"passport\.jd\.com|扫码登录|请登录", text, re.I)),
            "empty": bool(re.search(r"购物车.{0,12}(?:空|没有商品)", text, re.I)),
        },
        "script_hosts": sorted(set(
            re.sub(r"^(https?:)?//([^/]+).*$", r"\2", value)
            for value in re.findall(r'<script[^>]+src=["\']([^"\']+)', text, re.I)
        )),
        "app_scripts": [
            value if value.startswith("http") else "https:" + value
            for value in re.findall(r'<script[^>]+src=["\']([^"\']+)', text, re.I)
        ][-20:],
        "structural_ids": sorted(set(
            value for value in re.findall(r'\bid=["\']([A-Za-z][A-Za-z0-9_-]{2,50})["\']', text, re.I)
            if any(word in value.lower() for word in ("cart", "app", "root", "item", "list"))
        ))[:30],
        "sign_assets": sorted(set(
            value for value in re.findall(r'(?:https?:)?//[^"\'<> ]+', text, re.I)
            if any(word in value.lower() for word in ("paramsign", "jdsec", "jdm.js", "h5st"))
        ))[:20],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
