const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function element() {
  return {
    value: "", children: [], handlers: {}, textContent: "",
    classList: { add() {}, remove() {} },
    addEventListener(type, callback) { this.handlers[type] = callback; },
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
    get options() { return this.children; },
  };
}

function visibleText(node) {
  return [node.textContent, ...node.children.map(visibleText)].join(" ");
}

test("CSV import refreshes the ERP rows and stores without hiding the GSP status", async () => {
  const template = fs.readFileSync(path.join(__dirname, "../app/templates/orders.html"), "utf8");
  const controls = Object.fromEntries([...template.matchAll(/id="([^"]+)"/g)].map(([, id]) => [id, element()]));
  controls.storeFilter.append(element());
  const posts = [];
  const order = {
    order_no: "PREP-1", shipping_order_no: "SHIP-1", store_name: "North Shop",
    receiving_warehouse: "威海仓", shipping_warehouse: "惠州仓",
    status: "PENDING_ACCEPTANCE", fulfillment_status: "待组包发货",
    estimated_ship_at: "2027-01-02T01:00:00Z", deadline_at: "2027-01-03T01:00:00Z",
    items: [{ sku: "JIT-1", quantity: 2, supply_price: "12.50" }],
  };
  const context = {
    URLSearchParams,
    document: {
      querySelector: (selector) => controls[selector.slice(1)],
      createElement: element,
    },
    fetch: async (url, options) => {
      if (options.method === "POST") {
        posts.push({url, options});
        return { ok: true, json: async () => ({
          message: "已导入", orders_created: 1, orders_updated: 0, orders_unchanged: 0,
          items_created: 1, items_updated: 0, items_unchanged: 0,
        }) };
      }
      if (url === "/api/managed-orders/status") return { ok: true, json: async () => ({}) };
      return { ok: true, json: async () => posts.length
        ? { total: 1, stores: ["North Shop"], items: [order] }
        : { total: 0, stores: [], items: [] } };
    },
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../app/static/orders.js"), "utf8"), context);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(typeof controls.syncGspOrders.handlers.click, "function");
  assert.equal(controls.storeFilter.options.length, 1);

  const file = new Blob([fs.readFileSync(path.join(__dirname, "fixtures/dianxiaomi_jit_prep_order_sample.csv"))]);
  controls.dianxiaomiJitCsv.files = [file];
  await controls.dianxiaomiJitImportForm.handlers.submit({ preventDefault() {} });
  assert.equal(posts.length, 1);
  assert.equal(posts[0].url, "/api/erp/orders/import/dianxiaomi-jit-prep-13col-v1");
  assert.equal(posts[0].options.body, file);
  assert.equal(posts[0].options.credentials, "same-origin");
  assert.equal(controls.importDianxiaomiJit.disabled, false);
  assert.match(visibleText(controls.orderImportMessage), /新建订单 1/);
  assert.deepEqual(controls.storeFilter.options.map((option) => option.value), ["", "North Shop"]);
  const row = visibleText(controls.orderRows);
  for (const value of ["PREP-1", "SHIP-1", "威海仓", "惠州仓", "待接单", "待组包发货", "预计发货", "最晚到仓", "¥12.50"]) {
    assert.ok(row.includes(value), `Expected ${value} in ${row}`);
  }
});
