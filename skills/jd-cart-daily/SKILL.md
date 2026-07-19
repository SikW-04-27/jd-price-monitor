---
name: jd-cart-daily
description: Run a token-efficient daily JD.com shopping-cart price check using the local jd-price-monitor project, record a snapshot, calculate current price, historical low and strict seven-day change for every active item, and produce per-item buying advice. Use when the user asks to check, monitor, summarize, or analyze their JD cart prices, especially for scheduled morning reports.
---

# JD Cart Daily

Run the deterministic collector first. Use AI only to interpret its compact JSON output.

## Workflow

1. Resolve the project root. Prefer the current working directory when it contains `scripts/run_cart_daily.py` and `chrome-extension/manifest.json`. Otherwise ask for the repository path.
2. Run the bundled wrapper with the resolved path:

   ```bash
   python3 scripts/run_daily.py --project <project-root>
   ```

   Resolve `scripts/run_daily.py` relative to this Skill directory, not the project directory.

   The deterministic workflow can take up to 100 seconds. If command execution reports that the process or cell is still running, keep waiting on that same execution until it exits. Do not treat empty stdout from an unfinished process as a result, and do not start a second command.

   Prerequisite: Chrome must have the project's unpacked `chrome-extension` collector enabled once and JD must remain signed in. This is a one-time browser permission; daily runs require no interaction.

3. Treat the final JSON object on stdout as authoritative. Do not re-fetch JD pages, inspect cookies, or recalculate price differences with the model.
4. If `ok` is false, report `stage`, `error`, and `next_action` once. Do not retry within the same run.
5. If `ok` is true, output one summary sentence followed by a Markdown table containing every object in `items`, exactly once. Use these columns: `商品`, `当前价`, `历史最低`, `近7日涨跌`, `AI建议`.
   - Convert cents to yuan with two decimal places.
   - Render `week_change_percent` with a sign and `%`. If `week_ago_price_cents` is null, render `样本不足` instead of estimating.
   - Keep each recommendation short and evidence-based. Use `可考虑购买` only when `at_historical_low` is true, `sample_count >= 3`, and `week_ago_price_cents` is not null.
   - If `week_ago_price_cents` is null, use `继续观察（7日样本不足）`; repeated captures on the same day do not count as sufficient history.
   - Use `建议等待` when the current price is materially above the historical low or the strict seven-day change is clearly positive.
   - Otherwise use `继续观察`, and mention insufficient history when `sample_count < 3`.
   - Avoid guessing future prices, coupons, stock, member discounts, or the user's urgency.
6. Keep the summary concise, but do not omit items from the table to save tokens.

## Guardrails

- Never print, transmit, or request `JD_COOKIE` in the report.
- Never modify the cart or place an order.
- Do not call an external AI API; the current Codex run is the analysis layer.
- The collector and database calculations consume no model tokens.
- Do not start a second collection after an error. Preserve the deterministic runner's one-run/one-report boundary.
