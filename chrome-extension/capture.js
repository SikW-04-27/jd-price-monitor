(() => {
  const EVENT = "JD_CART_MONITOR_SNAPSHOT";
  const STATUS_EVENT = "JD_CART_MONITOR_STATUS";
  const VERSION = "0.3.5";
  // JD has used both names. The current cart page uses the shorter one,
  // while keeping the legacy name here makes the collector tolerant of
  // staged rollouts and cached page bundles.
  const TARGETS = ["pcCart_jc_getCurrentCart", "pcCart_YF_jc_getCurrentCart"];

  function requestKind(url) {
    if (TARGETS.some(target => url.includes(target))) return "cart_function";
    try {
      const parsed = new URL(url, window.location.href);
      if (parsed.hostname === "api.m.jd.com" && parsed.pathname === "/api") return "jd_api";
    } catch (_) {}
    return null;
  }

  const normalizeWithStats = globalThis.__JD_CART_NORMALIZER__?.normalizeWithStats;
  delete globalThis.__JD_CART_NORMALIZER__;

  function status(stage, details = {}) {
    window.postMessage({ type: STATUS_EVENT, status: { version: VERSION, stage, ...details } }, "*");
  }

  function parsePayload(text) {
    const trimmed = String(text ?? "").trim();
    try {
      return JSON.parse(trimmed);
    } catch (_) {
      const open = trimmed.indexOf("(");
      const close = trimmed.lastIndexOf(")");
      if (open > 0 && close > open) return JSON.parse(trimmed.slice(open + 1, close));
      throw new Error("unsupported_response_format");
    }
  }

  function publish(payload) {
    const result = normalizeWithStats ? normalizeWithStats(payload) : {
      items: [],
      stats: { objects_visited: 0, sku_fields: 0, name_fields: 0, price_show_fields: 0, paired_items: 0 },
    };
    const { items, stats } = result;
    status("normalized", stats);
    if (items.length) window.postMessage({ type: EVENT, items }, "*");
  }

  function inspectResponse(text, matcher) {
    try {
      const payload = parsePayload(text);
      status("response_parsed", { matcher });
      publish(payload);
    } catch (error) {
      status("response_parse_failed", { matcher, error: error?.name || "Error" });
    }
  }

  setTimeout(() => status("capture_loaded"), 0);

  const originalFetch = window.fetch;
  window.fetch = async function (...args) {
    const response = await originalFetch.apply(this, args);
    const input = args[0];
    const url = String(input?.url ?? input ?? "");
    const matcher = requestKind(url);
    if (matcher) {
      status("request_matched", { matcher });
      response.clone().text()
        .then(text => inspectResponse(text, matcher))
        .catch(error => status("response_read_failed", { matcher, error: error?.name || "Error" }));
    }
    return response;
  };

  const originalOpen = XMLHttpRequest.prototype.open;
  const originalSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this.__jdCartMonitorUrl = String(url ?? "");
    return originalOpen.call(this, method, url, ...rest);
  };
  XMLHttpRequest.prototype.send = function (...args) {
    const matcher = requestKind(this.__jdCartMonitorUrl ?? "");
    if (matcher) {
      status("request_matched", { matcher });
      this.addEventListener("load", () => {
        inspectResponse(this.responseText, matcher);
      }, { once: true });
    }
    return originalSend.apply(this, args);
  };
})();
