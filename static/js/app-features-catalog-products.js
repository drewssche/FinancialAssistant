(() => {
  const { state, el, core } = window.App;
  const media = () => window.App.getRuntimeModule?.("catalog-media") || {};
  const catalog = () => window.App.getRuntimeModule?.("item-catalog") || {};
  const details = () => window.App.getRuntimeModule?.("catalog-product-details") || {};
  const operations = () => window.App.getRuntimeModule?.("operations") || {};
  const pickers = () => window.App.getRuntimeModule?.("picker-utils") || {};
  const CACHE_TTL_MS = 20000;
  let requestController = null;
  let searchTimer = null;
  let bound = false;
  let editorProduct = null;
  let editorRequest = 0;
  let editorReturnFocus = null;
  let tableColumns = null;
  const sorting = window.App.getRuntimeModule("table-sort");
  const sortColumns = [null,
    { key: "name" },
    { key: "brand", value: (p) => brandMeta(p).name },
    { key: "category", value: (p) => categoryMeta(p).name },
    { key: "sources_count", type: "number" },
    { key: "min_unit_price", type: "number", hint: "По минимальной цене среди источников" },
    { key: "last_used_at", type: "date" },
  ];

  function esc(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function asId(value) {
    const id = Number(value || 0);
    return Number.isInteger(id) && id > 0 ? id : null;
  }

  function renderLastUsed(value) {
    if (!value) return "—";
    const formatted = core.formatDateTimeRu(value);
    const [date, time] = formatted.split(", ");
    return `<time datetime="${esc(value)}">${esc(date)}${time ? `<span class="muted-small">${esc(time)}</span>` : ""}</time>`;
  }

  function openProductUsage(product) {
    if (!product) return;
    core.runAction({
      errorPrefix: "Не удалось открыть операции товара",
      action: () => window.App.getRuntimeModule?.("usage")?.openUsageModal?.("catalog_product", product.id, product.name),
    });
  }

  function normalizeOffer(raw = {}, product = {}) {
    const sourceName = String(raw.source_name || raw.shop_name || "").trim();
    return {
      ...raw,
      id: asId(raw.id || raw.template_id),
      template_id: asId(raw.template_id || raw.id),
      product_id: asId(raw.product_id || product.id),
      name: String(raw.name || raw.offer_name || product.name || "").trim(),
      source_id: asId(raw.source_id),
      source_name: sourceName,
      shop_name: sourceName,
      source_image_id: asId(raw.source_image_id),
      image_id: asId(raw.image_id || raw.item_image_id || product.image_id),
      latest_unit_price: raw.latest_unit_price == null ? null : Number(raw.latest_unit_price),
      latest_price_date: raw.latest_price_date || null,
      use_count: Number(raw.use_count || 0),
      last_used_at: raw.last_used_at || null,
      last_category_id: asId(raw.last_category_id || raw.category_id || product.category_id),
      brand_id: asId(raw.brand_id || product.brand_id),
      brand_name: raw.brand_name || product.brand_name || null,
      brand_accent_color: raw.brand_accent_color || product.brand_accent_color || null,
      brand_image_id: asId(raw.brand_image_id || product.brand_image_id),
    };
  }

  function normalizeProduct(raw = {}) {
    const offers = (Array.isArray(raw.offers) ? raw.offers : (raw.item_templates || []))
      .map((offer) => normalizeOffer(offer, raw))
      .filter((offer) => offer.id);
    const prices = offers.map((offer) => Number(offer.latest_unit_price)).filter((value) => value > 0);
    const latestOffer = offers.slice().sort((left, right) => (
      String(right.last_used_at || right.latest_price_date || "").localeCompare(String(left.last_used_at || left.latest_price_date || ""))
    ))[0] || null;
    return {
      ...raw,
      id: asId(raw.id || raw.product_id),
      name: String(raw.name || raw.product_name || "").trim(),
      image_id: asId(raw.image_id || raw.product_image_id),
      brand_id: asId(raw.brand_id),
      brand_name: raw.brand_name || null,
      brand_accent_color: raw.brand_accent_color || raw.accent_color || null,
      brand_image_id: asId(raw.brand_image_id),
      category_id: asId(raw.category_id || raw.last_category_id),
      category_name: raw.category_name || raw.last_category_name || null,
      category_icon: raw.category_icon || null,
      category_accent_color: raw.category_accent_color || raw.group_accent_color || null,
      offers,
      offers_count: Number(raw.offers_count ?? raw.offer_count ?? offers.length),
      sources_count: Number(raw.sources_count ?? new Set(offers.map((offer) => offer.source_id || offer.source_name.toLowerCase())).size),
      use_count: Number(raw.use_count || offers.reduce((sum, offer) => sum + Number(offer.use_count || 0), 0)),
      last_used_at: raw.last_used_at || latestOffer?.last_used_at || null,
      min_unit_price: raw.min_unit_price == null ? (prices.length ? Math.min(...prices) : null) : Number(raw.min_unit_price),
      max_unit_price: raw.max_unit_price == null ? (prices.length ? Math.max(...prices) : null) : Number(raw.max_unit_price),
      latest_price_date: raw.latest_price_date || latestOffer?.latest_price_date || null,
    };
  }

  function categoryMeta(product) {
    return (state.categories || []).find((item) => Number(item.id) === Number(product.category_id)) || {
      name: product.category_name || "Без категории",
      icon: product.category_icon || null,
      group_accent_color: product.category_accent_color || null,
    };
  }

  function brandMeta(product) {
    return (state.itemBrands || []).find((item) => Number(item.id) === Number(product.brand_id)) || {
      name: product.brand_name || "",
      accent_color: product.brand_accent_color || null,
      image_id: product.brand_image_id || null,
    };
  }

  function renderBrand(product) {
    const brand = brandMeta(product);
    if (!brand?.name) return "<span class='muted-small'>Без бренда</span>";
    const renderer = window.App.getRuntimeModule?.("item-brands")?.renderBrandChip;
    return typeof renderer === "function" ? renderer(brand) : esc(brand.name);
  }

  function renderCategory(product) {
    const category = categoryMeta(product);
    if (!product.category_id && !product.category_name) return "<span class='muted-small'>Без категории</span>";
    return core.renderCategoryChip?.({
      name: category.name || product.category_name || "Категория",
      icon: category.icon || category.group_icon || product.category_icon || null,
      accent_color: category.group_accent_color || category.accent_color || product.category_accent_color || null,
    }, "") || esc(category.name || product.category_name || "Категория");
  }

  function formatPriceRange(product) {
    const min = Number(product.min_unit_price || 0);
    const max = Number(product.max_unit_price || 0);
    if (!(min > 0) && !(max > 0)) return "—";
    if (!(max > 0) || Math.abs(min - max) < 0.000001) return core.formatMoney(min || max);
    return `${core.formatMoney(min)} – ${core.formatMoney(max)}`;
  }

  function productOfferSummary(product) {
    const labels = (product?.offers || []).map((offer) => {
      const source = String(offer.source_name || offer.shop_name || "").trim() || "Без источника";
      const price = Number(offer.latest_unit_price || 0);
      return price > 0 ? `${source} · ${core.formatMoney(price)}` : source;
    });
    return Array.from(new Set(labels)).join("; ") || "Без источника";
  }

  function renderOffer(product, offer) {
    const templateId = Number(offer.template_id || offer.id || 0);
    const source = offer.source_name || "Без источника";
    const image = media().renderThumb?.(offer.source_image_id, {
      kind: "source", size: "chip", alt: source, fallback: source.slice(0, 1),
    }) || "";
    return `
      <tr class="catalog-product-offer-row" data-catalog-product-offer-id="${templateId}" data-catalog-product-parent-id="${product.id}">
        <td></td>
        <td data-label="Предложение"><span class="catalog-product-tree-guide" aria-hidden="true">↳</span><span title="${esc(offer.name)}">${esc(offer.name)}</span></td>
        <td data-label="Источник"><span class="catalog-product-source-cell">${image}<span>${esc(source)}</span></span></td>
        <td data-label="Цена"><strong>${Number(offer.latest_unit_price || 0) > 0 ? core.formatMoney(offer.latest_unit_price) : "—"}</strong></td>
        <td data-label="Дата">${offer.latest_price_date ? esc(core.formatDateRu(offer.latest_price_date)) : "—"}</td>
        <td data-label="Покупок">${Number(offer.use_count || 0)}</td>
        <td colspan="2" class="catalog-product-offer-actions">
          <button class="btn btn-secondary btn-xs" type="button" data-open-catalog-product="${product.id}" data-open-product-tab="offers" data-open-product-offer="${templateId}">Открыть</button>
        </td>
      </tr>`;
  }

  function renderProduct(product) {
    const expanded = state.catalogProductExpandedIds.has(Number(product.id));
    const selected = state.selectedCatalogProductIds.has(Number(product.id));
    const thumb = media().renderThumb?.(product.image_id, {
      kind: "item", size: "row", alt: product.name, fallback: product.name.slice(0, 1),
    }) || "";
    const offerRows = expanded ? product.offers.map((offer) => renderOffer(product, offer)).join("") : "";
    return `
      <tr class="catalog-product-row ${expanded ? "is-expanded" : ""}" data-catalog-product-id="${product.id}">
        <td><input type="checkbox" data-select-catalog-product-id="${product.id}" ${selected ? "checked" : ""} aria-label="Выбрать ${esc(product.name)}" /></td>
        <td data-label="Товар">
          <button class="catalog-product-expand-btn" type="button" data-toggle-catalog-product="${product.id}" aria-expanded="${expanded}" aria-label="${expanded ? "Свернуть" : "Развернуть"} предложения">⌄</button>
          <button class="catalog-product-name-btn" type="button" data-open-catalog-product="${product.id}" title="Открыть карточку ${esc(product.name)}">${thumb}<span>${esc(product.name)}</span></button>
        </td>
        <td data-label="Бренд">${renderBrand(product)}</td>
        <td data-label="Категория">${renderCategory(product)}</td>
        <td data-label="Источники"><strong>${product.sources_count}</strong><span class="muted-small"> · ${product.offers_count} предл.</span></td>
        <td data-label="Цена"><strong>${formatPriceRange(product)}</strong></td>
        <td data-label="Последняя покупка" class="catalog-product-last-used">${renderLastUsed(product.last_used_at)}</td>
        <td data-label="Фасовка" class="catalog-product-row-actions"><span class="muted-small">${esc(window.App.measurements.summary(product))}</span></td>
      </tr>${offerRows}`;
  }

  function renderKpis() {
    if (!el.catalogProductsKpiGrid) return;
    const products = state.catalogProducts || [];
    const offers = products.reduce((sum, product) => sum + Number(product.offers_count || 0), 0);
    const sources = new Set(products.flatMap((product) => product.offers.map((offer) => offer.source_id || offer.source_name.toLowerCase())).filter(Boolean));
    el.catalogProductsKpiGrid.innerHTML = `
      <article class="analytics-kpi-card analytics-kpi-neutral"><div class="muted-small">Товаров</div><strong>${Number(state.catalogProductsTotal || products.length)}</strong></article>
      <article class="analytics-kpi-card analytics-kpi-positive"><div class="muted-small">Предложений</div><strong>${offers}</strong></article>
      <article class="analytics-kpi-card analytics-kpi-neutral"><div class="muted-small">Источников</div><strong>${sources.size}</strong></article>
      <article class="analytics-kpi-card ${state.catalogProductMergeCandidatesTotal ? "analytics-kpi-neutral" : "analytics-kpi-positive"}"><div class="muted-small">Возможных дублей</div><strong>${state.catalogProductMergeCandidatesTotal}</strong></article>`;
  }

  function syncSelection() {
    const visibleIds = new Set((state.catalogProducts || []).map((product) => Number(product.id)));
    for (const id of Array.from(state.selectedCatalogProductIds)) {
      if (!visibleIds.has(Number(id))) state.selectedCatalogProductIds.delete(id);
    }
    const count = state.selectedCatalogProductIds.size;
    el.catalogProductsBulkBar?.classList.toggle("hidden", count < 2);
    if (el.catalogProductsSelectedCount) el.catalogProductsSelectedCount.textContent = `Выбрано: ${count}`;
    if (el.mergeCatalogProductsBtn) el.mergeCatalogProductsBtn.disabled = count < 2;
    if (el.catalogProductsSelectAll) {
      el.catalogProductsSelectAll.checked = Boolean(visibleIds.size) && count === visibleIds.size;
      el.catalogProductsSelectAll.indeterminate = count > 0 && count < visibleIds.size;
    }
  }

  function render() {
    tableColumns?.apply();
    if (!el.catalogProductsBody) return;
    sorting.bind(el.catalogProductsBody.closest("table"), { key: "products", columns: sortColumns, onChange: render });
    const products = sorting.sort(state.catalogProducts || [], "products", sortColumns);
    const query = el.catalogProductsSearchQ?.value || "";
    const searchValues = (item) => [item.name, item.brand_name, item.category_name,
      ...(item.offers || []).flatMap((offer) => [offer.name, offer.shop_name, offer.source_name])];
    products.sort((a, b) => window.App.search.compare(query, searchValues(a), searchValues(b)));
    el.catalogProductsBody.innerHTML = products.length
      ? products.map(renderProduct).join("")
      : `<tr><td colspan="8"><div class="empty">${state.catalogProductsLoading ? "Загрузка товаров…" : query.trim() ? 'В активном каталоге совпадений нет <button type="button" class="btn btn-secondary btn-xs" data-search-archived>Проверить архив</button><div role="status" data-archive-results></div>' : "Товары не найдены"}</div></td></tr>`;
    renderKpis();
    syncSelection();
    media().hydrate?.(el.catalogProductsBody);
  }

  function candidateIds(candidate) {
    const raw = candidate?.product_ids || candidate?.products || candidate?.items || [candidate?.target_product, candidate?.source_product, candidate?.left_product_id, candidate?.right_product_id, candidate?.source_product_id, candidate?.target_product_id];
    return Array.from(new Set((Array.isArray(raw) ? raw : []).map((item) => asId(item?.id || item)).filter(Boolean)));
  }

  function renderCandidates() {
    const candidates = state.catalogProductMergeCandidates || [];
    el.catalogProductsCandidatesBtn?.classList.toggle("hidden", !candidates.length);
    if (el.catalogProductsCandidatesCount) el.catalogProductsCandidatesCount.textContent = candidates.length ? `(${state.catalogProductMergeCandidatesTotal || candidates.length})` : "";
    if (!el.catalogProductsCandidatesPanel) return;
    el.catalogProductsCandidatesPanel.innerHTML = candidates.map((candidate, index) => {
      const ids = candidateIds(candidate);
      const embedded = (candidate?.products || [candidate?.target_product, candidate?.source_product]).filter(Boolean).map(normalizeProduct);
      const products = ids.map((id) => (state.catalogProducts || []).find((item) => Number(item.id) === id) || embedded.find((item) => Number(item.id) === id)).filter(Boolean);
      const label = String(candidate?.name || candidate?.normalized_name || products[0]?.name || "Похожие товары");
      const summaries = products.map((product) => `
        <span class="catalog-product-candidate-product">
          <b>${esc(product.name)}</b>
          <small>${esc(productOfferSummary(product))}</small>
        </span>`).join("");
      return `<article class="catalog-product-candidate"><div><strong>${esc(label)}</strong><div class="catalog-product-candidate-products">${summaries}</div><span class="muted-small">Совпадение по названию — проверьте перед объединением</span></div><button class="btn btn-secondary btn-xs" type="button" data-merge-candidate-index="${index}" ${ids.length < 2 ? "disabled" : ""}>Проверить и объединить</button></article>`;
    }).join("") || "<div class='empty'>Возможных совпадений нет</div>";
  }

  async function fetchAllProducts(query, signal, includeArchived = false) {
    const params = new URLSearchParams({ page: "1", page_size: "100", include_identifiers: "true" });
    if (query) params.set("q", query);
    if (includeArchived) params.set("include_archived", "true");
    const first = await core.requestJson(`/api/v1/operations/catalog-products?${params}`, { headers: core.authHeaders(), signal });
    const items = (Array.isArray(first) ? first : (first.items || [])).slice();
    const total = Number(first?.total || items.length);
    const pageSize = Number(first?.page_size || 100) || 100;
    for (let page = 2; page <= Math.ceil(total / pageSize); page += 1) {
      const next = new URLSearchParams(params);
      next.set("page", String(page));
      const payload = await core.requestJson(`/api/v1/operations/catalog-products?${next}`, { headers: core.authHeaders(), signal });
      items.push(...(Array.isArray(payload) ? payload : (payload.items || [])));
    }
    return { items, total };
  }

  async function loadMergeCandidates(options = {}) {
    try {
      const payload = await core.requestJson("/api/v1/operations/catalog-products/merge-candidates?limit=500", { headers: core.authHeaders() });
      state.catalogProductMergeCandidates = Array.isArray(payload) ? payload : (payload?.items || payload?.candidates || []);
      state.catalogProductMergeCandidatesTotal = Number(payload?.total || state.catalogProductMergeCandidates.length);
    } catch (err) {
      if (options.silent !== true) throw err;
      state.catalogProductMergeCandidates = [];
      state.catalogProductMergeCandidatesTotal = 0;
    }
    renderCandidates();
    renderKpis();
  }

  async function load(options = {}) {
    const force = options.force === true;
    const query = String(el.catalogProductsSearchQ?.value || "").trim();
    const cacheKey = `catalog-products:q=${query.toLowerCase()}`;
    const cached = !force ? core.getUiRequestCache?.(cacheKey, CACHE_TTL_MS) : null;
    if (cached?.items) {
      requestController?.abort();
      requestController = null;
      state.catalogProductsLoading = false;
      state.catalogProducts = cached.items.map(normalizeProduct);
      state.catalogProductsTotal = Number(cached.total || state.catalogProducts.length);
      state.catalogProductsLoaded = true;
      render();
      return state.catalogProducts;
    }
    requestController?.abort();
    const controller = new AbortController();
    requestController = controller;
    state.catalogProductsLoading = true;
    render();
    try {
      await Promise.all([
        window.App.getRuntimeModule?.("item-brands")?.ensureItemBrandsLoaded?.().catch(() => []),
        (state.categories || []).length ? Promise.resolve() : window.App.getRuntimeModule?.("category-actions")?.loadCategories?.().catch(() => []),
      ]);
      if (controller.signal.aborted) return state.catalogProducts;
      const payload = await fetchAllProducts(query, controller.signal);
      if (controller.signal.aborted || requestController !== controller) return state.catalogProducts;
      state.catalogProducts = payload.items.map(normalizeProduct).filter((item) => item.id);
      state.catalogProductsTotal = payload.total;
      state.catalogProductsLoaded = true;
      core.setUiRequestCache?.(cacheKey, payload);
      render();
      if (!query) await loadMergeCandidates({ silent: true });
      return state.catalogProducts;
    } catch (err) {
      if (core.isAbortError?.(err)) return state.catalogProducts;
      throw err;
    } finally {
      if (requestController === controller) {
        state.catalogProductsLoading = false;
        requestController = null;
        render();
      }
    }
  }

  function productById(productId) {
    return (state.catalogProducts || []).find((item) => Number(item.id) === Number(productId)) || null;
  }

  function offerById(templateId) {
    for (const product of [editorProduct, ...(state.catalogProducts || [])].filter(Boolean)) {
      const offer = product.offers.find((item) => Number(item.template_id || item.id) === Number(templateId));
      if (offer) return { product, offer };
    }
    return null;
  }

  function metaPicker(kind) {
    const prefix = `catalogProduct${kind}`;
    return { value: el[prefix], input: el[`${prefix}Search`], field: el[`${prefix}Field`], popover: el[`${prefix}Picker`] };
  }

  function metaItems(kind) {
    const items = kind === "Brand" ? state.itemBrands || [] : (state.categories || []).filter((item) => item.kind === "expense");
    const key = kind.toLowerCase();
    const linkedId = editorProduct?.[`${key}_id`];
    const linked = linkedId && !items.some((item) => Number(item.id) === Number(linkedId))
      ? [{ id: linkedId, name: editorProduct[`${key}_name`] || (kind === "Brand" ? "Бренд" : "Категория"), is_archived: true }]
      : [];
    return [...linked, ...items.filter((item) => !item.is_archived || Number(item.id) === Number(linkedId))];
  }

  function closeMetaPicker(kind) {
    const { value, input, field, popover } = metaPicker(kind);
    pickers().setPopoverOpen?.(popover, false, { owners: [field] });
    if (input) {
      input.setAttribute("aria-expanded", "false");
      input.value = metaItems(kind).find((item) => Number(item.id) === Number(value?.value))?.name || "";
      if (kind === "Category") core.setCategoryInputIcon(input, metaItems(kind).find(item => Number(item.id) === Number(value?.value)));
    }
  }

  function renderMetaPicker(kind) {
    const { value, input, field, popover } = metaPicker(kind);
    if (!popover || !input) return;
    const selectedId = asId(value.value);
    const selected = metaItems(kind).find((item) => Number(item.id) === selectedId);
    const rawQuery = input.value.trim();
    const query = rawQuery.toLowerCase() === selected?.name?.toLowerCase() ? "" : rawQuery;
    const items = kind === "Category"
      ? pickers().sortCategoriesByUsage(metaItems(kind), query)
      : metaItems(kind).filter((item) => window.App.search.matches(item.name, query.toLowerCase())).sort((a, b) => window.App.search.compare(query, a.name, b.name) || a.name.localeCompare(b.name, "ru"));
    const list = popover.querySelector(".chip-list");
    list.replaceChildren(pickers().createMetaChipButton({
      datasetName: "productMetaId", selected: !selectedId, label: kind === "Brand" ? "Без бренда" : "Без категории", core,
    }));
    for (const item of items) {
      const html = kind === "Brand"
        ? window.App.getRuntimeModule?.("item-brands")?.renderBrandChip?.(item, { title: false }) || esc(item.name)
        : core.renderCategoryChip({ name: item.name, icon: item.icon || item.group_icon, accent_color: item.group_accent_color }, query);
      list.append(pickers().createChipButton({ datasetName: "productMetaId", datasetValue: item.id, selected: Number(item.id) === selectedId, html }));
    }
    if (!items.length) list.insertAdjacentHTML("beforeend", "<span class='muted-small'>Ничего не найдено</span>");
    input.setAttribute("aria-expanded", "true");
    pickers().setPopoverOpen(popover, true, { owners: [field], onClose: () => closeMetaPicker(kind) });
    media().hydrate?.(popover);
  }

  function bindMetaPickers() {
    for (const kind of ["Brand", "Category"]) {
      const { value, input, popover } = metaPicker(kind);
      input?.addEventListener("focus", () => renderMetaPicker(kind));
      input?.addEventListener("click", () => { if (popover.classList.contains("hidden")) renderMetaPicker(kind); });
      input?.addEventListener("input", () => renderMetaPicker(kind));
      input?.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && !popover.classList.contains("hidden")) {
          event.preventDefault();
          event.stopPropagation();
          closeMetaPicker(kind);
        } else if (event.key === "ArrowDown") {
          event.preventDefault();
          if (popover.classList.contains("hidden")) renderMetaPicker(kind);
          popover.querySelector("button")?.focus();
        } else if (event.key === "Enter" && !popover.classList.contains("hidden")) {
          event.preventDefault();
          const matches = popover.querySelectorAll("button[data-product-meta-id]");
          (input.value.trim() ? matches[1] : matches[0])?.click();
        }
      });
      popover?.addEventListener("click", (event) => {
        const button = event.target.closest("[data-product-meta-id]");
        if (!button) return;
        value.value = button.dataset.productMetaId;
        input.focus({ preventScroll: true });
        closeMetaPicker(kind);
      });
      popover?.addEventListener("keydown", (event) => {
        if (event.key !== "Escape") return;
        event.preventDefault();
        event.stopPropagation();
        input.focus({ preventScroll: true });
        closeMetaPicker(kind);
      });
    }
  }

  function renderModalOffers(product) {
    if (!el.catalogProductOffersList || !el.catalogProductOffersSection) return;

    el.catalogProductOffersList.innerHTML = (product?.offers || []).map((offer) => `
      <article class="catalog-product-modal-offer" data-catalog-product-parent-id="${product.id}" data-modal-offer-id="${offer.template_id}">
        <div class="catalog-product-source-cell">${media().renderThumb?.(offer.source_image_id, { kind: "source", size: "chip", alt: offer.source_name, fallback: offer.source_name?.slice(0, 1) }) || ""}<div><strong>${esc(offer.source_name || "Без источника")}</strong><span class="muted-small">${esc(offer.name)}</span></div></div>
        <div><strong>${Number(offer.latest_unit_price || 0) > 0 ? core.formatMoney(offer.latest_unit_price) : "—"}</strong><span class="muted-small">${offer.latest_price_date ? esc(core.formatDateRu(offer.latest_price_date)) : ""}</span></div>
        <div class="catalog-product-offer-menu">
          <button class="btn-icon btn btn-secondary btn-xs" type="button" data-product-offer-action="edit" data-template-id="${offer.template_id}" title="Изменить предложение" aria-label="Изменить предложение">${window.App.icons.svg("edit")}</button>

            <button class="btn-icon btn btn-secondary btn-xs" type="button" data-product-offer-action="history" data-template-id="${offer.template_id}" title="История цен" aria-label="История цен">${window.App.icons.svg("chart")}</button>
            <button class="btn-icon btn btn-secondary btn-xs" type="button" data-product-offer-action="operations" data-template-id="${offer.template_id}" title="Покупки" aria-label="Покупки">${window.App.icons.svg("receipt")}</button>
            <button class="btn-icon btn btn-danger btn-xs" type="button" data-product-offer-action="detach" data-template-id="${offer.template_id}" data-product-id="${product.id}" title="Отделить предложение" aria-label="Отделить предложение">${window.App.icons.svg("unlink")}</button>

        </div>
        <div class="catalog-offer-codes" data-offer-codes="${offer.template_id}"></div>
        <div class="catalog-offer-watch" data-offer-watch="${offer.template_id}"></div>
      </article>`).join("") || "<div class='empty'>Предложений пока нет. Нажмите «Добавить источник» или выберите этот товар в чеке магазина.</div>";
    media().hydrate?.(el.catalogProductOffersList);
  }

  async function openEditor(productOrId = null, options = {}) {
    const request = ++editorRequest;
    const trigger = document.activeElement;
    await Promise.all([
      window.App.getRuntimeModule?.("item-brands")?.ensureItemBrandsLoaded?.(),
      state.categories?.length ? null : window.App.getRuntimeModule?.("category-actions")?.loadCategories?.(),
    ]);
    const id = asId(productOrId?.id || productOrId);
    let product = id ? productById(id) : null;
    if (id && !product) {
      product = normalizeProduct(await core.requestJson(`/api/v1/operations/catalog-products/${id}`, { headers: core.authHeaders() }));
    }
    if (request !== editorRequest) return;
    editorReturnFocus = trigger;
    state.editCatalogProductId = product?.id || null;
    editorProduct = product;
    window.App.getRuntimeModule?.("activity")?.configureActivityButton?.(el.catalogProductActivityBtn, product ? "catalog_product" : null, product?.id);
    if (el.catalogProductModalTitle) el.catalogProductModalTitle.textContent = product ? product.name : "Новый товар";
    if (el.catalogProductName) el.catalogProductName.value = product?.name || "";
    document.getElementById("catalogProductTags").value = (product?.tags || []).join(", ");
    document.getElementById("catalogProductTagLinks").innerHTML = window.App.purchaseTags.chips(product?.tags);
    el.catalogProductSaleUnit.value = product?.sale_unit || "";
    el.catalogProductPackageQuantity.value = product?.package_quantity || "";
    el.catalogProductPackageUnit.value = product?.package_unit || "";
    window.App.measurements.mount(el.catalogProductSaleUnit.closest(".form-grid"), [el.catalogProductSaleUnit, el.catalogProductPackageQuantity, el.catalogProductPackageUnit]);
    for (const kind of ["Brand", "Category"]) {
      metaPicker(kind).value.value = product?.[`${kind.toLowerCase()}_id`] || "";
      closeMetaPicker(kind);
    }
    renderModalOffers(product);
    el.deleteCatalogProductBtn?.classList.toggle("hidden", !product);

    window.App.icons.apply(el.submitCatalogProductBtn, "save", product ? "Сохранить товар" : "Создать товар");
    media().resetPicker?.("catalog-product", { imageId: product?.image_id, kind: "item", label: product?.name || "Товар" });
    el.catalogProductModal?.classList.remove("hidden");
    core.bringModalToFront?.(el.catalogProductModal);
    details().open?.(product, options);
    setTimeout(() => {
      if (!el.catalogProductForm?.classList.contains("hidden")) el.catalogProductName?.focus();
    }, 0);
  }

  function closeEditor() {
    editorRequest += 1;
    details().close?.();
    ["Brand", "Category"].forEach(closeMetaPicker);
    state.editCatalogProductId = null;
    editorProduct = null;
    window.App.getRuntimeModule?.("activity")?.configureActivityButton?.(el.catalogProductActivityBtn, null, null);
    el.catalogProductModal?.classList.add("hidden");
    core.markModalClosed?.(el.catalogProductModal);
    el.catalogProductForm?.reset();
    if (editorReturnFocus?.isConnected) editorReturnFocus.focus({preventScroll: true});
    editorReturnFocus = null;
  }

  async function refreshOpenOffers(productId) {
    if (Number(state.editCatalogProductId) !== Number(productId) || el.catalogProductModal?.classList.contains("hidden")) return;
    const product = normalizeProduct(await core.requestJson(`/api/v1/operations/catalog-products/${productId}`, { headers: core.authHeaders() }));
    if (Number(state.editCatalogProductId) !== Number(productId)) return;
    editorProduct = product;
    state.catalogProducts = (state.catalogProducts || []).map((item) => Number(item.id) === Number(productId) ? product : item);
    // Refresh just the offers, preserving unsaved name/brand/photo edits above.
    renderModalOffers(product);
    details().refresh?.(product);
    render();
  }

  async function addSource() {
    const product = editorProduct;
    if (!product) return;
    await catalog().loadItemSources?.();
    if (editorProduct !== product) return;
    catalog().openItemTemplateModal?.({
      name: product.name, last_category_id: product.category_id,
      brand_id: product.brand_id, brand_name: product.brand_name,
      brand_accent_color: product.brand_accent_color, brand_image_id: product.brand_image_id,
      image_id: product.image_id,
    }, { product });
  }

  function invalidateLocal() {
    window.App.getRuntimeModule("catalog-price-changes").invalidate();
    requestController?.abort();
    requestController = null;
    state.catalogProductsLoading = false;
    core.invalidateUiRequestCache?.("catalog-products");
    core.invalidateUiRequestCache?.("op:receipt:products");
    core.invalidateUiRequestCache?.("op:receipt:templates");
    core.invalidateUiRequestCache?.("item-catalog");
    state.catalogProductsLoaded = false;
    state.receiptProductHints = [];
    state.receiptTemplateHints = [];
  }

  function invalidate() {
    invalidateLocal();
    catalog().invalidateItemCatalogDependentCaches?.();
  }

  async function save(event) {
    event?.preventDefault?.();
    const id = asId(state.editCatalogProductId);
    const name = String(el.catalogProductName?.value || "").replace(/\s+/g, " ").trim();
    if (!name) return;
    const payload = {
      name,
      tags: window.App.purchaseTags.parse(document.getElementById("catalogProductTags").value),
      codes: window.App.getRuntimeModule("catalog-product-codes").payload(),
      brand_id: asId(el.catalogProductBrand?.value),
      category_id: asId(el.catalogProductCategory?.value),
      sale_unit: el.catalogProductSaleUnit.value || null,
      package_quantity: el.catalogProductPackageQuantity.value || null,
      package_unit: el.catalogProductPackageUnit.value || null,
    };
    const saved = await core.requestJson(id ? `/api/v1/operations/catalog-products/${id}` : "/api/v1/operations/catalog-products", {
      method: id ? "PATCH" : "POST",
      headers: core.authHeaders(),
      body: JSON.stringify(payload),
    });
    const savedId = asId(saved?.id || id);
    try {
      if (savedId) await media().commitPicker?.("catalog-product", "product", savedId);
    } catch (err) {
      core.showToast?.(`Товар сохранён, но фото не обновлено: ${String(err?.message || err)}`, { type: "error" });
    }
    invalidate();
    closeEditor();
    await Promise.all([load({ force: true }), catalog().loadItemCatalog?.({ force: true }).catch(() => {})]);
    core.showToast?.(id ? "Товар обновлён" : "Товар создан", { type: "success" });
  }

  function removeCurrent() {
    const product = editorProduct;
    if (!product) return;
    core.showConfirm?.(`Удалить товар «${product.name}»? Его предложения будут скрыты из каталога, а история покупок и цен сохранится.`, async () => {
      await core.requestJson(`/api/v1/operations/catalog-products/${product.id}`, { method: "DELETE", headers: core.authHeaders() });
      closeEditor();
      invalidate();
      await Promise.all([load({ force: true }), catalog().loadItemCatalog?.({ force: true })]);
      core.showToast?.("Товар удалён", { type: "success" });
    });
  }

  function openMerge(idsInput) {
    const requested = idsInput || Array.from(state.selectedCatalogProductIds);
    const embedded = requested.filter((item) => item && typeof item === "object").map(normalizeProduct);
    const ids = Array.from(new Set(requested.map((item) => asId(item?.id || item)).filter(Boolean)));
    const products = ids.map((id) => productById(id) || embedded.find((item) => Number(item.id) === id)).filter(Boolean);
    if (products.length < 2) {
      core.showToast?.("Выберите минимум два товара", { type: "error" });
      return;
    }
    if (el.catalogProductMergeOptions) {
      el.catalogProductMergeOptions.innerHTML = products.map((product, index) => `
        <label class="catalog-product-merge-option">
          <input type="radio" name="catalogProductMergeTarget" value="${product.id}" ${index === 0 ? "checked" : ""} />
          ${media().renderThumb?.(product.image_id, { kind: "item", size: "picker", alt: product.name, fallback: product.name.slice(0, 1) }) || ""}
          <span><strong>${esc(product.name)}</strong><small class="catalog-product-merge-sources">${esc(productOfferSummary(product))}</small><small>${product.offers_count} предл. · ${product.sources_count} источн. · ${esc(window.App.measurements.units[product.sale_unit] || "Единица не указана")}${product.package_quantity ? ` · ${esc(window.App.measurements.summary(product))}` : ""}</small></span>
        </label>`).join("");
    }
    if (el.catalogProductMergeWarning) {
      const sourceCounts = new Map();
      for (const product of products) {
        const seenInProduct = new Set();
        for (const offer of product.offers || []) {
          const key = offer.source_id ? `id:${offer.source_id}` : `name:${String(offer.source_name || "").toLowerCase()}`;
          if (key !== "name:") seenInProduct.add(key);
        }
        for (const key of seenInProduct) sourceCounts.set(key, Number(sourceCounts.get(key) || 0) + 1);
      }
      const conflicts = Array.from(sourceCounts.values()).filter((count) => count > 1).length;
      el.catalogProductMergeWarning.classList.toggle("hidden", !conflicts);
      el.catalogProductMergeWarning.textContent = conflicts
        ? `Обратите внимание: у выбранных карточек совпадают ${conflicts} источн. После объединения предложения каждого магазина останутся отдельными — цены и история не потеряются.`
        : "";
    }
    const error = document.getElementById('catalogProductMergeError');
    error.hidden = true; error.textContent = '';
    el.catalogProductMergeModal.dataset.productIds = ids.join(",");
    el.catalogProductMergeModal?.classList.remove("hidden");
    core.bringModalToFront?.(el.catalogProductMergeModal);
    media().hydrate?.(el.catalogProductMergeOptions);
  }

  function closeMerge() {
    el.catalogProductMergeModal?.classList.add("hidden");
    core.markModalClosed?.(el.catalogProductMergeModal);
    if (el.catalogProductMergeModal) el.catalogProductMergeModal.dataset.productIds = "";
  }

  async function merge(event) {
    event?.preventDefault?.();
    const targetId = asId(el.catalogProductMergeOptions?.querySelector('input[name="catalogProductMergeTarget"]:checked')?.value);
    const allIds = String(el.catalogProductMergeModal?.dataset.productIds || "").split(",").map(asId).filter(Boolean);
    const sourceIds = allIds.filter((id) => id !== targetId);
    if (!targetId || !sourceIds.length) return;
    const result = await core.requestJson(`/api/v1/operations/catalog-products/${targetId}/merge`, {
      method: "POST", headers: core.authHeaders(), body: JSON.stringify({ source_product_ids: sourceIds }),
    });
    closeMerge();
    state.selectedCatalogProductIds.clear();
    invalidate();
    await Promise.all([load({ force: true }), catalog().loadItemCatalog?.({ force: true }).catch(() => {})]);
    const conflictCount = Array.isArray(result?.source_conflicts) ? result.source_conflicts.length : 0;
    core.showToast?.(conflictCount ? `Товары объединены; в ${conflictCount} источн. сохранено несколько предложений` : "Товары объединены", { type: "success" });
  }

  async function detach(productId, templateId) {
    await core.requestJson(`/api/v1/operations/catalog-products/${productId}/offers/${templateId}/detach`, {
      method: "POST", headers: core.authHeaders(), body: JSON.stringify({}),
    });
    invalidate();
    await Promise.all([load({ force: true }), catalog().loadItemCatalog?.({ force: true }).catch(() => {})]);
    await refreshOpenOffers(productId);
    core.showToast?.("Предложение отделено в самостоятельный товар", { type: "success" });
  }

  function editOffer(templateId) {
    const found = offerById(templateId);
    if (!found) return;
    const category = categoryMeta(found.product);
    catalog().openItemTemplateModal?.({
      ...found.offer,
      id: found.offer.template_id,
      product_id: found.product.id,
      product_name: found.product.name,
      product_image_id: found.product.image_id,
      brand_id: found.product.brand_id,
      brand_name: found.product.brand_name,
      brand_accent_color: found.product.brand_accent_color,
      brand_image_id: found.product.brand_image_id,
      last_category_id: found.offer.last_category_id || found.product.category_id || category?.id || null,
    });
    core.bringModalToFront?.(el.itemTemplateModal);
  }

  async function searchArchived(button) {
    const query = el.catalogProductsSearchQ.value.trim();
    if (!query) return;
    const results = button.parentElement.querySelector("[data-archive-results]");
    const isCurrent = () => button.isConnected && el.catalogProductsSearchQ.value.trim() === query;
    button.disabled = true;
    results.textContent = "Проверяем архив…";
    try {
      const {items} = await fetchAllProducts(query, undefined, true);
      if (!isCurrent()) return;
      results.replaceChildren();
      for (const item of items) {
        const line = document.createElement("div");
        line.textContent = item.name + (item.is_archived ? " · Карточка в архиве" : " · Найдено с учётом архива");
        results.append(line);
      }
      if (!items.length) results.textContent = "В архиве совпадений тоже нет.";
      button.hidden = true;
    } catch {
      if (isCurrent()) {
        results.textContent = "Не удалось проверить архив. Попробуйте ещё раз.";
        button.disabled = false;
      }
    }
  }

  function handleBodyClick(event) {
    const archive = event.target.closest("[data-search-archived]");
    if (archive) return searchArchived(archive);
    const toggle = event.target.closest("[data-toggle-catalog-product]");
    if (toggle) {
      const id = Number(toggle.dataset.toggleCatalogProduct);
      state.catalogProductExpandedIds.has(id) ? state.catalogProductExpandedIds.delete(id) : state.catalogProductExpandedIds.add(id);
      render();
      return;
    }
    const open = event.target.closest("[data-open-catalog-product]");
    if (open) {
      core.runAction({ errorPrefix: "Не удалось открыть товар", action: () => openEditor(open.dataset.openCatalogProduct, {tab: open.dataset.openProductTab, offerId: open.dataset.openProductOffer}) });
      return;
    }
    const productOperations = event.target.closest("[data-open-catalog-product-operations]");
    if (productOperations) {
      const product = productById(productOperations.dataset.openCatalogProductOperations);
      openProductUsage(product);
      return;
    }
    const offerAction = event.target.closest("[data-product-offer-action]");
    if (!offerAction) return;
    offerAction.closest("details")?.removeAttribute("open");
    const templateId = asId(offerAction.dataset.templateId);
    const productId = asId(offerAction.dataset.productId || offerAction.closest("[data-catalog-product-parent-id]")?.dataset.catalogProductParentId);
    const found = offerById(templateId);
    if (offerAction.dataset.productOfferAction === "edit") editOffer(templateId);
    if (offerAction.dataset.productOfferAction === "history" && found) details().select?.("prices", templateId);
    if (offerAction.dataset.productOfferAction === "operations" && found) details().select?.("purchases", templateId);
    if (offerAction.dataset.productOfferAction === "detach" && productId && templateId) {
      core.showConfirm?.(`Отделить предложение «${found?.offer?.name || "позиция"}» от товара? Связь с фасовкой будет снята; штрихкоды останутся у исходного товара.`, () => detach(productId, templateId), {
        title: "Отделить предложение", confirmLabel: "Отделить", confirmTone: "primary",
      });
    }
  }

  function bind() {
    if (bound) return;
    bound = true;
    window.App.getRuntimeModule("catalog-price-changes").bind();
    el.catalogProductsBody?.addEventListener("click", handleBodyClick);
    el.catalogProductsBody?.addEventListener("change", (event) => {
      const input = event.target.closest("[data-select-catalog-product-id]");
      if (!input) return;
      const id = Number(input.dataset.selectCatalogProductId);
      input.checked ? state.selectedCatalogProductIds.add(id) : state.selectedCatalogProductIds.delete(id);
      syncSelection();
    });
    el.catalogProductsSelectAll?.addEventListener("change", () => {
      state.selectedCatalogProductIds.clear();
      if (el.catalogProductsSelectAll.checked) (state.catalogProducts || []).forEach((product) => state.selectedCatalogProductIds.add(Number(product.id)));
      render();
    });
    el.clearSelectedCatalogProductsBtn?.addEventListener("click", () => { state.selectedCatalogProductIds.clear(); render(); });
    el.mergeCatalogProductsBtn?.addEventListener("click", () => openMerge());
    el.refreshCatalogProductsBtn?.addEventListener("click", () => core.runAction({ errorPrefix: "Не удалось обновить товары", action: () => load({ force: true }) }));
    el.catalogProductsCollapseAllBtn?.addEventListener("click", () => { state.catalogProductExpandedIds.clear(); render(); });
    el.catalogProductsExpandAllBtn?.addEventListener("click", () => { (state.catalogProducts || []).forEach((item) => state.catalogProductExpandedIds.add(Number(item.id))); render(); });
    el.catalogProductsCandidatesBtn?.addEventListener("click", () => el.catalogProductsCandidatesPanel?.classList.toggle("hidden"));
    el.catalogProductsCandidatesPanel?.addEventListener("click", (event) => {
      const button = event.target.closest("[data-merge-candidate-index]");
      if (button) {
        const candidate = state.catalogProductMergeCandidates[Number(button.dataset.mergeCandidateIndex)];
        openMerge(candidate?.products || [candidate?.target_product, candidate?.source_product].filter(Boolean));
      }
    });
    el.catalogProductsSearchQ?.addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => core.runAction({ errorPrefix: "Не удалось найти товары", action: () => load({ force: true }) }), 220);
    });
    tableColumns = window.App.getRuntimeModule?.("table-column-widths")?.bind(el.catalogProductsBody?.closest("table"), {
      defaults: [3, 27, 9, 15, 9, 10, 12, 15],
      minimums: [32, 160, 56, 90, 58, 72, 88, 86],
      storageKey: "fa_table_columns_v1:catalog-products",
      resetButton: document.getElementById("resetCatalogProductWidthsBtn"),
    });
    el.closeCatalogProductModalBtn?.addEventListener("click", closeEditor);
    bindMetaPickers();
    el.addCatalogProductSourceBtn?.addEventListener("click", () => core.runAction({ errorPrefix: "Не удалось открыть добавление источника", action: addSource }));
    el.catalogProductForm?.addEventListener("submit", (event) => core.runAction({ errorPrefix: "Не удалось сохранить товар", action: () => save(event) }));
    el.deleteCatalogProductBtn?.addEventListener("click", removeCurrent);
    el.catalogProductOffersList?.addEventListener("click", handleBodyClick);
    el.openCatalogProductOperationsBtn?.addEventListener("click", () => {
      openProductUsage(editorProduct);
    });
    el.closeCatalogProductMergeModalBtn?.addEventListener("click", closeMerge);
    el.catalogProductMergeForm?.addEventListener("submit", (event) => {
      event.preventDefault();
      const error = document.getElementById('catalogProductMergeError');
      error.hidden = true; error.textContent = '';
      core.runAction({button: document.getElementById('submitCatalogProductMergeBtn'), errorPrefix: "Не удалось объединить товары", action: async () => {
        try { await merge(event); }
        catch (err) { error.textContent = typeof err.detail === 'string' ? err.detail : core.errorMessage(err); error.hidden = false; throw err; }
      }});
    });
    for (const modal of [el.catalogProductModal, el.catalogProductMergeModal]) {
      modal?.addEventListener("click", (event) => { if (event.target === modal) (modal === el.catalogProductModal ? closeEditor : closeMerge)(); });
    }
  }

  function cleanupRuntime() {
    window.App.getRuntimeModule("catalog-price-changes").cleanup();
    editorRequest += 1;
    editorReturnFocus = null;
    tableColumns?.cancel();
    ["Brand", "Category"].forEach(closeMetaPicker);
    requestController?.abort();
    requestController = null;
    clearTimeout(searchTimer);
    state.catalogProducts = [];
    state.catalogProductsTotal = 0;
    state.catalogProductsLoaded = false;
    state.catalogProductMergeCandidates = [];
    state.catalogProductMergeCandidatesTotal = 0;
    state.catalogProductExpandedIds = new Set();
    state.selectedCatalogProductIds = new Set();
    state.editCatalogProductId = null;
    editorProduct = null;
    details().cleanup?.();
  }

  window.App.registerRuntimeModule?.("catalog-products", {
    bind, load, render, invalidate, invalidateLocal, openEditor, closeEditor, openMerge, closeMerge, cleanupRuntime, refreshOpenOffers,
    normalizeProduct, normalizeOffer, productById,
  });
})();
