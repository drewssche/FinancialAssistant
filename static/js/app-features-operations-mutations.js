(() => {
  function createOperationsMutationFeature(deps) {
    const {
      state,
      el,
      core,
      categoryActions,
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
    } = deps;
    function getDashboardData() {
      return window.App.getRuntimeModule?.("dashboard-data") || {};
    }

    function getCategoryActions() {
      return window.App.getRuntimeModule?.("category-actions") || categoryActions || {};
    }

    function getAnalyticsFeature() {
      return window.App.getRuntimeModule?.("analytics") || {};
    }

    function isSectionVisible(section) {
      return state.activeSection === section;
    }

    async function refreshAfterOperationMutation() {
      const itemCatalogFeature = window.App.getRuntimeModule?.("item-catalog") || {};
      if (itemCatalogFeature.invalidateItemCatalogDependentCaches) {
        itemCatalogFeature.invalidateItemCatalogDependentCaches();
      } else {
        core.invalidateUiRequestCache?.("analytics");
        core.invalidateUiRequestCache?.("dashboard:highlights");
        core.invalidateUiRequestCache?.("item-catalog");
        core.invalidateUiRequestCache?.("item-brands");
        core.invalidateUiRequestCache?.("op:receipt:templates");
        state.receiptTemplateHints = [];
        state.itemBrandsLoaded = false;
      }
      const tasks = [loadOperations({ reset: true })];
      const analyticsFeature = getAnalyticsFeature();
      const currencyFeature = window.App.getRuntimeModule?.("currency") || {};
      const itemBrandsFeature = window.App.getRuntimeModule?.("item-brands") || {};
      if (isSectionVisible("dashboard")) {
        tasks.push(loadDashboard(), loadDashboardOperations());
        if (analyticsFeature.loadDashboardAnalyticsPreview) {
          tasks.push(analyticsFeature.loadDashboardAnalyticsPreview({ force: true }));
        }
      }
      if (isSectionVisible("currency") && currencyFeature.loadCurrencySection) {
        tasks.push(currencyFeature.loadCurrencySection({ force: true }));
      }
      if (isSectionVisible("analytics") && analyticsFeature.loadAnalyticsSection) {
        tasks.push(analyticsFeature.loadAnalyticsSection({ force: true }));
      }
      if (isSectionVisible("item_catalog")) {
        tasks.push((async () => {
          await itemBrandsFeature.loadItemBrands?.({ force: true });
          await loadItemCatalog({ force: true });
        })());
      }
      await Promise.all(tasks);
    }

    function refreshAfterCreate(categoryId) {
      core.invalidateUiRequestCache("operations");
      getDashboardData().invalidateSummaryCache?.();
      invalidateAllTimeAnchor();
      trackCategoryUsage(categoryId);
      return refreshAfterOperationMutation();
    }

    async function refreshAfterDebtMutation() {
      const tasks = [];
      const analyticsFeature = getAnalyticsFeature();
      if (isSectionVisible("debts") || isSectionVisible("dashboard")) {
        tasks.push(loadDebtsCards());
      }
      if (isSectionVisible("dashboard")) {
        tasks.push(loadDashboard());
        if (analyticsFeature.loadDashboardAnalyticsPreview) {
          tasks.push(analyticsFeature.loadDashboardAnalyticsPreview({ force: true }));
        }
      }
      if (isSectionVisible("analytics") && analyticsFeature.loadAnalyticsSection) {
        tasks.push(analyticsFeature.loadAnalyticsSection({ force: true }));
      }
      if (!tasks.length) {
        return;
      }
      await Promise.all(tasks);
    }

    function validateOperationPayload(options = {}) {
      const {
        mode = "create",
        kind,
        categoryId,
        amountInputId,
        dateInputId,
        noteInputId,
        receiptPayloadGetter,
        currencySelectId,
        fxRateInputId,
      } = options;
      const operationDate = core.parseDateInputValue(document.getElementById(dateInputId).value);
      if (!operationDate) {
        throw new Error("Проверь дату операции");
      }
      const receiptItems = receiptPayloadGetter ? receiptPayloadGetter({validate: true}) : [];
      for (const [index,item] of receiptItems.entries()) {
        const reason=window.App.receiptCodes.validationError(item.catalog_codes||[],item.shop_name);
        if(reason){
          const row=document.querySelector(`#${mode}Modal .receipt-code-error:not([hidden])`)?.closest('.receipt-item-row');
          if(row?.classList.contains('is-compact'))row.querySelector('[data-receipt-details-toggle]')?.click();
          document.querySelector(`#${mode}Modal .receipt-code-error:not([hidden])`)?.closest('.receipt-item-row')?.querySelector('.receipt-code-line input')?.focus();
          throw new Error(`Позиция ${index+1}: ${reason}`);
        }
      }
      const amount = core.resolveMoneyInput(document.getElementById(amountInputId).value);
      const currency = String(document.getElementById(currencySelectId)?.value || (core.getCurrencyConfig?.().code || "BYN")).toUpperCase();
      const fxContext = getOperationCurrencyContext?.(mode);
      const fxRate = core.resolveRateInput(fxContext?.fxRate || document.getElementById(fxRateInputId)?.value || 1, 1, 6);
      const baseCurrency = core.getCurrencyConfig?.().code || "BYN";
      const hasReceiptItems = receiptItems.length > 0;
      const adjustments = hasReceiptItems && kind === "expense" ? window.App.receiptPayment.get(mode)?.serialize() : null;
      const adjusted = adjustments && Object.keys(adjustments).length > 0;
      const canDeriveAmountFromReceipt = hasReceiptItems && amount.empty;
      if (canDeriveAmountFromReceipt && mode === "edit" && state.editReceiptCurrency && currency !== state.editReceiptCurrency) {
        throw new Error(`Укажите сумму оплаты в ${currency}`);
      }
      if (!canDeriveAmountFromReceipt && (!amount.valid || (amount.value <= 0 && !(adjustments?.certificate && amount.value === 0)))) {
        throw new Error("Проверь сумму операции");
      }
      if (currency !== baseCurrency && (!fxRate.valid || fxRate.value <= 0)) {
        throw new Error("Проверь курс валюты");
      }
      return {
        kind,
        category_id: categoryId,
        amount: canDeriveAmountFromReceipt ? null : amount.formatted,
        currency,
        fx_rate: currency === baseCurrency ? null : fxRate.formatted,
        operation_date: operationDate,
        tags: window.App.purchaseTags.parse(document.getElementById(mode === "edit" ? "editTags" : "opTags").value),
        note: document.getElementById(noteInputId).value,
        receipt_items: receiptItems,
        ...(adjusted || mode === "edit" ? {receipt_adjustments: adjusted ? adjustments : null} : {}),
        _mode: mode,
      };
    }

    function getValidatedCreateOperationPayload() {
      const payload = validateOperationPayload({
        mode: "create",
        kind: el.opKind.value,
        categoryId: el.opCategory.value ? Number(el.opCategory.value) : null,
        amountInputId: "opAmount",
        dateInputId: "opDate",
        noteInputId: "opNote",
        receiptPayloadGetter: getCreateReceiptPayload,
        currencySelectId: "opCurrency",
        fxRateInputId: "opFxRate",
      });
      Object.assign(payload, getOperationFxPolicyPayload?.("create", { isPlan: false }) || {});
      if (payload.fx_rate_source) {
        delete payload.fx_rate;
      }
      delete payload._mode;
      return payload;
    }

    function getValidatedUpdateOperationPayload() {
      const payload = validateOperationPayload({
        mode: "edit",
        kind: el.editKind.value,
        categoryId: el.editCategory.value ? Number(el.editCategory.value) : null,
        amountInputId: "editAmount",
        dateInputId: "editDate",
        noteInputId: "editNote",
        receiptPayloadGetter: getEditReceiptPayload,
        currencySelectId: "editCurrency",
        fxRateInputId: "editFxRate",
      });
      Object.assign(payload, getOperationFxPolicyPayload?.("edit", { isPlan: false }) || {});
      if (state.editSplitVersion && payload.receipt_items.length) {
        payload.receipt_split_version = state.editSplitVersion;
        for (const row of payload.receipt_items) row.debt_shares ??= [];
      }
      if (payload.fx_rate_source) {
        delete payload.fx_rate;
      }
      delete payload._mode;
      return payload;
    }

    async function createOperation(event) {
      event.preventDefault();
      if (el.opEntryMode.value === "debt") {
        const startDate = core.parseDateInputValue(el.debtStartDate.value);
        const dueDate = core.parseDateInputValue(el.debtDueDate.value);
        if (!startDate) {
          throw new Error("Проверь дату долга");
        }
        if (el.debtDueDate.value && !dueDate) {
          throw new Error("Проверь срок долга");
        }
        const principal = core.resolveMoneyInput(el.debtPrincipal.value);
        if (!principal.valid || principal.value <= 0) {
          throw new Error("Проверь сумму долга");
        }
        const payload = {
          counterparty: el.debtCounterparty.value.trim(),
          direction: el.debtDirection.value,
          principal: principal.formatted,
          currency: String(el.debtCurrency?.value || (core.getCurrencyConfig?.().code || "BYN")).toUpperCase(),
          start_date: startDate,
          due_date: dueDate || null,
          note: el.debtNote.value.trim() || null,
        };
        const isEditDebt = Number(state.editDebtCreateId || 0) > 0;
        const url = isEditDebt ? `/api/v1/debts/${state.editDebtCreateId}` : "/api/v1/debts";
        await core.requestJson(url, {
          method: isEditDebt ? "PATCH" : "POST",
          headers: core.authHeaders(),
          body: JSON.stringify(payload),
        });
        const dashboardData = getDashboardData();
        core.invalidateUiRequestCache("debts");
        state.debtCounterpartyCardsCache = null;
        state.debtCounterpartyCardsCacheLoaded = false;
        dashboardData.invalidateReadCaches?.();
        if (!isEditDebt) {
          state.editDebtCreateId = null;
          closeCreateModal();
        }
        await refreshAfterDebtMutation();
        return;
      }
      if (el.opEntryMode.value === "currency") {
        const tradeDate = core.parseDateInputValue(el.currencyTradeDateModal?.value || "");
        if (!tradeDate) {
          throw new Error("Проверь дату валютной сделки");
        }
        const operationModal = window.App.getRuntimeModule?.("operation-modal") || {};
        const tradeContext = typeof operationModal.getCurrencyTradeContext === "function"
          ? operationModal.getCurrencyTradeContext()
          : null;
        const quantityInput = tradeContext?.quantityResolved || core.resolveMoneyInput(el.currencyQuantity?.value || 0);
        const quoteInput = tradeContext?.quoteResolved || core.resolveMoneyInput(el.currencyQuoteTotal?.value || 0);
        const unitPrice = tradeContext?.sourceField === "pair"
          ? core.resolveRateInput(tradeContext?.unitPrice || 0, 0, 6)
          : (tradeContext?.rateResolved || core.resolveRateInput(el.currencyUnitPrice?.value || 0, 0, 6));
        const sourceField = tradeContext?.sourceField === "quote"
          ? "quote"
          : tradeContext?.sourceField === "pair"
            ? "pair"
            : "quantity";
        const primaryInput = sourceField === "quote" ? quoteInput : quantityInput;
        if (!primaryInput.valid || primaryInput.value <= 0) {
          if (sourceField === "quote") {
            throw new Error((tradeContext?.side || "buy") === "buy" ? "Проверь сумму оплаты" : "Проверь сумму получения");
          }
          throw new Error((tradeContext?.side || "buy") === "buy" ? "Проверь количество покупаемой валюты" : "Проверь количество продаваемой валюты");
        }
        if (!unitPrice.valid || unitPrice.value <= 0) {
          throw new Error("Проверь курс валюты");
        }
        const effectiveQuantity = Number(tradeContext?.effectiveQuantity || 0);
        if (!(effectiveQuantity > 0)) {
          throw new Error((tradeContext?.side || "buy") === "buy" ? "Проверь количество покупки и курс" : "Проверь количество валюты");
        }
        const isEditTrade = Number(state.editCurrencyTradeId || 0) > 0;
        await core.requestJson(isEditTrade ? `/api/v1/currency/trades/${state.editCurrencyTradeId}` : "/api/v1/currency/trades", {
          method: isEditTrade ? "PATCH" : "POST",
          headers: core.authHeaders(),
          body: JSON.stringify({
            side: el.currencySide?.value || "buy",
            asset_currency: String(el.currencyAsset?.value || "USD").toUpperCase(),
            quote_currency: String(el.currencyQuote?.value || "BYN").toUpperCase(),
            quantity: tradeContext.quantityToSave,
            unit_price: unitPrice.formatted,
            fee: isEditTrade ? state.editCurrencyTradeFee || "0.00" : "0.00",
            trade_date: tradeDate,
            note: el.currencyNote?.value?.trim() || null,
          }),
        });
        const dashboardData = getDashboardData();
        dashboardData.invalidateSummaryCache?.();
        core.invalidateUiRequestCache("dashboard:summary");
        core.invalidateUiRequestCache("currency");
        if (!isEditTrade) {
          state.editCurrencyTradeId = null;
          if (el.currencyQuantity) {
            el.currencyQuantity.value = "";
          }
          if (el.currencyUnitPrice) {
            el.currencyUnitPrice.value = "";
          }
          if (el.currencyQuoteTotal) {
            el.currencyQuoteTotal.value = "";
          }
          if (el.currencyNote) {
            el.currencyNote.value = "";
          }
          closeCreateModal();
        }
        if (isSectionVisible("currency")) {
          window.App.getRuntimeModule?.("currency")?.loadCurrencySection?.({ force: true }).catch(() => {});
        }
        await refreshAfterOperationMutation();
        return;
      }
      const payload = getValidatedCreateOperationPayload();
      const scan = window.App.getRuntimeModule("receipt-scan").payload("create");
      if (scan) payload.receipt_scan = scan;
      const shared = window.App.receiptLineDebts.active(payload.receipt_items);
      const headers = {...core.authHeaders()};
      if (shared) {
        state.createDebtRequestKey ??= crypto.randomUUID();
        headers["Idempotency-Key"] = state.createDebtRequestKey;
      }
      try {
        await window.App.receiptCodes.saveRequest("/api/v1/operations", {
          method: "POST", headers, body: JSON.stringify(payload),
        }, "create", payload.receipt_items);
      } catch (error) {
        if ([400, 413, 415, 422].includes(error.status)) state.createDebtRequestKey = null;
        throw error;
      }
      if (shared) window.App.receiptLineDebts.invalidate();
      window.App.getRuntimeModule("receipt-scan").saved("create");
      document.getElementById("opAmount").value = "";
      document.getElementById("opTags").value = "";
      document.getElementById("opNote").value = "";
      el.opCategory.value = "";
      el.opCategorySearch.value = "";
      renderCreateCategoryPicker();
      updateCreatePreview();
      closeCreateModal();
      await refreshAfterCreate(payload.category_id);
    }

    async function updateOperation(event) {
      event.preventDefault();
      if (state.editDebtMovement) {
        await window.App.getRuntimeModule("debt-movement-editor").save();
        return;
      }
      if (!state.editOperationId) {
        return;
      }
      const payload = getValidatedUpdateOperationPayload();
      const scan = window.App.getRuntimeModule("receipt-scan").payload("edit");
      if (scan) payload.receipt_scan = scan;
      const editedRows = state.editReceiptItems;
      const result = await window.App.receiptCodes.saveRequest(`/api/v1/operations/${state.editOperationId}`, {
        method: "PATCH",
        headers: core.authHeaders(),
        body: JSON.stringify(payload),
      }, "edit", payload.receipt_items);
      if (payload.receipt_split_version || window.App.receiptLineDebts.active(payload.receipt_items)) {
        window.App.receiptLineDebts.invalidate();
        if (result?.id === state.editOperationId && editedRows === state.editReceiptItems) {
          window.App.receiptLineDebts.rememberSplit(result);
        }
      }
      window.App.getRuntimeModule("receipt-scan").saved("edit");
      const dashboardData = getDashboardData();
      core.invalidateUiRequestCache("operations");
      dashboardData.invalidateSummaryCache?.();
      invalidateAllTimeAnchor();
      trackCategoryUsage(payload.category_id);
      await refreshAfterOperationMutation();
    }

    async function deleteOperationFlow(item) {
      core.runDestructiveAction({
        confirmMessage: "Удалить операцию?",
        doDelete: async () => {
          await core.requestJson(`/api/v1/operations/${item.id}`, {
            method: "DELETE",
            headers: core.authHeaders(),
          });
          const dashboardData = getDashboardData();
          core.invalidateUiRequestCache("operations");
          dashboardData.invalidateSummaryCache?.();
          invalidateAllTimeAnchor();
        },
        onAfterDelete: async () => {
          await refreshAfterOperationMutation();
        },
        toastMessage: "Операция удалена",
        undoAction: async () => {
          await core.requestJson(`/api/v1/operations/${item.id}/restore`, {
            method: "POST",
            headers: core.authHeaders(),
          });
          const dashboardData = getDashboardData();
          core.invalidateUiRequestCache("operations");
          dashboardData.invalidateSummaryCache?.();
          invalidateAllTimeAnchor();
          await refreshAfterOperationMutation();
          return "Операция восстановлена";
        },
        onDeleteError: "Не удалось удалить операцию",
      });
    }

    async function applyFilters(savePreferences) {
      await savePreferences();
      await loadOperations({ reset: true });
    }

    async function applyRealtimeSearch(savePreferencesDebounced) {
      await loadOperations({ reset: true });
      savePreferencesDebounced(450);
    }

    async function setOperationsSortPreset(value, savePreferences) {
      state.operationSortPreset = value || "date";
      window.App.getRuntimeModule("table-sort").set("operations", null);
      localStorage.setItem("operations_sort_preset", state.operationSortPreset);
      core.syncSegmentedActive(el.operationsSortTabs, "op-sort", state.operationSortPreset);
      await loadOperations({ reset: true });
      await savePreferences();
    }

    async function refreshAll() {
      const analyticsFeature = getAnalyticsFeature();
      const tasks = [
        { label: "Дашборд", run: () => loadDashboard() },
        { label: "Аналитика (дашборд)", run: () => (analyticsFeature.loadDashboardAnalyticsPreview ? analyticsFeature.loadDashboardAnalyticsPreview({ force: true }) : Promise.resolve()) },
        { label: "Операции", run: () => loadOperations({ reset: true }) },
        { label: "Операции (дашборд)", run: () => loadDashboardOperations() },
        { label: "Аналитика", run: () => (analyticsFeature.loadAnalyticsSection ? analyticsFeature.loadAnalyticsSection({ force: true }) : Promise.resolve()) },
        { label: "Категории", run: () => getCategoryActions().loadCategories?.() || Promise.resolve() },
        { label: "Долги", run: () => loadDebtsCards() },
        { label: "Каталог позиций", run: () => loadItemCatalog({ force: true }) },
      ];
      const results = await Promise.allSettled(tasks.map((task) => task.run()));
      const failed = [];
      for (let idx = 0; idx < results.length; idx += 1) {
        const result = results[idx];
        if (result.status !== "rejected") {
          continue;
        }
        failed.push(`${tasks[idx].label}: ${core.errorMessage(result.reason)}`);
      }
      if (failed.length > 0) {
        core.setStatus(`Часть данных не загружена (${failed.length}/${tasks.length}): ${failed.join("; ")}`);
      }
    }

    return {
      getValidatedCreateOperationPayload,
      refreshAfterCreate,
      getValidatedUpdateOperationPayload,
      createOperation,
      updateOperation,
      deleteOperationFlow,
      applyFilters,
      applyRealtimeSearch,
      setOperationsSortPreset,
      refreshAll,
      refreshAfterOperationMutation,
      refreshAfterDebtMutation,
    };
  }

  window.App.registerRuntimeModule?.("operations-mutation-factory", createOperationsMutationFeature);
})();
