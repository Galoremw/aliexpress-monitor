(() => {
  const api = async (path, options = {}) => {
    const response = await fetch(path, {
      credentials: "include",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = data.detail;
      throw new Error(typeof detail === "string" ? detail : `Request failed (${response.status})`);
    }
    return data;
  };
  const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[character]));
  const showError = (error) => error?.message || "操作失败，请重试。";

  const editForm = document.querySelector("#product-edit-form");
  if (editForm) {
    const title = document.querySelector("#optimized-title");
    const meter = document.querySelector(".title-meter");
    const titleCount = document.querySelector("#title-count");
    const titleState = document.querySelector("#title-state");
    const punctuation = document.querySelector("#title-punctuation");
    const tbcAlert = document.querySelector("#tbc-alert");
    const formFields = [...editForm.querySelectorAll("input, textarea, select")];
    const updateTitle = () => {
      const count = title.value.length;
      titleCount.textContent = String(count);
      const good = count >= 115 && count <= 128;
      meter.classList.toggle("good", good);
      meter.classList.toggle("bad", !good);
      titleState.textContent = good ? "长度合适" : count < 115 ? "少于建议长度" : "超过建议长度";
      const found = [...title.value.matchAll(/[,-/]/g)].map((item) => item[0]);
      punctuation.textContent = found.length
        ? `发现不建议使用的标点：${[...new Set(found)].map((item) => `“${item}”`).join("、")}`
        : "未发现逗号、连字符或斜杠。";
      punctuation.classList.toggle("alert", found.length > 0);
    };
    const updateCalculations = () => {
      const grams = Number(document.querySelector("#filament-grams").value);
      document.querySelector("#shipping-weight").textContent = Number.isFinite(grams) && grams > 0
        ? `${(grams + 55).toFixed(1)} g` : "输入克重后计算";
      const cost = Number(document.querySelector("#purchase-cost").value);
      document.querySelector("#supply-price").textContent = Number.isFinite(cost) && cost >= 0
        && document.querySelector("#purchase-cost").value !== ""
        ? `¥${((cost + 1 + 0.4) * 2.1).toFixed(2)}` : "输入底价后计算";
      const dimensions = ["#length-mm", "#width-mm", "#height-mm"].map((selector) => Number(document.querySelector(selector).value));
      const fitHint = document.querySelector("#carton-fit");
      if (dimensions.every((value) => Number.isFinite(value) && value > 0)) {
        const item = [...dimensions].sort((a, b) => b - a);
        const carton = [175, 95, 57.5];
        const cartonFits = item.every((value, index) => value <= carton[index]);
        fitHint.textContent = cartonFits
          ? "当前尺寸可按方向旋转装入推荐纸箱。"
          : "当前尺寸超过 10 号半纸箱，请人工复核包装方案。";
        fitHint.classList.toggle("alert", !cartonFits);
      } else {
        fitHint.textContent = "";
        fitHint.classList.remove("alert");
      }
    };
    const scanTbc = () => {
      const found = formFields.some((field) => field.matches("textarea") && /\[TBC\]/i.test(field.value));
      tbcAlert.hidden = !found;
    };
    title.addEventListener("input", updateTitle);
    editForm.addEventListener("input", (event) => {
      updateCalculations();
      if (event.target.matches("textarea")) scanTbc();
    });
    editForm.addEventListener("change", updateCalculations);
    updateTitle();
    updateCalculations();
    scanTbc();

    editForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const message = document.querySelector("#save-message");
      const payload = Object.fromEntries(new FormData(editForm).entries());
      ["filament_grams", "length_mm", "width_mm", "height_mm", "purchase_cost"].forEach((name) => {
        payload[name] = payload[name] === "" ? null : Number(payload[name]);
      });
      payload.carton_name = "10 号半";
      const grams = payload.filament_grams;
      payload.shipment_weight_g = grams === null ? null : Number((grams + 55).toFixed(2));
      message.textContent = "正在保存草稿…";
      message.className = "save-message";
      try {
        const result = await api(`/api/erp/products/${editForm.dataset.productId}/update`, {
          method: "POST", body: JSON.stringify(payload),
        });
        message.textContent = result.status === "DRAFT" ? "已保存为本地待审草稿。" : "保存成功。";
        message.classList.add("success");
      } catch (error) {
        message.textContent = showError(error);
        message.classList.add("error");
      }
    });
  }

  const inventoryRoot = document.querySelector(".inventory-workbench");
  if (inventoryRoot) {
    const state = { warehouse_id: document.querySelector("#inventory-warehouse")?.value || "", zone: "picking", category: "all", search_field: "sku", keyword: "", match_mode: "fuzzy", product_type: "all", product_status: "all", sort: "created", sort_order: "desc", min_available: "", max_available: "", min_total: "", max_total: "", page: 1, page_size: 100, total: 0, items: [] };
    const rowsElement = document.querySelector("#inventory-rows");
    const feedback = document.querySelector("#inventory-feedback");
    const formatDate = (value) => value ? new Date(value).toLocaleString("sv-SE", { hour12: false }).replace("T", " ").slice(0, 16) : "-";
    const formatMoney = (value) => Number(value || 0).toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const typeLabel = (value) => value === "BUNDLE" ? "组合SKU" : "单品SKU";
    const valueText = (value) => escapeHtml(value === null || value === undefined || value === "" ? "-" : value);
    const imageMarkup = (item) => item.image_url
      ? `<img class="inventory-product-image" referrerpolicy="no-referrer" src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.name_zh || item.sku)}" loading="lazy">`
      : '<span class="inventory-image-empty" aria-label="暂无图片">无图</span>';

    const renderRows = () => {
      if (!state.items.length) {
        rowsElement.innerHTML = '<tr><td colspan="16" class="inventory-loading">暂无匹配的库存记录</td></tr>';
        document.querySelector("#inventory-select-all").checked = false;
        return;
      }
      rowsElement.innerHTML = state.items.map((item) => `<tr data-stock-row data-stock-id="${item.id}" data-product-id="${item.product_id}" data-sku="${escapeHtml(item.sku)}">
        <td class="inventory-select-cell" data-column="select"><input type="checkbox" class="inventory-row-select" value="${item.id}" aria-label="选择 ${escapeHtml(item.sku)}"></td>
        <td data-column="product"><div class="inventory-product-info">${imageMarkup(item)}<div class="inventory-product-copy"><strong>${escapeHtml(item.sku)}</strong><span class="inventory-product-name">${valueText(item.name_zh)}</span><small>${valueText(item.name_en)}</small><span class="inventory-product-tags"><span class="inventory-tag">${typeLabel(item.product_type)}</span><span class="inventory-tag ${item.on_sale ? "selling" : ""}">${item.on_sale ? "在售" : "停售"}</span><span class="inventory-tag">未分类</span></span></div></div></td>
        <td data-column="warehouse">${escapeHtml(item.warehouse_name)}</td>
        <td data-column="shelf"><button type="button" class="inventory-shelf-button" data-inventory-location="${item.id}" data-location="${escapeHtml(item.location || "")}">${item.location ? escapeHtml(item.location) : "无货架位"}</button></td>
        <td data-column="safety" class="inventory-number">${item.safety_stock}</td><td data-column="transit" class="inventory-number">${item.in_transit}</td><td data-column="unshipped" class="inventory-number">${item.unshipped}</td><td data-column="reserved" class="inventory-number">${item.reserved}</td><td data-column="available" class="inventory-number available">${item.available}</td><td data-column="total" class="inventory-number">${item.total}</td>
        <td data-column="sales" class="inventory-number">${item.sales["3"]}/${item.sales["7"]}/${item.sales["15"]}/${item.sales["30"]}</td><td data-column="unit" class="inventory-number">${formatMoney(item.unit_price)}</td><td data-column="total-price" class="inventory-number total-price">${formatMoney(item.total_price)}</td>
        <td data-column="updated" class="inventory-date">${formatDate(item.updated_at)}</td><td data-column="created" class="inventory-date">${formatDate(item.created_at)}</td>
        <td data-column="actions"><div class="inventory-row-actions"><button type="button" class="inventory-row-action primary" data-inventory-count="${item.id}">盘点</button><button type="button" class="inventory-row-action" data-inventory-note="${item.id}">备注</button><button type="button" class="inventory-row-action" data-inventory-ledger="${item.id}">流水</button></div></td>
      </tr>`).join("");
      document.querySelector("#inventory-select-all").checked = false;
      applyColumnVisibility();
    };

    const applyColumnVisibility = () => {
      document.querySelectorAll("[data-column-toggle]").forEach((toggle) => {
        const column = toggle.dataset.columnToggle;
        document.querySelectorAll(`[data-column="${CSS.escape(column)}"]`).forEach((cell) => { cell.hidden = !toggle.checked; });
      });
    };

    const queryString = (page = state.page, pageSize = state.page_size) => {
      const params = new URLSearchParams({ zone: state.zone, category: state.category, search_field: state.search_field, match_mode: state.match_mode, product_type: state.product_type, product_status: state.product_status, sort: state.sort, sort_order: state.sort_order, page: String(page), page_size: String(pageSize) });
      if (state.warehouse_id) params.set("warehouse_id", state.warehouse_id);
      if (state.keyword.trim()) params.set("keyword", state.keyword.trim());
      ["min_available", "max_available", "min_total", "max_total"].forEach((key) => { if (state[key] !== "") params.set(key, state[key]); });
      return params.toString();
    };

    const load = async () => {
      rowsElement.innerHTML = '<tr><td colspan="16" class="inventory-loading">正在读取仓库库存…</td></tr>';
      try {
        const result = await api(`${inventoryRoot.dataset.api}?${queryString()}`);
        state.items = result.items;
        state.total = result.total;
        state.warehouse_id = String(result.selected_warehouse_id || "");
        document.querySelectorAll("[data-zone-count]").forEach((node) => { node.textContent = String(result.zone_counts[node.dataset.zoneCount] || 0); });
        document.querySelectorAll("[data-category-count]").forEach((node) => { node.textContent = String(result.category_counts[node.dataset.categoryCount] || 0); });
        document.querySelectorAll("[data-summary]").forEach((node) => {
          const value = result.summary[node.dataset.summary] ?? 0;
          node.textContent = node.dataset.summary === "total_value" ? formatMoney(value) : Number(value).toLocaleString("zh-CN");
        });
        const first = state.total ? (state.page - 1) * state.page_size + 1 : 0;
        const last = Math.min(state.page * state.page_size, state.total);
        document.querySelector("#inventory-pagination-overview").textContent = `第 ${first}-${last} 条，共 ${state.total.toLocaleString("zh-CN")} 条记录`;
        document.querySelector("#inventory-page-label").textContent = `第 ${state.page} 页`;
        document.querySelector("#inventory-prev-page").disabled = state.page <= 1;
        document.querySelector("#inventory-next-page").disabled = last >= state.total;
        renderRows();
        feedback.textContent = "";
      } catch (error) {
        rowsElement.innerHTML = `<tr><td colspan="16" class="inventory-loading">${escapeHtml(showError(error))}</td></tr>`;
        feedback.textContent = showError(error);
      }
    };

    const selectedRows = () => [...rowsElement.querySelectorAll(".inventory-row-select:checked")].map((input) => input.closest("tr"));
    const updateSelectedCount = () => { document.querySelector("#inventory-selected-count").textContent = `已选 ${selectedRows().length} 项`; };
    const openCount = (row) => {
      document.querySelector("#count-stock-id").value = row.dataset.stockId;
      document.querySelector("#count-sku").textContent = row.dataset.sku;
      document.querySelector("#count-quantity").value = row.querySelector('[data-column="total"]').textContent.trim();
      document.querySelector("#count-detail").value = "";
      document.querySelector("#count-error").textContent = "";
      document.querySelector("#count-modal").showModal();
      document.querySelector("#count-quantity").focus();
    };
    const closeCount = () => document.querySelector("#count-modal")?.close();
    document.querySelectorAll("[data-close-count]").forEach((button) => button.addEventListener("click", closeCount));
    document.querySelector("#count-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const stockId = document.querySelector("#count-stock-id").value;
      const quantity = Number(document.querySelector("#count-quantity").value);
      const detail = document.querySelector("#count-detail").value.trim();
      const error = document.querySelector("#count-error");
      if (!Number.isInteger(quantity) || quantity < 0) { error.textContent = "实物盘点数必须为大于等于 0 的整数"; return; }
      try {
        await api(`/api/erp/inventory/stocks/${stockId}/adjust`, { method: "POST", body: JSON.stringify({ new_quantity: quantity, remarks: detail || "工作台快速盘点" }) });
        closeCount();
        feedback.textContent = `${document.querySelector("#count-sku").textContent} 盘点调整成功`;
        await load();
      } catch (failure) { error.textContent = showError(failure); }
    });

    document.querySelector("#inventory-search-form").addEventListener("submit", (event) => {
      event.preventDefault();
      state.search_field = document.querySelector("#inventory-search-field").value;
      state.keyword = document.querySelector("#inventory-keyword").value;
      state.match_mode = document.querySelector("#inventory-match-mode").value;
      state.min_available = document.querySelector("#inventory-min-available").value;
      state.max_available = document.querySelector("#inventory-max-available").value;
      state.min_total = document.querySelector("#inventory-min-total").value;
      state.max_total = document.querySelector("#inventory-max-total").value;
      state.page = 1;
      load();
    });
    document.querySelector("#inventory-warehouse").addEventListener("change", (event) => { state.warehouse_id = event.target.value; state.page = 1; load(); });
    document.querySelectorAll("[data-zone]").forEach((button) => button.addEventListener("click", () => {
      state.zone = button.dataset.zone; state.page = 1;
      document.querySelectorAll("[data-zone]").forEach((item) => { const active = item === button; item.classList.toggle("active", active); item.setAttribute("aria-selected", String(active)); });
      load();
    }));
    document.querySelectorAll("[data-category]").forEach((button) => button.addEventListener("click", () => {
      state.category = button.dataset.category; state.page = 1;
      document.querySelectorAll("[data-category]").forEach((item) => item.classList.toggle("active", item === button));
      load();
    }));
    document.querySelector("#inventory-category-search").addEventListener("input", (event) => {
      const term = event.target.value.trim().toLocaleLowerCase();
      document.querySelectorAll("[data-category]").forEach((button) => { button.hidden = term && !button.textContent.toLocaleLowerCase().includes(term); });
    });
    document.querySelectorAll("[data-product-type]").forEach((button) => button.addEventListener("click", () => {
      state.product_type = button.dataset.productType; state.page = 1;
      document.querySelectorAll("[data-product-type]").forEach((item) => item.classList.toggle("active", item === button)); load();
    }));
    document.querySelectorAll("[data-product-status]").forEach((button) => button.addEventListener("click", () => {
      state.product_status = button.dataset.productStatus; state.page = 1;
      document.querySelectorAll("[data-product-status]").forEach((item) => item.classList.toggle("active", item === button)); load();
    }));
    document.querySelectorAll("[data-sort]").forEach((button) => button.addEventListener("click", () => {
      if (state.sort === button.dataset.sort) state.sort_order = state.sort_order === "desc" ? "asc" : "desc";
      else { state.sort = button.dataset.sort; state.sort_order = "desc"; }
      state.page = 1;
      document.querySelectorAll("[data-sort]").forEach((item) => {
        const active = item === button;
        item.classList.toggle("active", active);
        const baseLabel = item.textContent.replace(/[↑↓?]/g, "").trim();
        item.innerHTML = active ? `${escapeHtml(baseLabel)} <span aria-hidden="true">${state.sort_order === "asc" ? "↑" : "↓"}</span>` : escapeHtml(baseLabel);
      });
      load();
    }));
    const sidebarToggle = document.querySelector("#inventory-sidebar-toggle");
    const appShell = document.querySelector(".inventory-app-shell");
    if (sidebarToggle && appShell) {
      sidebarToggle.addEventListener("click", () => {
        const collapsed = appShell.classList.toggle("sidebar-collapsed");
        sidebarToggle.textContent = collapsed ? "▶" : "◀";
        sidebarToggle.title = collapsed ? "展开分类栏" : "收起分类栏";
      });
    }
    document.querySelector("#inventory-advanced-toggle").addEventListener("click", (event) => {
      const panel = document.querySelector("#inventory-advanced"); const isOpen = panel.hidden;
      panel.hidden = !isOpen; event.currentTarget.setAttribute("aria-expanded", String(isOpen));
    });
    document.querySelector("#inventory-columns-toggle").addEventListener("click", (event) => {
      const menu = document.querySelector("#inventory-column-menu"); menu.hidden = !menu.hidden;
      event.currentTarget.setAttribute("aria-expanded", String(!menu.hidden));
    });
    document.querySelectorAll("[data-column-toggle]").forEach((toggle) => toggle.addEventListener("change", applyColumnVisibility));
    document.querySelector("#inventory-page-size").addEventListener("change", (event) => { state.page_size = Number(event.target.value); state.page = 1; load(); });
    document.querySelector("#inventory-prev-page").addEventListener("click", () => { if (state.page > 1) { state.page -= 1; load(); } });
    document.querySelector("#inventory-next-page").addEventListener("click", () => { if (state.page * state.page_size < state.total) { state.page += 1; load(); } });
    document.querySelector("#inventory-select-all").addEventListener("change", (event) => {
      rowsElement.querySelectorAll(".inventory-row-select").forEach((input) => { input.checked = event.target.checked; }); updateSelectedCount();
    });
    rowsElement.addEventListener("change", (event) => { if (event.target.matches(".inventory-row-select")) updateSelectedCount(); });
    rowsElement.addEventListener("click", async (event) => {
      const target = event.target.closest("button"); if (!target) return;
      const row = target.closest("tr");
      if (target.matches("[data-inventory-count]")) openCount(row);
      if (target.matches("[data-inventory-location]")) {
        const current = target.dataset.location || ""; const location = window.prompt("请输入新的货架位编号：", current);
        if (location === null) return;
        try { await api(`/api/erp/inventory/stocks/${target.dataset.inventoryLocation}/location`, { method: "POST", body: JSON.stringify({ location }) }); feedback.textContent = `${row.dataset.sku} 货架位已更新`; await load(); }
        catch (error) { feedback.textContent = showError(error); }
      }
      if (target.matches("[data-inventory-note]")) {
        const remarks = window.prompt("请输入库存备注："); if (remarks === null || !remarks.trim()) return;
        try { await api(`/api/erp/inventory/stocks/${target.dataset.inventoryNote}/note`, { method: "POST", body: JSON.stringify({ remarks: remarks.trim() }) }); feedback.textContent = `${row.dataset.sku} 备注已保存`; }
        catch (error) { feedback.textContent = showError(error); }
      }
      if (target.matches("[data-inventory-ledger]")) await openLedger(row);
    });

    const drawer = document.querySelector("#ledger-drawer"); const backdrop = document.querySelector("#drawer-backdrop");
    const closeDrawer = () => { drawer.classList.remove("open"); drawer.setAttribute("aria-hidden", "true"); backdrop.hidden = true; };
    document.querySelector("#close-drawer").addEventListener("click", closeDrawer); backdrop.addEventListener("click", closeDrawer);
    document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeDrawer(); });
    const openLedger = async (row) => {
      drawer.classList.add("open"); drawer.setAttribute("aria-hidden", "false"); backdrop.hidden = false;
      document.querySelector("#ledger-sku").textContent = row.dataset.sku;
      const content = document.querySelector("#ledger-content"); content.innerHTML = '<p class="erp-empty">暂无库存流水记录</p>';
      try {
        const result = await api(`/api/erp/transactions?warehouse_id=${state.warehouse_id}&product_id=${row.dataset.productId}&limit=100`);
        content.innerHTML = result.length ? result.map((transaction) => {
          const delta = Number(transaction.quantity_change); const label = transaction.transaction_type === "COUNT" ? "盘点调整" : transaction.transaction_type;
          return `<article class="ledger-entry"><div class="ledger-entry-top"><strong>${escapeHtml(label)}</strong><b class="ledger-delta ${delta < 0 ? "negative" : ""}">${delta > 0 ? "+" : ""}${delta}</b></div><p>${escapeHtml(transaction.remarks || "")}</p><small>${transaction.quantity_before} → ${transaction.quantity_after} · ${formatDate(transaction.created_at)}</small></article>`;
        }).join("") : '<p class="erp-empty">???????</p>';
      } catch (error) { content.innerHTML = `<p class="form-error">${escapeHtml(showError(error))}</p>`; }
    };

    const csvForRows = (items) => {
      const header = ["商品SKU", "商品名称", "仓库", "货架位", "安全库存", "在途库存", "未发数量", "占用库存", "可用库存", "总库存", "单价(CNY)", "总价(CNY)"];
      const lines = [header, ...items.map((item) => [item.sku, item.name_zh, item.warehouse_name, item.location || "", item.safety_stock, item.in_transit, item.unshipped, item.reserved, item.available, item.total, item.unit_price, item.total_price])];
      const csv = "\ufeff" + lines.map((line) => line.map((value) => `"${String(value ?? "").replaceAll('"', '""')}"`).join(",")).join("\r\n");
      const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" })); const link = document.createElement("a"); link.href = url; link.download = "warehouse-inventory.csv"; link.click(); URL.revokeObjectURL(url);
    };
    const exportFiltered = async () => {
      try {
        const items = []; const pages = Math.ceil(state.total / 100);
        for (let page = 1; page <= pages; page += 1) {
          const result = await api(`${inventoryRoot.dataset.api}?${queryString(page, 100)}`); items.push(...result.items);
        }
        csvForRows(items); feedback.textContent = `已导出 ${items.length} 条库存记录`;
      } catch (error) { feedback.textContent = showError(error); }
    };
    document.querySelectorAll("[data-export]").forEach((button) => button.addEventListener("click", () => button.dataset.export === "all" ? exportFiltered() : csvForRows(state.items)));
    document.querySelector("#inventory-bulk-action").addEventListener("change", async (event) => {
      const action = event.target.value; event.target.value = ""; if (!action) return;
      const rows = selectedRows(); if (!rows.length) { feedback.textContent = "请先勾选需要操作的商品"; return; }
      if (action === "export") { csvForRows(rows.map((row) => { const item = state.items.find((entry) => String(entry.id) === row.dataset.stockId); return item; }).filter(Boolean)); return; }
      if (action === "location") {
        const location = window.prompt("请输入批量分配的货架位："); if (location === null) return;
        try { for (const row of rows) await api(`/api/erp/inventory/stocks/${row.dataset.stockId}/location`, { method: "POST", body: JSON.stringify({ location }) }); feedback.textContent = `已更新 ${rows.length} 个商品的货架位`; await load(); }
        catch (error) { feedback.textContent = showError(error); }
        return;
      }
      if (action === "count") {
        for (const row of rows) {
          const item = state.items.find((entry) => String(entry.id) === row.dataset.stockId);
          const value = window.prompt(`商品 ${row.dataset.sku} 当前总量为 ${item.total}，请输入盘点实物数量：`, String(item.total));
          if (value === null) break;
          const quantity = Number(value); if (!Number.isInteger(quantity) || quantity < 0) { feedback.textContent = `${row.dataset.sku} ????????????????`; break; }
          try { await api(`/api/erp/inventory/stocks/${row.dataset.stockId}/adjust`, { method: "POST", body: JSON.stringify({ new_quantity: quantity, remarks: "批量盘点调整" }) }); }
          catch (error) { feedback.textContent = `${row.dataset.sku}: ${showError(error)}`; break; }
        }
        await load();
      }
    });
    document.querySelector("#inventory-search-form").addEventListener("keydown", (event) => { if (event.key === "Enter" && event.target.matches("input")) { event.preventDefault(); document.querySelector("#inventory-search-form").requestSubmit(); } });
    load();
  }

})();
