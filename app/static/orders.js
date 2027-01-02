(() => {
  const root = document.querySelector("#salesOrders");
  if (!root) return;

  const rows = document.querySelector("#orderRows");
  const storeFilter = document.querySelector("#storeFilter");
  const statusFilter = document.querySelector("#statusFilter");
  const typeFilter = document.querySelector("#typeFilter");
  const keyword = document.querySelector("#orderKeyword");
  const exportLink = document.querySelector("#exportOrders");
  const syncButton = document.querySelector("#syncGspOrders");
  const syncStatus = document.querySelector("#gspSyncStatus");
  const importForm = document.querySelector("#dianxiaomiJitImportForm");
  const importFile = document.querySelector("#dianxiaomiJitCsv");
  const importButton = document.querySelector("#importDianxiaomiJit");
  const importMessage = document.querySelector("#orderImportMessage");
  const pageSize = 25;
  const state = { page: 1, total: 0, timer: null };
  const statusLabels = {
    PENDING_ACCEPTANCE: "待接单",
    PENDING_SHIP: "待发货",
    SHIPPED: "已发货",
    IN_TRANSIT: "运输中",
    WAITING_RECEIPT: "待收货",
    PARTIALLY_RECEIVED: "部分收货",
    DELIVERED: "已送达",
    COMPLETED: "已完成",
    CANCELED: "已取消",
    TERMINATED: "已终止",
  };

  const escapeText = (value) => String(value ?? "");
  const money = (value) => value == null ? "供货价未知" : `¥${Number(value || 0).toFixed(2)}`;
  const formatDate = (value) => {
    if (!value) return "未设置时限";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "未设置时限" : date.toLocaleString("zh-CN", { hour12: false });
  };

  function currentFilters() {
    return {
      store_name: storeFilter.value,
      status: statusFilter.value,
      order_type: typeFilter.value,
      keyword: keyword.value.trim(),
    };
  }

  function queryString(filters, includePage) {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => { if (value) params.set(key, value); });
    if (includePage) {
      params.set("page", String(state.page));
      params.set("page_size", String(pageSize));
    }
    return params.toString();
  }

  function textCell(className, text) {
    const cell = document.createElement("div");
    cell.className = className;
    cell.textContent = escapeText(text);
    return cell;
  }

  function deadlineText(deadline) {
    if (!deadline) return { label: "未设置发货时限", className: "is-done" };
    const delta = new Date(deadline).getTime() - Date.now();
    if (!Number.isFinite(delta)) return { label: "未设置发货时限", className: "is-done" };
    if (delta <= 0) {
      const hours = Math.floor(Math.abs(delta) / 3600000);
      return { label: `已超时 ${hours} 小时`, className: "is-late" };
    }
    const days = Math.floor(delta / 86400000);
    const hours = Math.floor((delta % 86400000) / 3600000);
    const minutes = Math.floor((delta % 3600000) / 60000);
    return { label: days ? `剩 ${days} 天 ${hours} 小时` : `剩 ${hours} 小时 ${minutes} 分`, className: "" };
  }

  function renderLine(order, item) {
    const line = document.createElement("article");
    line.className = "orders-columns order-line";

    const meta = document.createElement("div");
    meta.className = "order-meta";
    const hasPrepDetails = order.shipping_order_no || order.receiving_warehouse ||
      order.shipping_warehouse || order.estimated_ship_at;
    const orderNo = textCell("order-number", hasPrepDetails ? `备货单 ${order.order_no}` : order.order_no);
    const store = textCell("order-store", order.store_name || "未标记店铺");
    const orderType = textCell("order-type", order.order_type || "JIT");
    meta.append(orderNo, store, orderType);
    if (order.shipping_order_no) {
      meta.append(textCell("order-store", `发货单号 ${order.shipping_order_no}`));
    }
    if (order.receiving_warehouse || order.shipping_warehouse) {
      const warehouseSummary = [
        order.receiving_warehouse ? `收货仓 ${order.receiving_warehouse}` : "",
        order.shipping_warehouse ? `发货仓 ${order.shipping_warehouse}` : "",
      ].filter(Boolean).join(" · ");
      meta.append(textCell("order-store", warehouseSummary));
    }
    line.append(meta);

    const product = document.createElement("div");
    product.className = "order-product";
    const image = document.createElement("img");
    image.className = "order-image";
    image.alt = "";
    image.loading = "lazy";
    if (item.image_url) image.src = item.image_url;
    else image.hidden = true;
    image.addEventListener("error", () => { image.hidden = true; }, { once: true });
    const copy = document.createElement("div");
    copy.className = "order-product-copy";
    copy.append(textCell("order-title", item.product_title || "未命名商品"));
    copy.append(textCell("order-sku", item.sku || "SKU 未匹配"));
    product.append(image, copy);
    line.append(product);

    line.append(textCell("order-quantity", item.quantity));
    line.append(textCell("order-money", money(item.supply_price)));
    line.append(textCell("order-money", money(item.cost_price)));
    line.append(textCell("order-money order-profit", money(item.estimated_gross_profit)));

    const deadline = document.createElement("div");
    deadline.className = "order-deadline";
    if (order.estimated_ship_at) {
      deadline.append(textCell("", `预计发货 ${formatDate(order.estimated_ship_at)}`));
    }
    const deadlineLabel = hasPrepDetails ? "最晚到仓" : "发货时限";
    if (order.deadline_at) {
      deadline.append(textCell("", `${deadlineLabel} ${formatDate(order.deadline_at)}`));
      const countdown = deadlineText(order.deadline_at);
      deadline.append(textCell(`deadline-countdown ${countdown.className}`, countdown.label));
    } else if (!order.estimated_ship_at) {
      deadline.append(textCell("", "未设置时限"));
    }
    line.append(deadline);

    const label = statusLabels[order.status] || order.status;
    const status = textCell(`order-status status-${String(order.status || "").toLowerCase().replaceAll("_", "-")}`, label);
    if (order.fulfillment_status && order.fulfillment_status !== label) {
      status.append(textCell("order-fulfillment", order.fulfillment_status));
    }
    line.append(status);
    return line;
  }

  function renderOrders(orders) {
    rows.replaceChildren();
    if (!orders.length) {
      const message = document.createElement("div");
      message.className = "orders-message";
      message.textContent = "当前筛选条件下没有订单";
      rows.append(message);
      return;
    }
    orders.forEach((order) => {
      if (!order.items?.length) {
        rows.append(renderLine(order, { product_title: "无商品明细", quantity: 0 }));
        return;
      }
      order.items.forEach((item) => rows.append(renderLine(order, item)));
    });
  }

  function renderSummary(summary) {
    const currencyFields = ["total_supply_amount", "total_cost_amount", "estimated_gross_profit"];
    currencyFields.forEach((field) => {
      const target = document.querySelector(`[data-summary="${field}"]`);
      if (target) target.textContent = money(summary[field]);
    });
    ["total_orders", "pending_jit_orders"].forEach((field) => {
      const target = document.querySelector(`[data-summary="${field}"]`);
      if (target) target.textContent = Number(summary[field] || 0).toLocaleString("zh-CN");
    });
    const margin = document.querySelector('[data-summary="average_gross_margin_rate"]');
    if (margin) margin.textContent = `${Number(summary.average_gross_margin_rate || 0).toFixed(2)}%`;
  }

  function renderStores(stores) {
    const current = storeFilter.value;
    storeFilter.replaceChildren(storeFilter.options[0]);
    stores.forEach((name) => {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = name;
      storeFilter.append(option);
    });
    storeFilter.value = current;
  }

  function showError(message) {
    rows.replaceChildren();
    const error = document.createElement("div");
    error.className = "orders-message is-error";
    error.textContent = message || "订单加载失败，请稍后重试";
    rows.append(error);
  }

  async function loadOrders() {
    const filters = currentFilters();
    const query = queryString(filters, true);
    exportLink.href = `/api/erp/orders/export?${queryString(filters, false)}`;
    rows.innerHTML = '<div class="orders-message">正在加载订单…</div>';
    try {
      const response = await fetch(`/api/erp/orders/workbench?${query}`, { credentials: "same-origin" });
      if (!response.ok) throw new Error(`订单加载失败 (${response.status})`);
      const data = await response.json();
      state.total = Number(data.total || 0);
      renderStores(data.stores || []);
      renderSummary(data.summary || {});
      renderOrders(data.items || []);
      const pages = Math.max(1, Math.ceil(state.total / pageSize));
      document.querySelector("#orderTotal").textContent = state.total.toLocaleString("zh-CN");
      document.querySelector("#pageSummary").textContent = state.total
        ? `显示第 ${(state.page - 1) * pageSize + 1}–${Math.min(state.page * pageSize, state.total)} 笔，共 ${state.total} 笔订单`
        : "显示 0 笔订单";
      document.querySelector("#pageNumber").textContent = `${state.page} / ${pages}`;
      document.querySelector("#previousPage").disabled = state.page <= 1;
      document.querySelector("#nextPage").disabled = state.page >= pages;
    } catch (error) {
      showError(error.message);
    }
  }


  async function refreshSyncStatus() {
    if (!syncStatus) return;
    try {
      const response = await fetch("/api/managed-orders/status", { credentials: "same-origin" });
      if (!response.ok) throw new Error("status unavailable");
      const data = await response.json();
      const lastSync = data.last_sync_at
        ? new Date(data.last_sync_at).toLocaleString("zh-CN", { hour12: false })
        : "尚未同步";
      syncStatus.textContent = data.session_status === "needs_login"
        ? `商家后台登录已失效 · 上次同步 ${lastSync}`
        : data.last_error ? `同步异常 · ${data.last_error}` : `上次同步：${lastSync}`;
      syncStatus.title = data.source_url || "";
    } catch {
      syncStatus.textContent = "同步状态不可用";
    }
  }

  function requestGspExtraction() {
    const requestId = globalThis.crypto?.randomUUID?.() || `gsp-${Date.now()}-${Math.random().toString(16).slice(2)}`;
    return new Promise((resolve) => {
      const onResult = (event) => {
        if (event.detail?.request_id !== requestId) return;
        window.removeEventListener("aliexpress-monitor:managed-orders-sync-result", onResult);
        window.clearTimeout(timer);
        resolve(event.detail);
      };
      const timer = window.setTimeout(() => {
        window.removeEventListener("aliexpress-monitor:managed-orders-sync-result", onResult);
        resolve({ ok: false, code: "extension_unavailable", message: "没有收到 Chrome 扩展响应，请更新并启用 AliExpress 监控采集助手扩展。" });
      }, 180000);
      window.addEventListener("aliexpress-monitor:managed-orders-sync-result", onResult);
      window.dispatchEvent(new CustomEvent("aliexpress-monitor:managed-orders-sync-requested", { detail: { request_id: requestId } }));
    });
  }

  async function syncGspOrders() {
    if (!syncButton) return;
    const label = syncButton.textContent;
    syncButton.disabled = true;
    syncButton.setAttribute("aria-busy", "true");
    syncButton.textContent = "正在读取后台订单…";
    try {
      const extracted = await requestGspExtraction();
      if (!extracted.ok) {
        await fetch("/api/managed-orders/session", {
          method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_status: extracted.code === "needs_login" ? "needs_login" : "error", source_url: extracted.source_url || null, message: extracted.message || "扩展无法读取订单列表。" }),
        }).catch(() => undefined);
        await refreshSyncStatus();
        window.alert(extracted.code === "needs_login"
          ? "速卖通商家后台登录已失效。请在同一个 Chrome 中登录 csp.aliexpress.com 或 GSP/Supply 后台，重新打开 JIT 订单列表后再同步。"
          : (extracted.message || "同步失败。请打开 JIT 订单列表并确认浏览器扩展已启用。"));
        return;
      }
      syncButton.textContent = "正在核对 SKU 成本…";
      const response = await fetch("/api/managed-orders/sync", {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_url: extracted.source_url, orders: extracted.orders }),
      });
      if (!response.ok) {
        const errorBody = await response.json().catch(() => ({}));
        const detail = typeof errorBody.detail === "string"
          ? errorBody.detail
          : Array.isArray(errorBody.detail)
            ? errorBody.detail.map((entry) => entry?.msg || "").filter(Boolean).join("; ")
            : "";
        throw new Error(detail || `同步失败（${response.status}）`);
      }
      const result = await response.json();
      await Promise.all([loadOrders(), refreshSyncStatus()]);
      const pageNote = extracted.pagination_complete === false
        ? `仅读取了 ${extracted.scanned_page_count || 1} 页列表，请回到第一页后重试。`
        : "";
      const unpricedNote = result.unpriced_item_count ? `，${result.unpriced_item_count} 行供货价未知（不计毛利）` : "";
      window.alert(`同步完成：${result.order_count} 个订单、${result.item_count} 行商品；新增 ${result.created_count}，更新 ${result.updated_count}，${result.unmatched_cost_count} 个 SKU 未匹配成本${unpricedNote}。${pageNote}`);
    } catch (error) {
      window.alert(error.message || "同步失败。请确认当前 Chrome 已登录商家后台并打开订单列表。");
    } finally {
      syncButton.disabled = false;
      syncButton.removeAttribute("aria-busy");
      syncButton.textContent = label;
    }
  }

  syncButton?.addEventListener("click", syncGspOrders);
  void refreshSyncStatus();

  importForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const file = importFile.files?.[0];
    importMessage.hidden = false;
    importMessage.classList.remove("is-blocked");
    importMessage.textContent = "";
    if (!file) {
      importMessage.textContent = "请选择 13 列 JIT CSV 文件。";
      importMessage.classList.add("is-blocked");
      return;
    }
    if (file.size > 20 * 1024 * 1024) {
      importMessage.textContent = "文件超过 20 MiB 限制，未上传。";
      importMessage.classList.add("is-blocked");
      return;
    }
    importButton.disabled = true;
    importButton.textContent = "正在校验并导入…";
    importMessage.textContent = "正在校验 13 列 JIT 备货单…";
    try {
      const response = await fetch("/api/erp/orders/import/dianxiaomi-jit-prep-13col-v1", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "text/csv; charset=utf-8" },
        body: file,
      });
      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.detail || `导入失败 (${response.status})`);
      }
      const message = document.createElement("p");
      message.textContent = `${data.message} 新建订单 ${data.orders_created}，更新订单 ${data.orders_updated}，未变化订单 ${data.orders_unchanged}；新建 SKU 行 ${data.items_created}，更新 SKU 行 ${data.items_updated}，未变化 SKU 行 ${data.items_unchanged}。`;
      importMessage.replaceChildren(message);
      state.page = 1;
      await loadOrders();
    } catch (error) {
      importMessage.textContent = error.message || "导入失败，未确认订单是否写入。";
      importMessage.classList.add("is-blocked");
    } finally {
      importButton.disabled = false;
      importButton.textContent = "导入 13 列 JIT CSV";
    }
  });

  [storeFilter, statusFilter, typeFilter].forEach((control) => control.addEventListener("change", () => {
    state.page = 1;
    loadOrders();
  }));
  keyword.addEventListener("input", () => {
    clearTimeout(state.timer);
    state.timer = setTimeout(() => { state.page = 1; loadOrders(); }, 250);
  });
  document.querySelector("#previousPage").addEventListener("click", () => {
    if (state.page > 1) { state.page -= 1; loadOrders(); }
  });
  document.querySelector("#nextPage").addEventListener("click", () => {
    if (state.page * pageSize < state.total) { state.page += 1; loadOrders(); }
  });

  loadOrders();
})();
