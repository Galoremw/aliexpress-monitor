// Extracts visible order rows from a seller-authenticated GSP / Supply tab.
// The normal Chrome profile owns login cookies; this bridge never reads or exports them.
(function () {
  if (globalThis.__ALIEXPRESS_MONITOR_GSP_ORDERS_BRIDGE__) return;
  globalThis.__ALIEXPRESS_MONITOR_GSP_ORDERS_BRIDGE__ = true;

  const textOf = (node) => (node?.innerText || node?.textContent || "").replace(/\s+/g, " ").trim();
  const isSellerHost = () => /(?:^|\.)(?:gsp|supply)\.aliexpress\.com$/i.test(location.hostname);

  function headerField(value) {
    const text = String(value || "").replace(/\s+/g, "").toLowerCase();
    if (/(订单号|订单编号|发货单号|采购单号|jit订单|order(?:no|number|id)|orderno)/i.test(text)) return "order_number";
    if (/(创建时间|下单时间|订单时间|创建日期|created|orderdate)/i.test(text)) return "platform_created_at";
    if (/(承诺.{0,8}(发货|揽收)|发货截止|揽收截止|截止时间|倒计时|剩余时间|ship.?by|deadline)/i.test(text)) return "deadline";
    if (/(店铺名称|店铺|store)/i.test(text)) return "store_name";
    if (/(商家sku|sku编码|sku|商家编码|商品编码|merchant.?sku)/i.test(text)) return "merchant_sku";
    if (/(供货价|采购价|单价|含税价|supply.?price|unit.?price|price)/i.test(text)) return "unit_supply_price";
    if (/(数量|件数|qty|quantity)/i.test(text)) return "quantity";
    if (/(履约状态|订单状态|状态|status)/i.test(text)) return "fulfillment_status";
    if (/(商品名称|商品标题|产品名称|product)/i.test(text)) return "item_title";
    if (/(子单号|明细编号|商品行号|item.?id|line.?id)/i.test(text)) return "external_item_id";
    return null;
  }

  function visibleTables() {
    const values = [];
    for (const table of document.querySelectorAll("table")) {
      const rows = [...table.querySelectorAll("tr")];
      if (rows.length < 2) continue;
      const headerRow = [...rows].find((row) => row.querySelector("th")) || rows[0];
      const headers = [...headerRow.querySelectorAll("th,td")].map(textOf);
      if (headers.length && rows.some((row) => row.querySelectorAll("td").length)) {
        values.push({ headers, rows: rows.filter((row) => row !== headerRow && row.querySelectorAll("td").length) });
      }
    }
    for (const table of document.querySelectorAll('[role="table"], [role="grid"]')) {
      const rows = [...table.querySelectorAll('[role="row"]')];
      const headerRow = rows.find((row) => row.querySelector('[role="columnheader"]'));
      if (!headerRow) continue;
      const headers = [...headerRow.querySelectorAll('[role="columnheader"]')].map(textOf);
      const dataRows = rows.filter((row) => row !== headerRow && row.querySelectorAll('[role="cell"], [role="gridcell"]').length);
      if (dataRows.length) values.push({ headers, rows: dataRows, roleRows: true });
    }
    return values;
  }

  function parseMoney(value) {
    const match = String(value || "").replace(/,/g, "").match(/-?\d+(?:\.\d+)?/);
    if (!match) return null;
    const number = Number(match[0]);
    return Number.isFinite(number) && number >= 0 ? number : null;
  }

  function parseDateOrCountdown(value) {
    const text = String(value || "").trim();
    if (!text) return { at: null, display: null };
    const absolute = text.match(/(20\d{2})[/-](\d{1,2})[/-](\d{1,2})[ T日](\d{1,2}):(\d{2})(?::(\d{2}))?/);
    if (absolute) {
      const iso = `${absolute[1]}-${String(absolute[2]).padStart(2, "0")}-${String(absolute[3]).padStart(2, "0")}T${String(absolute[4]).padStart(2, "0")}:${absolute[5]}:${absolute[6] || "00"}`;
      const date = new Date(iso);
      return { at: Number.isNaN(date.valueOf()) ? null : date.toISOString(), display: text.slice(0, 128) };
    }
    const countdown = [...text.matchAll(/(\d+)\s*(天|(?:小)?时|(?:钟)?分|秒)/g)];
    if (countdown.length) {
      const total = countdown.reduce((sum, match) => {
        const value = Number(match[1]);
        const unit = match[2];
        return sum + value * (unit === "天" ? 86400 : unit.endsWith("时") ? 3600 : unit.endsWith("分") ? 60 : 1);
      }, 0);
      if (total > 0 && total < 366 * 86400) return { at: new Date(Date.now() + total * 1000).toISOString(), display: text.slice(0, 128) };
    }
    return { at: null, display: text.slice(0, 128) };
  }

  function parseDate(value) {
    const text = String(value || "").trim();
    if (!text) return null;
    const normalized = text.replace(/年/g, "-").replace(/月/g, "-").replace(/日/g, " ").replaceAll("/", "-");
    const date = new Date(normalized);
    return Number.isNaN(date.valueOf()) ? null : date.toISOString();
  }

  function isLoginPage() {
    const title = `${document.title} ${location.href}`;
    const body = (document.body?.innerText || "").slice(0, 10000);
    return /(?:login|sign.?in|passport)/i.test(title)
      || /登录|重新登录|账号登录|验证码|安全验证|session expired|sign in to continue/i.test(body)
        && !/订单列表|JIT订单|采购订单|订单编号/i.test(body);
  }

  function extract() {
    if (!isSellerHost()) return { ok: false, code: "wrong_host", message: "请在 GSP 或 Supply 商家后台页面同步。" };
    if (isLoginPage()) return { ok: false, code: "needs_login", source_url: location.href, message: "速卖通商家后台登录态已失效，请先在当前 Chrome 登录后重新同步。" };

    const pageText = document.body?.innerText || "";
    const isPurchasePage = /采购订单|采购单|purchase\s*order/i.test(`${location.href} ${document.title} ${pageText.slice(0, 1600)}`);
    const orderType = isPurchasePage ? "purchase" : "jit";
    const grouped = new Map();
    let mappedRowCount = 0;
    for (const table of visibleTables()) {
      const fields = table.headers.map(headerField);
      const orderColumn = fields.indexOf("order_number");
      if (orderColumn < 0) continue;
      for (const row of table.rows) {
        const cells = [...row.querySelectorAll(table.roleRows ? '[role="cell"], [role="gridcell"]' : "td")];
        if (!cells.length) continue;
        const raw = {};
        fields.forEach((field, index) => { if (field && cells[index]) raw[field] = textOf(cells[index]); });
        const orderNumber = String(raw.order_number || "").trim();
        if (!orderNumber || /^(?:订单号|order\s*(?:no|number))$/i.test(orderNumber)) continue;
        const key = `${orderType}:${orderNumber}`;
        let order = grouped.get(key);
        if (!order) {
          const deadline = parseDateOrCountdown(raw.deadline);
          order = {
            order_number: orderNumber,
            order_type: orderType,
            platform_created_at: parseDate(raw.platform_created_at),
            fulfillment_deadline_at: deadline.at,
            fulfillment_deadline_text: deadline.display,
            store_name: raw.store_name || null,
            fulfillment_status: raw.fulfillment_status || null,
            source_payload: { page_title: document.title },
            items: [],
          };
          grouped.set(key, order);
        }
        const quantityMatch = String(raw.quantity || "").replace(/,/g, "").match(/\d+/);
        const quantity = quantityMatch ? Number(quantityMatch[0]) : 1;
        const merchantSku = raw.merchant_sku?.trim() || null;
        const title = raw.item_title?.trim() || null;
        if (merchantSku || title || raw.unit_supply_price != null || raw.quantity != null) {
          order.items.push({
            external_item_id: raw.external_item_id?.trim() || null,
            merchant_sku: merchantSku,
            item_title: title,
            unit_supply_price: parseMoney(raw.unit_supply_price),
            quantity: quantity > 0 ? quantity : 1,
            fulfillment_status: raw.fulfillment_status || null,
            source_payload: raw,
          });
        }
        mappedRowCount += 1;
      }
    }

    const orders = [...grouped.values()];
    if (!orders.length) {
      return {
        ok: false,
        code: "page_not_supported",
        source_url: location.href,
        message: "当前页没有识别到订单列表。请打开全托管 JIT 发货单或采购订单列表，并确认订单表格已加载。",
      };
    }
    return {
      ok: true,
      source_url: location.href,
      orders,
      order_count: orders.length,
      item_count: orders.reduce((sum, order) => sum + order.items.length, 0),
      extracted_row_count: mappedRowCount,
      page_title: document.title,
    };
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (message?.type !== "extract-managed-gsp-orders") return false;
    sendResponse(extract());
    return false;
  });
})();
