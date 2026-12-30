(() => {
  "use strict";

  const state = { tab: "all", page: 1, pageSize: 50, total: 0, orders: [], catalog: [], mappings: [], demand: [], editingMappingId: null, importRows: [], toastTimer: null };
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const rows = $("#proc-order-rows");
  const orderDialog = $("#order-dialog");
  const draftDialog = $("#draft-dialog");
  const mappingDialog = $("#mapping-dialog");
  const mappingImportDialog = $("#mapping-import-dialog");

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (character) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    })[character]);
  }

  function money(value) {
    const amount = Number(value || 0);
    return `¥${Number.isFinite(amount) ? amount.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "0.00"}`;
  }

  function dateText(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "—";
    return new Intl.DateTimeFormat("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }).format(date);
  }

  function statusInfo(status) {
    const values = {
      draft: ["草稿", "draft"],
      ordered_unpaid: ["待审核 · 未付款", "review"],
      pending_arrival: ["已下单 · 等待发货", "transit"],
      partially_received: ["部分入库", "partial"],
      completed: ["已入库 · 待对账", "completed"],
      reconciled: ["已对账", "completed"],
      cancelled: ["已取消", "cancelled"],
    };
    return values[status] || [status || "未知状态", "draft"];
  }

  async function request(url, options = {}) {
    const response = await fetch(url, {
      credentials: "same-origin",
      ...options,
      headers: { ...(options.body ? { "Content-Type": "application/json" } : {}), ...(options.headers || {}) },
    });
    let data = null;
    try { data = await response.json(); } catch { /* response has no JSON body */ }
    if (!response.ok) throw new Error(data?.detail || `请求失败 (${response.status})`);
    return data;
  }

  function showToast(message) {
    const toast = $("#proc-toast");
    toast.textContent = message;
    toast.classList.add("is-visible");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => toast.classList.remove("is-visible"), 3200);
  }

  function selectedWarehouse() {
    return $("#proc-warehouse").value;
  }

  function queryString(values) {
    const params = new URLSearchParams();
    Object.entries(values).forEach(([key, value]) => {
      if (value !== "" && value !== null && value !== undefined) params.set(key, value);
    });
    return params.toString();
  }

  async function loadMeta() {
    const meta = await request("/api/procurement/meta");
    const operator = $("#proc-operator");
    const current = operator.value;
    operator.innerHTML = '<option value="">全部采购员</option>' + meta.operators.map((name) => `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`).join("");
    if (current) operator.value = current;
    if (!selectedWarehouse() && meta.default_warehouse_id) $("#proc-warehouse").value = String(meta.default_warehouse_id);
  }

  async function loadSummary() {
    const query = queryString({ warehouse_id: selectedWarehouse() });
    const summary = await request(`/api/procurement/summary${query ? `?${query}` : ""}`);
    $("#kpi-transit").textContent = money(summary.in_transit_total);
    $("#kpi-month").textContent = money(summary.month_total);
    $("#kpi-quantity").textContent = Number(summary.waiting_item_quantity || 0).toLocaleString("zh-CN");
    $("#kpi-receipts").textContent = Number(summary.pending_receipt_count || 0).toLocaleString("zh-CN");
  }

  function demandMarkup(row) {
    return `<tr>
      <td data-label="店铺 / AliExpress SKU"><strong>${escapeHtml(row.store_name)}</strong><span class="proc-subrow">${escapeHtml(row.platform_sku)}${row.variant_key ? ` · ${escapeHtml(row.variant_key)}` : ""}</span></td>
      <td data-label="ERP SKU"><strong>${escapeHtml(row.erp_sku)}</strong><span class="proc-subrow">${escapeHtml(row.product_name)}</span></td>
      <td data-label="待发货">${Number(row.pending_shipment_quantity || 0)}</td>
      <td data-label="低库存缺口">${Number(row.low_stock_quantity || 0)}</td>
      <td data-label="建议采购"><strong>${Number(row.recommended_quantity || 0)}</strong> 件</td>
      <td data-label="默认货源 / 估算"><strong>${escapeHtml(row.supplier_name)}</strong><span class="proc-subrow">${escapeHtml(row.source_item_title || row.source_offer_id || "1688 货源")} · ${Number(row.moq || 1)} 件起订</span><span class="proc-subrow">估算 ${escapeHtml(row.currency)} ${Number(row.estimated_cost || 0).toFixed(2)}</span></td>
      <td data-label="操作"><div class="proc-actions"><a class="proc-action" href="${escapeHtml(row.source_offer_url)}" target="_blank" rel="noopener noreferrer">打开 1688 货源</a><button class="proc-action proc-action-primary" type="button" data-demand-order="${row.mapping_id}" data-quantity="${row.recommended_quantity}">建立采购草稿</button></div></td>
    </tr>`;
  }

  async function loadDemand() {
    const demandRows = $("#proc-demand-rows");
    demandRows.innerHTML = '<tr><td colspan="7" class="proc-empty">正在读取采购需求…</td></tr>';
    const query = queryString({ warehouse_id: selectedWarehouse() });
    try {
      const data = await request(`/api/procurement/workbench${query ? `?${query}` : ""}`);
      state.demand = data.items || [];
      demandRows.innerHTML = state.demand.length ? state.demand.map(demandMarkup).join("") : '<tr><td colspan="7" class="proc-empty">没有待发货或低库存需求，或尚未设置启用的默认货源。</td></tr>';
      $("#proc-demand-count").textContent = `${state.demand.length} 个店铺 SKU 有待采购需求`;
    } catch (error) {
      demandRows.innerHTML = `<tr><td colspan="7" class="proc-empty">${escapeHtml(error.message)}</td></tr>`;
      $("#proc-demand-count").textContent = "需求读取失败";
    }
  }

  function mappingMarkup(mapping) {
    const stateText = mapping.is_default ? "默认货源" : "备选货源";
    const stateClass = mapping.is_default ? "completed" : "review";
    return `<tr>
      <td data-label="店铺 / AliExpress SKU"><strong>${escapeHtml(mapping.store_name)}</strong><span class="proc-subrow">${escapeHtml(mapping.platform_sku)}${mapping.variant_key ? ` · ${escapeHtml(mapping.variant_key)}` : ""}</span>${mapping.listing_product_id ? `<span class="proc-subrow">商品 ID ${escapeHtml(mapping.listing_product_id)}</span>` : ""}</td>
      <td data-label="ERP SKU / 商品"><strong>${escapeHtml(mapping.erp_sku)}</strong><span class="proc-subrow">${escapeHtml(mapping.product_name)}</span></td>
      <td data-label="1688 商品 / 规格"><a href="${escapeHtml(mapping.source_offer_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(mapping.source_item_title || mapping.source_offer_id || "打开 1688 offer")}</a><span class="proc-subrow">${escapeHtml(mapping.variant_key || "未填写规格键")}</span></td>
      <td data-label="供应商">${escapeHtml(mapping.supplier_name)}${mapping.wangwang ? `<span class="proc-subrow">旺旺：${escapeHtml(mapping.wangwang)}</span>` : ""}</td>
      <td data-label="单价 / 起订量">${escapeHtml(mapping.currency)} ${Number(mapping.unit_price || 0).toFixed(4)}<span class="proc-subrow">${Number(mapping.moq || 1)} 件起订</span></td>
      <td data-label="货源状态"><span class="proc-status proc-status-${stateClass}">${stateText}</span><span class="proc-subrow">${mapping.is_active ? "已启用" : "已停用"}</span></td>
      <td data-label="操作"><div class="proc-actions"><button type="button" class="proc-action" data-mapping-edit="${mapping.id}">编辑</button>${!mapping.is_default && mapping.is_active ? `<button type="button" class="proc-action proc-action-primary" data-mapping-default="${mapping.id}">设为默认</button>` : ""}<button type="button" class="proc-action proc-action-danger" data-mapping-delete="${mapping.id}">删除</button></div></td>
    </tr>`;
  }

  async function loadMappings() {
    const mappingRows = $("#proc-mapping-rows");
    try {
      state.mappings = await request("/api/procurement/mappings");
      mappingRows.innerHTML = state.mappings.length ? state.mappings.map(mappingMarkup).join("") : '<tr><td colspan="7" class="proc-empty">尚未维护货源映射。可以单条新增或从采购记录生成候选。</td></tr>';
      $("#proc-mapping-count").textContent = `${state.mappings.length} 条映射`;
    } catch (error) {
      mappingRows.innerHTML = `<tr><td colspan="7" class="proc-empty">${escapeHtml(error.message)}</td></tr>`;
      $("#proc-mapping-count").textContent = "映射读取失败";
    }
  }

  async function loadMappingCatalog() {
    if (!state.catalog.length) state.catalog = await request("/api/procurement/catalog?limit=500");
    const select = $("#mapping-form [name=product_id]");
    select.innerHTML = '<option value="">选择 ERP 商品</option>' + state.catalog.map((product) => `<option value="${product.id}">${escapeHtml(product.sku)} · ${escapeHtml(product.name_zh)}</option>`).join("");
  }

  async function openMapping(mappingId = null) {
    try {
      await loadMappingCatalog();
      state.editingMappingId = mappingId;
      const form = $("#mapping-form");
      form.reset();
      $("#mapping-error").textContent = "";
      $("#mapping-dialog-title").textContent = mappingId ? "编辑货源映射" : "新增货源映射";
      $("#save-mapping").textContent = mappingId ? "保存更改" : "保存映射";
      if (mappingId) {
        const mapping = await request(`/api/procurement/mappings/${mappingId}`);
        Object.entries(mapping).forEach(([key, value]) => {
          const field = form.elements.namedItem(key);
          if (!field) return;
          if (field.type === "checkbox") field.checked = Boolean(value);
          else if (key === "spec_values") field.value = JSON.stringify(value || {}, null, 2);
          else if (value !== null && value !== undefined) field.value = value;
        });
      } else {
        $("#mapping-form [name=is_active]").checked = true;
        $("#mapping-form [name=spec_values]").value = "{}";
        $("#mapping-form [name=currency]").value = "CNY";
        $("#mapping-form [name=moq]").value = "1";
      }
      mappingDialog.showModal();
    } catch (error) { showToast(error.message); }
  }

  async function submitMapping(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const errorNode = $("#mapping-error");
    const submit = $("#save-mapping");
    const data = new FormData(form);
    let specs;
    try { specs = JSON.parse(String(data.get("spec_values") || "{}").trim() || "{}"); }
    catch { errorNode.textContent = "规格必须是有效 JSON 对象。"; return; }
    if (!specs || Array.isArray(specs) || typeof specs !== "object") { errorNode.textContent = "规格必须是 JSON 对象。"; return; }
    const payload = {
      product_id: Number(data.get("product_id")),
      store_name: String(data.get("store_name") || "").trim(),
      listing_product_id: String(data.get("listing_product_id") || "").trim(),
      platform_sku: String(data.get("platform_sku") || "").trim(),
      variant_key: String(data.get("variant_key") || "").trim(),
      source_offer_id: String(data.get("source_offer_id") || "").trim() || null,
      source_offer_url: String(data.get("source_offer_url") || "").trim() || null,
      source_item_title: String(data.get("source_item_title") || "").trim(),
      spec_values: specs,
      unit_price: Number(data.get("unit_price")),
      currency: String(data.get("currency") || "CNY").trim().toUpperCase(),
      moq: Number(data.get("moq") || 1),
      supplier_name: String(data.get("supplier_name") || "").trim(),
      wangwang: String(data.get("wangwang") || "").trim() || null,
      notes: String(data.get("notes") || "").trim() || null,
      is_active: form.elements.namedItem("is_active").checked,
      is_default: form.elements.namedItem("is_default").checked,
    };
    errorNode.textContent = "";
    submit.disabled = true;
    try {
      await request(state.editingMappingId ? `/api/procurement/mappings/${state.editingMappingId}` : "/api/procurement/mappings", {
        method: state.editingMappingId ? "PATCH" : "POST",
        body: JSON.stringify(payload),
      });
      mappingDialog.close();
      showToast("货源映射已保存");
      await Promise.all([loadMappings(), loadDemand()]);
    } catch (error) { errorNode.textContent = error.message; }
    finally { submit.disabled = false; }
  }

  async function createDemandDraft(mappingId, quantity) {
    try {
      const order = await request("/api/procurement/workbench/orders", {
        method: "POST",
        body: JSON.stringify({ mapping_id: Number(mappingId), warehouse_id: Number(selectedWarehouse()), quantity: Number(quantity) }),
      });
      showToast(`已建立采购草稿 ${order.po_number}；请手动打开 1688 货源并登记结果。`);
      state.tab = "draft";
      state.page = 1;
      $$('[data-tab]').forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.tab === "draft")));
      await reloadAll();
      await openDetail(order.id);
    } catch (error) { showToast(error.message); }
  }

  function renderImportPreview(preview) {
    state.importRows = (preview || []).map((row) => row.values);
    const valid = (preview || []).filter((row) => !row.errors?.length).length;
    $("#proc-mapping-import-commit").disabled = valid === 0;
    $("#proc-mapping-import-preview").innerHTML = `<p>${(preview || []).length} 行，${valid} 行可导入。</p>` + ((preview || []).length ? `<div class="proc-import-table-wrap"><table class="proc-import-table"><thead><tr><th>行</th><th>结果</th><th>店铺 / SKU</th><th>1688 offer</th><th>错误</th></tr></thead><tbody>${preview.map((row) => `<tr><td>${row.row}</td><td>${row.errors?.length ? "有错误" : row.action}</td><td>${escapeHtml(row.values?.store_name || "")} / ${escapeHtml(row.values?.platform_sku || "")}</td><td>${escapeHtml(row.values?.source_offer_id || row.values?.source_offer_url || "")}</td><td>${escapeHtml((row.errors || []).join("；"))}</td></tr>`).join("")}</tbody></table></div>` : "");
  }

  async function previewMappingFile(file) {
    if (!file) return;
    $("#proc-mapping-import-preview").innerHTML = "<p>正在解析并校验文件…</p>";
    $("#proc-mapping-import-commit").disabled = true;
    try {
      const response = await fetch(`/api/procurement/mappings/import/preview-file?filename=${encodeURIComponent(file.name)}`, {
        method: "POST", credentials: "same-origin", body: file,
        headers: { "Content-Type": "application/octet-stream" },
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.detail || `读取失败 (${response.status})`);
      renderImportPreview(data.rows || []);
    } catch (error) { $("#proc-mapping-import-preview").innerHTML = `<p class="proc-form-error">${escapeHtml(error.message)}</p>`; }
  }

  async function commitMappingImport() {
    if (!state.importRows.length) return;
    const button = $("#proc-mapping-import-commit");
    button.disabled = true;
    try {
      const result = await request("/api/procurement/mappings/import/commit", { method: "POST", body: JSON.stringify({ rows: state.importRows }) });
      showToast(`导入完成：新增 ${result.created}，更新 ${result.updated}，跳过 ${result.skipped}`);
      mappingImportDialog.close();
      await Promise.all([loadMappings(), loadDemand()]);
    } catch (error) { $("#proc-mapping-import-preview").innerHTML = `<p class="proc-form-error">${escapeHtml(error.message)}</p>`; }
    finally { button.disabled = false; }
  }

  function updateTabCounts(counts = {}) {
    const all = Object.values(counts).reduce((sum, value) => sum + Number(value || 0), 0);
    const values = {
      all,
      draft: counts.draft || 0,
      ordered_unpaid: counts.ordered_unpaid || 0,
      pending_arrival: counts.pending_arrival || 0,
      completed: counts.completed || 0,
      reconciled: counts.reconciled || 0,
      cancelled: counts.cancelled || 0,
      partially_received: counts.partially_received || 0,
      received: Number(counts.completed || 0) + Number(counts.partially_received || 0) + Number(counts.reconciled || 0),
    };
    $$('[data-count]').forEach((badge) => { badge.textContent = Number(values[badge.dataset.count] || 0).toLocaleString("zh-CN"); });
  }

  function itemMarkup(item) {
    const image = item.image_url
      ? `<img src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.product_name || item.sku)}" width="38" height="38" loading="lazy">`
      : escapeHtml((item.sku || "SKU").slice(0, 2).toUpperCase());
    const name = item.product_name_en ? `${item.product_name} · ${item.product_name_en}` : (item.product_name || "商品");
    return `<div class="proc-line"><span class="proc-thumb">${image}</span><span class="proc-line-info"><strong>${escapeHtml(item.sku)}</strong><span>${escapeHtml(name)}${item.supplier_sku_title ? ` · ${escapeHtml(item.supplier_sku_title)}` : ""}</span></span><span class="proc-line-price">${money(item.unit_price)} × ${Number(item.quantity_ordered || 0)}<br>${money(item.line_total)}</span></div>`;
  }

  function actionsMarkup(order) {
    const actions = [`<button type="button" class="proc-action" data-action="detail" data-id="${order.id}">查看详情</button>`];
    if (order.tracking_number) actions.push(`<button type="button" class="proc-action" data-action="tracking" data-id="${order.id}">物流追踪</button>`);
    if (order.status === "draft") actions.push(`<button type="button" class="proc-action proc-action-primary" data-action="submit" data-id="${order.id}">提交审核</button>`);
    if (order.status === "ordered_unpaid") actions.push(`<button type="button" class="proc-action proc-action-primary" data-action="paid" data-id="${order.id}">登记付款完成</button>`);
    if (["pending_arrival", "partially_received"].includes(order.status)) actions.push(`<button type="button" class="proc-action proc-action-primary" data-action="receive" data-id="${order.id}">到货入库</button>`);
    if (["draft", "ordered_unpaid", "pending_arrival"].includes(order.status)) actions.push(`<button type="button" class="proc-action proc-action-danger" data-action="cancel" data-id="${order.id}">作废</button>`);
    return `<div class="proc-actions">${actions.join("")}</div>`;
  }

  function rowMarkup(order) {
    const [statusLabel, statusClass] = statusInfo(order.status);
    const items = (order.items || []).map(itemMarkup).join("") || "<span>无采购明细</span>";
    const recordLabel = order.status === "draft" ? "待登记供应商订单" : order.status === "pending_arrival" ? "已登记供应商订单" : order.status === "completed" ? "待采购对账" : order.status === "reconciled" ? "已完成对账" : order.status === "cancelled" ? "已取消" : "待审核";
    const tracking = order.tracking_number
      ? `${escapeHtml(order.carrier_name || "快递")} · <button type="button" data-action="tracking" data-id="${order.id}">${escapeHtml(order.tracking_number)}</button>`
      : "未填写运单号";
    return `<tr>
      <td data-label="采购单 / 商品信息"><div class="proc-order-title"><strong>${escapeHtml(order.po_number)}</strong><span class="proc-source">${escapeHtml(order.source_platform || "1688")}</span></div>${items}</td>
      <td data-label="费用与录单状态"><span class="proc-money">${money(order.procurement_total)}</span><span class="proc-money-sub">货款 ${money(order.total_amount)}</span><span class="proc-money-sub">运费 ${money(order.shipping_fee)}</span><span class="proc-status ${order.status === "completed" || order.status === "reconciled" ? "proc-status-completed" : "proc-status-review"}">${recordLabel}</span></td>
      <td data-label="供应商与物流"><span class="proc-supplier">${escapeHtml(order.supplier_name)}</span><span class="proc-track">${tracking}</span><span class="proc-track">采购员：${escapeHtml(order.operator || "未分配")}</span></td>
      <td data-label="目标仓库"><span class="proc-warehouse-name">${escapeHtml(order.warehouse_name || "—")}</span><span class="proc-warehouse-code">${escapeHtml(order.warehouse_code || "")}</span></td>
      <td data-label="时间与状态"><span class="proc-date">创建 ${dateText(order.created_at)}</span><span class="proc-date" style="display:block;margin-top:5px">更新 ${dateText(order.updated_at)}</span><span class="proc-status proc-status-${statusClass}">${statusLabel}</span></td>
      <td data-label="操作">${actionsMarkup(order)}</td>
    </tr>`;
  }

  async function loadOrders() {
    rows.innerHTML = '<tr><td colspan="6" class="proc-empty">正在读取采购订单…</td></tr>';
    const query = queryString({
      tab: state.tab,
      keyword: $("#proc-keyword").value.trim(),
      warehouse_id: selectedWarehouse(),
      operator: $("#proc-operator").value,
      time_field: $("#proc-time-field").value,
      date_from: $("#proc-date-from").value ? `${$("#proc-date-from").value}T00:00:00` : "",
      date_to: $("#proc-date-to").value ? `${$("#proc-date-to").value}T23:59:59` : "",
      page: state.page,
      page_size: state.pageSize,
    });
    try {
      const data = await request(`/api/procurement/orders?${query}`);
      state.orders = data.items || [];
      state.total = data.total || 0;
      updateTabCounts(data.status_counts || {});
      rows.innerHTML = state.orders.length ? state.orders.map(rowMarkup).join("") : '<tr><td colspan="6" class="proc-empty">没有符合条件的采购订单。可以新建一张采购草稿开始。</td></tr>';
      $("#proc-result-count").textContent = `共 ${Number(state.total).toLocaleString("zh-CN")} 张采购单`;
      const pageCount = Math.max(1, Math.ceil(state.total / state.pageSize));
      $("#proc-page-label").textContent = `第 ${state.page} / ${pageCount} 页`;
      $("#proc-prev").disabled = state.page <= 1;
      $("#proc-next").disabled = state.page >= pageCount;
    } catch (error) {
      rows.innerHTML = `<tr><td colspan="6" class="proc-empty">${escapeHtml(error.message)}</td></tr>`;
      $("#proc-result-count").textContent = "列表读取失败";
    }
  }

  async function reloadAll() {
    await Promise.allSettled([loadSummary(), loadOrders(), loadDemand(), loadMappings()]);
  }

  function trackingUrl(order) {
    const number = encodeURIComponent(order.tracking_number || "");
    const carrier = (order.carrier_name || "").toLowerCase();
    if (carrier.includes("顺丰") || carrier.includes("sf")) return `https://www.sf-express.com/chn/sc/dynamic_function/waybill/#search/bill-number/${number}`;
    if (carrier.includes("中通") || carrier.includes("zto")) return `https://www.zto.com/express/expressCheck.html?txtBill=${number}`;
    if (carrier.includes("圆通") || carrier.includes("yto")) return `https://www.yto.net.cn/gw/index/index.html?billNo=${number}`;
    if (carrier.includes("韵达") || carrier.includes("yunda")) return `https://www.yundaex.com/cn/trace/trace.shtml?mailNo=${number}`;
    return null;
  }

  async function copyTracking(order) {
    try {
      await navigator.clipboard.writeText(order.tracking_number);
      showToast("运单号已复制");
    } catch {
      const input = document.createElement("textarea");
      input.value = order.tracking_number;
      input.style.position = "fixed";
      input.style.opacity = "0";
      document.body.append(input);
      input.select();
      document.execCommand("copy");
      input.remove();
      showToast("运单号已复制");
    }
    const url = trackingUrl(order);
    if (url && window.confirm(`已复制运单号。是否打开${order.carrier_name}官方查询页？`)) window.open(url, "_blank", "noopener,noreferrer");
  }

  function detailMarkup(order) {
    const [statusLabel, statusClass] = statusInfo(order.status);
    const items = (order.items || []).map((item) => `<tr><td><strong>${escapeHtml(item.sku)}</strong><br>${escapeHtml(item.product_name || "")}${item.supplier_sku_title ? `<br><span>${escapeHtml(item.supplier_sku_title)}</span>` : ""}${item.supplier_product_url ? `<br><a href="${escapeHtml(item.supplier_product_url)}" target="_blank" rel="noopener noreferrer">打开 1688 货源</a>` : ""}</td><td>${money(item.unit_price)}</td><td>${item.quantity_ordered}</td><td>${item.quantity_received}</td><td>${money(item.line_total)}</td></tr>`).join("");
    const buttons = [];
    if (order.status === "draft") buttons.push(`<button class="proc-action proc-action-primary" type="button" data-detail-action="record-order" data-id="${order.id}">登记已下单信息</button>`);
    if (order.status === "draft") buttons.push(`<button class="proc-action proc-action-primary" type="button" data-detail-action="submit" data-id="${order.id}">提交审核</button>`);
    if (order.status === "ordered_unpaid") buttons.push(`<button class="proc-action proc-action-primary" type="button" data-detail-action="paid" data-id="${order.id}">登记付款完成并进入在途</button>`);
    if (["pending_arrival", "partially_received"].includes(order.status)) buttons.push(`<button class="proc-action proc-action-primary" type="button" data-detail-action="receive" data-id="${order.id}">到货验货入库</button>`);
    if (order.status === "completed") buttons.push(`<button class="proc-action proc-action-primary" type="button" data-detail-action="reconcile" data-id="${order.id}">标记采购对账完成</button>`);
    if (order.tracking_number) buttons.push(`<button class="proc-action" type="button" data-detail-action="tracking" data-id="${order.id}">复制运单号</button>`);
    return `<div class="proc-detail-meta">
      <div><span>供应商</span><strong>${escapeHtml(order.supplier_name)}</strong></div>
      <div><span>外部订单号</span><strong>${escapeHtml(order.external_order_id || "尚未登记")}</strong></div>
      <div><span>供应商下单时间</span><strong>${dateText(order.ordered_at)}</strong></div>
      <div><span>采购状态</span><strong><span class="proc-status proc-status-${statusClass}">${statusLabel}</span></strong></div>
      <div><span>采购员</span><strong>${escapeHtml(order.operator || "未分配")}</strong></div>
      <div><span>快递与运单号</span><strong>${escapeHtml(order.carrier_name || "未填写")} ${escapeHtml(order.tracking_number || "")}</strong></div>
      <div><span>目标仓库</span><strong>${escapeHtml(order.warehouse_name || "—")} ${escapeHtml(order.warehouse_code || "")}</strong></div>
      <div><span>创建时间</span><strong>${dateText(order.created_at)}</strong></div>
      <div><span>更新时间</span><strong>${dateText(order.updated_at)}</strong></div>
      <div><span>采购总额</span><strong>${money(order.procurement_total)}（含运费）</strong></div>
      <div><span>对账时间</span><strong>${dateText(order.reconciled_at)}</strong></div>
    </div>
    <table class="proc-detail-items"><thead><tr><th>SKU / 商品</th><th>单价</th><th>采购数</th><th>已入库</th><th>小计</th></tr></thead><tbody>${items}</tbody></table>
    ${order.note ? `<p class="proc-detail-note">${escapeHtml(order.note)}</p>` : ""}
    ${(order.audit_events || []).length ? `<div class="proc-audit"><h3>操作记录</h3>${order.audit_events.map((event) => `<p><strong>${escapeHtml(event.event_type)}</strong> · ${escapeHtml(event.from_status || "new")} → ${escapeHtml(event.to_status)} · ${dateText(event.created_at)}</p>`).join("")}</div>` : ""}
    <div class="proc-detail-actions">${buttons.join("")}${["draft", "ordered_unpaid", "pending_arrival"].includes(order.status) ? `<button class="proc-action proc-action-danger" type="button" data-detail-action="cancel" data-id="${order.id}">作废采购单</button>` : ""}</div>
    <div id="proc-receipt-slot"></div>`;
  }

  async function openDetail(orderId) {
    try {
      const order = await request(`/api/procurement/orders/${orderId}`);
      $("#order-dialog-title").textContent = `采购单 ${order.po_number}`;
      $("#order-dialog-body").innerHTML = detailMarkup(order);
      if (!orderDialog.open) orderDialog.showModal();
    } catch (error) { showToast(error.message); }
  }

  function openRecordOrderForm(order) {
    const slot = $("#proc-receipt-slot");
    const localNow = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    slot.innerHTML = `<form class="proc-receipt-form" id="proc-record-order-form">
      <h3>登记供应商订单结果</h3>
      <p class="proc-help">请先在 1688 页面完成供应商操作，再填写实际下单信息。此表单只记录 ERP，不会向供应商提交订单或付款。</p>
      <div class="proc-form-grid"><label><span>1688 订单号 <b>*</b></span><input name="external_order_id" required maxlength="64"></label><label><span>实际下单时间 <b>*</b></span><input name="ordered_at" type="datetime-local" value="${localNow}" required></label><label><span>采购员</span><input name="operator_name" value="${escapeHtml(order.operator || "")}" maxlength="128"></label></div>
      ${(order.items || []).map((item) => `<div class="proc-receipt-row"><span><strong>${escapeHtml(item.sku)}</strong><br>${escapeHtml(item.product_name)}</span><label><span>实际数量</span><input name="qty-${item.id}" type="number" min="1" step="1" value="${item.quantity_ordered}" required></label><label><span>实际单价</span><input name="price-${item.id}" type="number" min="0" step="0.0001" value="${Number(item.unit_price).toFixed(4)}" required></label></div>`).join("")}
      <label><span>备注</span><input name="note" maxlength="2000" value="${escapeHtml(order.note || "")}"></label>
      <p class="proc-form-error" id="record-order-error" role="alert"></p>
      <div class="proc-dialog-foot"><button class="proc-secondary" type="button" data-cancel-record-order>返回详情</button><button class="proc-primary" type="submit">登记已下单并进入待发货</button></div>
    </form>`;
    slot.scrollIntoView({ block: "nearest", behavior: "smooth" });
    $("#proc-record-order-form").addEventListener("submit", (event) => submitRecordOrder(event, order));
    $(`[data-cancel-record-order]`).addEventListener("click", () => { slot.innerHTML = ""; });
  }

  async function submitRecordOrder(event, order) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const items = (order.items || []).map((item) => ({
      item_id: item.id,
      quantity: Number(data.get(`qty-${item.id}`)),
      unit_price: Number(data.get(`price-${item.id}`)),
    }));
    const submit = $("button[type=submit]", form);
    const errorNode = $("#record-order-error");
    submit.disabled = true;
    try {
      const updated = await request(`/api/procurement/orders/${order.id}/record-order`, {
        method: "POST",
        body: JSON.stringify({
          external_order_id: String(data.get("external_order_id") || "").trim(),
          ordered_at: new Date(String(data.get("ordered_at"))).toISOString(),
          operator_name: data.get("operator_name") || null,
          note: data.get("note") || null,
          items,
        }),
      });
      orderDialog.close();
      showToast("供应商订单结果已登记，数量已计入在途库存");
      await reloadAll();
      await openDetail(updated.id);
    } catch (error) { errorNode.textContent = error.message; submit.disabled = false; }
  }

  function openReceiptForm(order) {
    const slot = $("#proc-receipt-slot");
    const outstanding = (order.items || []).filter((item) => item.quantity_remaining > 0);
    slot.innerHTML = `<form class="proc-receipt-form" id="proc-receipt-form">
      <h3>验货并登记实收入库</h3>
      <input type="hidden" name="idempotency_key" value="${window.crypto?.randomUUID ? window.crypto.randomUUID() : `${Date.now()}-${Math.random()}`}" />
      <div class="proc-form-grid"><label><span>验收人</span><input name="operator_name" value="${escapeHtml(order.operator || "")}" maxlength="128"></label></div>
      ${outstanding.map((item) => `<div class="proc-receipt-row"><span><strong>${escapeHtml(item.sku)}</strong><br>${escapeHtml(item.product_name)} · 待入 ${item.quantity_remaining}<br>${money(item.unit_price)} / 件</span><label><span>实收数量</span><input name="qty-${item.id}" type="number" min="0" max="${item.quantity_remaining}" value="${item.quantity_remaining}" required></label><label><span>库区</span><input name="zone-${item.id}" value="默认区" maxlength="128" required></label><label><span>货架位</span><input name="shelf-${item.id}" placeholder="A-01-03" maxlength="64" required></label></div>`).join("")}
      <label><span>验收备注</span><input name="remarks" maxlength="1000" placeholder="破损、短少或包装情况"></label>
      <p class="proc-form-error" id="receipt-error" role="alert"></p>
      <div class="proc-dialog-foot"><button class="proc-secondary" type="button" data-cancel-receipt>返回详情</button><button class="proc-primary" type="submit">确认实收并入库</button></div>
    </form>`;
    slot.scrollIntoView({ block: "nearest", behavior: "smooth" });
    $("#proc-receipt-form").addEventListener("submit", (event) => submitReceipt(event, order));
    $("[data-cancel-receipt]").addEventListener("click", () => { slot.innerHTML = ""; });
  }

  async function submitReceipt(event, order) {
    event.preventDefault();
    const form = event.currentTarget;
    const submit = $("button[type=submit]", form);
    const errorNode = $("#receipt-error");
    const data = new FormData(form);
    const receipts = (order.items || []).map((item) => ({
      item_id: item.id,
      quantity: Number(data.get(`qty-${item.id}`) || 0),
      zone_name: data.get(`zone-${item.id}`),
      shelf_code: data.get(`shelf-${item.id}`),
    })).filter((item) => item.quantity > 0);
    if (!receipts.length) { errorNode.textContent = "请至少录入一项实收数量。"; return; }
    submit.disabled = true;
    submit.textContent = "正在更新库存…";
    try {
      await request(`/api/procurement/orders/${order.id}/receive`, {
        method: "POST",
        body: JSON.stringify({
          items: receipts,
          zone_name: "默认区",
          operator_name: data.get("operator_name"),
          remarks: data.get("remarks"),
          idempotency_key: data.get("idempotency_key"),
        }),
      });
      orderDialog.close();
      showToast("验收完成，库存数量与入库流水已更新");
      await reloadAll();
    } catch (error) {
      errorNode.textContent = error.message;
      submit.disabled = false;
      submit.textContent = "确认实收并入库";
    }
  }

  async function action(name, orderId) {
    const order = state.orders.find((row) => row.id === Number(orderId));
    if (name === "detail") return openDetail(orderId);
    if (name === "tracking" && order) return copyTracking(order);
    if (name === "record-order") {
      try {
        const detail = await request(`/api/procurement/orders/${orderId}`);
        $("#order-dialog-title").textContent = `采购单 ${detail.po_number}`;
        $("#order-dialog-body").innerHTML = detailMarkup(detail);
        if (!orderDialog.open) orderDialog.showModal();
        openRecordOrderForm(detail);
      } catch (error) { showToast(error.message); }
      return;
    }
    if (name === "receive") {
      try {
        const detail = await request(`/api/procurement/orders/${orderId}`);
        $("#order-dialog-title").textContent = `采购单 ${detail.po_number}`;
        $("#order-dialog-body").innerHTML = detailMarkup(detail);
        if (!orderDialog.open) orderDialog.showModal();
        openReceiptForm(detail);
      } catch (error) { showToast(error.message); }
      return;
    }
    if (name === "cancel" && !window.confirm("确定作废这张采购单吗？在途数量会同步扣回。")) return;
    if (name === "submit" && !window.confirm("提交后采购单进入待审核状态。继续吗？")) return;
    if (name === "paid" && !window.confirm("只在 ERP 中登记已付款状态并将采购数量计入在途库存；此操作不会向供应商付款。继续吗？")) return;
    if (name === "reconcile" && !window.confirm("确认库存实收数量与采购记录已核对？")) return;
    const paths = { submit: "submit", paid: "mark-paid", cancel: "cancel", reconcile: "reconcile" };
    if (!paths[name]) return;
    try {
      await request(`/api/procurement/orders/${orderId}/${paths[name]}`, { method: "POST" });
      showToast(name === "cancel" ? "采购单已作废" : name === "paid" ? "ERP 已登记付款状态和在途数量" : name === "reconcile" ? "采购单已完成对账" : "采购单已提交审核");
      await reloadAll();
      if (orderDialog.open) orderDialog.close();
    } catch (error) { showToast(error.message); }
  }

  async function mappingAction(event) {
    const editButton = event.target.closest("[data-mapping-edit]");
    if (editButton) return openMapping(Number(editButton.dataset.mappingEdit));
    const defaultButton = event.target.closest("[data-mapping-default]");
    if (defaultButton) {
      try {
        await request(`/api/procurement/mappings/${defaultButton.dataset.mappingDefault}`, { method: "PATCH", body: JSON.stringify({ is_default: true }) });
        showToast("默认货源已更新");
        await Promise.all([loadMappings(), loadDemand()]);
      } catch (error) { showToast(error.message); }
      return;
    }
    const deleteButton = event.target.closest("[data-mapping-delete]");
    if (deleteButton && window.confirm("删除这条货源映射？历史采购明细会保留自身快照。")) {
      try {
        await request(`/api/procurement/mappings/${deleteButton.dataset.mappingDelete}`, { method: "DELETE" });
        showToast("货源映射已删除");
        await Promise.all([loadMappings(), loadDemand()]);
      } catch (error) { showToast(error.message); }
    }
  }

  function addDraftLine() {
    const line = document.createElement("div");
    line.className = "proc-draft-line";
    const options = state.catalog.map((product) => `<option value="${product.id}" data-price="${Number(product.cost_price || 0)}">${escapeHtml(product.sku)} · ${escapeHtml(product.name_zh)}</option>`).join("");
    line.innerHTML = `<label><span>商品 SKU</span><select name="product_id" required><option value="">选择商品</option>${options}</select></label><label><span>规格备注</span><input name="supplier_sku_title" maxlength="255" placeholder="颜色 / 尺寸"></label><label><span>采购数量</span><input name="quantity_ordered" type="number" min="1" step="1" value="1" required></label><label><span>采购单价（CNY）</span><input name="unit_price" type="number" min="0" step="0.0001" value="0" required></label><button class="proc-line-remove" type="button" aria-label="移除此商品">移除</button>`;
    $("select[name=product_id]", line).addEventListener("change", (event) => {
      const price = $("option:checked", event.currentTarget)?.dataset.price;
      if (price !== undefined) $("input[name=unit_price]", line).value = Number(price).toFixed(4);
    });
    $(".proc-line-remove", line).addEventListener("click", () => {
      if ($$(".proc-draft-line", $("#draft-lines")).length <= 1) { showToast("采购单至少保留一项商品"); return; }
      line.remove();
    });
    $("#draft-lines").append(line);
  }

  async function openDraft() {
    try {
      state.catalog = await request("/api/procurement/catalog?limit=500");
      if (!state.catalog.length) { showToast("商品目录为空，请先在商品中台维护 SKU"); return; }
      $("#draft-lines").innerHTML = "";
      $("#draft-error").textContent = "";
      $("#draft-form").reset();
      const warehouse = selectedWarehouse();
      if (warehouse) $("select[name=target_warehouse_id]").value = warehouse;
      $("#draft-lines").innerHTML = "";
      addDraftLine();
      draftDialog.showModal();
    } catch (error) { showToast(error.message); }
  }

  async function submitDraft(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const errorNode = $("#draft-error");
    const submit = $("#save-draft");
    errorNode.textContent = "";
    const data = new FormData(form);
    const lines = $$(".proc-draft-line", $("#draft-lines"));
    const items = lines.map((line) => ({
      product_id: Number($("[name=product_id]", line).value),
      supplier_sku_title: $("[name=supplier_sku_title]", line).value.trim() || null,
      quantity_ordered: Number($("[name=quantity_ordered]", line).value),
      unit_price: Number($("[name=unit_price]", line).value),
    }));
    if (items.some((item) => !item.product_id || item.quantity_ordered < 1 || item.unit_price < 0)) {
      errorNode.textContent = "请检查每一行的 SKU、采购数量和采购单价。";
      return;
    }
    submit.disabled = true;
    submit.textContent = "正在保存…";
    try {
      await request("/api/procurement/orders", {
        method: "POST",
        body: JSON.stringify({
          supplier_name: data.get("supplier_name"),
          target_warehouse_id: Number(data.get("target_warehouse_id")),
          operator: data.get("operator") || null,
          shipping_fee: Number(data.get("shipping_fee") || 0),
          external_order_id: data.get("external_order_id") || null,
          carrier_name: data.get("carrier_name") || null,
          tracking_number: data.get("tracking_number") || null,
          note: data.get("note") || null,
          items,
        }),
      });
      draftDialog.close();
      showToast("采购草稿已保存");
      state.tab = "draft";
      state.page = 1;
      $$('[data-tab]').forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.tab === "draft")));
      await reloadAll();
    } catch (error) { errorNode.textContent = error.message; }
    finally { submit.disabled = false; submit.textContent = "保存为草稿"; }
  }

  $$("[data-tab]").forEach((button) => button.addEventListener("click", () => {
    state.tab = button.dataset.tab;
    state.page = 1;
    $$('[data-tab]').forEach((tab) => tab.setAttribute("aria-pressed", String(tab === button)));
    loadOrders();
  }));
  rows.addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]");
    if (button) action(button.dataset.action, button.dataset.id);
  });
  $("#proc-demand-rows").addEventListener("click", (event) => {
    const button = event.target.closest("[data-demand-order]");
    if (button) createDemandDraft(button.dataset.demandOrder, button.dataset.quantity);
  });
  $("#proc-mapping-rows").addEventListener("click", mappingAction);
  $("#order-dialog-body").addEventListener("click", (event) => {
    const button = event.target.closest("[data-detail-action]");
    if (button) action(button.dataset.detailAction, button.dataset.id);
  });
  $$("[data-close-dialog]").forEach((button) => button.addEventListener("click", () => button.closest("dialog").close()));
  $("#proc-filters").addEventListener("submit", (event) => { event.preventDefault(); state.page = 1; reloadAll(); });
  $("#proc-keyword").addEventListener("input", () => {
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(() => { state.page = 1; loadOrders(); }, 250);
  });
  ["#proc-warehouse", "#proc-operator", "#proc-time-field", "#proc-date-from", "#proc-date-to"].forEach((selector) => $(selector).addEventListener("change", () => { state.page = 1; reloadAll(); }));
  $("#proc-reset").addEventListener("click", () => {
    $("#proc-keyword").value = "";
    $("#proc-operator").value = "";
    $("#proc-time-field").value = "created";
    $("#proc-date-from").value = "";
    $("#proc-date-to").value = "";
    state.page = 1;
    reloadAll();
  });
  $("#proc-refresh").addEventListener("click", reloadAll);
  $("#proc-prev").addEventListener("click", () => { if (state.page > 1) { state.page -= 1; loadOrders(); } });
  $("#proc-next").addEventListener("click", () => { if (state.page * state.pageSize < state.total) { state.page += 1; loadOrders(); } });
  $("#new-draft").addEventListener("click", openDraft);
  $("#add-draft-line").addEventListener("click", addDraftLine);
  $("#draft-form").addEventListener("submit", submitDraft);
  $("#proc-demand-refresh").addEventListener("click", loadDemand);
  $("#new-mapping").addEventListener("click", () => openMapping());
  $("#mapping-form").addEventListener("submit", submitMapping);
  $("#proc-mapping-import").addEventListener("click", () => {
    state.importRows = [];
    $("#proc-mapping-file").value = "";
    $("#proc-mapping-import-preview").innerHTML = "<p>选择文件后会显示预览和逐行错误。</p>";
    $("#proc-mapping-import-commit").disabled = true;
    mappingImportDialog.showModal();
  });
  $("#proc-mapping-file").addEventListener("change", (event) => previewMappingFile(event.currentTarget.files?.[0]));
  $("#proc-mapping-import-commit").addEventListener("click", commitMappingImport);
  $("#proc-mapping-derive").addEventListener("click", async () => {
    try {
      const result = await request("/api/procurement/mappings/derive-from-purchases", { method: "POST" });
      showToast(`生成候选 ${result.created_count} 条，已存在 ${result.skipped_count} 条；未设为默认货源。`);
      await Promise.all([loadMappings(), loadDemand()]);
    } catch (error) { showToast(error.message); }
  });

  (async () => {
    try { await loadMeta(); } catch (error) { showToast(error.message); }
    await reloadAll();
  })();
})();
