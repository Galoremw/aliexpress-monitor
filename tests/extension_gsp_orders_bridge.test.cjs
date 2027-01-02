const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

function makeCell(entry) {
  if (typeof entry === "string") return { textContent: entry };
  return entry;
}

function loadBridge({
  url = "https://gsp.aliexpress.com/seller/jit/orders",
  title = "JIT orders",
  body = "Managed JIT orders",
  headerText = "",
  headers = ["Order number", "Created time", "Ship by", "Store", "Merchant SKU", "Supply price", "Quantity", "Status"],
  rowsValues = [["JIT-1001", "2026-12-30 09:30:00", "1 day 2 hours", "North Store", "SKU-001", "10.50", "2", "Ready to ship"]],
  splitTable = false,
  pages = null,
} = {}) {
  let listener;
  let currentPageIndex = 0;

  const currentRows = () => (pages ? pages[currentPageIndex] : rowsValues);
  const buildHeaderRow = () => ({
    querySelector: (selector) => selector === "th" ? {} : null,
    querySelectorAll: (selector) => selector === "th,td" ? headers.map((textContent) => ({ textContent })) : [],
  });
  const buildDataRows = () => currentRows().map((values) => ({
    querySelector: () => null,
    querySelectorAll: (selector) => selector === "td" ? values.map(makeCell) : [],
  }));

  const headerTable = {
    querySelector: (selector) => selector === "tr" ? buildHeaderRow() : null,
    querySelectorAll: (selector) => selector === "tr" ? [buildHeaderRow()] : [],
  };
  const bodyTable = {
    querySelectorAll: (selector) => selector === "tr" ? buildDataRows() : [],
  };
  const singleTable = {
    querySelectorAll: (selector) => selector === "tr" ? [buildHeaderRow(), ...buildDataRows()] : [],
  };
  const splitContainer = {
    querySelector: (selector) => {
      if (selector.includes("header")) return headerTable;
      if (selector.includes("body")) return bodyTable;
      return null;
    },
  };

  const makePageButtons = () => {
    if (!pages) return [];
    const prev = {
      getAttribute: (name) => name === "aria-label" ? `上一页，当前第${currentPageIndex + 1}页` : null,
      title: "",
      textContent: "",
      className: "next-btn next-pagination-item next-prev",
      disabled: currentPageIndex <= 0,
      click() { if (currentPageIndex > 0) currentPageIndex -= 1; },
    };
    const next = {
      getAttribute: (name) => name === "aria-label" ? `下一页，当前第${currentPageIndex + 1}页` : null,
      title: "",
      textContent: "",
      className: "next-btn next-pagination-item next-next",
      disabled: currentPageIndex >= pages.length - 1,
      click() { if (currentPageIndex < pages.length - 1) currentPageIndex += 1; },
    };
    return [prev, next];
  };

  const context = {
    URL,
    Date,
    String,
    Number,
    Map,
    Set,
    Promise,
    setTimeout: (fn) => { fn(); return 0; },
    globalThis: null,
    location: { hostname: new URL(url).hostname, href: url },
    document: {
      title,
      body: { innerText: body },
      querySelector: (selector) => selector === "header" ? { innerText: headerText } : null,
      querySelectorAll: (selector) => {
        if (selector.includes(".next-table-inner")) return splitTable ? [splitContainer] : [];
        if (selector === "table") return splitTable ? [headerTable, bodyTable] : [singleTable];
        if (selector === 'button, a, [role="button"]') return makePageButtons();
        return [];
      },
    },
    chrome: { runtime: { onMessage: { addListener(value) { listener = value; } } } },
  };
  context.globalThis = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../extension/gsp_orders_bridge.js"), "utf8"), context);
  return {
    extract(options = {}) {
      return new Promise((resolve) => {
        listener({ type: "extract-managed-gsp-orders", ...options }, {}, (value) => {
          resolve(JSON.parse(JSON.stringify(value)));
        });
      });
    },
  };
}

test("GSP bridge extracts visible JIT rows and countdowns without reading cookies", async () => {
  const result = await loadBridge().extract();
  assert.equal(result.ok, true);
  assert.equal(result.order_count, 1);
  assert.equal(result.orders[0].order_number, "JIT-1001");
  assert.equal(result.orders[0].items[0].merchant_sku, "SKU-001");
  assert.equal(result.orders[0].items[0].unit_supply_price, 10.5);
  assert.equal(result.orders[0].items[0].quantity, 2);
  assert.ok(result.orders[0].fulfillment_deadline_at);
});

test("CSP dchain-web split table extracts untruncated SKU, PONY item IDs, clean title, and deadline", async () => {
  const ellipsizedSkuCell = {
    textContent: "Two Car Umbrella Hooks...Color Name:2Pcs Double Hook 货品编码： 3DQCSG1-2Pcs D...Hook 更多信息",
    querySelectorAll: (selector) => {
      if (!selector.includes("outer-fields-item")) return [];
      return [{
        textContent: "货品编码： 3DQCSG1-2Pcs D...Hook",
        querySelector: () => ({
          textContent: "3DQCSG1-2Pcs D...Hook",
          querySelectorAll: () => [
            { getAttribute: () => "3DQCSG1-2Pcs Double Hook" },
            { getAttribute: () => "复制" },
          ],
        }),
      }];
    },
  };
  const result = await loadBridge({
    url: "https://dchain-web.aliexpress.com/pages/aechoice/purchase_jit_order_list?channelId=2439460",
    title: "JIT备货单列表",
    body: "JIT订单发货",
    headerText: "全托管\nXIHoGalore Official Store\n5",
    splitTable: true,
    headers: ["", "单号", "商货品信息", "订单总件数", "送货仓库", "日期信息", "状态", "操作"],
    rowsValues: [
      [
        "",
        "交易单：8216997705214911 入库单：PONY2701024915647066",
        "Cartoon Shark Peg...Color:MIX-6PCS 货品编码： 3DSYJZ-MIX-6PCS 新品 更多信息",
        "下单总件数：1 实收总件数：",
        "TRAN_STORE_30299685",
        "入库单创建： 2027-01-02 05:50:32 期望到仓： 2027-01-04 15:50:32 到仓登记： - 收货完成： -",
        "待到仓 揽收倒计时 06:00:54",
        "打印",
      ],
      [
        "",
        "交易单：8216997705214911 入库单：PONY2701024915653802",
        "Cartoon Shark Peg...Color:MIX-6PCS 货品编码： 3DSYJZ-MIX-6PCS 更多信息",
        "下单总件数：1 实收总件数：",
        "TRAN_STORE_30299685",
        "入库单创建： 2027-01-02 05:50:28 期望到仓： 2027-01-04 15:50:28 到仓登记： - 收货完成： -",
        "待到仓 揽收倒计时 06:00:54",
        "打印",
      ],
      [
        "",
        "交易单：3078788971499750 入库单：PONY2701024915641630",
        ellipsizedSkuCell,
        "下单总件数：2 实收总件数：",
        "TRAN_STORE_30299685",
        "入库单创建： 2027-01-02 05:42:42 期望到仓： 2027-01-04 15:42:42 到仓登记： - 收货完成： -",
        "待组包发货 到仓倒计时 4天09小时",
        "组包发货",
      ],
    ],
  }).extract();

  assert.equal(result.ok, true);
  assert.equal(result.order_count, 2);
  assert.equal(result.item_count, 3);
  assert.equal(result.orders[0].order_number, "8216997705214911");
  assert.equal(result.orders[0].store_name, "XIHoGalore Official Store");
  assert.equal(result.orders[0].items.length, 2);
  assert.deepEqual(
    result.orders[0].items.map((item) => item.external_item_id),
    ["PONY2701024915647066", "PONY2701024915653802"],
  );
  assert.equal(result.orders[0].items[0].item_title, "Cartoon Shark Peg...Color:MIX-6PCS");
  assert.equal(result.orders[0].fulfillment_deadline_text, "2027-01-04 15:50:32");
  assert.equal(
    new Date(result.orders[0].fulfillment_deadline_at).toISOString(),
    new Date("2027-01-04T15:50:32").toISOString(),
  );
  assert.equal(result.orders[1].order_number, "3078788971499750");
  assert.equal(result.orders[1].items[0].merchant_sku, "3DQCSG1-2Pcs Double Hook");
  assert.equal(result.orders[1].items[0].quantity, 2);
  assert.equal(result.orders[1].items[0].unit_supply_price, null);
});

test("GSP bridge paginates across Fusion Design Chinese aria-label controls", async () => {
  const result = await loadBridge({
    url: "https://dchain-web.aliexpress.com/pages/aechoice/purchase_jit_order_list?channelId=2439460",
    splitTable: true,
    headers: ["单号", "商货品信息", "订单总件数", "日期信息", "状态"],
    pages: [
      [["交易单：1001 入库单：PONY-1", "Item A 货品编码： SKU-A", "下单总件数：1", "入库单创建： 2027-01-02 10:00:00 期望到仓： 2027-01-04 10:00:00", "待组包发货"]],
      [["交易单：1002 入库单：PONY-2", "Item B 货品编码： SKU-B", "下单总件数：3", "入库单创建： 2027-01-02 09:00:00 期望到仓： 2027-01-04 09:00:00", "待到仓"]],
    ],
  }).extract();

  assert.equal(result.ok, true);
  assert.equal(result.scanned_page_count, 2);
  assert.equal(result.pagination_complete, true);
  assert.equal(result.order_count, 2);
  assert.deepEqual(result.orders.map((order) => order.order_number), ["1001", "1002"]);
});

test("GSP bridge reports an expired merchant login session", async () => {
  const result = await loadBridge({ title: "Login - AliExpress", body: "登录后继续访问" }).extract();
  assert.equal(result.ok, false);
  assert.equal(result.code, "needs_login");
});

test("GSP extension permissions include CSP and dchain-web iframe with all_frames", () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(__dirname, "../extension/manifest.json"), "utf8"));
  const script = manifest.content_scripts.find((entry) => entry.js.includes("gsp_orders_bridge.js"));
  assert.ok(script);
  assert.equal(script.all_frames, true);
  assert.ok(script.matches.includes("https://gsp.aliexpress.com/*"));
  assert.ok(script.matches.includes("https://supply.aliexpress.com/*"));
  assert.ok(script.matches.includes("https://csp.aliexpress.com/*"));
  assert.ok(script.matches.includes("https://dchain-web.aliexpress.com/*"));
});
