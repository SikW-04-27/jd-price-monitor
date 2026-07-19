import html
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


class JDProviderError(RuntimeError):
    pass


@dataclass(frozen=True)
class ProductSnapshot:
    sku: str
    name: str
    price_cents: int
    image_url: str | None = None


def extract_sku(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r"\d{5,20}", value):
        return value
    try:
        parsed = urlparse(value)
    except ValueError as exc:
        raise ValueError("商品链接格式不正确") from exc
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("请输入完整的京东商品链接")
    host = (parsed.hostname or "").lower()
    if host != "jd.com" and not host.endswith(".jd.com"):
        raise ValueError("目前仅支持 jd.com 商品链接")
    patterns = [r"/(\d{5,20})\.html(?:$|[/?#])", r"/product/(\d{5,20})(?:\.html)?(?:$|[/?#])"]
    for pattern in patterns:
        match = re.search(pattern, parsed.path + ("?" + parsed.query if parsed.query else ""))
        if match:
            return match.group(1)
    query_match = re.search(r"(?:^|[?&])(?:sku|skuId)=(\d{5,20})(?:&|$)", "?" + parsed.query)
    if query_match:
        return query_match.group(1)
    raise ValueError("无法从链接中识别商品 SKU")


def yuan_to_cents(value) -> int:
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("价格格式不正确") from exc
    cents = int(amount * 100)
    if cents <= 0:
        raise ValueError("价格必须大于 0")
    return cents


class JDProvider:
    user_agent = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )

    def _get(self, url: str, referer: str | None = None) -> bytes:
        headers = {"User-Agent": self.user_agent, "Accept-Language": "zh-CN,zh;q=0.9"}
        if referer:
            headers["Referer"] = referer
        request = Request(url, headers=headers)
        try:
            with urlopen(request, timeout=10) as response:
                return response.read()
        except (HTTPError, URLError, TimeoutError) as exc:
            raise JDProviderError(f"京东请求失败：{exc}") from exc

    def fetch(self, sku: str) -> ProductSnapshot:
        item_url = f"https://item.jd.com/{sku}.html"
        raw_price = self._get(
            f"https://p.3.cn/prices/mgets?skuIds=J_{sku}&type=1",
            referer=item_url,
        )
        try:
            payload = json.loads(raw_price.decode("utf-8"))
            price = payload[0].get("p")
            cents = yuan_to_cents(price)
        except (json.JSONDecodeError, UnicodeDecodeError, IndexError, KeyError, TypeError, ValueError) as exc:
            raise JDProviderError("京东暂未返回有效价格，可能需要稍后重试") from exc

        name = f"京东商品 {sku}"
        image_url = None
        try:
            page = self._get(item_url).decode("utf-8", errors="ignore")
            title_match = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
            if title_match:
                name = re.sub(r"\s+", " ", html.unescape(title_match.group(1))).strip()
                name = re.split(r"【|京东】| - 京东", name)[0].strip() or name
            image_match = re.search(
                r'<meta[^>]+(?:property|name)=["\']og:image["\'][^>]+content=["\']([^"\']+)',
                page,
                re.I,
            )
            if image_match:
                image_url = html.unescape(image_match.group(1))
                if image_url.startswith("//"):
                    image_url = "https:" + image_url
        except JDProviderError:
            pass
        return ProductSnapshot(sku=sku, name=name[:300], price_cents=cents, image_url=image_url)
