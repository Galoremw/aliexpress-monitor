(() => {
  const root = document.querySelector("#listingWorkbench");
  if (!root) return;

  const $ = (selector) => document.querySelector(selector);
  const titleInput = $("#titleInput");
  const titleMeter = $("#titleMeter");
  const titleRuleMessage = $("#titleRuleMessage");
  const variantRows = $("#variantRows");
  const imageGallery = $("#imageGallery");
  const savedDrafts = $("#savedDrafts");
  let draftId = root.dataset.draftId ? Number(root.dataset.draftId) : null;
  let variants = [];
  let attributes = [];
  let images = [];
  let complianceTemplates = [];
  let responsiblePersonOptions = [];
  let activeComplianceTemplateId = null;
  let selectedResponsiblePersonOptionId = "";
  const complianceDirty = new Set();

  const cartons = [
    { name: "12号半纸箱", dims: [13, 8, 5], weight: 30 },
    { name: "10号半纸箱", dims: [17.5, 9.5, 5.75], weight: 50 },
    { name: "10号纸箱", dims: [18, 10, 12], weight: 50 },
    { name: "9号纸箱", dims: [20, 11, 14], weight: 65 },
    { name: "7号纸箱", dims: [23, 13, 16], weight: 95 },
  ];
  const roleLabels = {
    main_white: "1:1 白底主图",
    marketing: "3:4 营销场景图",
    gallery: "轮播附图",
  };

  function suggestPrice(cost) {
    return Math.round((Number(cost || 0) + 1.4) * 2.1 * 100) / 100;
  }

  function hasPunctuation(value) {
    return Array.from(value).some((character) => /\p{P}/u.test(character));
  }

  function reviewTitle() {
    const title = titleInput.value;
    const count = Array.from(title).length;
    const punctuation = hasPunctuation(title);
    titleMeter.textContent = `${count} / 115–128 字符`;
    const valid = count >= 115 && count <= 128 && !punctuation;
    titleMeter.classList.toggle("is-valid", valid);
    titleMeter.classList.toggle("is-invalid", title.length > 0 && !valid);
    titleRuleMessage.classList.toggle("is-invalid", title.length > 0 && !valid);
    if (punctuation) {
      titleRuleMessage.textContent = "检测到标点符号，请删除逗号、连字符、斜杠等标点";
    } else if (count < 115) {
      titleRuleMessage.textContent = `还需补充 ${115 - count} 个字符，达到最低长度`;
    } else if (count > 128) {
      titleRuleMessage.textContent = `标题超出上限 ${count - 128} 个字符`;
    } else {
      titleRuleMessage.textContent = "标题长度与标点规则均符合要求";
    }
  }

  function setSavedState(message, isError = false) {
    const target = $("#saveStatus");
    target.textContent = message;
    target.classList.toggle("is-error", isError);
  }

  function syncTbcWarning() {
    const content = [
      $("#sellingPoints").value,
      $("#desktopDescription").value,
      $("#mobileDescription").value,
    ].join("\n");
    $("#tbcWarning").hidden = !content.toUpperCase().includes("[TBC]");
  }

  function addAttribute(key = "", value = "") {
    attributes.push({ key, value });
    renderAttributes();
  }

  function renderAttributes() {
    const list = $("#attributesList");
    list.replaceChildren();
    attributes.forEach((item, index) => {
      const row = document.createElement("div");
      row.className = "attribute-row";
      row.innerHTML = `<input aria-label="属性名称" placeholder="属性名称（如材质）"><input aria-label="属性值" placeholder="属性值"><button class="icon-button" type="button" aria-label="删除属性">×</button>`;
      const [keyInput, valueInput, removeButton] = row.children;
      keyInput.value = item.key;
      valueInput.value = item.value;
      keyInput.addEventListener("input", () => { attributes[index].key = keyInput.value; });
      valueInput.addEventListener("input", () => { attributes[index].value = valueInput.value; });
      removeButton.addEventListener("click", () => {
        attributes.splice(index, 1);
        renderAttributes();
      });
      list.append(row);
    });
  }

  function addVariant(variant = {}) {
    variants.push({
      variant_name: "",
      sku_code: "",
      supply_cost: 0,
      suggested_price: null,
      price_manual: false,
      stock: 0,
      image_url: "",
      ...variant,
    });
    renderVariants();
  }

  function renderVariants() {
    variantRows.replaceChildren();
    $("#emptyVariants").hidden = variants.length > 0;
    variants.forEach((variant, index) => {
      const row = document.createElement("tr");
      row.dataset.index = String(index);
      row.innerHTML = `
        <td><input data-field="variant_name" aria-label="变体规格名" placeholder="红色 / 大号"></td>
        <td><input data-field="sku_code" aria-label="变体 SKU 编码" placeholder="SKU-RED-01"></td>
        <td><input data-field="supply_cost" aria-label="供货底价" type="number" min="0" step="0.01"></td>
        <td><input data-field="suggested_price" aria-label="建议售价" type="number" min="0" step="0.01"></td>
        <td><input data-field="stock" aria-label="库存数量" type="number" min="0" step="1"></td>
        <td><div class="variant-preview"></div><input data-field="image_url" aria-label="变体图片地址" placeholder="图片 URL"></td>
        <td><button class="icon-button" type="button" aria-label="删除变体">×</button></td>`;
      Object.entries(variant).forEach(([key, value]) => {
        const input = row.querySelector(`[data-field="${key}"]`);
        if (input && value !== null && value !== undefined) input.value = String(value);
      });
      const priceInput = row.querySelector('[data-field="suggested_price"]');
      const costInput = row.querySelector('[data-field="supply_cost"]');
      priceInput.dataset.edited = variant.price_manual ? "true" : "false";
      if (!variant.price_manual && variant.suggested_price === null) {
        priceInput.value = suggestPrice(variant.supply_cost).toFixed(2);
      }
      costInput.addEventListener("input", () => {
        if (priceInput.dataset.edited !== "true") {
          priceInput.value = suggestPrice(costInput.value).toFixed(2);
          variants[index].suggested_price = Number(priceInput.value);
        }
      });
      priceInput.addEventListener("input", () => {
        priceInput.dataset.edited = "true";
        variants[index].price_manual = true;
      });
      const imageInput = row.querySelector('[data-field="image_url"]');
      const preview = row.querySelector(".variant-preview");
      const updatePreview = () => {
        preview.replaceChildren();
        if (imageInput.value.trim()) {
          const image = document.createElement("img");
          image.src = imageInput.value.trim();
          image.alt = "变体图片预览";
          preview.append(image);
        } else {
          const placeholder = document.createElement("span");
          placeholder.textContent = "未关联";
          preview.append(placeholder);
        }
      };
      updatePreview();
      imageInput.addEventListener("input", updatePreview);
      row.querySelector(".icon-button").addEventListener("click", () => {
        variants.splice(index, 1);
        renderVariants();
      });
      variantRows.append(row);
    });
  }

  function renderImages() {
    imageGallery.replaceChildren();
    images.forEach((image, index) => {
      const card = document.createElement("article");
      card.className = "image-card";
      const preview = document.createElement("img");
      preview.src = image.url;
      preview.alt = `${roleLabels[image.role] || "商品图片"}预览`;
      preview.loading = "lazy";
      const meta = document.createElement("div");
      meta.className = "image-card-meta";
      const label = document.createElement("strong");
      label.textContent = roleLabels[image.role] || "轮播附图";
      const binding = document.createElement("span");
      binding.textContent = image.variant_sku ? `绑定 SKU ${image.variant_sku}` : `图片 ${index + 1} · 第 ${index + 1} 张`;
      meta.append(label, binding);
      const actions = document.createElement("div");
      actions.className = "image-card-actions";
      const up = document.createElement("button");
      up.className = "icon-button";
      up.type = "button";
      up.textContent = "上移";
      up.disabled = index === 0;
      up.addEventListener("click", () => moveImage(index, -1));
      const down = document.createElement("button");
      down.className = "icon-button";
      down.type = "button";
      down.textContent = "下移";
      down.disabled = index === images.length - 1;
      down.addEventListener("click", () => moveImage(index, 1));
      const remove = document.createElement("button");
      remove.className = "icon-button";
      remove.type = "button";
      remove.textContent = "删除";
      remove.addEventListener("click", () => {
        images.splice(index, 1);
        renderImages();
      });
      actions.append(up, down, remove);
      card.append(preview, meta, actions);
      imageGallery.append(card);
    });
  }

  function moveImage(index, delta) {
    const next = index + delta;
    if (next < 0 || next >= images.length) return;
    [images[index], images[next]] = [images[next], images[index]];
    renderImages();
  }

  function numOrNull(selector) {
    const value = $(selector).value;
    return value === "" ? null : Number(value);
  }

  const complianceTextFields = {
    hs_code: "#hsCode",
    customs_name_en: "#customsNameEn",
    customs_name_zh: "#customsNameZh",
    origin_country: "#originCountry",
    material: "#complianceMaterial",
  };
  const responsiblePersonFields = {
    name: "#rpName",
    organization: "#rpOrganization",
    address: "#rpAddress",
    postal_code: "#rpPostalCode",
    city: "#rpCity",
    country: "#rpCountry",
    email: "#rpEmail",
    phone: "#rpPhone",
  };
  const packageDimensionFields = {
    length_cm: "#complianceLengthCm",
    width_cm: "#complianceWidthCm",
    height_cm: "#complianceHeightCm",
  };

  function currentResponsiblePerson({ includeEmpty = false } = {}) {
    const person = {};
    for (const [key, selector] of Object.entries(responsiblePersonFields)) {
      const value = $(selector).value.trim();
      if (value || includeEmpty || complianceDirty.has(`eu_responsible_person.${key}`)) {
        person[key] = value || null;
      }
    }
    return person;
  }

  function compliancePayloadFromForm() {
    const compliance = {};
    for (const [key, selector] of Object.entries(complianceTextFields)) {
      const value = $(selector).value.trim();
      if (value || complianceDirty.has(key)) compliance[key] = value || null;
    }
    const optionId = $("#responsiblePersonOption").value;
    if (optionId || complianceDirty.has("eu_responsible_person_option_id")) {
      compliance.eu_responsible_person_option_id = optionId || null;
    }
    const person = currentResponsiblePerson();
    if (Object.keys(person).length) compliance.eu_responsible_person = person;
    const dimensions = {};
    for (const [key, selector] of Object.entries(packageDimensionFields)) {
      const value = numOrNull(selector);
      if (value !== null || complianceDirty.has(`package_dimensions.${key}`)) {
        dimensions[key] = value;
      }
    }
    if (Object.keys(dimensions).length) compliance.package_dimensions = dimensions;
    const mode = $("#weightAdjustmentMode").value;
    const weightValue = numOrNull("#weightAdjustmentValue") ?? 0;
    if (mode !== "none" || weightValue !== 0 || complianceDirty.has("weight_adjustment")) {
      compliance.weight_adjustment = { mode, value: weightValue };
    }
    return compliance;
  }

  function setComplianceForm(compliance = {}) {
    complianceDirty.clear();
    for (const [key, selector] of Object.entries(complianceTextFields)) {
      $(selector).value = compliance[key] ?? "";
    }
    selectedResponsiblePersonOptionId = compliance.eu_responsible_person_option_id || "";
    $("#responsiblePersonOption").value = selectedResponsiblePersonOptionId;
    const person = compliance.eu_responsible_person || {};
    for (const [key, selector] of Object.entries(responsiblePersonFields)) {
      $(selector).value = person[key] ?? "";
    }
    const dimensions = compliance.package_dimensions || {};
    for (const [key, selector] of Object.entries(packageDimensionFields)) {
      $(selector).value = dimensions[key] ?? "";
    }
    const rule = compliance.weight_adjustment || {};
    $("#weightAdjustmentMode").value = rule.mode || "none";
    $("#weightAdjustmentValue").value = rule.value ?? "";
  }

  function renderResponsiblePersonOptions(selectedId = selectedResponsiblePersonOptionId) {
    const select = $("#responsiblePersonOption");
    select.replaceChildren(new Option("Custom details", ""));
    for (const option of responsiblePersonOptions) {
      select.add(new Option(option.label, option.option_id));
    }
    select.value = selectedId || "";
  }

  function setResponsiblePersonOptions(options = [], selectedId = "") {
    responsiblePersonOptions = Array.isArray(options) ? options : [];
    renderResponsiblePersonOptions(selectedId || selectedResponsiblePersonOptionId);
  }

  function fillPersonFromOption(optionId) {
    const option = responsiblePersonOptions.find((item) => item.option_id === optionId);
    if (!option) return;
    for (const [key, selector] of Object.entries(responsiblePersonFields)) {
      $(selector).value = option.person?.[key] ?? "";
      complianceDirty.add(`eu_responsible_person.${key}`);
    }
    complianceDirty.add("eu_responsible_person_option_id");
  }

  async function loadComplianceTemplates({ applyDefaults = false } = {}) {
    const canApplyDefaults = applyDefaults
      && !draftId
      && Object.keys(compliancePayloadFromForm()).length === 0;
    const params = new URLSearchParams();
    if ($("#storeName").value.trim()) params.set("store_name", $("#storeName").value.trim());
    if ($("#categoryPath").value.trim()) params.set("category_path", $("#categoryPath").value.trim());
    try {
      const response = await fetch(`/api/erp/listing-drafts/compliance-templates?${params}`, { credentials: "include" });
      if (!response.ok) throw new Error("Could not load compliance templates");
      complianceTemplates = await response.json();
      const select = $("#complianceTemplate");
      select.replaceChildren(new Option("Use matching defaults", ""));
      for (const template of complianceTemplates) {
        const scope = [template.store_name, template.category_path].filter(Boolean).join(" · ");
        select.add(new Option(template.name || scope, String(template.id)));
      }
      let selected = complianceTemplates.find((template) => template.id === activeComplianceTemplateId);
      if (!selected && activeComplianceTemplateId) activeComplianceTemplateId = null;
      if (!selected && canApplyDefaults) selected = complianceTemplates[0];
      activeComplianceTemplateId = selected?.id ?? null;
      select.value = activeComplianceTemplateId ? String(activeComplianceTemplateId) : "";
      if (selected) {
        setResponsiblePersonOptions(selected.responsible_person_options, selectedResponsiblePersonOptionId);
        if (canApplyDefaults) setComplianceForm(selected.defaults || {});
      } else {
        setResponsiblePersonOptions([], selectedResponsiblePersonOptionId);
      }
    } catch (error) {
      setSavedState(error.message, true);
    }
  }

  function templateWritePayload() {
    const defaults = compliancePayloadFromForm();
    const storeName = $("#storeName").value.trim();
    const categoryPath = $("#categoryPath").value.trim();
    return {
      name: [storeName, categoryPath].filter(Boolean).join(" · ").slice(0, 128),
      store_name: storeName,
      category_path: categoryPath,
      defaults,
      responsible_person_options: responsiblePersonOptions,
      is_active: true,
    };
  }

  function payloadFromForm() {
    const rowVariants = [...variantRows.querySelectorAll("tr")].map((row) => {
      const get = (field) => row.querySelector(`[data-field="${field}"]`).value;
      return {
        variant_name: get("variant_name").trim(),
        sku_code: get("sku_code").trim(),
        supply_cost: Number(get("supply_cost") || 0),
        suggested_price: Number(get("suggested_price") || 0),
        price_manual: row.querySelector('[data-field="suggested_price"]').dataset.edited === "true",
        stock: Number(get("stock") || 0),
        image_url: get("image_url").trim(),
      };
    }).filter((variant) => variant.variant_name || variant.sku_code || variant.supply_cost || variant.price_manual || variant.stock || variant.image_url);
    const attributeValues = {};
    for (const item of attributes) {
      const key = item.key.trim();
      if (key) attributeValues[key] = item.value.trim();
    }
    return {
      platform: $("#platform").value,
      store_name: $("#storeName").value.trim(),
      title: titleInput.value.trim(),
      category_path: $("#categoryPath").value.trim(),
      ...(activeComplianceTemplateId ? { compliance_template_id: activeComplianceTemplateId } : {}),
      compliance: compliancePayloadFromForm(),
      attributes: attributeValues,
      variants: rowVariants,
      images: images.map((image, order) => ({ ...image, order })),
      packaging: {
        product_type: $("#productType").value,
        material: $("#material").value,
        length_cm: numOrNull("#lengthCm"),
        width_cm: numOrNull("#widthCm"),
        height_cm: numOrNull("#heightCm"),
        total_weight_kg: numOrNull("#totalWeightKg"),
        sliced_weight_g: numOrNull("#slicedWeightG"),
      },
      selling_points: $("#sellingPoints").value.split(/\r?\n/).map((point) => point.trim()).filter(Boolean),
      desktop_description: $("#desktopDescription").value,
      mobile_description: $("#mobileDescription").value,
      status: "DRAFT",
    };
  }

  function estimateLogistics() {
    const dims = [Number($("#lengthCm").value), Number($("#widthCm").value), Number($("#heightCm").value)];
    const target = $("#logisticsEstimate");
    if (dims.some((value) => !value || value <= 0)) {
      target.innerHTML = '<span class="estimate-icon">◇</span><span>填入商品尺寸后自动匹配纸箱，并估算装箱总重。</span>';
      return;
    }
    const matches = cartons.filter((carton) => {
      const rotations = [
        [dims[0], dims[1], dims[2]], [dims[0], dims[2], dims[1]],
        [dims[1], dims[0], dims[2]], [dims[1], dims[2], dims[0]],
        [dims[2], dims[0], dims[1]], [dims[2], dims[1], dims[0]],
      ];
      return rotations.some((orientation) => carton.dims.every((size, index) => size >= orientation[index]));
    }).sort((first, second) => first.dims.reduce((a, b) => a * b, 1) - second.dims.reduce((a, b) => a * b, 1));
    if (!matches.length) {
      target.innerHTML = '<span class="estimate-icon">!</span><span>现有纸箱没有合适尺寸，请人工确认包装方案。</span>';
      return;
    }
    const carton = matches[0];
    const enteredWeight = numOrNull("#totalWeightKg");
    const slicedWeight = numOrNull("#slicedWeightG");
    const baseGrams = enteredWeight !== null ? enteredWeight * 1000 : $("#productType").value === "printed_3d" ? slicedWeight : null;
    const gross = baseGrams === null ? null : Math.round((baseGrams + carton.weight + 5) * 100) / 100;
    const weightText = gross === null ? "重量待填写" : `预计装箱总重 ${(gross / 1000).toFixed(3)} kg（${baseGrams.toFixed(1)} g 商品 + ${carton.weight} g 箱重 + 5 g 缓冲）`;
    target.innerHTML = `<span class="estimate-icon">✓</span><span>匹配 <strong>${carton.name} ${carton.dims.join(" × ")} cm</strong> · ${weightText}</span>`;
  }

  function fillForm(draft) {
    draftId = draft.id;
    root.dataset.draftId = String(draft.id);
    activeComplianceTemplateId = draft.compliance_template_id || null;
    $("#platform").value = draft.platform || "aliexpress";
    $("#storeName").value = draft.store_name || "";
    titleInput.value = draft.title || "";
    $("#categoryPath").value = draft.category_path || "";
    attributes = Object.entries(draft.attributes || {}).map(([key, value]) => ({ key, value }));
    variants = draft.variants || [];
    if (!variants.length) variants = [{ variant_name: "", sku_code: "", supply_cost: 0, suggested_price: null, price_manual: false, stock: 0, image_url: "" }];
    images = (draft.images || []).map((image) => ({ ...image }));
    const packaging = draft.packaging || {};
    $("#productType").value = packaging.product_type || "ordinary";
    $("#material").value = packaging.material || "PLA";
    $("#lengthCm").value = packaging.length_cm ?? "";
    $("#widthCm").value = packaging.width_cm ?? "";
    $("#heightCm").value = packaging.height_cm ?? "";
    $("#totalWeightKg").value = packaging.total_weight_kg ?? "";
    $("#slicedWeightG").value = packaging.sliced_weight_g ?? "";
    setComplianceForm(draft.compliance || {});
    $("#sellingPoints").value = (draft.selling_points || []).join("\n");
    $("#desktopDescription").value = draft.desktop_description || "";
    $("#mobileDescription").value = draft.mobile_description || "";
    $("#draftName").textContent = draft.title || `商品草稿 #${draft.id}`;
    $("#draftStatus").textContent = "待发布草稿";
    $("#draftStatus").classList.add("is-saved");
    $("#draftUpdated").textContent = `最近保存：${new Date(draft.updated_at).toLocaleString("zh-CN")}`;
    renderAttributes();
    renderVariants();
    renderImages();
    reviewTitle();
    syncTbcWarning();
    estimateLogistics();
    setSavedState("草稿已保存");
  }

  async function loadDrafts() {
    try {
      const response = await fetch("/api/erp/listing-drafts", { credentials: "include" });
      if (!response.ok) throw new Error("读取草稿失败");
      const drafts = await response.json();
      savedDrafts.replaceChildren();
      if (!drafts.length) {
        const empty = document.createElement("p");
        empty.className = "sidebar-muted";
        empty.textContent = "还没有已保存的草稿。";
        savedDrafts.append(empty);
        return;
      }
      for (const draft of drafts) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `saved-draft-item${draft.id === draftId ? " is-current" : ""}`;
        const name = document.createElement("strong");
        name.textContent = draft.title || `未命名草稿 #${draft.id}`;
        const metadata = document.createElement("span");
        metadata.textContent = `${draft.platform === "managed" ? "全托管" : "速卖通"} · ${new Date(draft.updated_at).toLocaleDateString("zh-CN")}`;
        button.append(name, metadata);
        button.addEventListener("click", () => { location.href = `/product-edit/${draft.id}`; });
        savedDrafts.append(button);
      }
    } catch (error) {
      savedDrafts.textContent = error.message;
    }
  }

  async function saveDraft() {
    setSavedState("正在保存…");
    const method = draftId ? "PUT" : "POST";
    const url = draftId ? `/api/erp/listing-drafts/${draftId}` : "/api/erp/listing-drafts";
    try {
      const response = await fetch(url, {
        method,
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payloadFromForm()),
      });
      const result = await response.json();
      if (!response.ok) {
        const detail = typeof result.detail === "string" ? result.detail : "请检查输入内容后重试";
        throw new Error(detail);
      }
      fillForm(result);
      history.replaceState({}, "", `/product-edit/${result.id}`);
      await loadComplianceTemplates();
      await loadDrafts();
      $("#toast").textContent = "待发布草稿已保存";
      $("#toast").classList.add("visible");
      window.setTimeout(() => $("#toast").classList.remove("visible"), 2200);
    } catch (error) {
      setSavedState(`保存失败：${error.message}`, true);
    }
  }

  function resetWorkbench() {
    draftId = null;
    root.dataset.draftId = "";
    history.replaceState({}, "", "/product-edit");
    $("#platform").value = "aliexpress";
    $("#storeName").value = "";
    titleInput.value = "";
    $("#categoryPreset").value = "";
    $("#categoryPath").value = "";
    attributes = [];
    variants = [{ variant_name: "", sku_code: "", supply_cost: 0, suggested_price: null, price_manual: false, stock: 0, image_url: "" }];
    images = [];
    activeComplianceTemplateId = null;
    selectedResponsiblePersonOptionId = "";
    setResponsiblePersonOptions([]);
    setComplianceForm({});
    $("#productType").value = "ordinary";
    $("#material").value = "PLA";
    ["#lengthCm", "#widthCm", "#heightCm", "#totalWeightKg", "#slicedWeightG", "#sellingPoints", "#desktopDescription", "#mobileDescription"].forEach((selector) => { $(selector).value = ""; });
    $("#draftName").textContent = "新建商品草稿";
    $("#draftStatus").textContent = "待保存";
    $("#draftStatus").classList.remove("is-saved");
    $("#draftUpdated").textContent = "完善信息后保存，草稿会保留在本地数据库。";
    renderAttributes();
    renderVariants();
    renderImages();
    reviewTitle();
    syncTbcWarning();
    estimateLogistics();
    setSavedState("草稿尚未保存");
    loadComplianceTemplates({ applyDefaults: true });
    loadDrafts();
  }

  function addImageFromFields() {
    const url = $("#imageUrl").value.trim();
    if (!url) {
      $("#imageUrl").focus();
      return;
    }
    images.push({ url, role: $("#imageRole").value, order: images.length, variant_sku: $("#imageVariantSku").value.trim() });
    $("#imageUrl").value = "";
    $("#imageVariantSku").value = "";
    renderImages();
  }

  titleInput.addEventListener("input", reviewTitle);
  ["#sellingPoints", "#desktopDescription", "#mobileDescription"].forEach((selector) => $(selector).addEventListener("input", syncTbcWarning));
  ["#productType", "#lengthCm", "#widthCm", "#heightCm", "#totalWeightKg", "#slicedWeightG"].forEach((selector) => $(selector).addEventListener("input", estimateLogistics));
  $("#categoryPreset").addEventListener("change", (event) => {
    if (event.target.value) $("#categoryPath").value = event.target.value;
    loadComplianceTemplates({ applyDefaults: !draftId });
  });
  $("#storeName").addEventListener("change", () => loadComplianceTemplates({ applyDefaults: !draftId }));
  $("#categoryPath").addEventListener("change", () => loadComplianceTemplates({ applyDefaults: !draftId }));
  $("#complianceTemplate").addEventListener("change", (event) => {
    const template = complianceTemplates.find((item) => String(item.id) === event.target.value);
    activeComplianceTemplateId = template?.id ?? null;
    if (template) {
      setResponsiblePersonOptions(template.responsible_person_options || []);
      setComplianceForm(template.defaults || {});
      renderResponsiblePersonOptions(selectedResponsiblePersonOptionId);
    } else {
      setResponsiblePersonOptions([]);
    }
  });
  for (const [key, selector] of Object.entries(complianceTextFields)) {
    $(selector).addEventListener("input", () => complianceDirty.add(key));
  }
  $("#responsiblePersonOption").addEventListener("change", (event) => {
    selectedResponsiblePersonOptionId = event.target.value;
    complianceDirty.add("eu_responsible_person_option_id");
    if (selectedResponsiblePersonOptionId) fillPersonFromOption(selectedResponsiblePersonOptionId);
  });
  for (const [key, selector] of Object.entries(responsiblePersonFields)) {
    $(selector).addEventListener("input", () => complianceDirty.add(`eu_responsible_person.${key}`));
  }
  for (const [key, selector] of Object.entries(packageDimensionFields)) {
    $(selector).addEventListener("input", () => complianceDirty.add(`package_dimensions.${key}`));
  }
  $("#weightAdjustmentMode").addEventListener("change", () => complianceDirty.add("weight_adjustment"));
  $("#weightAdjustmentValue").addEventListener("input", () => complianceDirty.add("weight_adjustment"));
  $("#addResponsibleOption").addEventListener("click", () => {
    const label = $("#responsibleOptionLabel").value.trim();
    const person = currentResponsiblePerson({ includeEmpty: true });
    if (!label || !Object.values(person).some(Boolean)) {
      setSavedState("Enter an option label and at least one responsible person detail.", true);
      return;
    }
    const option = { option_id: `rp-${Date.now()}`, label, person };
    responsiblePersonOptions.push(option);
    selectedResponsiblePersonOptionId = option.option_id;
    renderResponsiblePersonOptions(selectedResponsiblePersonOptionId);
    complianceDirty.add("eu_responsible_person_option_id");
    $("#responsibleOptionLabel").value = "";
  });
  $("#saveComplianceTemplate").addEventListener("click", async () => {
    const body = templateWritePayload();
    if (!body.store_name && !body.category_path) {
      setSavedState("Enter a shop or category before saving a compliance template.", true);
      return;
    }
    const method = activeComplianceTemplateId ? "PUT" : "POST";
    const url = activeComplianceTemplateId
      ? `/api/erp/listing-drafts/compliance-templates/${activeComplianceTemplateId}`
      : "/api/erp/listing-drafts/compliance-templates";
    try {
      const response = await fetch(url, {
        method,
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "Could not save compliance template");
      activeComplianceTemplateId = result.id;
      await loadComplianceTemplates();
      $("#complianceTemplate").value = String(result.id);
      setSavedState("Compliance template saved.");
    } catch (error) {
      setSavedState(error.message, true);
    }
  });
  $("#addAttributeButton").addEventListener("click", () => addAttribute());
  $("#addVariantButton").addEventListener("click", () => addVariant());
  $("#addImageButton").addEventListener("click", addImageFromFields);
  $("#imageUrl").addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); addImageFromFields(); } });
  $("#applyBulkPrice").addEventListener("click", () => {
    const value = numOrNull("#bulkPrice");
    if (value === null) return;
    variantRows.querySelectorAll('[data-field="suggested_price"]').forEach((input) => {
      input.value = value.toFixed(2);
      input.dataset.edited = "true";
    });
  });
  $("#applyBulkStock").addEventListener("click", () => {
    const value = numOrNull("#bulkStock");
    if (value === null) return;
    variantRows.querySelectorAll('[data-field="stock"]').forEach((input) => { input.value = String(Math.trunc(value)); });
  });
  $("#saveDraftButton").addEventListener("click", saveDraft);
  $("#saveDraftBottom").addEventListener("click", saveDraft);
  $("#newDraftButton").addEventListener("click", resetWorkbench);
  $("#refreshDraftsButton").addEventListener("click", loadDrafts);
  $("#pushPlatformButton").addEventListener("click", () => pushTo("platform-draft"));
  $("#pushDianxiaomiButton").addEventListener("click", () => pushTo("dianxiaomi-collection"));

  async function pushTo(target) {
    if (!draftId) {
      setSavedState("请先保存草稿，再使用推送接口。", true);
      return;
    }
    try {
      const response = await fetch(`/api/erp/listing-drafts/${draftId}/push/${target}`, { method: "POST", credentials: "include" });
      const result = await response.json();
      setSavedState(result.message || "推送接口尚未连接。", true);
    } catch (error) {
      setSavedState(`推送失败：${error.message}`, true);
    }
  }

  async function initialize() {
    renderVariants();
    reviewTitle();
    estimateLogistics();
    syncTbcWarning();
    if (draftId) {
      try {
        const response = await fetch(`/api/erp/listing-drafts/${draftId}`, { credentials: "include" });
        if (!response.ok) throw new Error("找不到这个草稿");
        fillForm(await response.json());
      } catch (error) {
        setSavedState(error.message, true);
      }
    } else {
      addVariant();
    }
    await loadComplianceTemplates({ applyDefaults: !draftId });
    await loadDrafts();
  }

  initialize();
})();
