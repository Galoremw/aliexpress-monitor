const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

function loadBridge({ url = "https://gsp.aliexpress.com/seller/jit/orders", title = "JIT 订单列表", body = "全托管 JIT 订单" } = {}) {
  let listener;
  const headerCells = ["订单号", "创建时间", "承诺揽收截止", "店铺名称", "商家 SKU", "供货价", "数量", "履约状态"];
  const rowCells = ["JIT-1001", "2026-12-30 09:30:00", "剩余 1 天 2 小时", "North Store", "SKU-001", "¥10.50", "2", "待揽收"];
  const header = {
    querySelector: (selector) => selector === "th" ? {} : null,
    querySelectorAll: (selector) => selector === "th,td" ? headerCells.map((textContent) => ({ textContent })) : [],
  };
  const row = {
    querySelector: () => null,
    querySelectorAll: (selector) => selector === "td" ? rowCells.map((textContent) => ({ textContent })) : [],
  };
  const table = {
    querySelectorAll: (selector) => selector === "tr" ? [header, row] : [],
  };
  const context = {
    URL,
    Date,
    String,
    Number,
    Map,
    globalThis: null,
    location: { hostname: new URL(url).hostname, href: url },
    document: {
      title,
      body: { innerText: body },
      querySelectorAll(selector) { return selector === "table" ? [table] : []; },
    },
    chrome: { runtime: { onMessage: { addListener(value) { listener = value; } } } },
  };
  context.globalThis = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../extension/gsp_orders_bridge.js"), "utf8"), context);
  return {
    extract() {
      let result;
      listener({ type: "extract-managed-gsp-orders" }, {}, (value) => { result = value; });
      return result;
    },
  };
}

test("GSP bridge extracts visible JIT rows and countdowns without reading cookies", () => {
  const result = loadBridge().extract();
  assert.equal(result.ok, true);
  assert.equal(result.order_count, 1);
  assert.equal(result.orders[0].order_number, "JIT-1001");
  assert.equal(result.orders[0].items[0].merchant_sku, "SKU-001");
  assert.equal(result.orders[0].items[0].unit_supply_price, 10.5);
  assert.equal(result.orders[0].items[0].quantity, 2);
  assert.ok(result.orders[0].fulfillment_deadline_at);
});

test("GSP bridge reports an expired merchant login session", () => {
  const result = loadBridge({
    title: "Login - AliExpress",
    body: "登录后继续访问",
  }).extract();
  assert.equal(result.ok, false);
  assert.equal(result.code, "needs_login");
});

test("GSP extension permissions cover seller portals and order bridge", () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(__dirname, "../extension/manifest.json"), "utf8"));
  const script = manifest.content_scripts.find((entry) => entry.js.includes("gsp_orders_bridge.js"));
  assert.ok(script);
  assert.ok(script.matches.includes("https://gsp.aliexpress.com/*"));
  assert.ok(script.matches.includes("https://supply.aliexpress.com/*"));
});
