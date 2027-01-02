const config = window.MONITOR_CONFIG || { apiBaseUrl: "", mode: "demo" };
const app = document.querySelector("#app");
let dianxiaomiRefreshTimer = null;
let managedOrdersCountdownTimer = null;

function api(path, options = {}) {
  if (!config.apiBaseUrl) return Promise.reject(new Error("Backend 尚未配置"));
  return fetch(`${config.apiBaseUrl.replace(/\/$/, "")}${path}`, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    credentials: "include",
    ...options,
  }).then(async (response) => {
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.detail || `Backend 请求失败 (${response.status})`);
      error.status = response.status;
      throw error;
    }
    return data;
  });
}

function currentRoute() { return location.hash.replace(/^#/, "") || "/dashboard"; }

async function render() {
  app.innerHTML = `<div class="loading">正在连接 Backend…</div>`;
  try {
    const route = currentRoute();
    if (!config.apiBaseUrl) return renderError("BACKEND_NOT_CONFIGURED", "当前 Pages 构建没有配置 Backend 地址。");
    if (route === "/login") return loginPage();
    try { await api("/api/auth/me"); } catch (error) {
      if (error.status === 401) return loginPage();
      throw error;
    }
    if (route === "/dashboard") return dashboard();
    if (route === "/selection") return selectionPage();
    if (route === "/stores") return storesPage();
    if (route === "/products") return productsPage();
    if (route === "/commodity-products") return commodityProductsPage();
    if (route === "/inventory") return inventoryPage();
    if (route === "/procurement") return procurementPage();
    if (route === "/orders") return managedOrdersPage();
    if (route === "/manual" || route === "/pending") return pendingPage();
    const [, type, id] = route.split("/");
    if (type === "stores" && id) return storePage(Number(id));
    if (type === "products" && id) return productPage(Number(id));
    location.hash = "#/dashboard";
  } catch (error) {
    renderError("Backend 连接失败", `${error.message}。请确认云端 Backend 健康检查正常，并已允许当前前端域名跨域访问。`);
  }
}

async function dashboard() {
  const [status, stores, products, browserRun, dianxiaomi] = await Promise.all([
    api("/api/collection/status/today"), api("/api/stores?status=active"), api("/api/products?status=active"),
    api("/api/browser-collection/runs/today").catch(() => null),
    api("/api/integrations/dianxiaomi/status").catch(() => null),
  ]);
  app.innerHTML = shell("监控台", `<section class="hero"><div><p class="eyebrow">HOSTED BACKEND</p><h1>AliExpress 竞品监控</h1><p class="lead">前端已连接托管 Backend，监控数据不依赖当前电脑上的本地服务。</p></div><span class="status-badge ok">BACKEND_CONNECTED</span></section>${metrics(status)}${browserCollectionPanel(browserRun)}${dianxiaomiPanel(dianxiaomi)}<section class="section"><div class="section-heading"><h2>活跃店铺</h2><a class="button" href="#/stores">查看全部</a></div><div class="list">${stores.map(storeRow).join("") || empty("暂无活跃店铺")}</div></section><section class="section"><div class="section-heading"><h2>选品工作台候选</h2><a class="button" href="#/selection">查看资格与七日增量</a></div><p class="lead">查看独立选品范围的 IXSPY 七日数据、筛选阈值和店小秘交接状态。</p></section><section class="section"><div class="section-heading"><h2>快捷操作</h2></div><div class="action-row"><button class="button primary" data-action="collect-all">立即采集全部活跃商品</button><a class="button" href="#/manual">进入人工处理</a></div></section>`);
  bindActions();
  if (!dianxiaomiRefreshTimer) {
    dianxiaomiRefreshTimer = window.setInterval(async () => {
      if (currentRoute() !== "/dashboard") return;
      const panel = document.querySelector(".dianxiaomi-band");
      if (!panel) return;
      const status = await api("/api/integrations/dianxiaomi/status").catch(() => null);
      if (!status) return;
      panel.outerHTML = dianxiaomiPanel(status);
      bindDianxiaomiQueueActions();
    }, 5000);
  }
  void products;
}

async function selectionPage() {
  const [rule, candidates] = await Promise.all([
    api("/api/selection-qualification/rule"),
    api("/api/selection-qualification/candidates"),
  ]);
  const candidateRows = candidates.map((candidate) => {
    const evidence = candidate.evidence || {};
    const daily = (evidence.daily_values || []).map((value) =>
      `<span class="selection-day${value === null ? " missing" : value === 0 ? " zero" : ""}">${value === null ? "缺" : escapeHtml(value)}</span>`
    ).join("");
    const retry = ["FAILED", "NEEDS_CONFIRMATION"].includes(candidate.handoff_status)
      ? `<button class="button selection-retry" data-handoff-id="${candidate.handoff_id}">人工检查后重试</button>` : "";
    const batches = (candidate.provenance || []).map((source) => `<span class="selection-batch">${escapeHtml(source.batch_id)}</span>`).join("");
    return `<tr><td><a href="#/products/${candidate.product_id}"><strong>${escapeHtml(candidate.title || candidate.aliexpress_product_id)}</strong></a><small>${escapeHtml(candidate.aliexpress_product_id)}</small></td><td>${escapeHtml(evidence.window_start || "—")} → ${escapeHtml(evidence.window_end || "—")}<small>覆盖 ${evidence.observed_days || 0}/7 天 · 合计 ${evidence.total_increment || 0} · 正增量 ${evidence.positive_days || 0} 天</small></td><td class="selection-days">${daily || "等待数据"}</td><td><b class="selection-status ${escapeHtml(String(candidate.qualification_status || "").toLowerCase())}">${escapeHtml(candidate.qualification_status || "—")}</b></td><td><b class="selection-status ${escapeHtml(String(candidate.handoff_status || "none").toLowerCase())}">${escapeHtml(candidate.handoff_status || "未入队")}</b><small>尝试 ${candidate.attempt_count ?? "—"} 次</small>${retry}</td><td>${batches}</td><td><b class="selection-status ${escapeHtml(String(candidate.collection_status || "none").toLowerCase())}">${escapeHtml(candidate.collection_status || "等待每日 run")}</b></td></tr>`;
  }).join("");
  app.innerHTML = shell("选品候选资格", `<section class="page-heading"><div><p class="eyebrow">SELECTION WORKBENCH</p><h1>选品候选资格</h1><p>候选会加入每日浏览器 IXSPY 采集 run；采集仍受现有采集电脑和队列启动/暂停控制。缺失日期保持缺失。</p></div><span class="status-badge${rule.configured ? " ok" : ""}">${rule.configured ? "自动入队已启用" : "观察模式 · 自动入队关闭"}</span></section><section class="section selection-rule-panel"><div class="section-heading"><h2>七日筛选规则</h2><span>时区 ${escapeHtml(rule.timezone || "Asia/Shanghai")}</span></div><form id="selection-rule-form" class="selection-rule-form"><label>七日总增量至少<input name="minimum_7d_increment_total" type="number" min="0" step="1" value="${rule.minimum_7d_increment_total ?? ""}" placeholder="留空"></label><label>有增量天数至少<input name="minimum_positive_days" type="number" min="0" max="7" step="1" value="${rule.minimum_positive_days ?? ""}" placeholder="留空"></label><button class="button primary" type="submit">保存规则</button><button class="button" type="button" data-action="selection-evaluate">重新评估</button><button class="button" id="selection-queue-all" type="button">加入今日候选采集队列</button></form><small>两个阈值都填写后才会自动创建一次店小秘任务；两个都留空则只观察。</small></section><section class="section"><div class="section-heading"><h2>工作台导入候选</h2><span>${candidates.length} 个商品</span></div><div class="table-wrap"><table class="selection-table"><thead><tr><th>商品</th><th>七日累计增量与覆盖</th><th>每日 IXSPY 增量</th><th>资格判定</th><th>店小秘任务</th><th>来源批次</th><th>每日采集任务</th></tr></thead><tbody>${candidateRows || `<tr><td colspan="7">尚无选品候选</td></tr>`}</tbody></table></div></section>`);
  const form = document.querySelector("#selection-rule-form");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const total = String(data.get("minimum_7d_increment_total") || "").trim();
    const days = String(data.get("minimum_positive_days") || "").trim();
    if (Boolean(total) !== Boolean(days)) return alert("请同时填写两个阈值，或同时留空以保持观察模式");
    await api("/api/selection-qualification/rule", { method: "PUT", body: JSON.stringify({ minimum_7d_increment_total: total ? Number(total) : null, minimum_positive_days: days ? Number(days) : null }) });
    await selectionPage();
  });
  document.querySelector("[data-action='selection-evaluate']").addEventListener("click", async () => {
    await api("/api/selection-qualification/evaluate", { method: "POST" });
    await selectionPage();
  });
  document.querySelector("#selection-queue-all").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const result = await api("/api/selection-qualification/collect", { method: "POST" });
      alert(`已加入今日候选采集队列：${result.queued_count} / ${result.candidate_count}`);
      await selectionPage();
    } catch (error) { alert(error.message); button.disabled = false; }
  });
  document.querySelectorAll(".selection-retry").forEach((button) => button.addEventListener("click", async () => {
    if (!confirm("请确认已检查失败原因，是否重新加入店小秘队列？")) return;
    await api(`/api/integrations/dianxiaomi/handoffs/${button.dataset.handoffId}/resume`, { method: "POST" });
    await selectionPage();
  }));
}

async function storesPage() {
  const stores = await api("/api/stores");
  app.innerHTML = shell("监控店铺", `<section class="page-heading"><div><p class="eyebrow">STORES</p><h1>监控店铺</h1><p>点击店铺查看商品、昨日 IXSPY 日增量和历史记录。</p></div><button class="button primary" data-action="add-store">添加店铺</button></section><div class="list">${stores.map(storeRow).join("") || empty("暂无店铺")}</div>`);
  bindActions();
}

async function productsPage() {
  const [products, stores] = await Promise.all([api("/api/products"), api("/api/stores")]);
  app.innerHTML = shell("监控商品", `<section class="page-heading"><div><p class="eyebrow">PRODUCTS</p><h1>监控商品</h1><p>商品快照由 Auto、Chrome Extension 或 Manual 渠道写入。</p></div><button class="button primary" data-action="add-product">添加商品</button></section><div class="list">${products.map((product) => productRow(product, stores)).join("") || empty("暂无商品")}</div>`);
  bindActions();
}

async function commodityProductsPage(keyword = "") {
  const query = keyword.trim();
  const products = await api(`/api/erp/products${query ? `?keyword=${encodeURIComponent(query)}` : ""}`);
  const rows = products.map((product) => {
    const dimensions = [product.length_mm, product.width_mm, product.height_mm]
      .map((value) => value == null ? "—" : `${escapeHtml(value)} mm`).join(" × ");
    const material = product.filament_type
      ? `<span class="erp-tag material">${escapeHtml(product.filament_type)}</span>` : "—";
    const nas = product.nas_archived
      ? `<span class="erp-tag nas" title="${escapeHtml(product.nas_directory_unc)}">NAS 已归档</span><small class="erp-path">${escapeHtml(product.nas_directory_unc)}</small>`
      : `<span class="erp-tag muted">未归档</span>`;
    return `<tr><td><strong>${escapeHtml(product.sku)}</strong><small>${escapeHtml(product.name_zh)}${product.name_en ? ` · ${escapeHtml(product.name_en)}` : ""}</small></td><td>${material}<small>切片 ${product.sliced_weight_g == null ? "—" : `${escapeHtml(product.sliced_weight_g)} g`}</small><small>打印 ${product.print_duration_minutes == null ? "—" : `${escapeHtml(product.print_duration_minutes)} 分钟`}</small></td><td>${dimensions}<small>净重 ${product.net_weight_g == null ? "—" : `${escapeHtml(product.net_weight_g)} g`}</small></td><td>${escapeHtml(product.carton_model || "—")}<small>建议发货重 ${product.suggested_shipping_weight_g == null ? "—" : `${escapeHtml(product.suggested_shipping_weight_g)} g`}</small></td><td>${formatErpMoney(product.cost_price)}</td><td>${nas}</td></tr>`;
  }).join("");
  app.innerHTML = shell("商品中台", `<section class="page-heading"><div><p class="eyebrow">COMMODITY PRODUCTS</p><h1>商品中台</h1><p>集中查看 SKU、3D 打印规格、包装建议、供货成本和 NAS 归档位置。</p></div><span class="status-badge ok">${products.length} 个 SKU</span></section><section class="section"><form id="erp-product-search" class="erp-toolbar"><label class="erp-search-label">按 SKU / 关键词检索<input name="keyword" value="${escapeHtml(query)}" placeholder="输入 SKU 或中英文商品名" autocomplete="off"></label><button class="button primary" type="submit">搜索</button>${query ? '<button class="button" id="erp-product-clear" type="button">清除</button>' : ""}</form><div class="table-wrap"><table class="erp-table commodity-table"><thead><tr><th>SKU / 商品</th><th>耗材与切片</th><th>尺寸与净重</th><th>匹配纸箱</th><th>供货价</th><th>NAS 归档</th></tr></thead><tbody>${rows || '<tr><td colspan="6">暂无匹配商品</td></tr>'}</tbody></table></div></section>`);
  document.querySelector("#erp-product-search").addEventListener("submit", (event) => {
    event.preventDefault();
    commodityProductsPage(new FormData(event.currentTarget).get("keyword") || "");
  });
  document.querySelector("#erp-product-clear")?.addEventListener("click", () => commodityProductsPage());
}

async function inventoryPage(keyword = "", lowStockOnly = false) {
  const params = new URLSearchParams();
  if (keyword.trim()) params.set("keyword", keyword.trim());
  if (lowStockOnly) params.set("low_stock_only", "true");
  const suffix = params.size ? `?${params}` : "";
  const [summary, stocks] = await Promise.all([
    api("/api/erp/stocks/summary"),
    api(`/api/erp/stocks${suffix}`),
  ]);
  const rows = stocks.map((stock) => `<tr class="${stock.below_safety_stock ? "erp-low-stock" : ""}"><td><strong>${escapeHtml(stock.sku)}</strong><small>${escapeHtml(stock.product_name)} · ${escapeHtml(stock.warehouse_name)}</small></td><td>${stock.total_quantity}</td><td><strong>${stock.available_quantity}</strong></td><td>${stock.reserved_quantity}</td><td>${stock.in_transit_quantity}</td><td>${stock.safety_stock_min}</td><td>${stock.below_safety_stock ? '<span class="erp-alert">低于安全库存</span>' : '<span class="erp-tag ok">正常</span>'}</td></tr>`).join("");
  app.innerHTML = shell("仓库库存", `<section class="page-heading"><div><p class="eyebrow">WAREHOUSE INVENTORY</p><h1>仓库库存</h1><p>查看塘厦仓实存、订单占用、可用量与采购在途，并及时发现补货风险。</p></div><span class="status-badge ok">库存价值 ${formatErpMoney(summary.total_value)}</span></section><section class="erp-kpis"><article><span>在库总数</span><strong>${summary.total_quantity}</strong><small>实物库存</small></article><article><span>可用总数</span><strong>${summary.available_quantity}</strong><small>可销售库存</small></article><article><span>待发占用</span><strong>${summary.reserved_quantity}</strong><small>已分配库存</small></article><article><span>待到货在途</span><strong>${summary.in_transit_quantity}</strong><small>已付款采购</small></article></section><section class="section"><form id="erp-stock-search" class="erp-toolbar"><label class="erp-search-label">检索 SKU / 商品名<input name="keyword" value="${escapeHtml(keyword)}" placeholder="输入 SKU 或商品名" autocomplete="off"></label><label class="erp-check-label"><input name="low_stock_only" type="checkbox" ${lowStockOnly ? "checked" : ""}>只看安全库存告急</label><button class="button primary" type="submit">筛选</button></form><div class="table-wrap"><table class="erp-table inventory-table"><thead><tr><th>SKU / 商品 / 仓库</th><th>在库总数</th><th>可用库存</th><th>待发占用</th><th>在途库存</th><th>安全库存</th><th>预警</th></tr></thead><tbody>${rows || '<tr><td colspan="7">暂无库存记录</td></tr>'}</tbody></table></div></section>`);
  document.querySelector("#erp-stock-search").addEventListener("submit", (event) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    inventoryPage(data.get("keyword") || "", data.has("low_stock_only"));
  });
}

async function procurementPage() {
  const [orders, summary] = await Promise.all([
    api("/api/erp/procurement/orders"),
    api("/api/erp/stocks/summary"),
  ]);
  const rows = orders.map((order) => {
    const label = procurementStatusLabel(order.status);
    const canReceive = ["pending_arrival", "partially_received"].includes(order.status);
    const details = (order.items || []).map((item) => `<li><strong>${escapeHtml(item.sku)}</strong> ${escapeHtml(item.product_name)} · ${item.quantity_received}/${item.quantity_ordered} 件 · ${formatErpMoney(item.unit_price)}/件</li>`).join("");
    return `<article class="erp-order"><div class="erp-order-head"><div><p class="eyebrow">${escapeHtml(order.source_platform || "1688")} 采购单</p><h2>${escapeHtml(order.po_number)}</h2><p>${escapeHtml(order.supplier_name)} · ${escapeHtml(order.warehouse_name)}</p></div><span class="erp-order-status ${escapeHtml(order.status)}">${label}</span></div><div class="erp-order-meta"><span>1688 单号 <strong>${escapeHtml(order.order_1688_no || "—")}</strong></span><span>物流单号 <strong>${escapeHtml(order.tracking_number || "—")}</strong></span><span>采购总额 <strong>${formatErpMoney(order.procurement_total)}</strong></span></div><ul class="erp-order-lines">${details || "<li>暂无采购明细</li>"}</ul><div class="erp-order-actions">${canReceive ? `<button class="button primary" data-erp-receive="${order.id}">一键收货入库</button>` : ""}</div></article>`;
  }).join("");
  app.innerHTML = shell("采购管理", `<section class="page-heading"><div><p class="eyebrow">1688 PROCUREMENT</p><h1>采购管理</h1><p>跟踪供应商订单、物流和采购明细；确认收货后自动更新塘厦仓库存与流水。</p></div><span class="status-badge">${orders.length} 张采购单</span></section><section class="erp-mini-summary"><span>当前在库 <strong>${summary.total_quantity}</strong></span><span>可用库存 <strong>${summary.available_quantity}</strong></span><span>待到货在途 <strong>${summary.in_transit_quantity}</strong></span></section><section class="section"><div class="erp-order-list">${rows || '<div class="empty-state"><strong>暂无采购单</strong><span>采购单会在录入后显示于此。</span></div>'}</div></section>`);
  document.querySelectorAll("[data-erp-receive]").forEach((button) => button.addEventListener("click", async () => {
    const poId = button.dataset.erpReceive;
    const order = orders.find((item) => String(item.id) === String(poId));
    if (!window.confirm(`确认采购单 ${order?.po_number || poId} 已收货？该操作会自动增加可用库存并核减在途数量。`)) return;
    button.disabled = true;
    try {
      await api(`/api/erp/procurement/orders/${poId}/receive`, { method: "POST" });
      await procurementPage();
    } catch (error) {
      alert(error.message);
      button.disabled = false;
    }
  }));
}

async function managedOrdersPage() {
  const [syncState, orders] = await Promise.all([
    api("/api/managed-orders/status"),
    api("/api/managed-orders?limit=500"),
  ]);
  const summary = syncState.summary || {};
  const sessionStates = {
    valid: ["Chrome 会话可用", " ok"],
    needs_login: ["待重新登录", " error"],
    error: ["同步异常", " error"],
    unknown: ["尚未连接", ""],
  };
  const state = sessionStates[syncState.session_status] || sessionStates.unknown;
  const rows = orders.map((order) => {
    const typeLabel = order.order_type === "purchase" ? "采购单" : "JIT 发货单";
    const deadline = order.fulfillment_deadline_at
      ? "<strong>" + formatDate(order.fulfillment_deadline_at) + "</strong><small class=\"managed-order-countdown\" data-deadline-at=\"" + escapeHtml(order.fulfillment_deadline_at) + "\"></small>"
      : escapeHtml(order.fulfillment_deadline_text || "—");
    const lines = (order.items || []).map((item) => {
      const margin = item.gross_margin_rate == null
        ? "待匹配 SKU 成本"
        : formatErpMoney(item.unit_gross_profit) + " / 件 · " + Number(item.gross_margin_rate).toFixed(2) + "%";
      return "<li><strong>" + escapeHtml(item.merchant_sku || "未提供 SKU") + "</strong>"
        + (item.item_title ? " · " + escapeHtml(item.item_title) : "")
        + " · " + item.quantity + " 件 · 供货 " + (item.unit_supply_price == null ? "—" : formatErpMoney(item.unit_supply_price))
        + " / 件 · 成本 " + (item.unit_cost == null ? "—" : formatErpMoney(item.unit_cost))
        + " / 件 · 毛利 " + margin + "</li>";
    }).join("");
    return "<tr><td><strong>" + escapeHtml(order.order_number) + "</strong><small>" + typeLabel + " · "
      + escapeHtml(order.store_name || "未识别店铺") + "</small></td><td>"
      + (order.platform_created_at ? formatDate(order.platform_created_at) : "—") + "</td><td>" + deadline
      + "</td><td>" + escapeHtml(order.fulfillment_status || "—") + "</td><td><ul class=\"managed-order-lines\">"
      + (lines || "<li>当前后台列表未提供 SKU 明细</li>")
      + "</ul></td><td>" + formatDate(order.last_synced_at) + "</td></tr>";
  }).join("");
  const lastSync = syncState.last_sync_at ? formatDate(syncState.last_sync_at) : "尚未同步";
  app.innerHTML = shell("全托管订单", '<section class="page-heading"><div><p class="eyebrow">GSP MANAGED ORDERS</p><h1>全托管订单工作台</h1><p>从已登录 Chrome 的速卖通 GSP / Supply 订单列表同步 JIT 发货单和采购单，并按商家 SKU 关联本地商品成本。</p></div><div class="managed-order-heading-actions"><span class="status-badge' + state[1] + '">' + state[0] + '</span><button id="managed-order-sync" class="button primary">🔄 同步速卖通后台订单</button></div></section>'
    + '<section class="erp-kpis managed-order-kpis"><article><span>订单数</span><strong>' + (summary.order_count || 0) + '</strong><small>去重后的 JIT / 采购单</small></article><article><span>明细数量</span><strong>' + (summary.quantity || 0) + '</strong><small>' + (summary.item_count || 0) + ' 条 SKU 行</small></article><article><span>已核算毛利</span><strong>' + formatErpMoney(summary.gross_profit || 0) + '</strong><small>按匹配 SKU 的本地成本计算</small></article><article><span>待匹配成本</span><strong>' + (summary.unmatched_cost_count || 0) + '</strong><small>请核对商品中台的 SKU 编码</small></article></section>'
    + '<section class="section managed-order-session"><div><strong>最后同步：' + lastSync + '</strong><small>登录 Cookie 保存在当前 Chrome 商家会话中；监控台只保存会话状态和同步结果。</small></div>'
    + (syncState.last_error ? '<p class="warning-text">' + escapeHtml(syncState.last_error) + '</p>' : "")
    + '<p>同步前请在当前 Chrome 打开并登录 GSP / Supply，再进入全托管 JIT 订单或采购单列表。每次读取当前打开的列表页，切换分页后可重复同步，重复订单会更新而不会重复入库。</p></section>'
    + '<section class="section"><div class="section-heading"><h2>订单与 SKU 成本</h2><span>' + orders.length + ' 条订单</span></div><div class="table-wrap"><table class="erp-table managed-orders-table"><thead><tr><th>订单 / 店铺</th><th>创建时间</th><th>承诺发货 / 揽收</th><th>履约状态</th><th>SKU、供货价与成本毛利</th><th>最近同步</th></tr></thead><tbody>'
    + (rows || '<tr><td colspan="6">还没有同步订单。打开 GSP 订单列表后点击页面顶部的同步按钮。</td></tr>')
    + '</tbody></table></div></section>');
  document.querySelector("#managed-order-sync").addEventListener("click", (event) => syncManagedOrdersFromGsp(event.currentTarget));
  updateManagedOrderCountdowns();
  if (!managedOrdersCountdownTimer) {
    managedOrdersCountdownTimer = window.setInterval(() => {
      if (currentRoute() === "/orders") updateManagedOrderCountdowns();
    }, 1000);
  }
}

function updateManagedOrderCountdowns() {
  document.querySelectorAll(".managed-order-countdown").forEach((node) => {
    const seconds = Math.floor((Date.parse(node.dataset.deadlineAt) - Date.now()) / 1000);
    if (!Number.isFinite(seconds)) {
      node.textContent = "";
      return;
    }
    if (seconds <= 0) {
      node.textContent = "已超时";
      node.classList.add("expired");
      return;
    }
    node.classList.remove("expired");
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor((seconds % 86400) / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    const remaining = days ? days + "天 " + hours + "小时" : hours ? hours + "小时 " + minutes + "分" : minutes + "分";
    node.textContent = "剩余 " + remaining;
  });
}

function requestManagedGspExtraction(timeoutMs = 20000) {
  const requestId = globalThis.crypto?.randomUUID?.() || "gsp-" + Date.now() + "-" + Math.random().toString(16).slice(2);
  return new Promise((resolve) => {
    const onResult = (event) => {
      if (event.detail?.request_id !== requestId) return;
      window.removeEventListener("aliexpress-monitor:managed-orders-sync-result", onResult);
      window.clearTimeout(timer);
      resolve(event.detail);
    };
    const timer = window.setTimeout(() => {
      window.removeEventListener("aliexpress-monitor:managed-orders-sync-result", onResult);
      resolve({ ok: false, code: "extension_unavailable", message: "没有收到 Chrome 扩展响应。请更新并启用 AliExpress 监控扩展，然后重试。" });
    }, timeoutMs);
    window.addEventListener("aliexpress-monitor:managed-orders-sync-result", onResult);
    window.dispatchEvent(new CustomEvent("aliexpress-monitor:managed-orders-sync-requested", { detail: { request_id: requestId } }));
  });
}

async function syncManagedOrdersFromGsp(button) {
  const original = button.textContent;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  button.textContent = "正在读取 GSP 订单…";
  try {
    const extracted = await requestManagedGspExtraction();
    if (!extracted.ok) {
      await api("/api/managed-orders/session", {
        method: "POST",
        body: JSON.stringify({
          session_status: extracted.code === "needs_login" ? "needs_login" : "error",
          source_url: extracted.source_url || null,
          message: extracted.message || "Chrome 扩展未能读取订单列表。",
        }),
      }).catch(() => undefined);
      await managedOrdersPage();
      window.alert(extracted.message || "同步失败，请检查 Chrome 商家后台登录状态。");
      return;
    }
    button.textContent = "正在写入订单和核算成本…";
    const result = await api("/api/managed-orders/sync", {
      method: "POST",
      body: JSON.stringify({ source_url: extracted.source_url, orders: extracted.orders }),
    });
    await managedOrdersPage();
    window.alert("同步完成：读取 " + result.order_count + " 个订单、" + result.item_count + " 条 SKU 明细；新增 "
      + result.created_count + " 单，更新 " + result.updated_count + " 单，" + result.unmatched_cost_count + " 条明细未匹配成本。");
  } catch (error) {
    await api("/api/managed-orders/session", {
      method: "POST",
      body: JSON.stringify({ session_status: "error", message: error.message || "同步失败" }),
    }).catch(() => undefined);
    await managedOrdersPage().catch(() => undefined);
    window.alert(error.message || "同步失败，请刷新页面后重试。");
  } finally {
    const currentButton = document.querySelector("#managed-order-sync");
    if (currentButton) {
      currentButton.disabled = false;
      currentButton.removeAttribute("aria-busy");
      currentButton.textContent = original;
    }
  }
}

async function pendingPage() {
  const [pending, status] = await Promise.all([api("/api/collection/pending"), api("/api/collection/status/today")]);
  app.innerHTML = shell("待人工补采", `<section class="page-heading"><div><p class="eyebrow">MANUAL FALLBACK</p><h1>待人工补采</h1><p>自动采集失败的商品需要在 Chrome 商品页主动补采。</p></div></section>${metrics(status)}<div class="list">${pending.map((row) => `<article class="row"><div><a href="#/products/${row.product_id}"><strong>${row.title || row.platform_product_id}</strong></a><span>${row.store_name} · ${row.failure_reason || "自动采集失败"}</span></div><a class="button" href="${trackedPendingUrl(row)}" target="_blank" rel="noreferrer">打开商品</a></article>`).join("") || empty("当前没有待人工补采商品")}</div>`);
}

async function storePage(id) {
  const [store, products, allMetrics, top] = await Promise.all([api(`/api/stores/${id}`), api(`/api/products?store_id=${id}`), api(`/api/stores/${id}/daily-metrics`), api(`/api/stores/${id}/top-products`)]);
  const metrics = allMetrics.filter((row) => row.calculation_method === "sum_of_ixspy_visible_daily_increments");
  app.innerHTML = shell(store.name, `<section class="page-heading"><div><p class="eyebrow">STORE ${store.aliexpress_store_id || store.id}</p><h1 class="store-detail-title"><span data-store-name="${store.id}">${store.name}</span><button class="icon-button" data-action="edit-store" data-id="${store.id}" title="编辑店铺名称" aria-label="编辑店铺名称">✎</button></h1><p>仅汇总监控商品的 IXSPY 可见日增量。</p></div><div class="action-row"><button class="button primary dianxiaomi-store" data-product-ids="${products.filter((product) => product.status === "active").map((product) => product.id).join(",")}">采集到店小秘</button><a class="button" href="${store.url}" target="_blank" rel="noreferrer">打开店铺</a><button class="button" data-action="collect-store" data-id="${id}">采集店铺页</button></div></section><section class="section"><div class="section-heading"><h2>昨日 IXSPY 日增量 Top 商品</h2><span>${top.status}</span></div><div class="list">${(top.products || []).map((product) => `<article class="row"><div><a href="#/products/${product.product_id}"><strong>${product.title || product.aliexpress_product_id}</strong></a><span>${product.url}</span></div><b>日增量 ${product.estimated_sales}</b></article>`).join("") || empty("暂无昨日 IXSPY 日增量")}</div></section><section class="section"><div class="section-heading"><h2>监控商品</h2><span>${products.length} 个</span></div><div class="list">${products.map((product) => productRow(product, [store])).join("") || empty("暂无商品")}</div></section><section class="section"><div class="section-heading"><h2>店铺 IXSPY 日增量汇总</h2></div>${metricTable(metrics)}</section>`);
  bindActions();
}

async function productPage(id) {
  const [product, snapshots, allMetrics] = await Promise.all([api(`/api/products/${id}`), api(`/api/products/${id}/snapshots`), api(`/api/products/${id}/daily-metrics?limit=365`)]);
  const metrics = allMetrics.filter((row) => row.calculation_method === "ixspy_visible_daily_increment");
  app.innerHTML = shell(product.title || product.aliexpress_product_id, `<section class="page-heading"><div><p class="eyebrow">PRODUCT ${product.aliexpress_product_id}</p><h1>${product.title || "未命名商品"}</h1><p>仅展示 IXSPY 页面可见日增量；历史快照保留。</p></div><div class="action-row"><a class="button primary" href="${trackedProductUrl(product)}" target="_blank" rel="noreferrer">打开商品链接</a>${product.status === "active" ? `<button class="button dianxiaomi-product" data-product-id="${product.id}">采集到店小秘</button><button class="button danger" data-action="deactivate" data-id="${product.id}">删除监控</button>` : ""}</div></section><section class="section"><div class="section-heading"><h2>IXSPY 日增量历史</h2><span>未读取的日期保持缺失</span></div><div class="history-periods" role="group" aria-label="日增量范围">${[7, 30, 90, 365].map((days) => `<button class="button${days === 30 ? " primary" : ""}" type="button" data-history-days="${days}" aria-pressed="${days === 30}">${days === 365 ? "近一年" : `近 ${days} 天`}</button>`).join("")}</div>${productHistoryTable(metrics)}</section><section class="section"><div class="section-heading"><h2>采集快照历史</h2><span>只追加，不覆盖</span></div><div class="table-wrap"><table><thead><tr><th>时间</th><th>来源</th><th>状态</th><th>价格</th><th>评价数</th><th>IXSPY 日增量覆盖</th></tr></thead><tbody>${snapshots.map((snapshot) => { const points = (snapshot.raw_data?.historical_sales || []).filter((point) => point.value_type === "daily_increment"); return `<tr><td>${formatDate(snapshot.captured_at || snapshot.collected_at)}</td><td>${snapshot.source || "AUTO"}</td><td>${snapshot.status || snapshot.parse_status}</td><td>${snapshot.price ?? snapshot.price_amount ?? "—"}</td><td>${snapshot.review_count ?? "—"}</td><td>${points.length ? `${points.length} 个日增量` : "无 IXSPY 日增量"}</td></tr>`; }).join("") || `<tr><td colspan="6">暂无快照</td></tr>`}</tbody></table></div></section>`);
  bindHistoryPeriods();
  bindActions();
}

function isDedicatedWorkerPage() { return new URLSearchParams(location.search).get("dianxiaomi_worker") === "1"; }
function shell(title, content) {
  const workerMode = isDedicatedWorkerPage();
  document.title = workerMode ? `${title} · 隔离 Chrome 工作模式` : `${title} · AliExpress 竞品监控`;
  return `<header class="topbar"><a class="brand" href="#/dashboard">AliExpress 竞品监控</a>${workerMode ? '<span class="worker-mode-badge">隔离 Chrome 工作模式</span>' : ''}<nav><a href="#/dashboard">监控台</a><a href="#/stores">店铺</a><a href="#/products">商品</a><a href="#/commodity-products">商品中台</a><a href="#/inventory">仓库库存</a><a href="#/procurement">采购管理</a><a href="#/selection">选品候选</a><a href="#/manual">人工处理</a><button class="nav-logout" data-action="logout">退出登录</button></nav></header><main><div class="page-title">${title}</div>${content}</main>`;
}
function loginPage() { app.innerHTML = `<main class="auth-page"><section class="auth-panel"><p class="eyebrow">PRIVATE MONITOR</p><h1>登录监控台</h1><p class="auth-hint">登录后访问云端店铺、商品和历史快照。</p><form id="hosted-login"><label>账号<input name="username" autocomplete="username" required></label><label>密码<input name="password" type="password" autocomplete="current-password" required></label><button class="button primary" type="submit">登录</button></form><p id="hosted-login-error" class="warning-text" hidden></p></section></main>`; document.querySelector("#hosted-login").addEventListener("submit", async (event) => { event.preventDefault(); const form = event.currentTarget; const error = document.querySelector("#hosted-login-error"); error.hidden = true; try { await api("/api/auth/login", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(form))) }); location.hash = "#/dashboard"; await render(); } catch (err) { error.textContent = err.message; error.hidden = false; } }); }
function metrics(s) { return `<section class="metric-grid">${metric("活跃商品", s.total_products, "今日")}${metric("自动成功", s.auto_success, "今日")}${metric("自动失败", s.auto_failed, "今日")}${metric("手动完成", s.manual_completed, "今日")}${metric("待人工补采", s.pending_manual, "当前")}${metric("成功率", `${s.success_rate}%`, "公开数据采集")}</section>`; }
function browserCollectionPanel(run) { if (!run) return `<section class="section browser-collection"><div class="section-heading"><h2>每日浏览器采集</h2><span>今日任务尚未创建</span></div><div class="action-row"><button class="button primary" data-action="ensure-browser">立即运行今日任务</button></div></section>`; const phase = { STORE_DISCOVERY: "采集店铺商品页", PRODUCT_COLLECTION: "单商品诊断", COMPLETED: "今日任务完成" }[run.phase] || run.phase; const challenge = run.status === "NEEDS_VERIFICATION" ? `<p class="warning-text">AliExpress 要求人工完成验证。完成验证后点击继续任务。</p>` : ""; const resume = run.status === "NEEDS_VERIFICATION" ? `<button class="button primary" data-action="resume-browser" data-id="${run.id}">验证完成，继续任务</button>` : ""; return `<section class="section browser-collection"><div class="section-heading"><h2>每日浏览器采集</h2><span>${run.target_date} · ${phase}</span></div><div class="browser-summary"><span>Chrome：${run.chrome_online ? "在线" : "离线"}</span><span>总任务：${run.total_count}</span><span>成功：${run.succeeded_count}</span><span>部分：${run.partial_count}</span><span>失败：${run.failed_count}</span><span>待处理：${run.pending_count}</span></div>${challenge}<div class="action-row"><button class="button" data-action="ensure-browser">立即运行今日任务</button>${resume}</div></section>`; }
function metric(label, value, note) { return `<article class="metric"><span>${label}</span><strong>${value ?? "—"}</strong><small>${note}</small></article>`; }
function storeRow(store) { return `<article class="row"><div><span class="store-name-line"><a href="#/stores/${store.id}"><strong data-store-name="${store.id}">${store.name}</strong></a><button class="icon-button" data-action="edit-store" data-id="${store.id}" title="编辑店铺名称" aria-label="编辑店铺名称">✎</button></span><span>${store.aliexpress_store_id || "未识别店铺 ID"} · ${store.status}</span></div><a class="button" href="#/stores/${store.id}">展开</a></article>`; }
function trackedProductUrl(product) { return `${product.url}#monitor_product_id=${encodeURIComponent(product.aliexpress_product_id)}`; }
function trackedPendingUrl(row) { return `${row.product_url}#monitor_product_id=${encodeURIComponent(row.platform_product_id)}`; }
function productRow(product, stores) { const store = stores.find((item) => item.id === product.store_id); return `<article class="row"><div><a href="#/products/${product.id}"><strong>${product.title || product.aliexpress_product_id}</strong></a><span>${store?.name || "店铺"} · ${product.aliexpress_product_id}</span></div><div class="row-actions"><a class="button" href="${trackedProductUrl(product)}" target="_blank" rel="noreferrer">打开商品页</a>${product.status === "active" ? `<button class="button dianxiaomi-product" data-product-id="${product.id}">采集到店小秘</button><button class="button danger" data-action="deactivate" data-id="${product.id}">删除监控</button>` : ""}</div></article>`; }
const dianxiaomiStatusLabels = { QUEUED: "待发送", CLAIMED: "扩展已领取", OPENED: "后台页面已打开", FILLED: "链接已填入", COLLECTING: "店小秘采集中", SUCCEEDED: "店小秘已完成", FAILED: "失败", NEEDS_CONFIRMATION: "需人工确认", CANCELED: "已取消" };
function escapeHtml(value) { return String(value ?? "").replace(/[&<>"']/g, (character) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[character])); }
function dianxiaomiNextAction(item) { if (item.status === "NEEDS_CONFIRMATION") { const message = String(item.error_message || ""); if (message.includes("协议")) return "请在店小秘页面勾选采集协议后点击“重新排队”"; if (message.includes("登录")) return "请在店小秘页面登录后点击“重新排队”"; return "请处理店小秘页面提示后点击“重新排队”"; } if (item.status === "FAILED") return "请检查店小秘页面后点击“重新排队”"; return ""; }
function dianxiaomiItem(item) { const status = dianxiaomiStatusLabels[item.status] || item.status; const statusClass = item.status === "SUCCEEDED" ? "success" : ["FAILED", "NEEDS_CONFIRMATION"].includes(item.status) ? "error" : ""; const action = ["NEEDS_CONFIRMATION", "FAILED"].includes(item.status) ? `<button class="button" data-action="dianxiaomi-resume" data-id="${item.id}">重新排队</button>` : ["QUEUED", "CLAIMED", "OPENED", "FILLED", "COLLECTING"].includes(item.status) ? `<button class="button" data-action="dianxiaomi-cancel" data-id="${item.id}">取消</button>` : ""; const title = escapeHtml(item.product_title || item.platform_product_id || `商品 #${item.product_id}`); const store = escapeHtml(item.store_name || `店铺 #${item.store_id}`); const url = escapeHtml(item.target_url); const error = item.error_message ? ` · ${escapeHtml(item.error_message)}` : ""; const nextAction = dianxiaomiNextAction(item); return `<article class="dianxiaomi-item"><div class="dianxiaomi-item-main"><strong class="dianxiaomi-item-title">${title}</strong><span class="dianxiaomi-item-meta">${store} · <a href="${url}" target="_blank" rel="noreferrer">${url}</a></span><span class="dianxiaomi-item-meta">${formatDate(item.requested_at)}${error}</span>${nextAction ? `<span class="dianxiaomi-item-hint">${escapeHtml(nextAction)}</span>` : ""}</div><div class="dianxiaomi-item-side"><span class="dianxiaomi-status ${statusClass}">${status}</span><span class="dianxiaomi-item-actions">${action}</span></div></article>`; }
function dianxiaomiPanel(status) { const values = status || {}; const items = values.items || values.latest || []; return `<section class="section dianxiaomi-band"><div class="section-heading"><h2>店小秘采集队列</h2><span>通过已登录 Chrome 的正常页面提交</span></div><div class="browser-summary"><span>待发送：${values.queued || 0}</span><span>处理中：${values.processing || 0}</span><span>已提交：${values.submitted || 0}</span><span>失败：${values.failed || 0}</span><span>需人工确认：${values.needs_confirmation || 0}</span></div><p class="muted-value">${items[0] ? `${escapeHtml(items[0].product_title || items[0].platform_product_id || "商品")} · ${dianxiaomiStatusLabels[items[0].status] || items[0].status}` : "尚未提交店小秘采集任务。"}</p><div class="dianxiaomi-items">${items.map(dianxiaomiItem).join("") || empty("当前没有店小秘任务")}</div></section>`; }
function metricTable(rows) { return `<div class="table-wrap"><table><thead><tr><th>日期</th><th>IXSPY 日增量合计</th><th>有数据商品</th><th>无数据商品</th></tr></thead><tbody>${rows.map((row) => `<tr><td>${row.metric_date}</td><td>${row.is_estimable ? row.estimated_sales : "—"}</td><td>${row.estimable_products ?? "—"}</td><td>${row.unavailable_products ?? "—"}</td></tr>`).join("") || `<tr><td colspan="4">暂无 IXSPY 汇总数据</td></tr>`}</tbody></table></div>`; }
function productHistoryTable(rows) { return `<div class="table-wrap"><table><thead><tr><th>日期</th><th>IXSPY 日增量</th><th>数据来源</th></tr></thead><tbody>${rows.map((row) => `<tr data-history-date="${row.metric_date}"><td>${row.metric_date}</td><td>${row.is_estimable ? row.estimated_sales : "—"}</td><td>IXSPY 页面可见日增量</td></tr>`).join("") || `<tr><td colspan="3">暂无 IXSPY 日增量历史</td></tr>`}</tbody></table></div>`; }
function bindHistoryPeriods() { document.querySelectorAll("[data-history-days]").forEach((button) => button.addEventListener("click", () => { const days = Number(button.dataset.historyDays) || 30; const cutoff = new Date(); cutoff.setHours(0, 0, 0, 0); cutoff.setDate(cutoff.getDate() - days + 1); const cutoffDate = `${cutoff.getFullYear()}-${String(cutoff.getMonth() + 1).padStart(2, "0")}-${String(cutoff.getDate()).padStart(2, "0")}`; document.querySelectorAll("tr[data-history-date]").forEach((row) => { row.hidden = row.dataset.historyDate < cutoffDate; }); document.querySelectorAll("[data-history-days]").forEach((item) => { const active = item === button; item.classList.toggle("primary", active); item.setAttribute("aria-pressed", String(active)); }); })); document.querySelector('[data-history-days="30"]')?.click(); }
function empty(text) { return `<div class="empty-state"><strong>${text}</strong></div>`; }
function formatDate(value) { return value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—"; }
function formatErpMoney(value) { return Number(value || 0).toLocaleString("zh-CN", { style: "currency", currency: "CNY" }); }
function procurementStatusLabel(status) { return ({ draft: "草稿", ordered_unpaid: "待付款", pending_arrival: "待到货", partially_received: "部分入库", completed: "已入库", cancelled: "已取消" })[status] || status || "未知状态"; }
function renderError(title, detail) { app.innerHTML = `<main class="error-page"><p class="eyebrow">${title}</p><h1>监控台暂时无法连接</h1><p>${detail}</p><p>Backend 地址：<code>${config.apiBaseUrl || "未配置"}</code></p><button class="button primary" onclick="location.reload()">重新连接</button></main>`; }

function bindActions() {
  document.querySelectorAll("[data-action='logout']").forEach((button) => button.addEventListener("click", async () => { await api("/api/auth/logout", { method: "POST" }).catch(() => null); location.hash = "#/login"; await render(); }));
  document.querySelectorAll("[data-action='collect']").forEach((button) => button.addEventListener("click", async () => { await action(button, `/api/products/${button.dataset.id}/collect`, "采集任务已完成"); }));
  document.querySelectorAll("[data-action='collect-all']").forEach((button) => button.addEventListener("click", async () => { await action(button, "/api/jobs/collect-now", "全量采集任务已完成"); }));
  document.querySelectorAll("[data-action='collect-store']").forEach((button) => button.addEventListener("click", async () => { await action(button, `/api/stores/${button.dataset.id}/browser-collection`, "店铺页采集任务已加入队列"); }));
  document.querySelectorAll("[data-action='add-store']").forEach((button) => button.addEventListener("click", addStore));
  document.querySelectorAll("[data-action='add-product']").forEach((button) => button.addEventListener("click", addProduct));
  document.querySelectorAll("[data-action='deactivate']").forEach((button) => button.addEventListener("click", async () => {
    if (!window.confirm("确定删除这个商品的监控吗？历史快照会保留，但它将不再参与自动采集和店铺汇总。")) return;
    await action(button, `/api/products/${button.dataset.id}/deactivate`, "商品已移出监控，历史数据已保留");
  }));
  document.querySelectorAll("[data-action='ensure-browser']").forEach((button) => button.addEventListener("click", async () => { await action(button, "/api/browser-collection/runs/ensure", "今日浏览器采集任务已创建", { trigger: "MANUAL" }); }));
  document.querySelectorAll("[data-action='resume-browser']").forEach((button) => button.addEventListener("click", async () => { await action(button, `/api/browser-collection/runs/${button.dataset.id}/resume`, "浏览器采集任务已恢复"); }));
  document.querySelectorAll(".dianxiaomi-product").forEach((button) => button.addEventListener("click", () => submitDianxiaomi([button.dataset.productId], button)));
  document.querySelectorAll(".dianxiaomi-store").forEach((button) => button.addEventListener("click", () => submitDianxiaomi((button.dataset.productIds || "").split(","), button)));
  bindDianxiaomiQueueActions();
  document.querySelectorAll("[data-action='edit-store']").forEach((button) => button.addEventListener("click", async () => editStoreName(button.dataset.id)));
}
function bindDianxiaomiQueueActions() { document.querySelectorAll("[data-action='dianxiaomi-resume']").forEach((button) => button.addEventListener("click", async () => { await action(button, `/api/integrations/dianxiaomi/handoffs/${button.dataset.id}/resume`, "店小秘任务已重新排队"); })); document.querySelectorAll("[data-action='dianxiaomi-cancel']").forEach((button) => button.addEventListener("click", async () => { await action(button, `/api/integrations/dianxiaomi/handoffs/${button.dataset.id}/cancel`, "店小秘任务已取消"); })); }
async function action(button, path, message, payload = null) { button.disabled = true; button.textContent = "处理中…"; try { await api(path, { method: "POST", ...(payload ? { body: JSON.stringify(payload) } : {}) }); alert(message); await render(); } catch (error) { alert(error.message); button.disabled = false; button.textContent = "重试"; } }
async function addStore() { const name = prompt("监控店铺名称（可选）", ""); const url = prompt("AliExpress 店铺链接"); if (!url) return; try { await api("/api/stores", { method: "POST", body: JSON.stringify({ name, url }) }); alert("店铺已添加；请在 Orders 商品页用扩展按近 7 日增量筛选并入池"); await render(); } catch (error) { alert(error.message); } }
async function addProduct() { const storeId = prompt("所属店铺 ID（留空则归入“自定义监控”）"); const url = prompt("AliExpress 商品链接"); if (!url) return; try { await api("/api/products", { method: "POST", body: JSON.stringify({ store_id: storeId ? Number(storeId) : null, url }) }); await render(); } catch (error) { alert(error.message); } }

async function submitDianxiaomi(productIds, button) {
  const ids = [...new Set(productIds.map((value) => Number(value)).filter(Boolean))];
  if (!ids.length) return alert("没有可发送的有效监控商品");
  const original = button.textContent;
  button.disabled = true;
  button.textContent = "加入队列…";
  try {
    const result = await api("/api/integrations/dianxiaomi/handoffs", { method: "POST", body: JSON.stringify({ product_ids: ids }) });
    alert(`已加入店小秘队列：${result.queued_count} 个${result.reused_count ? `，${result.reused_count} 个已在队列中` : ""}`);
  } catch (error) { alert(error.message); }
  finally { button.disabled = false; button.textContent = original; }
}

async function editStoreName(storeId) {
  const nameNode = document.querySelector(`[data-store-name="${storeId}"]`);
  if (!nameNode) return;
  const current = nameNode.textContent.trim();
  const name = window.prompt("店铺名称", current);
  if (!name || name.trim() === current) return;
  try { await api(`/api/stores/${storeId}`, { method: "PATCH", body: JSON.stringify({ name: name.trim() }) }); await render(); }
  catch (error) { alert(error.message); }
}

window.addEventListener("hashchange", render);
render();
