(() => {
  const root = document.querySelector("#salesOrders");
  if (!root) return;

  const rows = document.querySelector("#orderRows");
  const storeFilter = document.querySelector("#storeFilter");
  const statusFilter = document.querySelector("#statusFilter");
  const typeFilter = document.querySelector("#typeFilter");
  const keyword = document.querySelector("#orderKeyword");
  const exportLink = document.querySelector("#exportOrders");
  const pageSize = 25;
  const state = { page: 1, total: 0, storesLoaded: false, timer: null };
  const statusLabels = {
    PENDING_SHIP: "待发货",
    SHIPPED: "已发货",
    IN_TRANSIT: "运输中",
    DELIVERED: "已送达",
    CANCELED: "已取消",
  };

  const escapeText = (value) => String(value ?? "");
  const money = (value) => `¥${Number(value || 0).toFixed(2)}`;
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
    const orderNo = textCell("order-number", order.order_no);
    const store = textCell("order-store", order.store_name || "未标记店铺");
    const orderType = textCell("order-type", order.order_type || "JIT");
    meta.append(orderNo, store, orderType);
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
    deadline.append(textCell("", formatDate(order.deadline_at)));
    const countdown = deadlineText(order.deadline_at);
    deadline.append(textCell(`deadline-countdown ${countdown.className}`, countdown.label));
    line.append(deadline);

    const status = textCell(`order-status status-${String(order.status || "").toLowerCase().replaceAll("_", "-")}`, statusLabels[order.status] || order.status);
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
    if (state.storesLoaded) return;
    const current = storeFilter.value;
    stores.forEach((name) => {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = name;
      storeFilter.append(option);
    });
    storeFilter.value = current;
    state.storesLoaded = true;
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
