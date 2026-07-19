const assert = require("node:assert/strict");
const { normalize, normalizeWithStats } = require("../chrome-extension/normalizer.js");

const nested = {
  result: {
    groups: [{
      product: {
        identity: { skuId: "100012345678", skuName: "嵌套价格商品", num: 2 },
        pricing: { display: { PriceShow: "¥88.90" } },
      },
    }],
  },
};
assert.deepEqual(normalize(nested), [{
  sku: "100012345678",
  name: "嵌套价格商品",
  price_cents: 8890,
  quantity: 2,
}]);

const fallbackOnly = {
  item: { skuId: "100012345678", skuName: "不能回退", price: "1.00", jdPrice: "2.00" },
};
assert.deepEqual(normalize(fallbackOnly), []);
assert.equal(normalizeWithStats(fallbackOnly).stats.price_show_fields, 0);

const twoProducts = {
  items: [
    { skuId: "100012345678", skuName: "商品一", priceInfo: { PriceShow: "10.00" } },
    { skuId: "100087654321", skuName: "商品二", priceInfo: { PriceShow: "20.00" } },
  ],
};
assert.deepEqual(normalize(twoProducts), [
  { sku: "100012345678", name: "商品一", price_cents: 1000, quantity: 1 },
  { sku: "100087654321", name: "商品二", price_cents: 2000, quantity: 1 },
]);
assert.deepEqual(normalizeWithStats(twoProducts).stats, {
  objects_visited: 6,
  sku_fields: 2,
  name_fields: 2,
  price_show_fields: 2,
  paired_items: 2,
});

console.log("normalizer contract ok");
