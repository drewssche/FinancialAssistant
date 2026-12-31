(() => {
  const { state, el, core } = window.App;
  const dashboardFeatures = window.App.getRuntimeModule?.("dashboard") || {};
  const debtFeatures = window.App.getRuntimeModule?.("debts") || {};
  const sessionFeatures = window.App.getRuntimeModule?.("session") || {};
  const itemCatalogFeatures = window.App.getRuntimeModule?.("item-catalog") || {};
  const operationModal = window.App.getRuntimeModule?.("operation-modal") || {};
  let operationsRawItems = [];
  const tableSort = window.App.getRuntimeModule("table-sort");
  const operationSortColumns = [
    { key: "operation_date" }, { key: "flow_direction" }, { key: "title" },
    { key: "source_kind" }, { key: "amount", hint: "В базовой валюте" }, { key: "note" },
  ];
  const defaultOperationSort = () => ({ by: state.operationSortPreset === "amount" ? "amount" : "operation_date", dir: "desc" });
  function bindOperationSorting() {
    tableSort.bind(el.operationsBody?.closest("table"), {
      key: "operations", columns: operationSortColumns, fallback: defaultOperationSort(),
      onChange: async (choice) => {
        if (["amount", "operation_date"].includes(choice.by)) {
          const preset = choice.by === "amount" ? "amount" : "date";
          if (state.operationSortPreset !== preset) {
            state.operationSortPreset = preset;
            localStorage.setItem("operations_sort_preset", preset);
            savePreferencesDebounced(300);
          }
        }
        await loadOperations({ reset: true });
      },
    });
    const choice = tableSort.get("operations", defaultOperationSort());
    const preset = { operation_date: "date", amount: "amount" }[choice.by] || "";
    core.syncSegmentedActive(el.operationsSortTabs, "op-sort", preset);
    for (const button of el.operationsSortTabs?.querySelectorAll("[data-op-sort]") || []) {
      const active = button.dataset.opSort === preset;
      const ascending = active && choice.dir === "asc";
      button.querySelector("span").textContent = active ? (ascending ? "↑" : "↓") : "↕";
      button.dataset.quickTip = ascending ? "Сортировать по убыванию" : "Сортировать по возрастанию";
      button.setAttribute("aria-label", (button.dataset.opSort === "date" ? "Дата" : "Сумма") +
        (active ? (ascending ? ", по возрастанию" : ", по убыванию") : ""));
    }
  }
  let operationsRequestController = null;
  let operationsRequestSeq = 0;
  let operationsSummaryRequestController = null;
  let operationsSummaryRequestSeq = 0;
  const OPERATIONS_CACHE_TTL_MS = 15000;
  const getCategoryMetaById = operationModal.getCategoryMetaById;
  const trackCategoryUsage = operationModal.trackCategoryUsage;
  const renderCreateCategoryPicker = operationModal.renderCreateCategoryPicker;
  const updateCreatePreview = operationModal.updateCreatePreview;
  const getCreateReceiptPayload = operationModal.getCreateReceiptPayload;
  const getEditReceiptPayload = operationModal.getEditReceiptPayload;
  const getOperationFxPolicyPayload = operationModal.getOperationFxPolicyPayload;
  const getOperationCurrencyContext = operationModal.getOperationCurrencyContext;
  const closeCreateModal = operationModal.closeCreateModal;
  const closeEditModal = operationModal.closeEditModal;
  const savePreferences = sessionFeatures.savePreferences;
  const savePreferencesDebounced = sessionFeatures.savePreferencesDebounced;
  const loadDashboard = dashboardFeatures.loadDashboard;
  const loadDashboardOperations = dashboardFeatures.loadDashboardOperations;
  const loadDebtsCards = debtFeatures.loadDebtsCards;
  const loadItemCatalog = itemCatalogFeatures.loadItemCatalog;
  const OPERATIONS_SUMMARY_CACHE_TTL_MS = 15000;
  const createOperationsMutationFeature = window.App.getRuntimeModule?.("operations-mutation-factory");
  const createOperationsDisplayFeature = window.App.getRuntimeModule?.("operations-display-factory");
  const analyticsShared = window.App.analyticsShared || {};
  const describeResult = analyticsShared.describeResult || ((balanceRaw) => {
    const balance = Number(balanceRaw || 0);
    if (balance > 0) {
      return { label: "Профицит", tone: "positive", cardClass: "positive", amount: balance };
    }
    if (balance < 0) {
      return { label: "Дефицит", tone: "negative", cardClass: "negative", amount: Math.abs(balance) };
    }
    return { label: "Ноль", tone: "neutral", cardClass: "neutral", amount: 0 };
  });

  function getNavigationActions() {
    return window.App.getRuntimeModule?.("navigation") || {};
  }

  function getCategoryActions() {
    return window.App.getRuntimeModule?.("category-actions") || {};
  }

  function getBulkUi() {
    return window.App.getRuntimeModule?.("bulk-ui") || {};
  }

  function getLoadingSkeletons() {
    return window.App.getRuntimeModule?.("loading-skeletons") || {};
  }

  function getInlineRefreshState() {
    return window.App.getRuntimeModule?.("inline-refresh-state") || {};
  }

  function invalidateAllTimeAnchor() {
    state.firstOperationDate = "";
    state.allTimeAnchorResolved = false;
  }

  async function ensureAllTimeBounds(force = false, periodOverride = null) {
    const targetPeriod = periodOverride || state.period;
    if (targetPeriod !== "all_time") {
      return;
    }
    if (state.allTimeAnchorResolved && !force) {
      return;
    }
    const params = new URLSearchParams({
      page: "1",
      page_size: "1",
      sort_by: "operation_date",
      sort_dir: "asc",
    });
    const data = await core.requestJson(`/api/v1/operations?${params.toString()}`, {
      headers: core.authHeaders(),
    });
    state.firstOperationDate = data.items?.[0]?.operation_date || "";
    state.allTimeAnchorResolved = true;
  }

  function updateOperationsPeriodLabel() {
    if (!el.operationsPeriodLabel) {
      return;
    }
    const { dateFrom, dateTo } = core.getPeriodBounds(state.period);
    const label = state.period === "all_time" ? "За всё время" : core.formatPeriodLabel(dateFrom, dateTo);
    el.operationsPeriodLabel.textContent = label;
    if (el.operationsPeriodControlLabel) {
      el.operationsPeriodControlLabel.textContent = label || "Период";
    }
  }

  function buildOperationsQuery(page) {
    const { dateFrom, dateTo } = core.getPeriodBounds(state.period);
    updateOperationsPeriodLabel();
    state.operationsMode = "money_flow";
    const isMoneyFlowMode = true;
    const choice = tableSort.get("operations", defaultOperationSort());
    const params = new URLSearchParams({
      page: String(page),
      page_size: String(state.pageSize),
      sort_by: choice.by,
      sort_dir: choice.dir,
      date_from: dateFrom,
      date_to: dateTo,
    });
    if (state.period === "all_time") {
      params.delete("date_from");
      params.delete("date_to");
    }

    if (state.filterKind) {
      if (isMoneyFlowMode) {
        params.set("direction", state.filterKind === "income" ? "inflow" : "outflow");
      } else {
        params.set("kind", state.filterKind);
      }
    }
    if (isMoneyFlowMode && (state.operationsSourceFilter || "all") !== "all") {
      params.set("source", state.operationsSourceFilter);
    }
    if (!isMoneyFlowMode && (state.operationsQuickView || "all") !== "all") {
      params.set("quick_view", state.operationsQuickView);
    }
    if ((state.operationsCurrencyScope || "all") !== "all") {
      params.set("currency_scope", state.operationsCurrencyScope);
    }
    if (state.operationsCategoryFilterId !== null && state.operationsCategoryFilterId !== undefined && state.operationsCategoryFilterId !== "") {
      params.set("category_id", String(state.operationsCategoryFilterId));
    }
    if (state.operationsItemTemplateFilterId !== null && state.operationsItemTemplateFilterId !== undefined && state.operationsItemTemplateFilterId !== "") {
      params.set("item_template_id", String(state.operationsItemTemplateFilterId));
      params.set("source", "operation");
    }
    if (state.operationsProductFilterId !== null && state.operationsProductFilterId !== undefined && state.operationsProductFilterId !== "") {
      params.set("product_id", String(state.operationsProductFilterId));
      params.set("source", "operation");
    }
    if (state.operationsBrandFilterId !== null && state.operationsBrandFilterId !== undefined && state.operationsBrandFilterId !== "") {
      params.set("brand_id", String(state.operationsBrandFilterId));
      params.set("source", "operation");
    }
    const query = el.filterQ.value.trim();
    if (query) {
      params.set("q", query);
    }
    return params;
  }

  function syncOperationsCurrencyScopeUi() {
    const baseCurrency = String(core.getCurrencyConfig?.().code || "BYN").toUpperCase();
    if (el.operationsBaseCurrencyLabels?.length) {
      el.operationsBaseCurrencyLabels.forEach((node) => {
        node.textContent = baseCurrency;
      });
    }
    if (el.operationsCurrencyScopeTabs) {
      core.syncSegmentedActive(el.operationsCurrencyScopeTabs, "operations-currency-scope", state.operationsCurrencyScope || "all");
    }
    return baseCurrency;
  }

  function renderOperationsActiveFilters() {
    if (!el.operationsActiveFilters || !el.operationsCategoryFilterChip) {
      return;
    }
    state.operationsMode = "money_flow";
    const isMoneyFlowMode = true;
    const baseCurrency = syncOperationsCurrencyScopeUi();
    const hasCategory = state.operationsCategoryFilterId !== null && state.operationsCategoryFilterId !== undefined && state.operationsCategoryFilterId !== "";
    const hasItemTemplate = state.operationsItemTemplateFilterId !== null && state.operationsItemTemplateFilterId !== undefined && state.operationsItemTemplateFilterId !== "";
    const hasProduct = state.operationsProductFilterId !== null && state.operationsProductFilterId !== undefined && state.operationsProductFilterId !== "";
    const hasBrand = state.operationsBrandFilterId !== null && state.operationsBrandFilterId !== undefined && state.operationsBrandFilterId !== "";
    const sourceValue = isMoneyFlowMode && state.operationsSourceFilter === "operation"
      ? "Операции"
      : isMoneyFlowMode && state.operationsSourceFilter === "debt"
        ? "Долги"
        : isMoneyFlowMode && state.operationsSourceFilter === "fx"
          ? "Валюта"
          : "";
    const quickViewValue = state.operationsQuickView === "receipt"
      ? "Только с чеком"
      : state.operationsQuickView === "large"
        ? `Крупные от ${core.formatMoney(100)}`
        : state.operationsQuickView === "uncategorized"
          ? "Без категории"
          : "";
    const kindValue = state.filterKind === "expense"
      ? `Только ${isMoneyFlowMode ? "оттоки" : "расходы"}`
      : state.filterKind === "income"
        ? `Только ${isMoneyFlowMode ? "притоки" : "доходы"}`
        : "";
    const currencyScopeValue = state.operationsCurrencyScope === "base"
      ? baseCurrency
      : state.operationsCurrencyScope === "foreign"
        ? "Другая"
        : "";
    const hasQuickView = Boolean(quickViewValue);
    const hasKind = Boolean(kindValue);
    const hasCurrencyScope = Boolean(currencyScopeValue);
    const hasSource = Boolean(sourceValue);
    const hasAny = hasCategory || hasItemTemplate || hasProduct || hasBrand;
    const renderChip = (node, label, value, visible) => {
      if (!node) return;
      node.classList.toggle("hidden", !visible);
      node.innerHTML = visible
        ? `<span>${core.escapeHtml(label)}</span><strong>${core.escapeHtml(value)}</strong><i aria-hidden="true">×</i>`
        : "";
      node.title = visible ? `Снять фильтр «${label}: ${value}»` : "";
      node.setAttribute("aria-label", visible ? `Снять фильтр ${label}: ${value}` : label);
    };
    el.operationsActiveFilters.classList.toggle("hidden", !hasAny);
    renderChip(el.operationsKindFilterChip, "Тип", kindValue, false);
    renderChip(el.operationsSourceFilterChip, "Источник", sourceValue, false);
    renderChip(el.operationsQuickViewChip, "Срез", quickViewValue, false);
    renderChip(el.operationsCurrencyScopeChip, "Валюта", currencyScopeValue, false);
    const filterCategory = state.categories.find(category => String(category.id) === String(state.operationsCategoryFilterId));
    renderChip(el.operationsCategoryFilterChip, "Категория", filterCategory ? core.categoryLabel(filterCategory) : state.operationsCategoryFilterName || `#${state.operationsCategoryFilterId}`, hasCategory);
    renderChip(
      el.operationsItemTemplateFilterChip,
      hasProduct ? "Товар" : "Позиция",
      hasProduct ? (state.operationsProductFilterName || `#${state.operationsProductFilterId}`) : (state.operationsItemTemplateFilterName || `#${state.operationsItemTemplateFilterId}`),
      hasItemTemplate || hasProduct,
    );
    renderChip(el.operationsBrandFilterChip, "Бренд", state.operationsBrandFilterName || `#${state.operationsBrandFilterId}`, hasBrand);
    if (el.resetOperationsFiltersBtn) {
      const hasQuery = Boolean(el.filterQ?.value.trim());
      el.resetOperationsFiltersBtn.disabled = !(hasAny || hasQuery || hasKind || hasSource || hasQuickView || hasCurrencyScope);
    }
  }

  function renderOperationsSummary(data) {
    state.operationsMode = "money_flow";
    const resultValue = Number(data?.balance || 0);
    const resultTone = resultValue > 0 ? "income" : resultValue < 0 ? "expense" : "neutral";
    if (el.operationsResultCard) {
      el.operationsResultCard.classList.remove(
        "analytics-kpi-income",
        "analytics-kpi-expense",
        "analytics-kpi-balance",
        "analytics-kpi-positive",
        "analytics-kpi-negative",
        "analytics-kpi-neutral",
      );
      el.operationsResultCard.classList.add(`analytics-kpi-${resultTone}`);
    }
    if (el.operationsResultLabel) {
      el.operationsResultLabel.textContent = "Разница";
    }
    if (el.operationsIncomeTotal) {
      el.operationsIncomeTotal.textContent = core.formatMoney(data?.income_total || 0);
    }
    if (el.operationsExpenseTotal) {
      el.operationsExpenseTotal.textContent = core.formatMoney(data?.expense_total || 0);
    }
    if (el.operationsBalanceTotal) {
      el.operationsBalanceTotal.textContent = core.formatMoney(resultValue || 0);
    }
    el.operationsSummaryGrid?.classList.toggle("long-totals",
      [el.operationsIncomeTotal, el.operationsExpenseTotal, el.operationsBalanceTotal]
        .some((node) => node?.textContent.length > 9));
    if (el.operationsTotalCount) {
      el.operationsTotalCount.textContent = String(data?.total || 0);
    }
    if (el.operationsIncomeLabel) {
      el.operationsIncomeLabel.textContent = "Пришло";
    }
    if (el.operationsExpenseLabel) {
      el.operationsExpenseLabel.textContent = "Ушло";
    }
  }

  async function loadOperationsSummarySafely(options = {}) {
    try {
      return await loadOperationsSummary(options);
    } catch (err) {
      const message = core.errorMessage ? core.errorMessage(err) : String(err);
      if (!String(message).includes("[404]")) {
        core.setStatus(`Не удалось обновить сводку операций: ${message}`);
      }
      return null;
    }
  }

  async function loadOperationsSummary(options = {}) {
    const requestSeq = ++operationsSummaryRequestSeq;
    operationsSummaryRequestController?.abort();
    operationsSummaryRequestController = null;
    if (options.summary) {
      renderOperationsSummary(options.summary);
      return options.summary;
    }
    const force = options.force === true;
    const { dateFrom, dateTo } = core.getPeriodBounds(state.period);
    state.operationsMode = "money_flow";
    const isMoneyFlowMode = true;
    const params = new URLSearchParams({
      date_from: dateFrom,
      date_to: dateTo,
    });
    if (state.period === "all_time") {
      params.delete("date_from");
      params.delete("date_to");
    }
    if (state.filterKind) {
      if (isMoneyFlowMode) {
        params.set("direction", state.filterKind === "income" ? "inflow" : "outflow");
      } else {
        params.set("kind", state.filterKind);
      }
    }
    if (isMoneyFlowMode && (state.operationsSourceFilter || "all") !== "all") {
      params.set("source", state.operationsSourceFilter);
    }
    if (!isMoneyFlowMode && (state.operationsQuickView || "all") !== "all") {
      params.set("quick_view", state.operationsQuickView);
    }
    if ((state.operationsCurrencyScope || "all") !== "all") {
      params.set("currency_scope", state.operationsCurrencyScope);
    }
    if (state.operationsCategoryFilterId !== null && state.operationsCategoryFilterId !== undefined && state.operationsCategoryFilterId !== "") {
      params.set("category_id", String(state.operationsCategoryFilterId));
    }
    if (state.operationsItemTemplateFilterId !== null && state.operationsItemTemplateFilterId !== undefined && state.operationsItemTemplateFilterId !== "") {
      params.set("item_template_id", String(state.operationsItemTemplateFilterId));
      params.set("source", "operation");
    }
    if (state.operationsProductFilterId !== null && state.operationsProductFilterId !== undefined && state.operationsProductFilterId !== "") {
      params.set("product_id", String(state.operationsProductFilterId));
      params.set("source", "operation");
    }
    if (state.operationsBrandFilterId !== null && state.operationsBrandFilterId !== undefined && state.operationsBrandFilterId !== "") {
      params.set("brand_id", String(state.operationsBrandFilterId));
      params.set("source", "operation");
    }
    const query = el.filterQ.value.trim();
    if (query) {
      params.set("q", query);
    }
    const cacheKey = `operations:${isMoneyFlowMode ? "money-flow" : "list"}:summary:${params.toString()}`;
    if (!force) {
      const cached = core.getUiRequestCache(cacheKey, OPERATIONS_SUMMARY_CACHE_TTL_MS);
      if (cached) {
        renderOperationsSummary(cached);
        return cached;
      }
    }
    const requestController = new AbortController();
    operationsSummaryRequestController = requestController;
    const endpoint = isMoneyFlowMode ? "/api/v1/operations/money-flow/summary" : "/api/v1/operations/summary";
    try {
      const data = await core.requestJson(`${endpoint}?${params.toString()}`, {
        headers: core.authHeaders(),
        signal: requestController.signal,
      });
      if (requestSeq !== operationsSummaryRequestSeq) {
        return null;
      }
      core.setUiRequestCache(cacheKey, data);
      renderOperationsSummary(data);
      return data;
    } catch (err) {
      if (core.isAbortError && core.isAbortError(err)) {
        return null;
      }
      throw err;
    } finally {
      if (operationsSummaryRequestController === requestController) {
        operationsSummaryRequestController = null;
      }
    }
  }

  function renderPagination() {
    const loaded = operationsRawItems.length;
    el.pageInfo.textContent = `Показано ${loaded} из ${state.total}`;
    el.prevPageBtn.disabled = true;
    el.nextPageBtn.disabled = !state.operationsHasMore;
  }

  function compareIsoDateDesc(a, b) {
    const aDate = String(a || "");
    const bDate = String(b || "");
    return bDate.localeCompare(aDate);
  }

  function applyOperationsSort(items) {
    const preset = state.operationSortPreset || "date";
    const sorted = items.slice();
    return sorted;
  }

  function applyOperationsModeUi() {
    state.operationsMode = "money_flow";
    const isMoneyFlowMode = true;
    if (el.operationsModeTabs) {
      core.syncSegmentedActive(el.operationsModeTabs, "operations-mode", "money_flow");
    }
    if (el.operationsQuickViewCard) {
      el.operationsQuickViewCard.classList.add("hidden");
    }
    if (el.operationsSourceCard) {
      el.operationsSourceCard.classList.remove("hidden");
    }
    if (el.operationsModeHint) {
      el.operationsModeHint.textContent = isMoneyFlowMode
        ? "Единый поток денег: операции, долги и FX в одной ленте."
        : "Текущий CRUD-режим по доходам и расходам.";
    }
    if (el.operationsCategoryHeader) {
      el.operationsCategoryHeader.textContent = isMoneyFlowMode ? "Контекст" : "Категория";
    }
    if (el.operationsReceiptHeader) {
      el.operationsReceiptHeader.textContent = isMoneyFlowMode ? "Источник" : "Чек";
    }
    if (el.operationsBulkBar) {
      el.operationsBulkBar.classList.add("hidden");
    }
    core.syncSegmentedActive(el.operationsSourceTabs, "operations-source", state.operationsSourceFilter || "all");
    if (el.operationsSelectAll) {
      el.operationsSelectAll.disabled = isMoneyFlowMode;
      el.operationsSelectAll.checked = false;
      el.operationsSelectAll.indeterminate = false;
    }
  }

  function appendUniqueOperations(items) {
    const existing = new Set(operationsRawItems.map((item) => item.id));
    for (const item of items) {
      if (!existing.has(item.id)) {
        operationsRawItems.push(item);
      }
    }
  }

  function applyOperationsPageData(data, reset, requestPage) {
    state.total = data.total;
    if (reset) {
      operationsRawItems = data.items.slice();
    } else {
      appendUniqueOperations(data.items);
    }
    if (data.items.length > 0) {
      state.page = requestPage + 1;
    }
    state.operationsHasMore = operationsRawItems.length < state.total && data.items.length > 0;
    renderOperations(operationsRawItems);
    renderPagination();
  }

  function renderOperations(items) {
    state.operationsMode = "money_flow";
    const isMoneyFlowMode = true;
    const sortedItems = applyOperationsSort(items);
    const query = el.filterQ.value.trim();
    applyOperationsModeUi();
    bindOperationSorting();
    renderOperationsActiveFilters();
    const visibleIds = new Set(sortedItems.map((item) => String(item.id)));
    for (const id of Array.from(state.selectedOperationIds)) {
      if (!visibleIds.has(String(id))) {
        state.selectedOperationIds.delete(id);
      }
    }
    el.operationsBody.innerHTML = "";
    if (!sortedItems.length) {
      const row = document.createElement("tr");
      const cell = row.insertCell();
      cell.colSpan = 7;
      cell.textContent = query ? `По запросу «${query}» покупок и других операций не найдено.` : "Нет операций";
      if (query && state.period !== "all_time") {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "btn btn-secondary";
        button.dataset.searchAllDates = "";
        button.textContent = "Искать за всё время";
        cell.append(" ", button);
      }
      el.operationsBody.appendChild(row);
      return;
    }
    for (const item of sortedItems) {
      const row = isMoneyFlowMode
        ? core.createMoneyFlowRow(item, {
          searchQuery: query,
          selectable: false,
          selected: false,
        })
        : core.createOperationRow(item, {
          searchQuery: query,
          category: getOperationDisplayCategory(item),
          categories: getOperationDisplayCategories(item),
          selectable: true,
          selected: state.selectedOperationIds.has(item.id),
        });
      el.operationsBody.appendChild(row);
    }
    getBulkUi().updateOperationsBulkUi?.();
  }

  async function loadOperations(options = {}) {
    await ensureAllTimeBounds();
    applyOperationsModeUi();
    bindOperationSorting();
    syncOperationsCurrencyScopeUi();
    updateOperationsPeriodLabel();
    renderOperationsActiveFilters();
    const reset = options.reset !== false;
    const force = options.force === true;
    if (state.operationsLoading && reset && operationsRequestController) {
      operationsRequestController.abort();
    } else if (state.operationsLoading && !force) {
      return;
    }
    if (!reset && !state.operationsHasMore) {
      return;
    }

    if (reset) {
      state.page = 1;
      state.operationsHasMore = true;
      operationsRawItems = [];
      state.selectedOperationIds.clear();
    }

    const requestPage = state.page;
    const params = buildOperationsQuery(requestPage);
    state.operationsMode = "money_flow";
    const isMoneyFlowMode = true;
    const endpoint = isMoneyFlowMode ? "/api/v1/operations/money-flow" : "/api/v1/operations";
    const cacheKey = `operations:${isMoneyFlowMode ? "money-flow" : "list"}:${params.toString()}`;
    if (!force) {
      const cached = core.getUiRequestCache(cacheKey, OPERATIONS_CACHE_TTL_MS);
      if (cached) {
        applyOperationsPageData(cached, reset, requestPage);
        if (reset) await loadOperationsSummarySafely({ force: false, summary: cached.summary });
        state.operationsSectionHydrated = true;
        return;
      }
    }

    if (reset && !state.operationsSectionHydrated && state.activeSection === "operations") {
      getLoadingSkeletons().renderOperationsSectionSkeleton?.();
    }
    const refreshState = getInlineRefreshState();
    const shouldRefreshInline = reset && state.operationsSectionHydrated && state.activeSection === "operations";
    if (shouldRefreshInline) {
      refreshState.begin?.(el.operationsSection, "Обновляется");
    }

    state.operationsLoading = true;
    const requestController = new AbortController();
    operationsRequestController = requestController;
    const requestSeq = ++operationsRequestSeq;
    try {
      const data = await core.requestJson(`${endpoint}?${params.toString()}`, {
        headers: core.authHeaders(),
        signal: requestController.signal,
      });
      if (requestSeq !== operationsRequestSeq) {
        return;
      }
      core.setUiRequestCache(cacheKey, data);
      applyOperationsPageData(data, reset, requestPage);
      if (reset) await loadOperationsSummarySafely({ force, summary: data.summary });
      state.operationsSectionHydrated = true;
    } catch (err) {
      if (core.isAbortError && core.isAbortError(err)) {
        return;
      }
      throw err;
    } finally {
      if (shouldRefreshInline) {
        refreshState.end?.(el.operationsSection);
      }
      if (operationsRequestController === requestController) {
        operationsRequestController = null;
        state.operationsLoading = false;
      }
    }
  }

  async function loadMoreOperations() {
    await loadOperations({ reset: false });
  }

  async function clearOperationsCategoryFilter() {
    state.operationsCategoryFilterId = null;
    state.operationsCategoryFilterName = "";
    state.operationsItemTemplateFilterId = null;
    state.operationsItemTemplateFilterName = "";
    state.operationsProductFilterId = null;
    state.operationsProductFilterName = "";
    state.operationsBrandFilterId = null;
    state.operationsBrandFilterName = "";
    renderOperationsActiveFilters();
    await loadOperations({ reset: true, force: true });
    await savePreferences();
  }

  async function clearOperationsFilter(filterName) {
    if (filterName === "kind") state.filterKind = "";
    if (filterName === "source") state.operationsSourceFilter = "all";
    if (filterName === "quick_view") state.operationsQuickView = "all";
    if (filterName === "currency") state.operationsCurrencyScope = "all";
    if (filterName === "category") {
      state.operationsCategoryFilterId = null;
      state.operationsCategoryFilterName = "";
    }
    if (filterName === "position") {
      state.operationsItemTemplateFilterId = null;
      state.operationsItemTemplateFilterName = "";
      state.operationsProductFilterId = null;
      state.operationsProductFilterName = "";
    }
    if (filterName === "brand") {
      state.operationsBrandFilterId = null;
      state.operationsBrandFilterName = "";
    }
    core.syncSegmentedActive(el.kindFilters, "kind", state.filterKind);
    core.syncSegmentedActive(el.operationsSourceTabs, "operations-source", state.operationsSourceFilter);
    core.syncSegmentedActive(el.operationsQuickViewTabs, "operations-quick-view", state.operationsQuickView);
    core.syncSegmentedActive(el.operationsCurrencyScopeTabs, "operations-currency-scope", state.operationsCurrencyScope);
    renderOperationsActiveFilters();
    await loadOperations({ reset: true, force: true });
    await savePreferences();
  }

  async function resetOperationsFilters() {
    state.filterKind = "";
    state.operationsMode = "money_flow";
    state.operationsSourceFilter = "all";
    state.operationsQuickView = "all";
    state.operationsCurrencyScope = "all";
    state.operationsCategoryFilterId = null;
    state.operationsCategoryFilterName = "";
    state.operationsItemTemplateFilterId = null;
    state.operationsItemTemplateFilterName = "";
    state.operationsProductFilterId = null;
    state.operationsProductFilterName = "";
    state.operationsBrandFilterId = null;
    state.operationsBrandFilterName = "";
    if (el.filterQ) {
      el.filterQ.value = "";
    }
    if (el.operationsModeTabs) {
      core.syncSegmentedActive(el.operationsModeTabs, "operations-mode", state.operationsMode);
    }
    core.syncSegmentedActive(el.kindFilters, "kind", state.filterKind);
    core.syncSegmentedActive(el.operationsSourceTabs, "operations-source", state.operationsSourceFilter);
    core.syncSegmentedActive(el.operationsQuickViewTabs, "operations-quick-view", state.operationsQuickView);
    core.syncSegmentedActive(el.operationsCurrencyScopeTabs, "operations-currency-scope", state.operationsCurrencyScope);
    renderOperationsActiveFilters();
    await loadOperations({ reset: true, force: true });
    await savePreferences();
  }

  async function setOperationsQuickView(value) {
    state.operationsQuickView = value || "all";
    core.syncSegmentedActive(el.operationsQuickViewTabs, "operations-quick-view", state.operationsQuickView);
    renderOperationsActiveFilters();
    await loadOperations({ reset: true, force: true });
    await savePreferences();
  }

  async function setOperationsCurrencyScope(value) {
    state.operationsCurrencyScope = ["base", "foreign"].includes(value) ? value : "all";
    syncOperationsCurrencyScopeUi();
    renderOperationsActiveFilters();
    await loadOperations({ reset: true, force: true });
    await savePreferences();
  }

  function selectVisibleOperations() {
    const checkboxes = Array.from(el.operationsBody?.querySelectorAll("input[data-select-operation-id]") || []);
    for (const checkbox of checkboxes) {
      const id = Number(checkbox.dataset.selectOperationId);
      state.selectedOperationIds.add(id);
      checkbox.checked = true;
      const row = checkbox.closest("tr[data-item]");
      if (row) {
        row.classList.add("row-selected");
      }
    }
    getBulkUi().updateOperationsBulkUi?.();
  }

  function clearVisibleOperationsSelection() {
    const checkboxes = Array.from(el.operationsBody?.querySelectorAll("input[data-select-operation-id]") || []);
    for (const checkbox of checkboxes) {
      const id = Number(checkbox.dataset.selectOperationId);
      state.selectedOperationIds.delete(id);
      checkbox.checked = false;
      const row = checkbox.closest("tr[data-item]");
      if (row) {
        row.classList.remove("row-selected");
      }
    }
    getBulkUi().updateOperationsBulkUi?.();
  }

  async function setOperationsKindFilter(value) {
    state.filterKind = value || "";
    core.syncSegmentedActive(el.kindFilters, "kind", state.filterKind);
    renderOperationsActiveFilters();
    await loadOperations({ reset: true, force: true });
    await savePreferences();
  }
  function refreshOperationsView() {
    renderOperations(operationsRawItems);
  }

  async function setOperationsSourceFilter(value) {
    state.operationsSourceFilter = ["operation", "debt", "fx"].includes(value) ? value : "all";
    core.syncSegmentedActive(el.operationsSourceTabs, "operations-source", state.operationsSourceFilter);
    renderOperationsActiveFilters();
    await loadOperations({ reset: true, force: true });
    await savePreferences();
  }

  async function setOperationsMode(value) {
    state.operationsMode = "money_flow";
    state.selectedOperationIds.clear();
    state.operationsQuickView = "all";
    applyOperationsModeUi();
    renderOperationsActiveFilters();
    await loadOperations({ reset: true, force: true });
    await savePreferences();
  }

  async function openOperationsForCategory(categoryId, categoryName = "") {
    const resolvedId = Number(categoryId || 0);
    if (!(resolvedId > 0)) {
      return;
    }
    state.operationsMode = "money_flow";
    state.operationsSourceFilter = "operation";
    state.operationsCategoryFilterId = resolvedId;
    state.operationsCategoryFilterName = categoryName || "";
    state.operationsItemTemplateFilterId = null;
    state.operationsItemTemplateFilterName = "";
    state.operationsProductFilterId = null;
    state.operationsProductFilterName = "";
    state.operationsBrandFilterId = null;
    state.operationsBrandFilterName = "";
    const navigation = getNavigationActions();
    const hasSourceContext = state.activeSection !== "operations";
    if (hasSourceContext) navigation.pushSectionBackContext?.();
    await navigation.switchSection?.("operations", { preserveBackStack: hasSourceContext, scrollToTop: hasSourceContext });
    renderOperationsActiveFilters();
    await loadOperations({ reset: true, force: true });
    await savePreferences();
  }

  async function openOperationsForItemTemplate(templateId, templateName = "") {
    const resolvedId = Number(templateId || 0);
    if (!(resolvedId > 0)) {
      return;
    }
    state.operationsMode = "money_flow";
    state.operationsSourceFilter = "operation";
    state.operationsCategoryFilterId = null;
    state.operationsCategoryFilterName = "";
    state.operationsItemTemplateFilterId = resolvedId;
    state.operationsItemTemplateFilterName = templateName || "";
    state.operationsProductFilterId = null;
    state.operationsProductFilterName = "";
    state.operationsBrandFilterId = null;
    state.operationsBrandFilterName = "";
    const navigation = getNavigationActions();
    const hasSourceContext = state.activeSection !== "operations";
    if (hasSourceContext) navigation.pushSectionBackContext?.();
    await navigation.switchSection?.("operations", { preserveBackStack: hasSourceContext, scrollToTop: hasSourceContext });
    renderOperationsActiveFilters();
    await loadOperations({ reset: true, force: true });
    await savePreferences();
  }

  async function openOperationsForProduct(productId, productName = "") {
    const resolvedId = Number(productId || 0);
    if (!(resolvedId > 0)) return;
    const navigation = getNavigationActions();
    const hasSourceContext = state.activeSection !== "operations";
    if (hasSourceContext) navigation.pushSectionBackContext?.();
    state.period = "all_time";
    state.filterKind = "";
    state.operationsQuickView = "all";
    state.operationsCurrencyScope = "all";
    if (el.filterQ) el.filterQ.value = "";
    state.operationsMode = "money_flow";
    state.operationsSourceFilter = "operation";
    state.operationsCategoryFilterId = null;
    state.operationsCategoryFilterName = "";
    state.operationsItemTemplateFilterId = null;
    state.operationsItemTemplateFilterName = "";
    state.operationsProductFilterId = resolvedId;
    state.operationsProductFilterName = productName || "";
    state.operationsBrandFilterId = null;
    state.operationsBrandFilterName = "";
    await navigation.switchSection?.("operations", { preserveBackStack: hasSourceContext, scrollToTop: hasSourceContext });
    core.syncSegmentedActive(el.kindFilters, "kind", state.filterKind);
    core.syncSegmentedActive(el.operationsCurrencyScopeTabs, "operations-currency-scope", state.operationsCurrencyScope);
    renderOperationsActiveFilters();
    await loadOperations({ reset: true, force: true });
    await savePreferences();
  }

  async function openOperationsForBrand(brandId, brandName = "") {
    const resolvedId = Number(brandId || 0);
    if (!(resolvedId > 0)) {
      return;
    }
    state.operationsMode = "money_flow";
    state.operationsSourceFilter = "operation";
    state.operationsCategoryFilterId = null;
    state.operationsCategoryFilterName = "";
    state.operationsItemTemplateFilterId = null;
    state.operationsItemTemplateFilterName = "";
    state.operationsProductFilterId = null;
    state.operationsProductFilterName = "";
    state.operationsBrandFilterId = resolvedId;
    state.operationsBrandFilterName = brandName || "";
    const navigation = getNavigationActions();
    const hasSourceContext = state.activeSection !== "operations";
    if (hasSourceContext) navigation.pushSectionBackContext?.();
    await navigation.switchSection?.("operations", { preserveBackStack: hasSourceContext, scrollToTop: hasSourceContext });
    renderOperationsActiveFilters();
    await loadOperations({ reset: true, force: true });
    await savePreferences();
  }

  async function openMoneyFlowSource({ sourceKind, sourceId, mode = "edit", flowId = "" }) {
    const navigation = getNavigationActions();
    const debtsFeature = window.App.getRuntimeModule?.("debts") || {};
    const currencyFeature = window.App.getRuntimeModule?.("currency") || {};
    if (sourceKind === "operation") {
      const resolvedId = Number(sourceId || 0);
      if (!(resolvedId > 0)) {
        return;
      }
      const item = await core.requestJson(`/api/v1/operations/${resolvedId}`, {
        headers: core.authHeaders(),
      });
      operationModal.openEditModal?.(item);
      return;
    }
    if (sourceKind === "plan") {
      const resolvedId = Number(sourceId || 0);
      if (!(resolvedId > 0)) {
        return;
      }
      await window.App.getRuntimeModule("plans").openPlanEdit(resolvedId);
      return;
    }
    if (sourceKind === "debt") {
      if (mode === "edit" && flowId) {
        await window.App.getRuntimeModule("debt-movement-editor").open(sourceId, flowId);
        return;
      }
      navigation.pushSectionBackContext?.();
      await navigation.switchSection?.("debts", { preserveBackStack: true, scrollToTop: true });
      if (mode === "history") {
        await debtsFeature.openDebtHistoryModal?.(Number(sourceId || 0));
        return;
      }
      await debtsFeature.openEditDebtModal?.(Number(sourceId || 0));
      return;
    }
    if (sourceKind === "fx") {
      navigation.pushSectionBackContext?.();
      currencyFeature.setCurrencyView?.("portfolio", { load: false });
      await navigation.switchSection?.("currency", { preserveBackStack: true, scrollToTop: true });
      await currencyFeature.openCurrencyTradeEdit?.(Number(sourceId || 0));
    }
  }

  function getCurrentOperationItems() {
    return operationsRawItems.slice();
  }
  function cleanupOperationsRuntime() {
    if (operationsRequestController) {
      operationsRequestController.abort();
      operationsRequestController = null;
    }
    operationsRequestSeq = 0;
    operationsRawItems = [];
    state.operationsLoading = false;
  }
  const mutationFeature = createOperationsMutationFeature
    ? createOperationsMutationFeature({
      state,
      el,
      core,
      categoryActions: getCategoryActions(),
      trackCategoryUsage,
      renderCreateCategoryPicker,
      updateCreatePreview,
      getCreateReceiptPayload,
      getEditReceiptPayload,
      getOperationFxPolicyPayload,
      getOperationCurrencyContext,
      closeCreateModal,
      closeEditModal,
      loadOperations,
      loadDashboard,
      loadDashboardOperations,
      loadDebtsCards,
      loadItemCatalog,
      invalidateAllTimeAnchor,
    })
    : {};
  const createOperation = mutationFeature.createOperation || (async () => {});
  const updateOperation = mutationFeature.updateOperation || (async () => {});
  const deleteOperationFlow = mutationFeature.deleteOperationFlow || (async () => {});
  const applyFilters = mutationFeature.applyFilters
    ? () => mutationFeature.applyFilters(savePreferences)
    : (async () => {});
  const applyRealtimeSearch = mutationFeature.applyRealtimeSearch
    ? () => mutationFeature.applyRealtimeSearch(savePreferencesDebounced)
    : (async () => {});
  const setOperationsSortPreset = (value) => tableSort.toggle(
    el.operationsBody?.closest("table"), value === "amount" ? "amount" : "operation_date",
  );
  const refreshAll = mutationFeature.refreshAll || (async () => {});
  const displayFeature = createOperationsDisplayFeature
    ? createOperationsDisplayFeature({
      el,
      core,
      getCategoryMetaById,
    })
    : {};
  const getOperationDisplayCategory = displayFeature.getOperationDisplayCategory || (() => null);
  const getOperationDisplayCategories = displayFeature.getOperationDisplayCategories || (() => []);
  const openOperationReceiptModal = displayFeature.openOperationReceiptModal || (() => {});
  const closeOperationReceiptModal = displayFeature.closeOperationReceiptModal || (() => {});
  const refreshOpenReceiptTemplate = displayFeature.refreshOpenReceiptTemplate || (() => false);
  const api = {
    ensureAllTimeBounds,
    invalidateAllTimeAnchor,
    updateOperationsPeriodLabel,
    loadOperations,
    loadMoreOperations,
    createOperation,
    updateOperation,
    deleteOperationFlow,
    applyFilters,
    applyRealtimeSearch,
    setOperationsSortPreset,
    refreshAll,
    refreshAfterDebtMutation: mutationFeature.refreshAfterDebtMutation,
    refreshAfterCreate: mutationFeature.refreshAfterCreate,
    refreshOperationsView,
    getCurrentOperationItems,
    clearOperationsCategoryFilter,
    clearOperationsFilter,
    resetOperationsFilters,
    setOperationsMode,
    setOperationsSourceFilter,
    setOperationsQuickView,
    setOperationsCurrencyScope,
    selectVisibleOperations,
    clearVisibleOperationsSelection,
    setOperationsKindFilter,
    loadOperationsSummary,
    openOperationsForCategory,
    openOperationsForItemTemplate,
    openOperationsForProduct,
    openOperationsForBrand,
    openOperationReceiptModal,
    closeOperationReceiptModal,
    refreshOpenReceiptTemplate,
    openMoneyFlowSource,
    cleanupOperationsRuntime,
  };

  window.App.registerRuntimeModule?.("operations", api);
})();
