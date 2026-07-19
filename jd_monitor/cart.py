import html
import json
import re
import ssl
from dataclasses import dataclass, asdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class CartError(RuntimeError):
    pass


class CartAuthError(CartError):
    pass


@dataclass(frozen=True)
class CartItem:
    sku: str
    name: str
    price_cents: int
    quantity: int = 1
    url: str = ""
    image_url: str | None = None

    def to_dict(self):
        return asdict(self)


def _price_to_cents(value) -> int | None:
    if value is None:
        return None
    text = re.sub(r"[^0-9.]", "", str(value))
    if not text:
        return None
    try:
        amount = Decimal(text).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None
    cents = int(amount * 100)
    return cents if cents > 0 else None


def _clean_text(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def parse_cart_html(source: str) -> list[CartItem]:
    """Parse JD's server-rendered cart HTML without executing page JavaScript."""
    if re.search(r"passport\.jd\.com|请登录|扫码登录", source, re.I) and "data-sku" not in source:
        raise CartAuthError("京东登录态已失效，请更新 JD_COOKIE")

    starts = list(re.finditer(r'<(?:div|li)\b[^>]*\bdata-sku=["\'](\d{5,20})["\'][^>]*>', source, re.I))
    items: dict[str, CartItem] = {}
    for index, match in enumerate(starts):
        sku = match.group(1)
        end = starts[index + 1].start() if index + 1 < len(starts) else min(len(source), match.start() + 25000)
        block = source[match.start():end]
        # Ignore small nested data-sku markers; the first useful block has a name and price.
        name_match = re.search(
            r'class=["\'][^"\']*(?:p-name|item-name)[^"\']*["\'][^>]*>(.*?)(?:</div>|</p>)',
            block, re.I | re.S,
        )
        if not name_match:
            name_match = re.search(r'<a[^>]+href=["\'][^"\']*(?:item\.jd\.com|item\.m\.jd\.com)[^"\']*["\'][^>]*>(.*?)</a>', block, re.I | re.S)
        name = _clean_text(name_match.group(1)) if name_match else ""

        price_match = re.search(
            r'class=["\'][^"\']*(?:p-price|price)[^"\']*["\'][^>]*>.{0,500}?(?:¥|&yen;)?\s*([0-9]+(?:\.[0-9]{1,2})?)',
            block, re.I | re.S,
        )
        if not price_match:
            price_match = re.search(r'\bdata-(?:price|jdprice)=["\']([0-9.]+)["\']', block, re.I)
        price_cents = _price_to_cents(price_match.group(1)) if price_match else None
        if not name or not price_cents:
            continue

        quantity_match = re.search(r'<input[^>]+(?:class=["\'][^"\']*(?:itxt|quantity)[^"\']*["\'][^>]+)?value=["\'](\d+)["\']', block, re.I)
        quantity = max(1, int(quantity_match.group(1))) if quantity_match else 1
        image_match = re.search(r'<img[^>]+(?:src|data-lazy-img)=["\']([^"\']+)["\']', block, re.I)
        image_url = html.unescape(image_match.group(1)) if image_match else None
        if image_url and image_url.startswith("//"):
            image_url = "https:" + image_url
        candidate = CartItem(
            sku=sku, name=name[:500], price_cents=price_cents, quantity=quantity,
            url=f"https://item.jd.com/{sku}.html", image_url=image_url,
        )
        # Prefer the richest occurrence when the SKU appears on nested elements.
        previous = items.get(sku)
        if previous is None or len(candidate.name) > len(previous.name):
            items[sku] = candidate
    if not items:
        raise CartError("购物车页面中没有解析到商品；可能购物车为空或京东页面结构已变化")
    return list(items.values())


def _walk_json(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json(child)


def parse_cart_json(payload) -> list[CartItem]:
    """Best-effort adapter for a user-supplied JD cart JSON endpoint."""
    items: dict[str, CartItem] = {}
    for obj in _walk_json(payload):
        sku = obj.get("skuId") or obj.get("skuUuid") or obj.get("sku") or obj.get("Id") or obj.get("id")
        name = obj.get("skuName") or obj.get("name") or obj.get("Name") or obj.get("title")
        price = obj.get("PriceShow")
        if not (sku and name and price is not None):
            continue
        sku = str(sku)
        if not re.fullmatch(r"\d{5,20}", sku):
            continue
        cents = _price_to_cents(price)
        if not cents:
            continue
        quantity = int(obj.get("num") or obj.get("Num") or obj.get("quantity") or 1)
        items[sku] = CartItem(
            sku=sku, name=str(name)[:500], price_cents=cents, quantity=max(1, quantity),
            url=f"https://item.jd.com/{sku}.html",
            image_url=obj.get("imageUrl") or obj.get("imgUrl") or obj.get("ImgUrl") or obj.get("image") or None,
        )
    if not items:
        raise CartError("购物车接口未返回可识别的商品数据")
    return list(items.values())


class JDCartClient:
    def __init__(self, cookie: str, url: str = "https://cart.jd.com/cart_index"):
        self.cookie = cookie.strip()
        self.url = url

    def request_raw(self):
        if not self.cookie:
            raise CartAuthError("未配置 JD_COOKIE")
        request = Request(self.url, headers={
            "Cookie": self.cookie,
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/124 Safari/537.36",
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": "https://www.jd.com/",
        })
        default_paths = ssl.get_default_verify_paths()
        system_ca = Path("/etc/ssl/cert.pem")
        context = ssl.create_default_context(
            cafile=str(system_ca) if not default_paths.cafile and system_ca.is_file() else None
        )
        try:
            with urlopen(request, timeout=20, context=context) as response:
                raw = response.read()
                content_type = response.headers.get("Content-Type", "")
                final_url = response.geturl()
        except (HTTPError, URLError, TimeoutError) as exc:
            raise CartError(f"请求京东购物车失败：{exc}") from exc
        return raw, content_type, final_url

    def fetch(self) -> list[CartItem]:
        raw, content_type, final_url = self.request_raw()
        if "passport.jd.com" in final_url:
            raise CartAuthError("京东登录态已失效，请更新 JD_COOKIE")
        text = raw.decode("utf-8", errors="ignore")
        if "json" in content_type or text.lstrip().startswith(("{", "[")):
            try:
                return parse_cart_json(json.loads(text))
            except json.JSONDecodeError as exc:
                raise CartError("购物车接口返回了无效 JSON") from exc
        return parse_cart_html(text)
