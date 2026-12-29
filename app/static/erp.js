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

  const inventoryRows = [...document.querySelectorAll("[data-stock-row]")];
  if (inventoryRows.length || document.querySelector(".inventory-tabs")) {
    const tabs = [...document.querySelectorAll(".inventory-tab")];
    const isUrgent = (row) => Number(row.dataset.available) <= Number(row.dataset.threshold);
    const matches = (row, filter) => {
      if (filter === "selling") return Number(row.dataset.available) > 0;
      if (filter === "urgent") return isUrgent(row);
      if (filter === "incoming") return Number(row.dataset.incoming) > 0;
      return true;
    };
    const updateCounts = () => {
      const counts = {
        all: inventoryRows.length,
        selling: inventoryRows.filter((row) => matches(row, "selling")).length,
        urgent: inventoryRows.filter((row) => matches(row, "urgent")).length,
        incoming: inventoryRows.filter((row) => matches(row, "incoming")).length,
      };
      Object.entries(counts).forEach(([key, value]) => {
        const element = document.querySelector(`[data-count="${key}"]`);
        if (element) element.textContent = String(value);
      });
    };
    const applyFilter = (filter) => {
      inventoryRows.forEach((row) => { row.hidden = !matches(row, filter); });
      tabs.forEach((tab) => {
        const active = tab.dataset.filter === filter;
        tab.classList.toggle("active", active);
        tab.setAttribute("aria-selected", String(active));
      });
    };
    tabs.forEach((tab) => tab.addEventListener("click", () => applyFilter(tab.dataset.filter)));
    updateCounts();

    const feedback = document.querySelector("#inventory-feedback");
    const countModal = document.querySelector("#count-modal");
    const countForm = document.querySelector("#count-form");
    const closeCount = () => countModal?.close();
    document.querySelectorAll("[data-close-count]").forEach((button) => button.addEventListener("click", closeCount));
    document.querySelectorAll("[data-count-button]").forEach((button) => button.addEventListener("click", () => {
      document.querySelector("#count-stock-id").value = button.dataset.stockId;
      document.querySelector("#count-sku").textContent = button.dataset.sku;
      const row = button.closest("tr");
      document.querySelector("#count-quantity").value = row.querySelector("[data-stock-on-hand]").textContent.trim();
      document.querySelector("#count-reason").value = "清点差异";
      document.querySelector("#count-detail").value = "";
      document.querySelector("#count-error").textContent = "";
      countModal.showModal();
      document.querySelector("#count-quantity").focus();
    }));
    countForm?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const stockId = document.querySelector("#count-stock-id").value;
      const quantity = Number(document.querySelector("#count-quantity").value);
      const reason = document.querySelector("#count-reason").value;
      const detail = document.querySelector("#count-detail").value.trim();
      const remarks = `${reason}${detail ? `：${detail}` : ""}`;
      const errorElement = document.querySelector("#count-error");
      if (!Number.isInteger(quantity) || quantity < 0) {
        errorElement.textContent = "请输入不小于 0 的整数。";
        return;
      }
      try {
        const stock = await api(`/api/erp/stocks/${stockId}/quick-adjust`, {
          method: "POST", body: JSON.stringify({ new_quantity: quantity, remarks }),
        });
        const row = document.querySelector(`[data-stock-row] [data-count-button][data-stock-id="${CSS.escape(stockId)}"]`)?.closest("tr");
        if (row) updateStockRow(row, stock);
        updateCounts();
        feedback.textContent = `${stock.sku} 盘点已记账`;
        closeCount();
      } catch (error) {
        errorElement.textContent = showError(error);
      }
    });

    document.querySelectorAll("[data-location-button]").forEach((button) => button.addEventListener("click", async () => {
      const previous = button.textContent.trim() === "设置货架位" ? "" : button.textContent.trim();
      const location = window.prompt("输入货架位编码", previous);
      if (location === null) return;
      try {
        const stock = await api(`/api/erp/stocks/${button.dataset.stockId}/location`, {
          method: "POST", body: JSON.stringify({ location }),
        });
        button.textContent = stock.location || "设置货架位";
        feedback.textContent = `${stock.sku} 货架位已更新`;
      } catch (error) {
        feedback.textContent = showError(error);
      }
    }));

    const drawer = document.querySelector("#ledger-drawer");
    const backdrop = document.querySelector("#drawer-backdrop");
    const closeDrawer = () => {
      drawer.classList.remove("open");
      drawer.setAttribute("aria-hidden", "true");
      backdrop.hidden = true;
    };
    document.querySelector("#close-drawer")?.addEventListener("click", closeDrawer);
    backdrop?.addEventListener("click", closeDrawer);
    document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeDrawer(); });
    document.querySelectorAll("[data-ledger-button]").forEach((button) => button.addEventListener("click", async () => {
      drawer.classList.add("open");
      drawer.setAttribute("aria-hidden", "false");
      backdrop.hidden = false;
      document.querySelector("#ledger-sku").textContent = button.dataset.sku;
      const content = document.querySelector("#ledger-content");
      content.innerHTML = '<p class="erp-empty">正在读取流水…</p>';
      try {
        const result = await api(`/api/erp/stocks/${button.dataset.stockId}/transactions`);
        content.innerHTML = result.transactions.length ? result.transactions.map((transaction) => {
          const date = new Date(transaction.created_at).toLocaleString("zh-CN", { hour12: false });
          const delta = Number(transaction.quantity_change);
          return `<article class="ledger-entry"><div class="ledger-entry-top"><strong>${escapeHtml(transaction.transaction_type === "COUNT_ADJUSTMENT" ? "快捷盘点" : transaction.transaction_type)}</strong><b class="ledger-delta ${delta < 0 ? "negative" : ""}">${delta > 0 ? "+" : ""}${delta}</b></div><p>${escapeHtml(transaction.remarks)}</p><small>${transaction.quantity_before} → ${transaction.quantity_after} · ${escapeHtml(date)}</small></article>`;
        }).join("") : '<p class="erp-empty">暂无出入库流水。</p>';
      } catch (error) {
        content.innerHTML = `<p class="form-error">${escapeHtml(showError(error))}</p>`;
      }
    }));
  }

  function updateStockRow(row, stock) {
    row.querySelector("[data-stock-on-hand]").textContent = String(stock.on_hand);
    row.querySelector("[data-stock-reserved]").textContent = String(stock.reserved);
    row.querySelector("[data-stock-available]").textContent = String(stock.available);
    row.querySelector("[data-stock-incoming]").textContent = String(stock.incoming);
    row.dataset.available = String(stock.available);
    row.dataset.incoming = String(stock.incoming);
    const available = row.querySelector(".stock-available");
    available.classList.toggle("urgent", stock.available <= stock.reorder_threshold);
  }
})();
