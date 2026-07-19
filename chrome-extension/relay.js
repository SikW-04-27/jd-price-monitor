(() => {
  const EVENT = "JD_CART_MONITOR_SNAPSHOT";
  const STATUS_EVENT = "JD_CART_MONITOR_STATUS";
  const VERSION = "0.3.5";
  // A new content-script instance is created for every cart page load. Mixing
  // this nonce into the content digest keeps retries idempotent while allowing
  // an unchanged cart to be recorded again on the next scheduled capture.
  const captureNonce = crypto.randomUUID();
  let lastPayload = "";

  async function snapshotId(payload) {
    const bytes = new TextEncoder().encode(`${captureNonce}\n${payload}`);
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return [...new Uint8Array(digest)].map(value => value.toString(16).padStart(2, "0")).join("");
  }

  async function submit(payload) {
    const id = await snapshotId(payload);
    const delays = [0, 400, 1200];
    let lastError;
    for (const delay of delays) {
      if (delay) await new Promise(resolve => setTimeout(resolve, delay));
      try {
        const response = await fetch("http://127.0.0.1:8787/api/cart/import", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Cart-Collector": "jd-local-v1",
            "X-Cart-Snapshot-Id": id
          },
          body: payload
        });
        const result = await response.json();
        if (!response.ok || !result.ok) throw new Error(result.error || `HTTP ${response.status}`);
        return result;
      } catch (error) {
        lastError = error;
      }
    }
    throw lastError;
  }

  async function submitStatus(status) {
    try {
      await fetch("http://127.0.0.1:8787/api/cart/status", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Cart-Collector": "jd-local-v1" },
        body: JSON.stringify({ version: VERSION, ...status })
      });
    } catch (_) {}
  }

  submitStatus({ stage: "relay_loaded" });

  window.addEventListener("message", async event => {
    if (event.source !== window) return;
    if (event.data?.type === STATUS_EVENT && event.data.status) {
      submitStatus(event.data.status);
      return;
    }
    if (event.data?.type !== EVENT || !Array.isArray(event.data.items)) return;
    const payload = JSON.stringify({ items: event.data.items });
    if (payload === lastPayload) return;
    lastPayload = payload;
    submitStatus({ stage: "snapshot_submit_started", paired_items: event.data.items.length });
    try {
      const result = await submit(payload);
      submitStatus({ stage: "snapshot_submit_succeeded", paired_items: event.data.items.length });
      console.info("[购物车价格采集器]", result.ok ? `已同步 ${result.count} 件商品` : result.error);
    } catch (error) {
      submitStatus({ stage: "snapshot_submit_failed", error: error?.name || "Error" });
      console.warn("[购物车价格采集器] 本地服务未启动", error);
    }
  });
})();
