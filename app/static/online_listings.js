(() => {
  const root = document.querySelector("#onlineListings");
  if (!root) return;

  const rows = document.querySelector("#listingRows");
  const search = document.querySelector("#listingSearch");
  const fulfillment = document.querySelector("#fulfillmentFilter");
  const category = document.querySelector("#categoryFilter");
  const pageSize = 25;
  const state = { store: "", status: "", keyword: "", fulfillment: "", category: "", page: 1, total: 0 };
  const statusLabels = {
    SELLING: "销售中",
    PENDING: "待上架",
    AUDITING: "审核中",
    REJECTED: "审核不通过",
    DELISTED: "已下架",
  };

  const escapeText = (value) => String(value ?? "");
  const formatPrice = (value) => {
    const raw = typeof value === "string" ? value.match(/-?\d+(?:\.\d+)?/)?.[0] : value;
    const amount = Number(raw || 0);
    return Number.isFinite(amount) ? amount.toFixed(2) : "0.00";
  };

  function updateSummary(summary) {
    Object.entries(summary || {}).forEach(([key, value]) => {
      const target = document.querySelector(`[data-listing-summary="${key}"]`);
      if (target) target.textContent = Number(value || 0).toLocaleString("zh-CN");
    });
  }

  function updateCategories(categories) {
    const selected = category.value;
    category.replaceChildren(new Option("????", ""));
    (categories || []).forEach((name) => category.add(new Option(name, name)));
    category.value = (categories || []).includes(selected) ? selected : "";
  }

  function makeCell(className, text) {
    const cell = document.createElement("div");
    cell.className = className;
    cell.textContent = text;
    return cell;
  }

  function renderListing(listing) {
    const article = document.createElement("article");
    article.className = "online-table online-listing-row";

    const checkboxCell = document.createElement("div");
    checkboxCell.className = "check-cell";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.setAttribute("aria-label", `选择商品 ${escapeText(listing.title)}`);
    checkboxCell.append(checkbox);
    article.append(checkboxCell);

    const productCell = document.createElement("div");
    productCell.className = "listing-product-cell";
    const image = document.createElement("img");
    image.className = "listing-thumb";
    image.referrerPolicy = "no-referrer";
    image.src = listing.image_url || "https://placehold.co/72x72/f1f4f2/587267?text=ITEM";
    image.alt = "";
    image.loading = "lazy";
    image.addEventListener("error", () => { image.hidden = true; }, { once: true });
    const productCopy = document.createElement("div");
    productCopy.className = "listing-product-copy";
    const title = document.createElement("a");
    title.className = "listing-title";
    title.href = `https://www.aliexpress.com/item/${encodeURIComponent(listing.product_id)}.html`;
    title.target = "_blank";
    title.rel = "noreferrer";
    title.textContent = escapeText(listing.title);
    const productId = document.createElement("span");
    productId.className = "listing-product-id";
    productId.textContent = `产品ID：${escapeText(listing.product_id)}`;
    const badge = document.createElement("span");
    badge.className = `listing-status-badge status-${String(listing.status).toLowerCase()}`;
    badge.textContent = statusLabels[listing.status] || listing.status;
    productCopy.append(title, productId, badge);
    productCell.append(image, productCopy);
    article.append(productCell);

    article.append(makeCell("listing-store-cell", escapeText(listing.store_name)));
    article.append(makeCell("listing-category-cell", escapeText(listing.category_name || "—")));
    const fulfillmentLabel = listing.fulfillment_type === "FULL_MANAGED" ? "全托管" : listing.fulfillment_type;
    const fulfillmentCell = makeCell("listing-fulfillment-cell", escapeText(fulfillmentLabel));
    fulfillmentCell.classList.add(listing.fulfillment_type === "FULL_MANAGED" ? "is-domestic" : "is-overseas");
    article.append(fulfillmentCell);

    const variantsCell = document.createElement("div");
    variantsCell.className = "listing-variants-cell";
    const pricesCell = document.createElement("div");
    pricesCell.className = "listing-prices-cell";
    const stockCell = document.createElement("div");
    stockCell.className = "listing-stock-cell";
    const variants = Array.isArray(listing.variants) ? listing.variants : [];
    variants.forEach((variant) => {
      const sku = document.createElement("span");
      sku.className = "listing-variant-line";
      sku.textContent = escapeText(variant.sku || variant.sku_code || "—");
      variantsCell.append(sku);
      const price = document.createElement("span");
      price.className = "listing-variant-line listing-price";
      price.textContent = formatPrice(variant.price ?? variant.supply_price);
      pricesCell.append(price);
      const stock = document.createElement("span");
      stock.className = "listing-variant-line listing-stock";
      stock.textContent = escapeText(variant.stock ?? 0);
      stockCell.append(stock);
    });
    article.append(variantsCell, pricesCell, stockCell);

    const actionCell = document.createElement("div");
    actionCell.className = "listing-action-cell";
    const detailButton = document.createElement("button");
    detailButton.className = "listing-more-button";
    detailButton.type = "button";
    detailButton.textContent = "详情";
    detailButton.title = "查看商品状态和SKU信息";
    detailButton.addEventListener("click", () => {
      const details = variants.map((variant) => `${variant.sku || variant.sku_code}: ¥${formatPrice(variant.price ?? variant.supply_price)} · 库存 ${variant.stock}`).join("\n");
      window.alert(`${listing.title}\n产品ID：${listing.product_id}\n${statusLabels[listing.status] || listing.status}\n\n${details}`);
    });
    actionCell.append(detailButton);
    article.append(actionCell);
    return article;
  }

  function updateCounts(counts) {
    const sum = Object.values(counts).reduce((total, value) => total + Number(value || 0), 0);
    document.querySelector('[data-count="ALL"]').textContent = sum;
    Object.entries(counts).forEach(([status, count]) => {
      const badge = document.querySelector(`[data-count="${status}"]`);
      if (badge) badge.textContent = count;
    });
  }

  async function loadListings() {
    rows.replaceChildren();
    const loading = document.createElement("div");
    loading.className = "listing-loading";
    loading.innerHTML = '<span class="listing-spinner"></span>正在加载在线商品…';
    rows.append(loading);
    const params = new URLSearchParams({ page: String(state.page), page_size: String(pageSize) });
    if (state.store) params.set("store", state.store);
    if (state.status) params.set("status", state.status);
    if (state.keyword) params.set("keyword", state.keyword);
    if (state.fulfillment) params.set("fulfillment_type", state.fulfillment);
    if (state.category) params.set("category", state.category);
    try {
      const response = await fetch(`/api/erp/online-listings?${params}`, { credentials: "include" });
      if (!response.ok) throw new Error(`加载失败 (${response.status})`);
      const result = await response.json();
      rows.replaceChildren();
      result.items.forEach((listing) => rows.append(renderListing(listing)));
      if (!result.items.length) {
        const empty = document.createElement("div");
        empty.className = "listing-empty";
        empty.textContent = "没有找到符合条件的商品";
        rows.append(empty);
      }
      updateCounts(result.status_counts);
      updateSummary(result.summary);
      updateCategories(result.categories);
      state.total = result.total;
      document.querySelector("#resultTotal").textContent = result.total;
      const pages = Math.max(1, Math.ceil(result.total / pageSize));
      document.querySelector("#pageNumber").textContent = `${state.page} / ${pages}`;
      document.querySelector("#pageSummary").textContent = result.total
        ? `显示 ${(state.page - 1) * pageSize + 1}–${Math.min(state.page * pageSize, result.total)} 件商品，共 ${result.total} 件`
        : "显示 0 件商品";
      document.querySelector("#previousPage").disabled = state.page <= 1;
      document.querySelector("#nextPage").disabled = state.page >= pages;
      document.querySelector("#selectAllListings").checked = false;
    } catch (error) {
      rows.replaceChildren();
      const message = document.createElement("div");
      message.className = "listing-empty is-error";
      message.textContent = error.message || "在线商品加载失败，请刷新重试";
      rows.append(message);
    }
  }

  document.querySelectorAll(".store-tab").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelector(".store-tab.is-active")?.classList.remove("is-active");
      button.classList.add("is-active");
      state.store = button.dataset.store;
      root.classList.toggle("has-store-filter", Boolean(state.store));
      state.page = 1;
      loadListings();
    });
  });
  document.querySelectorAll(".status-tab").forEach((button) => {
    button.addEventListener("click", () => {
      const activeButton = document.querySelector(".status-tab.is-active");
      activeButton?.classList.remove("is-active");
      activeButton?.setAttribute("aria-selected", "false");
      button.classList.add("is-active");
      button.setAttribute("aria-selected", "true");
      state.status = button.dataset.status;
      state.page = 1;
      loadListings();
    });
  });
  let searchTimer;
  search.addEventListener("input", () => {
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => {
      state.keyword = search.value.trim();
      state.page = 1;
      loadListings();
    }, 180);
  });
  fulfillment.addEventListener("change", () => {
    state.fulfillment = fulfillment.value;
    state.page = 1;
    loadListings();
  });
  category.addEventListener("change", () => {
    state.category = category.value;
    state.page = 1;
    loadListings();
  });
  document.querySelector("#previousPage").addEventListener("click", () => {
    if (state.page > 1) { state.page -= 1; loadListings(); }
  });
  document.querySelector("#nextPage").addEventListener("click", () => {
    if (state.page < Math.ceil(state.total / pageSize)) { state.page += 1; loadListings(); }
  });
  document.querySelector("#selectAllListings").addEventListener("change", (event) => {
    rows.querySelectorAll('input[type="checkbox"]').forEach((checkbox) => { checkbox.checked = event.currentTarget.checked; });
  });

  loadListings();
})();
