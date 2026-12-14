(() => {
  const { state, el, core, actions } = window.App;
  let bound = false;
  let operationsObserver = null;
  let categoriesObserver = null;
  const pickerUtils = getPickerUtils();

  function getSessionFeature() {
    return window.App.getRuntimeModule?.("session") || {};
  }

  function getCategoryActions() {
    return window.App.getRuntimeModule?.("category-actions") || {};
  }

  function getDashboardFeature() {
    return window.App.getRuntimeModule?.("dashboard") || {};
  }

  function getAnalyticsFeature() {
    return window.App.getRuntimeModule?.("analytics") || {};
  }

  function getOperationsFeature() {
    return window.App.getRuntimeModule?.("operations") || {};
  }

  function getPlansFeature() {
    return window.App.getRuntimeModule?.("plans") || {};
  }

  function getItemCatalogFeature() {
    return window.App.getRuntimeModule?.("item-catalog") || {};
  }

  function getOperationModal() {
    return window.App.getRuntimeModule?.("operation-modal") || {};
  }

  function getFinanceCalculator() {
    return window.App.getRuntimeModule?.("finance-calculator") || {};
  }

  function bindFeatureHandlers() {
    async function refreshOperationsPeriodViews() {
      const sessionFeature = getSessionFeature();
      const operationsFeature = getOperationsFeature();
      await sessionFeature.savePreferences?.();
      await operationsFeature.loadOperations?.({ reset: true, force: true });
    }

    const operationsPeriodControls = getOperationsPeriodControls({
      state,
      el,
      core,
      pickerUtils,
      getOperationsFeature,
      getOperationModal,
      refreshOperationsPeriodViews,
    });

    function setPeriodCustomMode(mode) {
      const nextMode = mode === "range" ? "range" : "day";
      if (el.customPeriodMode) {
        el.customPeriodMode.value = nextMode;
      }
      if (el.periodCustomModeTabs) {
        core.syncSegmentedActive(el.periodCustomModeTabs, "period-custom-mode", nextMode);
      }
      const today = core.getTodayIso();
      if (nextMode === "day") {
        const fromValue = el.customDateFrom?.value || "";
        const toValue = el.customDateTo?.value || "";
        const nextDay = fromValue && fromValue === toValue
          ? fromValue
          : (fromValue || state.customDateFrom || today);
        core.syncDateFieldValue(el.customDayDate, nextDay);
      } else {
        const dayValue = el.customDayDate?.value || state.customDateFrom || today;
        if (!el.customDateFrom?.value || el.customDateFrom.value === el.customDateTo?.value) {
          core.syncDateFieldValue(el.customDateFrom, dayValue);
        }
        if (!el.customDateTo?.value) {
          core.syncDateFieldValue(el.customDateTo, dayValue);
        }
      }
      el.customDayField?.classList.toggle("hidden", nextMode !== "day");
      el.customRangeFields?.classList.toggle("hidden", nextMode !== "range");
      if (el.submitPeriodCustomBtn) {
        window.App.icons.apply(el.submitPeriodCustomBtn, "save", nextMode === "day" ? "Показать день" : "Применить период");
      }
    }

    function resolvePeriodCustomBounds() {
      const mode = el.customPeriodMode?.value === "range" ? "range" : "day";
      if (mode === "day") {
        const day = core.parseDateInputValue(el.customDayDate?.value || "");
        return day ? { from: day, to: day, mode } : { from: "", to: "", mode };
      }
      return {
        from: core.parseDateInputValue(el.customDateFrom.value),
        to: core.parseDateInputValue(el.customDateTo.value),
        mode,
      };
    }

    function getCreateFormActionMeta() {
      if (state.createFlowMode === "plan") {
        const isEditPlan = Number(state.editPlanId || 0) > 0;
        return {
          pendingText: isEditPlan ? "Сохранение..." : "Добавление...",
          successMessage: getPlansFeature().isResumingPlan?.()
            ? "План возобновлён и добавлен в регулярные"
            : isEditPlan ? "План обновлён" : "План создан",
          errorPrefix: isEditPlan ? "Ошибка сохранения плана" : "Ошибка создания плана",
        };
      }
      const isDebt = el.opEntryMode?.value === "debt";
      const isCurrency = el.opEntryMode?.value === "currency";
      if (isCurrency) {
        return {
          pendingText: "Сохранение...",
          successMessage: "Валютная сделка сохранена",
          errorPrefix: "Ошибка сохранения валютной сделки",
        };
      }
      if (!isDebt) {
        return {
          pendingText: "Добавление...",
          successMessage: "Операция добавлена",
          errorPrefix: "Ошибка добавления операции",
        };
      }
      const isDebtEdit = Number(state.editDebtCreateId || 0) > 0;
      return {
        pendingText: isDebtEdit ? "Сохранение..." : "Добавление...",
        successMessage: isDebtEdit ? "Долг обновлён" : "Долг создан",
        errorPrefix: isDebtEdit ? "Ошибка сохранения долга" : "Ошибка создания долга",
      };
    }

    el.createForm.addEventListener("submit", (event) => {
      const meta = getCreateFormActionMeta();
      const plansFeature = getPlansFeature();
      const operationsFeature = getOperationsFeature();
      core.runAction({
        button: event.submitter || document.getElementById("submitCreateOperationBtn"),
        pendingText: meta.pendingText,
        successMessage: meta.successMessage,
        errorPrefix: meta.errorPrefix,
        action: () => (
          state.createFlowMode === "plan"
            ? plansFeature.submitPlanForm?.(event)
            : operationsFeature.createOperation?.(event)
        ),
      });
    });

    el.editForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const operationsFeature = getOperationsFeature();
      const save = () => core.runAction({
        button: event.submitter || document.getElementById("submitEditOperationBtn"),
        pendingText: "Сохранение...",
        successMessage: "Операция обновлена",
        errorPrefix: "Ошибка сохранения операции",
        action: () => operationsFeature.updateOperation?.(event),
      });
      if (!state.editDebtMovement && state.editSplitVersion && el.editOperationMode.value === 'receipt') {
        const kept = new Set(state.editReceiptItems.flatMap(item =>
          (item.debt_shares || []).map(p => p.counterparty.trim().replace(/\s+/g, ' ').toLowerCase())));
        const removed = state.editSplitNames.filter(name => !kept.has(name.toLowerCase()));
        if (removed.length) {
          core.showConfirm('При сохранении удалятся долги по этому чеку для ' + removed.join(', ') + '.', save,
            {title:'Убрать доли из чека?', confirmLabel:'Убрать и сохранить'});
          return;
        }
      }
      save();
    });

    el.categoryModalForm.addEventListener("submit", (event) => {
      core.runAction({
        button: event.submitter || document.getElementById("submitCreateCategoryBtn"),
        pendingText: "Добавление...",
        successMessage: "Категория добавлена",
        errorPrefix: "Ошибка добавления категории",
        action: () => getCategoryActions().createCategory?.(event),
      });
    });

    el.editCategoryForm.addEventListener("submit", (event) => {
      core.runAction({
        button: event.submitter || document.getElementById("submitEditCategoryBtn"),
        pendingText: "Сохранение...",
        successMessage: "Категория обновлена",
        errorPrefix: "Ошибка обновления категории",
        action: () => getCategoryActions().updateCategory?.(event),
      });
    });

    el.editGroupForm.addEventListener("submit", (event) => {
      core.runAction({
        button: event.submitter || document.getElementById("submitEditGroupBtn"),
        pendingText: "Сохранение...",
        successMessage: "Группа обновлена",
        errorPrefix: "Ошибка обновления группы",
        action: () => getCategoryActions().updateGroup?.(event),
      });
    });

    el.groupModalForm.addEventListener("submit", (event) => {
      core.runAction({
        button: event.submitter || document.getElementById("submitCreateGroupBtn"),
        pendingText: "Создание...",
        successMessage: "Группа создана",
        errorPrefix: "Ошибка создания группы",
        action: () => getCategoryActions().createGroup?.(event),
      });
    });

    if (el.itemTemplateForm && getItemCatalogFeature().submitItemTemplateForm) {
      el.itemTemplateForm.addEventListener("submit", (event) => {
        const itemCatalogFeature = getItemCatalogFeature();
        core.runAction({
          button: event.submitter || document.getElementById("submitItemTemplateBtn"),
          pendingText: "Сохранение...",
          successMessage: "Позиция сохранена",
          errorPrefix: "Ошибка сохранения позиции",
          action: () => itemCatalogFeature.submitItemTemplateForm?.(event),
        });
      });
    }
    if (el.sourceGroupForm && getItemCatalogFeature().submitSourceGroupForm) {
      el.sourceGroupForm.addEventListener("submit", (event) => {
        const itemCatalogFeature = getItemCatalogFeature();
        const isEdit = Boolean(String(state.editItemSourceName || "").trim());
        core.runAction({
          button: event.submitter || document.getElementById("submitSourceGroupBtn"),
          pendingText: "Сохранение...",
          successMessage: isEdit ? "Источник сохранен" : "Источник создан",
          errorPrefix: isEdit ? "Ошибка сохранения источника" : "Ошибка создания источника",
          action: () => itemCatalogFeature.submitSourceGroupForm?.(event),
        });
      });
    }

    for (const container of el.periodTabGroups) {
      container.addEventListener("click", (event) => {
        const btn = event.target.closest("button[data-period]");
        if (!btn) {
          return;
        }
        if (btn.dataset.period === state.period && ["day", "week", "month", "year"].includes(btn.dataset.period || "")) {
          operationsPeriodControls.openQuickPeriodPopover(btn.dataset.period, btn);
          return;
        }
        if (btn.dataset.period === "custom") {
          operationsPeriodControls.openCustomRange();
          return;
        }
        if (btn.dataset.period === state.period) {
          return;
        }
        state.period = btn.dataset.period;
        core.syncAllPeriodTabs(state.period);
        core.runAction({
          errorPrefix: "Ошибка сохранения периода",
          action: async () => {
            const operationsFeature = getOperationsFeature();
            if (state.period === "all_time" && operationsFeature.ensureAllTimeBounds) {
              await operationsFeature.ensureAllTimeBounds();
            }
            await refreshOperationsPeriodViews();
          },
        });
      });
    }

    if (el.operationsPeriodTrigger) {
      el.operationsPeriodTrigger.addEventListener("click", () => {
        operationsPeriodControls.openQuickPeriodPopover(state.period || "day", el.operationsPeriodTrigger);
      });
    }

    document.querySelectorAll("[data-operations-period-step]").forEach((btn) => {
      btn.addEventListener("click", () => {
        operationsPeriodControls.shiftPeriod(Number(btn.dataset.operationsPeriodStep || 0));
      });
    });

    if (el.quickCustomRangeBtn) {
      el.quickCustomRangeBtn.addEventListener("click", () => {
        operationsPeriodControls.openCustomRange();
      });
    }

    el.operationsBody?.addEventListener("click", (event) => {
      if (event.target.closest("button[data-search-all-dates]")) {
        operationsPeriodControls.applyPeriodChoice("all_time");
      }
    });

    if (el.operationsPeriodOptions) {
      el.operationsPeriodOptions.addEventListener("click", (event) => {
        const choiceBtn = event.target.closest("[data-operations-period-choice]");
        if (choiceBtn) {
          operationsPeriodControls.applyPeriodChoice(String(choiceBtn.dataset.operationsPeriodChoice || "day"));
          return;
        }
        const btn = event.target.closest("[data-operations-quick-action][data-operations-quick-period]");
        if (!btn) {
          return;
        }
        operationsPeriodControls.applyQuickPeriod(
          String(btn.dataset.operationsQuickAction || ""),
          String(btn.dataset.operationsQuickPeriod || ""),
        );
      });
    }

    if (el.periodCustomModeTabs) {
      el.periodCustomModeTabs.addEventListener("click", (event) => {
        const btn = event.target.closest("button[data-period-custom-mode]");
        if (!btn) {
          return;
        }
        setPeriodCustomMode(String(btn.dataset.periodCustomMode || "day"));
      });
    }

    if (el.customDayTodayBtn) {
      el.customDayTodayBtn.addEventListener("click", () => {
        core.syncDateFieldValue(el.customDayDate, core.getTodayIso());
      });
    }

    el.periodCustomForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const { from, to, mode } = resolvePeriodCustomBounds();
      if (!from || !to || from > to) {
        core.setStatus(mode === "day" ? "Проверь дату" : "Проверь диапазон дат");
        return;
      }
      if (state.analyticsGlobalPendingCustom && (state.activeSection === "analytics" || (state.activeSection === "item_catalog" && state.itemCatalogView === "discounts"))) {
        state.analyticsGlobalPendingCustom = false;
        state.analyticsGlobalPeriod = "custom";
        state.analyticsGlobalDateFrom = from;
        state.analyticsGlobalDateTo = to;
        core.syncSegmentedActive(el.analyticsGlobalPeriodTabs, "analytics-global-period", state.analyticsGlobalPeriod);
        core.runAction({
          button: event.submitter || document.getElementById("submitPeriodCustomBtn"),
          pendingText: "Применение...",
          errorPrefix: "Ошибка сохранения периода",
          action: async () => {
            const analyticsFeature = getAnalyticsFeature();
            const sessionFeature = getSessionFeature();
            const operationModal = getOperationModal();
            await analyticsFeature.loadAnalyticsSection?.({ force: true });
            await sessionFeature.savePreferences?.();
            operationModal.closePeriodCustomModal?.();
          },
        });
        return;
      }
      if (state.dashboardAnalyticsPendingCustom && state.activeSection === "dashboard") {
        state.dashboardAnalyticsPendingCustom = false;
        state.dashboardAnalyticsPeriod = "custom";
        state.dashboardAnalyticsDateFrom = from;
        state.dashboardAnalyticsDateTo = to;
        core.syncSegmentedActive(el.dashboardAnalyticsPeriodTabs, "dashboard-analytics-period", state.dashboardAnalyticsPeriod);
        core.runAction({
          button: event.submitter || document.getElementById("submitPeriodCustomBtn"),
          pendingText: "Применение...",
          errorPrefix: "Ошибка сохранения периода",
          action: async () => {
            const analyticsFeature = getAnalyticsFeature();
            const dashboardFeature = getDashboardFeature();
            const sessionFeature = getSessionFeature();
            const operationModal = getOperationModal();
            await analyticsFeature.loadDashboardAnalyticsPreview?.({ force: true });
            await dashboardFeature.loadDashboardOperations?.();
            await sessionFeature.savePreferences?.();
            operationModal.closePeriodCustomModal?.();
          },
        });
        return;
      }
      state.customDateFrom = from;
      state.customDateTo = to;
      state.period = "custom";
      core.syncAllPeriodTabs("custom");
      getOperationsFeature().invalidateAllTimeAnchor?.();
      core.runAction({
        button: event.submitter || document.getElementById("submitPeriodCustomBtn"),
        pendingText: "Применение...",
        errorPrefix: "Ошибка сохранения периода",
        action: async () => {
          const operationModal = getOperationModal();
          await refreshOperationsPeriodViews();
          operationModal.closePeriodCustomModal?.();
        },
      });
    });

    const featureOperations = window.App.getFeatureInitModule?.("operations") || window.App.initFeatureOperations;
    if (featureOperations?.bindOperationsFeatureHandlers) {
      featureOperations.bindOperationsFeatureHandlers(
        () => operationsObserver,
        (observer) => {
          operationsObserver = observer;
        },
      );
    }

    const featureCatalog = window.App.getFeatureInitModule?.("catalog") || window.App.initFeatureCatalog;
    if (featureCatalog?.bindCatalogFeatureHandlers) {
      featureCatalog.bindCatalogFeatureHandlers(
        () => categoriesObserver,
        (observer) => {
          categoriesObserver = observer;
        },
      );
    }

    const featureAnalytics = window.App.getFeatureInitModule?.("analytics") || window.App.initFeatureAnalytics;
    if (featureAnalytics?.bindAnalyticsFeatureHandlers) {
      featureAnalytics.bindAnalyticsFeatureHandlers();
    }
    const featureAdmin = window.App.getFeatureInitModule?.("admin") || window.App.initFeatureAdmin;
    if (featureAdmin?.bindAdminFeatureHandlers) {
      featureAdmin.bindAdminFeatureHandlers();
    }

    el.toastArea.addEventListener("click", (event) => {
      const closeBtn = event.target.closest("button[data-toast-close]");
      if (closeBtn && core.dismissToast) {
        core.dismissToast(closeBtn.dataset.toastClose);
        return;
      }
      const activityBtn = event.target.closest("button[data-toast-activity]");
      if (activityBtn) {
        core.dismissToast?.(activityBtn.dataset.toastActivity);
        window.App.getRuntimeModule?.("activity")?.toggleActivityCenter?.().catch((err) => core.setStatus(String(err)));
        return;
      }
      const btn = event.target.closest("button[data-toast-undo]");
      if (!btn) {
        return;
      }
      core.handleUndoClick(btn.dataset.toastUndo);
    });

    const featureDebts = window.App.getFeatureInitModule?.("debts") || window.App.initFeatureDebts;
    if (featureDebts?.bindDebtFeatureHandlers) {
      featureDebts.bindDebtFeatureHandlers();
    }
    const featurePickers = window.App.getFeatureInitModule?.("pickers") || window.App.initFeaturePickers;
    if (featurePickers?.bindPickerFeatureHandlers) {
      featurePickers.bindPickerFeatureHandlers();
    }
    getFinanceCalculator().bind?.();
  }

  function bindFeatureInit() {
    if (bound) return;
    bound = true;
    bindFeatureHandlers();
  }

  const api = {
    bindFeatureInit,
  };

  window.App.initFeatures = api;
  window.App.registerBootstrapModule?.("features", api);
})();

function getPickerUtils() {
  return window.App.getRuntimeModule?.("picker-utils") || {};
}

function getOperationsPeriodControls(deps) {
  const factory = window.App.getRuntimeModule?.("operations-period-controls") || createOperationsPeriodControlsFallback;
  return factory(deps);
}

function createOperationsPeriodControlsFallback() {
  return {
    applyPeriodChoice() {},
    applyQuickPeriod() {},
    closeOperationsPeriodPopover() {},
    openCustomRange() {},
    openQuickPeriodPopover() {},
    shiftPeriod() {},
  };
}
