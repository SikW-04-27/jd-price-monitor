import json
import ssl
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


SYSTEM_PROMPT = """你是理性的购物决策助手。输入是脚本计算好的京东购物车价格表。
只分析提供的数据，不猜测优惠券、库存、用户需求或未来价格。先输出一句概览，再输出
Markdown 表格：商品、当前价、历史最低、近7日涨跌、AI建议。每件商品恰好一行。
价格单位分，转换为元并保留两位小数。week_ago_price_cents 为空时写“样本不足”。
只有当前价等于历史最低、sample_count>=3 且 week_ago_price_cents 不为空时才写“可考虑购买”。
week_ago_price_cents 为空时必须写“继续观察（7日样本不足）”，同日重复采集不算有效历史。
明显高于历史最低或近7日上涨时写“建议等待”；其他情况写“继续观察”。建议必须附极短的数据理由。"""


def analyze_price_table(compact_report, api_key, model="gpt-5.6-luna"):
    items = compact_report.get("items", [])
    if not items:
        return "当前购物车没有可分析的商品。"
    payload = {
        "model": model,
        "instructions": SYSTEM_PROMPT,
        "input": json.dumps(compact_report, ensure_ascii=False, separators=(",", ":")),
        "reasoning": {"effort": "low"},
        "max_output_tokens": 500,
        "store": False,
    }
    request = Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        default_paths = ssl.get_default_verify_paths()
        system_ca = Path("/etc/ssl/cert.pem")
        context = ssl.create_default_context(
            cafile=str(system_ca) if not default_paths.cafile and system_ca.is_file() else None
        )
        with urlopen(request, timeout=45, context=context) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:500]
        raise RuntimeError(f"AI 分析请求失败（HTTP {exc.code}）：{detail}") from exc
    except (URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"AI 分析请求失败：{exc}") from exc
    if result.get("output_text"):
        return result["output_text"].strip()
    texts = []
    for output in result.get("output", []):
        for content in output.get("content", []):
            if content.get("type") == "output_text" and content.get("text"):
                texts.append(content["text"])
    if not texts:
        raise RuntimeError("AI 分析接口没有返回文本")
    return "\n".join(texts).strip()


# Backward-compatible import name for existing integrations.
analyze_changes = analyze_price_table
