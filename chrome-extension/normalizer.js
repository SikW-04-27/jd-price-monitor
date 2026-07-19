(() => {
  function cents(value) {
    if (value == null) return 0;
    const clean = String(value).replace(/[^0-9.]/g, "");
    if (!clean) return 0;
    const amount = Number(clean);
    return Number.isFinite(amount) && amount > 0 ? Math.round(amount * 100) : 0;
  }

  function merge(target, source) {
    for (const [sku, quantity] of source.skus) {
      if (!target.skus.has(sku)) target.skus.set(sku, quantity);
    }
    for (const name of source.names) target.names.add(name);
    for (const price of source.prices) target.prices.add(price);
    target.nodes += source.nodes;
  }

  function normalize(payload) {
    return normalizeWithStats(payload).items;
  }

  function normalizeWithStats(payload) {
    const found = new Map();
    const seen = new WeakSet();
    const stats = {
      objects_visited: 0,
      sku_fields: 0,
      name_fields: 0,
      price_show_fields: 0,
      paired_items: 0,
    };

    function scan(value) {
      const summary = { skus: new Map(), names: new Set(), prices: new Set(), nodes: 0 };
      if (!value || typeof value !== "object" || seen.has(value)) return summary;
      seen.add(value);
      stats.objects_visited += 1;
      summary.nodes = 1;

      if (Array.isArray(value)) {
        for (const child of value) merge(summary, scan(child));
        return summary;
      }

      const rawSku = value.skuId ?? value.sku ?? value.Id ?? value.id;
      const sku = /^\d{5,20}$/.test(String(rawSku ?? "")) ? String(rawSku) : null;
      if (sku) {
        stats.sku_fields += 1;
        const quantity = Math.max(1, Number(value.num ?? value.Num ?? value.quantity ?? 1) || 1);
        summary.skus.set(sku, quantity);
      }

      const rawName = value.skuName ?? value.name ?? value.Name ?? value.title;
      if (typeof rawName === "string" && rawName.trim()) {
        stats.name_fields += 1;
        summary.names.add(rawName.trim());
      }

      // PriceShow is the only accepted price source. It may be nested below or
      // beside the SKU metadata inside one product subtree.
      if (Object.prototype.hasOwnProperty.call(value, "PriceShow")) stats.price_show_fields += 1;
      const price = cents(value.PriceShow);
      if (price) summary.prices.add(price);

      for (const child of Object.values(value)) merge(summary, scan(child));

      if (summary.skus.size === 1 && summary.names.size && summary.prices.size === 1) {
        const [[candidateSku, quantity]] = summary.skus;
        const name = [...summary.names].sort((a, b) => b.length - a.length)[0];
        const [priceCents] = summary.prices;
        const candidate = {
          item: { sku: candidateSku, name, price_cents: priceCents, quantity },
          scope_nodes: summary.nodes,
        };
        const previous = found.get(candidateSku);
        if (!previous || candidate.scope_nodes < previous.scope_nodes ||
            (candidate.scope_nodes === previous.scope_nodes && name.length > previous.item.name.length)) {
          found.set(candidateSku, candidate);
        }
      }
      return summary;
    }

    scan(payload);
    const items = [...found.values()].map(candidate => candidate.item);
    stats.paired_items = items.length;
    return { items, stats };
  }

  const api = { cents, normalize, normalizeWithStats };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  globalThis.__JD_CART_NORMALIZER__ = api;
})();
