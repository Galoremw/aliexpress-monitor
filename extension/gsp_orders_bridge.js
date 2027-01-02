// Extracts visible order rows from a seller-authenticated GSP / Supply / CSP tab.
// The normal Chrome profile owns login cookies; this bridge never reads or exports them.
(function () {
  if (globalThis.__ALIEXPRESS_MONITOR_GSP_ORDERS_BRIDGE__) return;
  globalThis.__ALIEXPRESS_MONITOR_GSP_ORDERS_BRIDGE__ = true;

  const textOf = (node) => (node?.innerText || node?.textContent || "").replace(/\s+/g, " ").trim();
  const isSellerHost = () => /(?:^|\.)(?:gsp|supply|csp|dchain-web)\.aliexpress\.com$/i.test(location.hostname);

  function headerField(value) {
    const text = String(value || "").replace(/\s+/g, "").toLowerCase();
    if (/单号|交易单/i.test(text)) return "order_number";
    if (/商货品信息/i.test(text)) return "item_title";
    if (/订单总件数/i.test(text)) return "quantity";
    if (/日期信息/i.test(text)) return "platform_created_at";
    if (/状态/i.test(text)) return "fulfillment_status";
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

  function isEmptyDataRow(row) {
    const cells = [...row.querySelectorAll("td")];
    if (!cells.length) return true;
    if (cells.length === 1 && /^(?:暂无数据|无数据|no\s*data|empty|-)$/i.test(textOf(cells[0]))) return true;
    return false;
  }

  function visibleTables() {
    const values = [];
    const pairedTables = new Set();

    // Support sticky-header split tables (Fusion Design .next-table, Ant Design .ant-table, Element .el-table)
    for (const container of document.querySelectorAll(".next-table-inner, .ant-table-container, .el-table")) {
      const headerTable = container.querySelector?.(".next-table-header table, .ant-table-header table, .el-table__header-wrapper table");
      const bodyTable = container.querySelector?.(".next-table-body table, .ant-table-body table, .el-table__body-wrapper table");
      if (!headerTable || !bodyTable || headerTable === bodyTable) continue;
      const headerRow = [...headerTable.querySelectorAll("tr")].find((row) => row.querySelector("th")) || headerTable.querySelector("tr");
      if (!headerRow) continue;
      const headers = [...headerRow.querySelectorAll("th,td")].map(textOf);
      const dataRows = [...bodyTable.querySelectorAll("tr")].filter((row) => !isEmptyDataRow(row));
      if (headers.length && dataRows.length) {
        pairedTables.add(headerTable);
        pairedTables.add(bodyTable);
        values.push({ headers, rows: dataRows });
      }
    }

    for (const table of document.querySelectorAll("table")) {
      if (pairedTables.has(table)) continue;
      const rows = [...table.querySelectorAll("tr")];
      if (rows.length < 2) continue;
      const headerRow = [...rows].find((row) => row.querySelector("th")) || rows[0];
      const headers = [...headerRow.querySelectorAll("th,td")].map(textOf);
      const dataRows = rows.filter((row) => row !== headerRow && !isEmptyDataRow(row));
      if (headers.length && dataRows.length) {
        values.push({ headers, rows: dataRows });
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
    const hms = text.match(/\b(\d{1,2}):(\d{2}):(\d{2})\b/);
    if (hms) {
      const total = Number(hms[1]) * 3600 + Number(hms[2]) * 60 + Number(hms[3]);
      if (total > 0 && total < 366 * 86400) {
        return { at: new Date(Date.now() + total * 1000).toISOString(), display: text.slice(0, 128) };
      }
    }
    const countdown = [...text.matchAll(/(\d+)\s*(天|(?:小)?时|(?:钟)?分|秒|days?|hours?|minutes?|seconds?)/gi)];
    if (countdown.length) {
      const total = countdown.reduce((sum, match) => {
        const amount = Number(match[1]);
        const unit = match[2].toLowerCase();
        if (unit === "天" || unit.startsWith("day")) return sum + amount * 86400;
        if (unit.endsWith("时") || unit.startsWith("hour")) return sum + amount * 3600;
        if (unit.endsWith("分") || unit.startsWith("minute")) return sum + amount * 60;
        return sum + amount;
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

  function extractPageStoreName(pageText) {
    const explicit = pageText.match(/(?:店铺名称|store\s*name)\s*[:：]\s*([^\r\n]+)/i)?.[1]?.trim();
    if (explicit) return explicit;
    const headerText = document.querySelector?.("header")?.innerText || "";
    const managedHeader = headerText.match(/(?:全托管|半托管)\s*[\r\n]+\s*([^\r\n]+)/)?.[1]?.trim();
    if (managedHeader && !/^\d+$/.test(managedHeader)) return managedHeader;
    return null;
  }

  function extractSkuFromProductCell(cell, productInfo) {
    if (cell?.querySelectorAll) {
      for (const item of cell.querySelectorAll('[class*="outer-fields-item"]')) {
        const itemText = textOf(item);
        if (!/货品编码|商家编码|sku/i.test(itemText)) continue;
        const valueNode = item.querySelector?.('[class*="item-value"]') || item;
        const ariaNodes = valueNode.querySelectorAll ? [...valueNode.querySelectorAll("[aria-label]")] : [];
        const labeled = ariaNodes
          .map((node) => String(node.getAttribute?.("aria-label") || "").trim())
          .find((label) => label && !/^(?:复制|copy)$/i.test(label));
        if (labeled) return labeled;
        const rawValue = textOf(valueNode).replace(/^(?:货品编码|商家编码|sku)\s*[:：]\s*/i, "").replace(/\s*复制$/, "").trim();
        if (rawValue) return rawValue;
      }
    }
    return productInfo.match(/货品编码\s*[:：]\s*([^\s]+)/)?.[1]?.trim() || null;
  }

  function extractTitleFromProductInfo(productInfo) {
    const explicit = productInfo.match(/货品名称\s*[:：]\s*(.*?)(?=货品编码|更多信息|$)/)?.[1]?.trim();
    if (explicit) return explicit;
    const stripped = productInfo
      .replace(/货品编码\s*[:：][\s\S]*$/, "")
      .replace(/\s*(?:新品|更多信息)\s*$/g, "")
      .trim();
    return stripped || productInfo || null;
  }

  function isLoginPage() {
    const title = `${document.title} ${location.href}`;
    const body = (document.body?.innerText || "").slice(0, 10000);
    return /(?:login|sign.?in|passport)/i.test(title)
      || /登录|重新登录|账号登录|验证码|安全验证|session expired|sign in to continue/i.test(body)
        && !/订单列表|JIT订单|JIT备货|采购订单|订单编号|交易单/i.test(body);
  }

  function extract() {
    if (!isSellerHost()) return { ok: false, code: "wrong_host", message: "请在 GSP、Supply 或 CSP 商家后台页面同步。" };
    if (isLoginPage()) return { ok: false, code: "needs_login", source_url: location.href, message: "速卖通商家后台登录态已失效，请先在当前 Chrome 登录后重新同步。" };

    const pageText = document.body?.innerText || "";
    const pageStoreName = extractPageStoreName(pageText);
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
        const cellByField = {};
        fields.forEach((field, index) => {
          if (field && cells[index]) {
            raw[field] = textOf(cells[index]);
            cellByField[field] = cells[index];
          }
        });
        const orderNumberText = String(raw.order_number || "").trim();
        const transactionNumber = orderNumberText.match(/交易单\s*[:：]\s*([A-Za-z0-9-]+)/)?.[1];
        const inboundOrderNumber = orderNumberText.match(/入库单\s*[:：]\s*([A-Za-z0-9-]+)/)?.[1] || null;
        const orderNumber = transactionNumber || orderNumberText;
        if (!orderNumber || /^(?:订单号|单号|order\s*(?:no|number))$/i.test(orderNumber)) continue;

        const key = `${orderType}:${orderNumber}`;
        let order = grouped.get(key);
        if (!order) {
          const dateInfo = String(raw.platform_created_at || "");
          const createdText = dateInfo.match(/入库单创建\s*[:：]\s*(.*?)(?=期望到仓|到仓登记|收货完成|$)/)?.[1] || dateInfo;
          const expectedText = dateInfo.match(/期望到仓\s*[:：]\s*(.*?)(?=入库单创建|到仓登记|收货完成|$)/)?.[1];
          const statusDeadline = String(raw.fulfillment_status || "").match(/(?:到仓|揽收)倒计时\s*[:：]?\s*(.*)/)?.[1];
          const deadline = parseDateOrCountdown(raw.deadline || expectedText || statusDeadline);
          order = {
            order_number: orderNumber,
            order_type: orderType,
            platform_created_at: parseDate(createdText),
            fulfillment_deadline_at: deadline.at,
            fulfillment_deadline_text: deadline.display,
            store_name: raw.store_name || pageStoreName || null,
            fulfillment_status: raw.fulfillment_status || null,
            items: [],
          };
          grouped.set(key, order);
        }

        const quantityMatch = String(raw.quantity || "").replace(/,/g, "").match(/(?:下单总件数\s*[:：]\s*)?(\d+)/);
        const quantity = quantityMatch ? Number(quantityMatch[1] || quantityMatch[0]) : 1;
        const productInfo = String(raw.item_title || "").trim();
        const skuFromCell = extractSkuFromProductCell(cellByField.item_title, productInfo);
        const merchantSku = raw.merchant_sku?.trim() || skuFromCell || null;
        const title = extractTitleFromProductInfo(productInfo);
        const externalItemId = raw.external_item_id?.trim() || inboundOrderNumber || null;

        if (merchantSku || title || raw.unit_supply_price != null || raw.quantity != null) {
          order.items.push({
            external_item_id: externalItemId,
            merchant_sku: merchantSku,
            item_title: title,
            unit_supply_price: parseMoney(raw.unit_supply_price),
            quantity: quantity > 0 ? quantity : 1,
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
        store_name: pageStoreName,
        message: "当前页没有识别到订单列表。请打开全托管 JIT 发货单或采购订单列表，并确认订单表格已加载。",
      };
    }
    return {
      ok: true,
      source_url: location.href,
      store_name: pageStoreName,
      orders,
      order_count: orders.length,
      item_count: orders.reduce((sum, order) => sum + order.items.length, 0),
      extracted_row_count: mappedRowCount,
      page_title: document.title,
    };
  }

  function pageFingerprint() {
    return visibleTables().flatMap((table) => table.rows.map((row) => {
      const selector = table.roleRows ? '[role="cell"], [role="gridcell"]' : "td";
      return [...row.querySelectorAll(selector)].map(textOf).join("\u001f");
    })).join("\u001e");
  }

  function pageControl(direction) {
    const exactLabels = direction === "next"
      ? new Set(["下一页", "下页", "next", "next page", ">", "›"])
      : new Set(["上一页", "上页", "previous", "previous page", "<", "‹"]);
    const prefixPattern = direction === "next"
      ? /^(?:下一页|下页|next(?:\s+page)?)(?:[，,\s]|$)/i
      : /^(?:上一页|上页|previous(?:\s+page)?)(?:[，,\s]|$)/i;
    const classToken = direction === "next" ? "next-next" : "next-prev";

    return [...document.querySelectorAll('button, a, [role="button"]')].find((node) => {
      const label = String(node.getAttribute?.("aria-label") || node.title || textOf(node)).replace(/\s+/g, " ").trim().toLowerCase();
      if (exactLabels.has(label) || prefixPattern.test(label)) return true;
      const className = String(node.className || "");
      return className.includes("next-pagination-item") && className.includes(classToken);
    }) || null;
  }

  function controlDisabled(node) {
    return !node || node.disabled === true
      || node.getAttribute?.("aria-disabled") === "true"
      || /disabled/i.test(String(node.className || ""));
  }

  async function waitForPageChange(previousFingerprint) {
    for (let attempt = 0; attempt < 40; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, 250));
      const current = pageFingerprint();
      if (current && current !== previousFingerprint) return true;
    }
    return false;
  }

  async function extractAllPages({ paginate = true } = {}) {
    const first = extract();
    if (!first.ok) return first;
    if (!paginate) {
      return {
        ...first,
        scanned_page_count: 1,
        pagination_complete: !pageControl("next") || controlDisabled(pageControl("next")),
      };
    }

    const orders = new Map(first.orders.map((order) => [`${order.order_type}:${order.order_number}`, order]));
    let scannedPageCount = 1;
    let paginationComplete = !pageControl("previous") || controlDisabled(pageControl("previous"));
    while (scannedPageCount < 100) {
      const next = pageControl("next");
      if (controlDisabled(next)) break;
      const fingerprint = pageFingerprint();
      if (!fingerprint) {
        paginationComplete = false;
        break;
      }
      next.click();
      if (!await waitForPageChange(fingerprint)) {
        paginationComplete = false;
        break;
      }
      const page = extract();
      if (!page.ok) {
        paginationComplete = false;
        break;
      }
      for (const order of page.orders) {
        const key = `${order.order_type}:${order.order_number}`;
        const existing = orders.get(key);
        if (!existing) {
          orders.set(key, order);
          continue;
        }
        const itemKeys = new Set(existing.items.map((item) => item.external_item_id || `${item.merchant_sku || ""}:${item.item_title || ""}`));
        for (const item of order.items) {
          const itemKey = item.external_item_id || `${item.merchant_sku || ""}:${item.item_title || ""}`;
          if (!itemKeys.has(itemKey)) existing.items.push(item);
        }
      }
      scannedPageCount += 1;
      if (scannedPageCount >= 100 && !controlDisabled(pageControl("next"))) paginationComplete = false;
    }
    const collected = [...orders.values()];
    return {
      ...first,
      orders: collected,
      order_count: collected.length,
      item_count: collected.reduce((sum, order) => sum + order.items.length, 0),
      scanned_page_count: scannedPageCount,
      pagination_complete: paginationComplete,
    };
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (message?.type !== "extract-managed-gsp-orders") return false;
    void extractAllPages({ paginate: message.paginate !== false }).then(sendResponse).catch((error) => sendResponse({
      ok: false,
      code: "extension_error",
      source_url: location.href,
      message: error?.message || "读取商家订单列表失败。",
    }));
    return true;
  });
})();
