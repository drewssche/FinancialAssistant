(() => {
  const { state, el, core } = window.App;
  const dashboardData = window.App.getRuntimeModule?.("dashboard-data") || {};
  const operationModal = window.App.getRuntimeModule?.("operation-modal") || {};
  const { addDaysIso } = window.App.getRuntimeModule("period-control-utils");

  function getSessionFeature() {
    return window.App.getRuntimeModule?.("session") || {};
  }

  function getItemCatalogFeature() {
    return window.App.getRuntimeModule?.("item-catalog") || {};
  }

  function getOperationsFeature() {
    return window.App.getRuntimeModule?.("operations") || {};
  }

  function getDashboardFeature() {
    return window.App.getRuntimeModule?.("dashboard") || {};
  }

  function getAnalyticsFeature() {
    return window.App.getRuntimeModule?.("analytics") || {};
  }

  function getPickerUtils() {
    return window.App.getRuntimeModule?.("picker-utils") || {};
  }

  function getLoadingSkeletons() {
    return window.App.getRuntimeModule?.("loading-skeletons") || {};
  }
  const createPlansRecurrenceFeature = window.App.getRuntimeModule?.("plans-recurrence");
  const plansRecurrence = createPlansRecurrenceFeature
    ? createPlansRecurrenceFeature({ el, core })
    : {};
  const syncPlanRecurrenceUi = plansRecurrence.syncPlanRecurrenceUi || (() => {});
  const togglePlanWeekday = plansRecurrence.togglePlanWeekday || (() => {});
  let plansRender = {};
  let plansDashboard = {};

  function getPlansCacheKey() {
    return `plans:list:${core.getPeriodBounds("day").dateFrom}`;
  }

  // Share the same period between the dashboard and plans, never between users or days.
  const pendingDetails = new Map();
  function planDetails(path) {
    const key = `${getPlansCacheKey()}:${state.currentUserId}:${path}`;
    const cached = core.getUiRequestCache?.(key, 30000);
    if (cached) return Promise.resolve(cached);
    if (pendingDetails.has(key)) return pendingDetails.get(key);
    const owner = state.currentUserId;
    const request = core.requestJson(`/api/v1/plans/${path}`, { headers: core.authHeaders() })
      .then(data => {
        if (owner !== state.currentUserId || pendingDetails.get(key) !== request) {
          throw new DOMException("Plans changed", "AbortError");
        }
        core.setUiRequestCache?.(key, data);
        return data;
      })
      .finally(() => { if (pendingDetails.get(key) === request) pendingDetails.delete(key); });
    pendingDetails.set(key, request);
    return request;
  }
  const loadForecast = days => planDetails(`forecast?days=${days}`);

  function getPlanItems() {
    return Array.isArray(state.plansItems) ? state.plansItems : [];
  }

  function getPlanHistoryItems() {
    return Array.isArray(state.plansHistoryItems) ? state.plansHistoryItems : [];
  }

  function getPlanPeriodBounds(days) {
    const { dateFrom } = core.getPeriodBounds("day");
    return { dateFrom, dateTo: days === null ? null : addDaysIso(dateFrom, days - 1) };
  }

  function isPlanInPeriod(item, { dateTo }) {
    const dueDate = item.scheduled_date || item.due_date || item.operation_date;
    // Outstanding payments from before today remain actionable in either period.
    return !dateTo || Boolean(dueDate && dueDate <= dateTo);
  }

  function getActivePlansForPeriod(bounds) {
    return getPlanItems().filter(item =>
      ["overdue", "due", "upcoming"].includes(item.status) && isPlanInPeriod(item, bounds));
  }

  function getCategoryMetaById(categoryId) {
    const id = Number(categoryId || 0);
    if (!id) {
      return null;
    }
    const category = (state.categories || []).find((item) => Number(item.id) === id);
    if (!category) {
      return null;
    }
    return {
      id: category.id,
      name: category.name,
      icon: category.icon || category.group_icon || null,
      accent_color: category.group_accent_color || null,
      kind: category.kind,
      group_name: category.group_name || "",
    };
  }

  function getPlanBaseAmountValue(item) {
    const live = Number(item?.current_base_amount ?? NaN);
    if (Number.isFinite(live)) {
      return live;
    }
    return Number(item?.amount || 0);
  }

  const createPlansRenderFeature = window.App.getRuntimeModule?.("plans-render");
  plansRender = createPlansRenderFeature
    ? createPlansRenderFeature({
      state,
      core,
      getCategoryMetaById,
      getPlanBaseAmountValue,
    })
    : {};
  const renderPlanCard = plansRender.renderPlanCard || (() => "");
  const renderHistoryCard = plansRender.renderHistoryCard || (() => "");

  const createPlansDashboardFeature = window.App.getRuntimeModule?.("plans-dashboard");
  plansDashboard = createPlansDashboardFeature
    ? createPlansDashboardFeature({
      state,
      el,
      core,
      getPickerUtils,
      getPlanItems,
      getPlanPeriodBounds,
      getActivePlansForPeriod,
      getSessionFeature,
      summarizePlans,
      renderPlanCard,
      loadPlans,
      loadForecast,
    })
    : {};
  const renderDashboardPlans = plansDashboard.renderDashboardPlans || (() => {});
  const setDashboardPlansPeriod = plansDashboard.setDashboardPlansPeriod || (async () => {});
  const openDashboardPlansPeriodPopover = plansDashboard.openDashboardPlansPeriodPopover || (() => {});

  function getFilteredPlans(periodItems) {
    const query = String(el.plansSearchQ?.value || "").trim().toLowerCase();
    const activeTab = state.plansTab || "due";
    const activeKind = state.plansKindFilter || "all";
    return periodItems.filter((item) => {
      const kindOk = activeKind === "all" || item.kind === activeKind;
      if (!kindOk || (activeTab === "oneoff" && item.recurrence_enabled) ||
          (activeTab === "recurring" && !item.recurrence_enabled)) {
        return false;
      }
      if (!query) {
        return true;
      }
      const haystack = [
        window.App.purchaseTags.text(window.App.purchaseTags.all(item)),
        ...(item.receipt_items || []).map(row => row.name || ""),
        item.category_name || "",
        item.note || "",
        item.title || "",
      ].join(" ").toLowerCase();
      return window.App.search.matches(haystack, query);
    }).sort((a, b) => window.App.search.compare(query,
      [a.category_name, a.note, a.title, a.event_type], [b.category_name, b.note, b.title, b.event_type]));
  }

  function getFilteredHistoryItems() {
    const query = String(el.plansSearchQ?.value || "").trim().toLowerCase();
    const activeKind = state.plansKindFilter || "all";
    const activeEventType = state.plansHistoryEventFilter || "all";
    return getPlanHistoryItems().filter((item) => {
      if (activeKind !== "all" && item.kind !== activeKind) {
        return false;
      }
      if (activeEventType !== "all" && item.event_type !== activeEventType) {
        return false;
      }
      if (!query) {
        return true;
      }
      const haystack = [
        window.App.purchaseTags.text(window.App.purchaseTags.all(item)),
        ...(item.receipt_items || []).map(row => row.name || ""),
        item.category_name || "",
        item.note || "",
        item.event_type || "",
      ].join(" ").toLowerCase();
      return window.App.search.matches(haystack, query);
    }).sort((a, b) => window.App.search.compare(query,
      [a.category_name, a.note, a.title, a.event_type], [b.category_name, b.note, b.title, b.event_type]));
  }

  function summarizePlans(items) {
    return items.reduce((acc, item) => {
      const amount = getPlanBaseAmountValue(item);
      acc.activeCount += 1;
      if (item.status === "due" || item.status === "overdue") {
        acc.dueCount += 1;
      }
      if (item.status === "due") {
        acc.todayCount += 1;
      }
      if (item.status === "overdue") {
        acc.overdueCount += 1;
      }
      if (item.status === "upcoming") {
        acc.upcomingCount += 1;
      }
      if (item.kind === "income") {
        acc.potentialIncome += amount;
      } else {
        acc.potentialExpense += amount;
      }
      acc.netPlanned += item.kind === "income" ? amount : -amount;
      return acc;
    }, {
      activeCount: 0,
      dueCount: 0,
      todayCount: 0,
      overdueCount: 0,
      upcomingCount: 0,
      potentialExpense: 0,
      potentialIncome: 0,
      netPlanned: 0,
    });
  }

  let forecastDays = 30;
  let forecastGeneration = 0;
  async function renderForecast() {
    const host = document.getElementById("plansForecast");
    if (!host) return;
    const token = ++forecastGeneration, owner = state.token;
    host.classList.toggle("hidden", forecastDays === null);
    if (forecastDays === null) {
      host.replaceChildren();
      return;
    }
    host.textContent = "Загружаю планы…";
    try {
      const data = await loadForecast(forecastDays);
      if (token !== forecastGeneration || owner !== state.token) return;
      if (data.income_total == null) { host.textContent = "Нет данных прогноза"; return; }
      host.innerHTML = core.renderPlansForecastKpi(data);
      host.classList.toggle("long-totals",
        Array.from(host.querySelectorAll("strong")).some((amount) => amount.textContent.length > 9));
    } catch (error) {
      if (token === forecastGeneration && owner === state.token) host.textContent = "Не удалось загрузить прогноз";
    }
  }
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-plans-horizon]");
    if (!button) return;
    const days = button.dataset.plansHorizon === "all" ? null : Number(button.dataset.plansHorizon);
    if (days === forecastDays) return;
    forecastDays = days;
    void renderPlansSection();
  });

  async function renderPlansSection({refreshForecast = true} = {}) {
    const isHistoryTab = (state.plansTab || "due") === "history";
    document.getElementById("plansKpiGrid")?.classList.toggle("hidden", isHistoryTab);
    el.plansStatusTabs?.classList.toggle("hidden", isHistoryTab);
    el.plansHistoryEventTabs?.classList.toggle("hidden", !isHistoryTab);
    if (!el.plansList) return;
    if (isHistoryTab) {
      document.getElementById("plansPayouts").classList.add("hidden");
      el.plansList.textContent = "Загружаю историю…";
      try {
        const data = await planDetails("history");
        if (state.plansTab !== "history" || state.activeSection !== "plans") return;
        state.plansHistoryItems = Array.isArray(data.items) ? data.items : [];
      } catch (err) {
        if (!core.isAbortError(err) && state.plansTab === "history") {
          el.plansList.innerHTML = '<div class="panel-load-state panel-load-state-error" role="alert">Не удалось загрузить историю <button type="button" class="btn btn-secondary" data-plans-retry>Повторить</button></div>';
        }
        return;
      }
      const history = getFilteredHistoryItems();
      el.plansList.innerHTML = history.length ? history.map(renderHistoryCard).join("")
        : "<div class='panel muted-small'>История по выбранному фильтру пока пуста</div>";
      return;
    }
    core.syncSegmentedActive(document.getElementById("plansHorizonTabs"), "plans-horizon", String(forecastDays ?? "all"));
    const period = getPlanPeriodBounds(forecastDays);
    const matching = getFilteredPlans(getActivePlansForPeriod(period));
    const payouts = window.App.getRuntimeModule("work-payouts").plans(period, getFilteredPlans);
    const summary = summarizePlans([...matching, ...payouts]);
    const labels = { all: `Все сроки · ${summary.activeCount}`, overdue: `Просрочено${summary.overdueCount ? ` · ${summary.overdueCount}` : ""}`, due: `Сегодня${summary.todayCount ? ` · ${summary.todayCount}` : ""}`, upcoming: `Впереди · ${summary.upcomingCount}` };
    el.plansStatusTabs?.querySelectorAll("[data-plan-status]").forEach(button => { button.textContent = labels[button.dataset.planStatus]; });
    const status = state.plansStatusFilter || "all";
    const items = status === "all" ? matching : matching.filter(item => item.status === status);
    el.plansList.innerHTML = items.length ? items.map(item => renderPlanCard(item, { today: period.dateFrom })).join("")
      : payouts.some(row => status === "all" || row.status === status) ? "" : "<div class='panel muted-small'>Планов для выбранного фильтра пока нет</div>";
    if (refreshForecast) void renderForecast();
  }

  const editor = window.App.getRuntimeModule("plans-editor")({ state, el, core, operationModal, plansRecurrence });
  const { fillPlanModal, hydrateCreateReceiptItems, getValidatedPlanPayload } = editor;

  async function refreshAfterPlanMutation({ confirmed = false } = {}) {
    const itemCatalogFeature = getItemCatalogFeature();
    if (itemCatalogFeature.invalidateItemCatalogDependentCaches) {
      itemCatalogFeature.invalidateItemCatalogDependentCaches();
    } else {
      core.invalidateUiRequestCache?.("plans");
      core.invalidateUiRequestCache?.("item-catalog");
      core.invalidateUiRequestCache?.("item-brands");
      core.invalidateUiRequestCache?.("analytics");
      core.invalidateUiRequestCache?.("dashboard:highlights");
      core.invalidateUiRequestCache?.("op:receipt:templates");
      state.receiptTemplateHints = [];
      state.itemBrandsLoaded = false;
    }
    if (confirmed) {

      dashboardData.invalidateSummaryCache?.();
    }
    await loadPlans({ force: true });
    await window.App.getRuntimeModule?.("item-brands")?.loadItemBrands?.({ force: true });
    if (itemCatalogFeature.loadItemCatalog) {
      await itemCatalogFeature.loadItemCatalog({ force: true });
    }
    if (!confirmed) {
      return;
    }
    const jobs = [];
    const operationsFeature = getOperationsFeature();
    const dashboardFeature = getDashboardFeature();
    const analyticsFeature = getAnalyticsFeature();
    if (operationsFeature.loadOperations) {
      jobs.push({ label: "Операции", run: () => operationsFeature.loadOperations({ reset: true }) });
    }
    if (dashboardFeature.loadDashboard) {
      jobs.push({ label: "Дашборд", run: () => dashboardFeature.loadDashboard() });
    }
    if (dashboardFeature.loadDashboardOperations) {
      jobs.push({ label: "Планы на дашборде", run: () => dashboardFeature.loadDashboardOperations() });
    }
    if (analyticsFeature.loadAnalyticsSection) {
      jobs.push({ label: "Аналитика", run: () => analyticsFeature.loadAnalyticsSection({ force: true }) });
    }
    const results = await Promise.allSettled(jobs.map((job) => job.run()));
    const failed = [];
    for (let idx = 0; idx < results.length; idx += 1) {
      if (results[idx].status !== "rejected") {
        continue;
      }
      failed.push(jobs[idx].label);
    }
    if (failed.length > 0) {
      console.warn("Plan confirm post-refresh partial failure", failed);
    }
  }

  async function displayPlans(data) {
    state.plansItems = Array.isArray(data.items) ? data.items : [];
    if (state.activeSection === "plans") {
      await renderPlansSection();
      state.plansSectionHydrated = true;
    } else if (state.activeSection === "dashboard") {
      renderDashboardPlans();
      state.dashboardPlansHydrated = true;
    }
  }

  let plansRequest = 0;
  async function loadPlans(options = {}) {
    const seq = ++plansRequest, owner = state.currentUserId;
    if (state.activeSection === "plans") void window.App.getRuntimeModule("work-payouts").load();
    const { force = false } = options;
    const { signal = null } = options;
    const cacheKey = getPlansCacheKey();
    if (force) {
      core.invalidateUiRequestCache?.("plans");
      pendingDetails.clear();
    } else {
      const cached = core.getUiRequestCache?.(cacheKey, 30_000);
      if (cached?.plans?.items) {
        return displayPlans(cached.plans);
      }
    }
    if (!state.plansSectionHydrated && state.activeSection === "plans") {
      getLoadingSkeletons().renderPlansSectionSkeleton?.();
    }
    if (!state.dashboardPlansHydrated && state.activeSection === "dashboard") {
      getLoadingSkeletons().renderDashboardPlansSkeleton?.();
    }
    let plansData;
    try {
      plansData = await core.requestJson("/api/v1/plans", { headers: core.authHeaders(), signal });
    } catch (err) {
      if (core.isAbortError?.(err) || seq !== plansRequest || owner !== state.currentUserId) return;
      if (state.activeSection === "plans" && el.plansList) {
        el.plansList.innerHTML = `<div class="panel-load-state panel-load-state-error" role="alert">
          <span>Не удалось загрузить планы</span>
          <button class="btn btn-secondary btn-xs btn-icon" type="button" data-plans-retry title="Повторить" aria-label="Повторить">${window.App.icons.svg("refresh")}</button>
        </div>`;
      }
      throw err;
    }
    if (signal?.aborted || seq !== plansRequest || owner !== state.currentUserId) return;
    core.setUiRequestCache?.(cacheKey, { plans: plansData });
    await displayPlans(plansData);
  }

  async function setPlansTab(value, { revealPlan } = {}) {
    state.plansTab = value || "due";
    if (revealPlan && value !== "history" && !isPlanInPeriod(revealPlan, getPlanPeriodBounds(forecastDays))) {
      forecastDays = null;
    }
    core.syncSegmentedActive(el.plansTabTabs, "plan-tab", state.plansTab);
    await renderPlansSection();
  }

  async function setPlansKindFilter(value) {
    state.plansKindFilter = value || "all";
    core.syncSegmentedActive(el.plansKindTabs, "plan-kind", state.plansKindFilter);
    await renderPlansSection();
  }

  async function setPlansStatusFilter(value) {
    state.plansStatusFilter = value || "all";
    core.syncSegmentedActive(el.plansStatusTabs, "plan-status", state.plansStatusFilter);
    await renderPlansSection();
    getSessionFeature().savePreferencesDebounced?.(250);
  }

  async function setPlansHistoryEventFilter(value) {
    state.plansHistoryEventFilter = value || "all";
    core.syncSegmentedActive(el.plansHistoryEventTabs, "plan-history-event", state.plansHistoryEventFilter);
    await renderPlansSection();
    getSessionFeature().savePreferencesDebounced?.(250);
  }

  function applyPlansSearch() {
    renderPlansSection().catch((err) => core.setStatus(String(err)));
  }

  async function openCreatePlan() {
    await operationModal.openCreateModal();
    await fillPlanModal(null);
    operationModal.setCreateModalActivity?.(null, null);
  }

  async function openCreatePlanWithReceiptItem(item = {}) {
    await openCreatePlan();
    hydrateCreateReceiptItems([{
      template_id: item.template_id || item.id || null,
      category_id: item.category_id || null,
      brand_id: item.brand_id || null,
      brand_name: item.brand_name || "",
      brand_accent_color: item.brand_accent_color || "",
      brand_is_archived: Boolean(item.brand_is_archived),
      shop_name: item.shop_name || "",
      name: item.name || "",
      quantity: item.base_quantity || item.quantity || 1,
      unit_price: item.latest_unit_price || item.unit_price || 0,
    }]);
    operationModal.setCreateOperationMode("receipt");
    const scheduledDate = item.effective_date || item.next_date || core.getTodayIso();
    core.syncDateFieldValue(document.getElementById("opDate"), scheduledDate < core.getTodayIso() ? core.getTodayIso() : scheduledDate);
    operationModal.renderReceiptItems?.("create");
    operationModal.renderReceiptSummary?.("create");
    operationModal.updateCreatePreview?.();
  }

  let planOpenGeneration = 0;
  async function openPlanEdit(planId) {
    const generation = ++planOpenGeneration;
    const item = await core.requestJson(`/api/v1/plans/${Number(planId)}`, {
      headers: core.authHeaders(),
    });
    if (generation !== planOpenGeneration) return;
    await operationModal.openCreateModal();
    if (generation !== planOpenGeneration) return;
    await fillPlanModal(item);
    operationModal.setCreateModalActivity?.("plan", item.id);
  }

  async function submitPlanForm(event) {
    event.preventDefault();
    const payload = getValidatedPlanPayload();
    const editorVersion = editor.getContextVersion();
    const planId = Number(state.editPlanId || 0);
    const method = planId > 0 ? "PATCH" : "POST";
    const url = planId > 0 ? `/api/v1/plans/${planId}` : "/api/v1/plans";
    const saved = await window.App.receiptCodes.saveRequest(url, {
      method,
      headers: core.authHeaders(),
      body: JSON.stringify(payload),
    }, "create", payload.receipt_items);
    if (editor.getContextVersion() === editorVersion) {
      if (planId <= 0) {
        operationModal.closeCreateModal();
      } else {
        await fillPlanModal(saved);
        operationModal.setCreateModalActivity?.("plan", saved.id);
      }
    }
    await refreshAfterPlanMutation();
  }

  function findPlanById(planId) {
    return getPlanItems().find((item) => Number(item.id) === Number(planId)) || null;
  }

  function openPlanOperation(operationId) {
    return getOperationsFeature().openMoneyFlowSource({sourceKind: "operation", sourceId: Number(operationId)});
  }

  async function handlePlanAction(action, planId) {
    const item = findPlanById(planId);
    if (!item) {
      throw new Error("План не найден");
    }
    if (action === "edit") {
      await operationModal.openCreateModal();
      await fillPlanModal(item);
      operationModal.setCreateModalActivity?.("plan", item.id);
      return;
    }
    if (action === "confirm") {
      const {plan, operation} = await core.requestJson(`/api/v1/plans/${planId}/confirm`, {
        method: "POST",
        headers: core.authHeaders(),
      });
      state.plansItems = getPlanItems().map(previous => previous.id === plan.id ? plan : previous);
      const result = operation.kind === "income" ? "Доход записан" : "Расход записан";
      core.notify(`${result} за ${core.formatDateRu(operation.operation_date)} · ${plansRender.getPlanTitle(item)}`, {
        type: "success", durationMs: 12000,
        action: {label: "Открыть операцию", onClick: () => openPlanOperation(operation.id)},
      });
      try {
        await refreshAfterPlanMutation({ confirmed: true });
      } catch {
        await renderPlansSection();
        renderDashboardPlans();
        core.notify("Операция сохранена. Не удалось обновить все списки.", {type: "info"});
      }
      return;
    }
    if (action === "skip") {
      await core.requestJson(`/api/v1/plans/${planId}/skip`, {
        method: "POST",
        headers: core.authHeaders(),
      });
      await refreshAfterPlanMutation();
      return;
    }
    if (action === "delete") {
      core.runDestructiveAction({
        confirmTitle: "Удалить план №" + planId + "?",
        confirmMessage: [
          item.title || item.category_name, item.scheduled_date && core.formatDateRu(item.scheduled_date),
          item.amount != null && core.formatMoney(item.original_amount ?? item.amount, {currency: item.currency}),
        ].filter(Boolean).join(" · ") || "План будет удалён.",
        doDelete: async () => {
          await core.requestJson(`/api/v1/plans/${planId}`, {
            method: "DELETE",
            headers: core.authHeaders(),
          });
        },
        onAfterDelete: async () => {
          await refreshAfterPlanMutation();
        },
        onDeleteError: "Не удалось удалить план",
      });
    }
  }

  function handlePlanActionClick(event) {
    if (event.__planActionHandled) {
      return;
    }
    const menuTrigger = event.target.closest("button[data-plan-menu-trigger]");
    if (menuTrigger) {
      const planId = String(menuTrigger.dataset.planMenuTrigger || "");
      const menu = document.querySelector(`.plan-card-actions-popover[data-plan-menu="${planId}"]`);
      const card = menuTrigger.closest(".plan-card");
      const pickerUtils = getPickerUtils();
      if (menu && pickerUtils?.setPopoverOpen) {
        const owners = [menuTrigger, menuTrigger.parentElement].filter(Boolean);
        const clearOpenState = () => {
          card?.classList.remove("plan-card-menu-open");
        };
        const shouldOpen = menu.classList.contains("hidden");
        document.querySelectorAll(".plan-card.plan-card-menu-open").forEach((node) => {
          if (node !== card) {
            node.classList.remove("plan-card-menu-open");
          }
        });
        document.querySelectorAll(".plan-card-actions-popover:not(.hidden)").forEach((node) => {
          if (node !== menu) {
            pickerUtils.setPopoverOpen(node, false, {
              owners: Array.isArray(node.__appPopoverOwners) ? node.__appPopoverOwners : [],
            });
            (Array.isArray(node.__appPopoverOwners) ? node.__appPopoverOwners : []).forEach((owner) => owner?.blur?.());
          }
        });
        pickerUtils.setPopoverOpen(menu, shouldOpen, { owners, onClose: clearOpenState });
        if (card) {
          card.classList.toggle("plan-card-menu-open", shouldOpen);
        }
        if (!shouldOpen) {
          clearOpenState();
          menuTrigger.blur?.();
        }
      }
      return;
    }
    const receiptBtn = event.target.closest("button[data-plan-receipt-view-id]");
    if (receiptBtn) {
      const item = findPlanById(Number(receiptBtn.dataset.planReceiptViewId || 0));
      const operationsFeature = getOperationsFeature();
      if (item?.id && operationsFeature.openOperationReceiptModal) {
        operationsFeature.openOperationReceiptModal({
          ...item,
          operation_date: item.due_date || item.operation_date || core.getTodayIso(),
        });
      }
      return;
    }
    const openPlanBtn = event.target.closest("button[data-open-plan-id]");
    if (openPlanBtn) {
      openPlanEdit(Number(openPlanBtn.dataset.openPlanId)).catch((err) => core.setStatus(String(err)));
      return;
    }
    const historyOperationBtn = event.target.closest("button[data-plan-history-operation-id]");
    if (historyOperationBtn) {
      openPlanOperation(historyOperationBtn.dataset.planHistoryOperationId).catch((err) => core.setStatus(String(err)));
      return;
    }
    const btn = event.target.closest("button[data-plan-action]");
    if (!btn) {
      const card = event.target.closest("article[data-plan-card-edit-id]");
      if (!card) {
        return;
      }
      const clickedInteractive = event.target.closest("button, a, input, select, textarea, label, .app-popover");
      if (clickedInteractive) {
        return;
      }
      const planId = Number(card.dataset.planCardEditId || 0);
      if (planId) {
        handlePlanAction("edit", planId).catch((err) => core.setStatus(String(err)));
      }
      return;
    }
    const menu = btn.closest(".plan-card-actions-popover");
    const pickerUtils = getPickerUtils();
    if (menu && pickerUtils?.setPopoverOpen) {
      const onClose = typeof menu.__appPopoverOnClose === "function" ? menu.__appPopoverOnClose : null;
      pickerUtils.setPopoverOpen(menu, false, {
        owners: Array.isArray(menu.__appPopoverOwners) ? menu.__appPopoverOwners : [],
      });
      (Array.isArray(menu.__appPopoverOwners) ? menu.__appPopoverOwners : []).forEach((owner) => owner?.blur?.());
      if (onClose) {
        onClose();
      } else {
        menu.closest(".plan-card")?.classList.remove("plan-card-menu-open");
      }
    }
    const action = btn.dataset.planAction || "";
    const planId = Number(btn.dataset.planId || 0);
    if (!planId || !action) {
      return;
    }
    event.__planActionHandled = true;
    const meta = {
      confirm: { pendingText: "Записываем…" },
      skip: { pendingText: "Обновление...", successMessage: "План обновлен" },
    }[action];
    if (!meta) {
      handlePlanAction(action, planId).catch((err) => core.setStatus(String(err)));
      return;
    }
    core.runAction({
      button: btn,
      pendingText: meta.pendingText,
      successMessage: meta.successMessage,
      errorPrefix: "Ошибка работы с планом",
      action: () => handlePlanAction(action, planId),
    });
  }

  plansDashboard.bindDashboardPlansPeriodOptions?.();

  const api = {
    loadPlans,
    renderPlansSection,
    renderDashboardPlans,
    renderPlanCardMarkup: renderPlanCard,
    setPlansTab,
    setPlansKindFilter,
    setPlansStatusFilter,
    setPlansHistoryEventFilter,
    setDashboardPlansPeriod,
    openDashboardPlansPeriodPopover,
    applyPlansSearch,
    openCreatePlan,
    openCreatePlanWithReceiptItem,
    openPlanEdit,
    resetEditorContext: editor.clearContext,
    isResumingPlan: editor.isResuming,
    submitPlanForm,
    handlePlanActionClick,
    syncPlanRecurrenceUi,
    togglePlanWeekday,
  };

  window.App.registerRuntimeModule?.("plans", api);

  document.addEventListener("keydown", (event) => {
    const card = event.target.closest?.("article[data-plan-card-edit-id]");
    if (!card || event.target !== card) {
      return;
    }
    if (event.key !== "Enter" && event.key !== " ") {
      return;
    }
    event.preventDefault();
    const planId = Number(card.dataset.planCardEditId || 0);
    if (planId) {
      handlePlanAction("edit", planId).catch((err) => core.setStatus(String(err)));
    }
  });

  document.addEventListener("click", (event) => {
    const btn = event.target.closest?.(".plan-card-actions-popover button[data-plan-action]");
    if (!btn) {
      return;
    }
    handlePlanActionClick(event);
  });
})();
