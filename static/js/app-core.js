(() => {
  const state = window.App.createAppState ? window.App.createAppState() : {};
  const el = window.App.createAppElements ? window.App.createAppElements() : {};

  function normalizeStatusMessage(message) {
    const raw = String(message || "").trim();
    return raw.replace(/^Error:\s*/i, "");
  }

  function inferStatusType(message) {
    const normalized = normalizeStatusMessage(message).toLowerCase();
    if (/(ошибк|сессия|истек|не удалось|неверн|invalid|denied|forbidden|unauthorized)/.test(normalized)) {
      return "error";
    }
    if (/(успеш|сохран|готов|добавл|обновл|удален|восстанов)/.test(normalized)) {
      return "success";
    }
    return "info";
  }

  function hideLoginAlert() {
    if (!el.loginAlert) {
      return;
    }
    el.loginAlert.textContent = "";
    el.loginAlert.classList.add("hidden");
    el.loginAlert.classList.remove("is-error", "is-success", "is-info");
  }

  function showLoginAlert(message, type = "error") {
    if (!el.loginAlert) {
      return;
    }
    el.loginAlert.textContent = normalizeStatusMessage(message);
    el.loginAlert.classList.remove("hidden", "is-error", "is-success", "is-info");
    el.loginAlert.classList.add(`is-${type}`);
    el.loginTelegramHint?.classList.add("hidden");
  }

  function setStatus(message, forLogin = false) {
    const normalized = normalizeStatusMessage(message);
    if (!normalized) {
      return;
    }
    const type = inferStatusType(normalized);
    if (forLogin) {
      showLoginAlert(normalized, type);
      return;
    }
    if (window.App?.core?.notify) {
      window.App.core.notify(normalized, { type });
    }
  }

  function authHeaders() {
    return {
      "Content-Type": "application/json",
      Authorization: `Bearer ${state.token}`,
    };
  }

  function showLogin(message = "", options = {}) {
    const preserveAlert = options?.preserveAlert === true;
    setMobileNavOpen(false);
    el.loginScreen.classList.remove("hidden");
    el.loginLoading?.classList.add("hidden");
    el.loginContent?.classList.remove("hidden");
    el.appShell.classList.add("hidden");
    if (message) {
      setStatus(message, true);
      return;
    }
    if (preserveAlert) {
      return;
    }
    if (el.loginAlert && !el.loginAlert.classList.contains("hidden") && String(el.loginAlert.textContent || "").trim()) {
      return;
    }
    hideLoginAlert();
  }

  function showSessionChecking(message = "Проверяем сессию...") {
    setMobileNavOpen(false);
    el.loginScreen.classList.remove("hidden");
    el.loginLoading?.classList.remove("hidden");
    el.loginContent?.classList.add("hidden");
    el.appShell.classList.add("hidden");
    const label = el.loginLoading?.querySelector("span");
    if (label) label.textContent = message;
  }

  function showApp() {
    el.loginScreen.classList.add("hidden");
    el.loginLoading?.classList.add("hidden");
    el.loginContent?.classList.add("hidden");
    el.appShell.classList.remove("hidden");
    setMobileNavOpen(false);
    hideLoginAlert();
    startCurrencyIconObserver(el.appShell);
    decorateCurrencyIcons(el.appShell);
  }

  function closeAllMenus() {
    // user dropdown is intentionally removed; keep API for backward compatibility
    setMobileNavOpen(false);
  }

  function isMobileViewport() {
    return window.matchMedia("(max-width: 900px)").matches;
  }

  function setMobileNavOpen(isOpen) {
    const next = Boolean(isOpen) && isMobileViewport();
    state.mobileNavOpen = next;
    document.body.classList.toggle("nav-open", next);
    el.appShell?.classList.toggle("mobile-nav-open", next);
    if (el.mobileNavOverlay) {
      el.mobileNavOverlay.classList.toggle("hidden", !next);
    }
    if (el.mobileNavToggleBtn) {
      el.mobileNavToggleBtn.setAttribute("aria-expanded", next ? "true" : "false");
    }
    if (next) {
      window.requestAnimationFrame(() => {
        el.sidebarNav
          ?.querySelector(".nav-btn.active")
          ?.scrollIntoView({ block: "nearest", inline: "nearest" });
      });
    }
  }

  function toggleMobileNav() {
    setMobileNavOpen(!state.mobileNavOpen);
  }

  function closeMobileNav() {
    setMobileNavOpen(false);
  }

  function syncSegmentedActive(container, attr, value) {
    if (!container) {
      return;
    }
    const buttons = container.querySelectorAll(`button[data-${attr}]`);
    const dataAttr = `data-${attr}`;
    for (const btn of buttons) {
      const selected = btn.getAttribute(dataAttr) === value;
      btn.classList.toggle("active", selected);
      if (btn.hasAttribute("aria-pressed") || container.classList.contains("choice-grid")) {
        btn.setAttribute("aria-pressed", String(selected));
      }
    }
  }

  // A drag from a field to the backdrop produces a click on their common
  // ancestor. Only a press AND release on the same backdrop may dismiss it.
  const backdropSelector = '.modal, [data-modal-layer], dialog';
  function backdropAt(event) {
    const target = event.target;
    if (!target?.matches?.(backdropSelector)) return null;
    if (target.tagName === 'DIALOG') {
      const rect = target.getBoundingClientRect();
      if (event.clientX >= rect.left && event.clientX <= rect.right &&
          event.clientY >= rect.top && event.clientY <= rect.bottom) return null;
    }
    return target;
  }
  let backdropGesture = null;
  document.addEventListener('pointerdown', event => {
    backdropGesture = event.isPrimary && event.button === 0 ? {
      backdrop: backdropAt(event), id: event.pointerId,
      x: event.clientX, y: event.clientY, released: false,
    } : null;
  }, true);
  document.addEventListener('pointerup', event => {
    if (!backdropGesture || event.pointerId !== backdropGesture.id) return;
    backdropGesture.released = backdropAt(event) === backdropGesture.backdrop &&
      Math.hypot(event.clientX - backdropGesture.x, event.clientY - backdropGesture.y) <= 8;
  }, true);
  document.addEventListener('pointercancel', () => {backdropGesture = null;}, true);
  window.addEventListener('blur', () => {backdropGesture = null;});
  document.addEventListener('click', event => {
    const gesture = backdropGesture;
    backdropGesture = null;
    // Preserve keyboard activation and explicit programmatic clicks.
    if (!event.detail || !event.target?.matches?.(backdropSelector)) return;
    if (!gesture?.released || !gesture.backdrop || gesture.backdrop !== backdropAt(event)) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);

  const modalOpeners = new WeakMap();
  const focusableControls = 'a[href], button, input, textarea, select, summary, [tabindex]';

  function keepTabInsideModal(event) {
    if (event.key !== "Tab" || event.defaultPrevented || document.querySelector("dialog:modal")) return;
    const modal = getTopVisibleModal();
    if (!modal) return;
    const portals = [...document.querySelectorAll(".app-popover:not(.hidden)")].filter(popover =>
      !modal.contains(popover) && popover.__appPopoverOwners?.some(owner => modal.contains(owner))
    );
    const scopes = [modal, ...portals];
    const controls = scopes.flatMap(scope => [...scope.querySelectorAll(focusableControls)]).filter(node =>
      node.tabIndex >= 0 && !node.matches(":disabled") && !node.closest("[inert]") && node.getClientRects().length
      && getComputedStyle(node).visibility === "visible"
    );
    const active = document.activeElement;
    const index = controls.indexOf(active);
    const next = index < 0 ? null : controls[index + (event.shiftKey ? -1 : 1)];
    const scope = scopes.find(node => node.contains(active));
    // The browser handles traversal within a scope, including segments of native date fields.
    if (next && scope?.contains(next)) return;
    event.preventDefault();
    (next || (event.shiftKey ? controls.at(-1) : controls[0]))?.focus();
  }

  let modalStackCounter = 0;
  let modalStackObserver = null;
  const MODAL_STACK_BASE_Z_INDEX = 200;
  const MODAL_LAYER_SELECTOR = ".modal, [data-modal-layer]";

  function getVisibleModalLayers() {
    return Array.from(document.querySelectorAll(MODAL_LAYER_SELECTOR))
      .filter((node) => !node.classList.contains("hidden"));
  }

  function bringModalToFront(modal, opener = document.activeElement) {
    if (!modal?.matches?.(MODAL_LAYER_SELECTOR)) {
      return;
    }
    if (!modal.dataset.modalStackIndex && opener instanceof HTMLElement && !modal.contains(opener)) {
      modalOpeners.set(modal, opener);
    }
    modalStackCounter += 1;
    modal.dataset.modalStackIndex = String(modalStackCounter);
    modal.style.zIndex = String(MODAL_STACK_BASE_Z_INDEX + modalStackCounter);
    document.querySelectorAll(".modal-front").forEach((node) => {
      if (node !== modal) {
        node.classList.remove("modal-front");
      }
    });
    modal.classList.add("modal-front");
  }

  function getTopVisibleModal() {
    const visible = getVisibleModalLayers();
    if (!visible.length) {
      return null;
    }
    return visible
      .map((modal, index) => ({ modal, index }))
      .sort((aItem, bItem) => {
      const a = aItem.modal;
      const b = bItem.modal;
      const stackA = Number(a.dataset.modalStackIndex || 0);
      const stackB = Number(b.dataset.modalStackIndex || 0);
      if (stackA !== stackB) {
        return stackB - stackA;
      }
      const zA = Number(window.getComputedStyle(a).zIndex || 0);
      const zB = Number(window.getComputedStyle(b).zIndex || 0);
      if (zA !== zB) {
        return zB - zA;
      }
      return bItem.index - aItem.index;
    })[0]?.modal || null;
  }

  function markModalClosed(modal) {
    if (!modal?.matches?.(MODAL_LAYER_SELECTOR)) {
      return;
    }
    modal.classList.remove("modal-front");
    modal.style.zIndex = "";
    delete modal.dataset.modalStackIndex;
    const opener = modalOpeners.get(modal);
    modalOpeners.delete(modal);
    const next = getTopVisibleModal();
    if (next) {
      bringModalToFront(next);
    } else {
      modalStackCounter = 0;
    }
    if (opener?.isConnected && opener.getClientRects().length && (!next || next.contains(opener))) {
      opener.focus({preventScroll: true});
    }
  }

  function installModalStackObserver() {
    if (modalStackObserver || !document.body || typeof MutationObserver === "undefined") {
      return;
    }
    document.addEventListener("keydown", keepTabInsideModal);
    modalStackObserver = new MutationObserver((mutations) => {
      for (const mutation of mutations) {
        const modal = mutation.target;
        if (!(modal instanceof HTMLElement) || !modal.matches(MODAL_LAYER_SELECTOR)) {
          continue;
        }
        const previousClasses = String(mutation.oldValue || "").split(/\s+/);
        const wasHidden = previousClasses.includes("hidden");
        const isHidden = modal.classList.contains("hidden");
        if (wasHidden && !isHidden && !modal.dataset.modalStackIndex) {
          bringModalToFront(modal);
        } else if (!wasHidden && isHidden && modal.dataset.modalStackIndex) {
          markModalClosed(modal);
        }
      }
    });
    modalStackObserver.observe(document.body, {
      attributes: true,
      attributeFilter: ["class"],
      attributeOldValue: true,
      subtree: true,
    });
    getVisibleModalLayers().forEach((modal) => bringModalToFront(modal));
  }

  function syncAllPeriodTabs(value) {
    for (const container of el.periodTabGroups) {
      syncSegmentedActive(container, "period", value);
    }
  }

  function getCoreUtils() {
    return window.App?.coreUtils;
  }

  function formatAmount(value) {
    return getCoreUtils().formatAmount(value);
  }

  function formatRateAmount(value, digits = 6) {
    return getCoreUtils().formatRateAmount(value, digits);
  }

  function formatRateDisplay(value, minDigits = 4, maxDigits = 6) {
    return getCoreUtils().formatRateDisplay(value, minDigits, maxDigits);
  }

  function getUiSettings() {
    const base = getCoreUtils().getUiSettings(state);
    const next = { ...base };

    if (el.currencySelect?.value) {
      next.currency = normalizeCurrencyCode(el.currencySelect.value || "BYN");
    }
    if (el.currencyPositionSelect?.value) {
      next.currencyPosition = el.currencyPositionSelect.value === "prefix" ? "prefix" : "suffix";
    }
    if (el.showDashboardAnalyticsToggle) {
      next.showDashboardAnalytics = Boolean(el.showDashboardAnalyticsToggle.checked);
    }
    if (el.showDashboardOperationsToggle) {
      next.showDashboardOperations = Boolean(el.showDashboardOperationsToggle.checked);
    }
    if (el.showDashboardDebtsToggle) {
      next.showDashboardDebts = Boolean(el.showDashboardDebtsToggle.checked);
    }
    if (el.dashboardOperationsLimitSelect?.value) {
      const opsLimit = Number(el.dashboardOperationsLimitSelect.value || 8);
      next.dashboardOperationsLimit = [5, 8, 12].includes(opsLimit) ? opsLimit : 8;
    }
    if (el.uiScaleRange?.value) {
      const scale = Number(el.uiScaleRange.value || 100);
      next.scalePercent = Number.isFinite(scale) ? Math.max(85, Math.min(115, Math.round(scale))) : 100;
    }

    return next;
  }

  function resolveCurrencyConfig(currencyCode, positionValue) {
    return getCoreUtils().resolveCurrencyConfig(currencyCode, positionValue);
  }

  function normalizeCurrencyCode(value, fallback = "BYN") {
    return getCoreUtils().normalizeCurrencyCode(value, fallback);
  }

  function getCurrencyConfig() {
    const ui = getUiSettings();
    return resolveCurrencyConfig(ui.currency, ui.currencyPosition);
  }

  function getTrackedCurrencies() {
    return getCoreUtils().getTrackedCurrencies(state);
  }

  function getSelectableCurrencies(options = {}) {
    return getCoreUtils().getSelectableCurrencies(state, options);
  }

  function formatCurrencyLabel(currencyCode, options = {}) {
    return getCoreUtils().formatCurrencyLabel(currencyCode, options);
  }

  function formatCurrencySymbol(currencyCode) {
    return getCoreUtils().formatCurrencySymbol(currencyCode);
  }

  function formatMoney(value, options = {}) {
    return getCoreUtils().formatMoney(state, value, options);
  }

  function evaluateMathExpression(value, precisionDigits = 2) {
    return getCoreUtils().evaluateMathExpression(value, precisionDigits);
  }

  function resolveMoneyInput(value, fallback = 0) {
    return getCoreUtils().resolveMoneyInput(value, fallback);
  }

  function resolveRateInput(value, fallback = 0, digits = 6) {
    return getCoreUtils().resolveRateInput(value, fallback, digits);
  }

  function applyUiScale(scalePercent) {
    getCoreUtils().applyUiScale(el, scalePercent);
  }

  function applyMoneyInputs(config = null) {
    getCoreUtils().applyMoneyInputs(el, state, config);
  }

  function decorateCurrencyIcons(root = null) {
    return getCoreUtils().decorateCurrencyIcons(root || document.body);
  }

  function startCurrencyIconObserver(root = null) {
    return getCoreUtils().startCurrencyIconObserver(root || document.body);
  }

  function isDashboardDebtsVisible() {
    return getUiSettings().showDashboardDebts;
  }

  function formatDateRu(value) {
    return getCoreUtils().formatDateRu(value);
  }

  function parseDateInputValue(value) {
    return getCoreUtils().parseDateInputValue(value);
  }

  function normalizeDateInputValue(value) {
    return getCoreUtils().normalizeDateInputValue(value);
  }

  function normalizeDateFieldValue(value, inputType = "text") {
    return getCoreUtils().normalizeDateFieldValue(value, inputType);
  }

  function syncDateFieldValue(node, value) {
    return getCoreUtils().syncDateFieldValue(node, value);
  }

  function getTodayIso() {
    return getCoreUtils().getTodayIso();
  }

  function kindLabel(kind) {
    return getCoreUtils().kindLabel(kind);
  }

  function formatPeriodLabel(dateFrom, dateTo) {
    return getCoreUtils().formatPeriodLabel(dateFrom, dateTo);
  }

  function getPreferenceTimeZone() {
    return getCoreUtils().getPreferenceTimeZone(state);
  }

  function getPeriodBounds(period) {
    return getCoreUtils().getPeriodBounds(state, period);
  }

  window.App = {
    icons: window.App.icons,
    theme: window.App.theme,
    state,
    el,
    core: {
      setStatus,
      authHeaders,
      showLogin,
      showSessionChecking,
      showApp,
    closeAllMenus,
    setMobileNavOpen,
    toggleMobileNav,
    closeMobileNav,
    isMobileViewport,
    isTelegramWebApp() {
      return state.telegramWebAppAvailable === true;
    },
	    syncSegmentedActive,
	      bringModalToFront,
	      getTopVisibleModal,
	      markModalClosed,
        installModalStackObserver,
      syncAllPeriodTabs,
      formatAmount,
      formatRateAmount,
      formatRateDisplay,
      formatMoney,
      formatCurrencyLabel,
      formatCurrencySymbol,
      evaluateMathExpression,
      resolveMoneyInput,
      resolveRateInput,
      formatDateRu,
      formatDateTimeRu: (value) => getCoreUtils().formatDateTimeRu(value, state),
      parseDateInputValue,
      normalizeDateInputValue,
      normalizeDateFieldValue,
      syncDateFieldValue,
      getTodayIso,
      kindLabel,
      formatPeriodLabel,
      getPreferenceTimeZone,
      getCurrencyConfig,
      getTrackedCurrencies,
      getSelectableCurrencies,
      normalizeCurrencyCode,
      resolveCurrencyConfig,
      getUiSettings,
      applyUiScale,
      applyMoneyInputs,
      decorateCurrencyIcons,
      startCurrencyIconObserver,
      isDashboardDebtsVisible,
      getPeriodBounds,
      hideLoginAlert,
      showLoginAlert,
      inferStatusType,
    },
    actions: {},
  };
})();
