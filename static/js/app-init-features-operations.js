(() => {
  const { state, el, core, actions } = window.App;
  const pickerUtils = window.App.getRuntimeModule?.("picker-utils");

  function getOperationsFeature() {
    return window.App.getRuntimeModule?.("operations") || {};
  }

  function getOperationModal() {
    return window.App.getRuntimeModule?.("operation-modal") || {};
  }

    function toggleTableMenu(trigger) {
    const menuId = String(trigger?.dataset.tableMenuTrigger || "");
    const menu = menuId ? document.querySelector(`.table-kebab-popover[data-table-menu="${CSS.escape(menuId)}"]`) : null;
    const ownerRow = trigger.closest("tr");
    const ownerCell = trigger.closest("td");
    if (!menu || !pickerUtils?.setPopoverOpen) {
      return false;
    }
      const owners = [trigger, trigger.parentElement].filter(Boolean);
      const clearOpenState = () => {
        ownerCell?.classList.remove("table-menu-open-cell");
        ownerRow?.classList.remove("table-menu-open-row");
      };
      const shouldOpen = menu.classList.contains("hidden");
    document.querySelectorAll(".table-kebab-popover:not(.hidden)").forEach((node) => {
      if (node !== menu) {
        pickerUtils.setPopoverOpen(node, false, {
          owners: Array.isArray(node.__appPopoverOwners) ? node.__appPopoverOwners : [],
        });
        (Array.isArray(node.__appPopoverOwners) ? node.__appPopoverOwners : []).forEach((owner) => owner?.blur?.());
        node.closest(".table-menu-open-cell")?.classList.remove("table-menu-open-cell");
        node.closest(".table-menu-open-row")?.classList.remove("table-menu-open-row");
      }
    });
      pickerUtils.setPopoverOpen(menu, shouldOpen, { owners, onClose: clearOpenState });
      ownerCell?.classList.toggle("table-menu-open-cell", shouldOpen);
      ownerRow?.classList.toggle("table-menu-open-row", shouldOpen);
      if (!shouldOpen) {
        clearOpenState();
        trigger?.blur?.();
      }
      return true;
  }

  function bindOperationsFeatureHandlers(getOperationsObserver, setOperationsObserver) {
    let filterDebounceId = null;

    async function copyOperationNumber(event) {
      const button = event.target.closest("button[data-copy-operation-id]");
      if (!button) return;
      const id = button.dataset.copyOperationId;
      try {
        await navigator.clipboard.writeText(id);
        core.notify(`Номер операции №${id} скопирован`, { type: "success", durationMs: 1600 });
      } catch {
        // WebViews can deny clipboard access. Leave the digits ready for manual copying.
        if (!button.isConnected) return;
        const range = document.createRange();
        range.selectNodeContents(button.querySelector(".operation-number-value"));
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        core.notify(`Скопируйте выделенный номер операции №${id}`, { type: "info" });
      }
    }
    for (const container of [el.operationsBody, el.editModal, el.operationReceiptMeta]) {
      container?.addEventListener("click", copyOperationNumber);
    }

    function editOperation(operationId, item) {
      // List rows omit debt shares. Fetch the receipt with its current edit version.
      if (item?.id && !item.receipt_items?.length) {
        actions.openEditModal(item);
        return;
      }
      core.runAction({
        errorPrefix: "Ошибка открытия операции",
        action: async () => {
          const fullItem = await core.requestJson(`/api/v1/operations/${operationId}`, {
            headers: core.authHeaders(),
          });
          await actions.openEditModal(fullItem);
        },
      });
    }

    function closeTableMenuForAction(target) {
      const menu = target?.closest?.(".table-kebab-popover[data-table-menu]");
      if (!menu || !pickerUtils?.setPopoverOpen) {
        return;
      }
      pickerUtils.setPopoverOpen(menu, false, {
        owners: Array.isArray(menu.__appPopoverOwners) ? menu.__appPopoverOwners : [],
      });
      (Array.isArray(menu.__appPopoverOwners) ? menu.__appPopoverOwners : []).forEach((owner) => owner?.blur?.());
      menu.closest(".table-menu-open-cell")?.classList.remove("table-menu-open-cell");
      menu.closest(".table-menu-open-row")?.classList.remove("table-menu-open-row");
    }

    function openReceipt(button) {
      const operationId = Number(button.dataset.receiptViewId);
      if (!(operationId > 0)) return;
      const row = button.closest("tr[data-money-flow-row-id]");
      const operationsFeature = getOperationsFeature();
      if (!operationsFeature.openOperationReceiptModal) return;
      core.runAction({
        errorPrefix: "Ошибка открытия чека",
        action: async () => {
          const flow = row && JSON.parse(row.dataset.item || "{}");
          const item = flow?.source_kind === "operation" && Number(flow.source_id) === operationId && flow.receipt_items?.length
            ? { ...flow, id: operationId, operation_date: flow.event_date }
            : await core.requestJson(`/api/v1/operations/${operationId}`, { headers: core.authHeaders() });
          operationsFeature.openOperationReceiptModal(item, { query: row?.dataset.receiptSearch || "", opener: button, operationId });
        },
      });
    }

    function handleOperationActionClick(event) {
      const receiptBtn = event.target.closest("button[data-receipt-view-id]");
      if (receiptBtn) {
        closeTableMenuForAction(event.target);
        openReceipt(receiptBtn);
        return true;
      }

      const deleteBtn = event.target.closest("button[data-delete-id]");
      if (deleteBtn) {
        closeTableMenuForAction(event.target);
        const row = event.target.closest("tr");
        const item = row ? JSON.parse(row.dataset.item || "{}") : null;
        if (item?.id && actions.deleteOperationFlow) {
          actions.deleteOperationFlow(item).catch((err) => core.setStatus(String(err)));
        }
        return true;
      }

      const deleteOperationSourceBtn = event.target.closest("button[data-delete-operation-source-id]");
      if (deleteOperationSourceBtn) {
        closeTableMenuForAction(event.target);
        const operationId = Number(deleteOperationSourceBtn.dataset.deleteOperationSourceId || 0);
        if (operationId > 0 && actions.deleteOperationFlow) {
          core.runAction({
            errorPrefix: "Ошибка удаления операции",
            action: async () => {
              const item = await core.requestJson(`/api/v1/operations/${operationId}`, {
                headers: core.authHeaders(),
              });
              await actions.deleteOperationFlow(item);
            },
          });
        }
        return true;
      }

      const deleteFxSourceBtn = event.target.closest("button[data-delete-fx-source-id]");
      if (deleteFxSourceBtn) {
        closeTableMenuForAction(event.target);
        const tradeId = Number(deleteFxSourceBtn.dataset.deleteFxSourceId || 0);
        const row = event.target.closest("tr");
        const item = row ? JSON.parse(row.dataset.item || "{}") : null;
        if (tradeId > 0) {
          core.runDestructiveAction({
            confirmMessage: `Удалить валютную сделку «${String(item?.title || "Сделка")}»?`,
            doDelete: async () => {
              await core.requestJson(`/api/v1/currency/trades/${tradeId}`, {
                method: "DELETE",
                headers: core.authHeaders(),
              });
              core.invalidateUiRequestCache?.("currency");
              core.invalidateUiRequestCache?.("dashboard:summary");
            },
            onAfterDelete: async () => {
              await actions.refreshAll?.();
            },
            toastMessage: "Валютная сделка удалена",
            onDeleteError: "Не удалось удалить валютную сделку",
          });
        }
        return true;
      }

      const deleteDebtSourceBtn = event.target.closest("button[data-delete-debt-source-id]");
      if (deleteDebtSourceBtn) {
        closeTableMenuForAction(event.target);
        const debtId = Number(deleteDebtSourceBtn.dataset.deleteDebtSourceId || 0);
        if (debtId > 0 && actions.deleteDebtFlow) {
          actions.deleteDebtFlow(debtId);
        }
        return true;
      }

      const editBtn = event.target.closest("button[data-edit-id]");
      if (editBtn) {
        closeTableMenuForAction(event.target);
        const row = event.target.closest("tr");
        const operationId = Number(editBtn.dataset.editId || row?.dataset.operationRowId || 0);
        if (operationId > 0 && actions.openEditModal) {
          const item = row && !row.dataset.moneyFlowRowId ? JSON.parse(row.dataset.item || "{}") : null;
          editOperation(operationId, item);
          return true;
        }
      }

      const openSourceBtn = event.target.closest("button[data-open-source-kind]");
      if (openSourceBtn && actions.openMoneyFlowSource) {
        closeTableMenuForAction(event.target);
        actions.openMoneyFlowSource({
          sourceKind: openSourceBtn.dataset.openSourceKind,
          sourceId: openSourceBtn.dataset.openSourceId,
          flowId: openSourceBtn.dataset.moneyFlowId || "",
          mode: openSourceBtn.dataset.openSourceMode || "edit",
        }).catch((err) => core.setStatus(String(err)));
        return true;
      }
      return false;
    }

    el.kindFilters.addEventListener("click", (event) => {
      const btn = event.target.closest("button[data-kind]");
      if (!btn) {
        return;
      }
      state.filterKind = btn.dataset.kind;
      core.syncSegmentedActive(el.kindFilters, "kind", state.filterKind);
      core.runAction({
        errorPrefix: "Ошибка применения фильтра",
        action: () => actions.applyFilters(),
      });
    });

    el.operationsActiveFilters?.addEventListener("click", (event) => {
      const chip = event.target.closest("button[data-clear-operations-filter]");
      if (!chip || !actions.clearOperationsFilter) return;
      core.runAction({
        errorPrefix: "Ошибка сброса фильтра",
        action: () => actions.clearOperationsFilter(chip.dataset.clearOperationsFilter),
      });
    });
    if (el.resetOperationsFiltersBtn && actions.resetOperationsFilters) {
      el.resetOperationsFiltersBtn.addEventListener("click", () => {
        core.runAction({
          errorPrefix: "Ошибка сброса фильтров",
          action: () => actions.resetOperationsFilters(),
        });
      });
    }
    if (el.operationsQuickViewTabs && actions.setOperationsQuickView) {
      el.operationsQuickViewTabs.addEventListener("click", (event) => {
        const btn = event.target.closest("button[data-operations-quick-view]");
        if (!btn) {
          return;
        }
        if (state.operationsQuickView === btn.dataset.operationsQuickView) {
          return;
        }
        core.runAction({
          errorPrefix: "Ошибка применения быстрого среза",
          action: () => actions.setOperationsQuickView(btn.dataset.operationsQuickView),
        });
      });
    }
    if (el.operationsSourceTabs && actions.setOperationsSourceFilter) {
      el.operationsSourceTabs.addEventListener("click", (event) => {
        const btn = event.target.closest("button[data-operations-source]");
        if (!btn) {
          return;
        }
        if (state.operationsSourceFilter === btn.dataset.operationsSource) {
          return;
        }
        core.runAction({
          errorPrefix: "Ошибка применения фильтра источника",
          action: () => actions.setOperationsSourceFilter(btn.dataset.operationsSource),
        });
      });
    }
    if (el.operationsModeTabs && actions.setOperationsMode) {
      el.operationsModeTabs.addEventListener("click", (event) => {
        const btn = event.target.closest("button[data-operations-mode]");
        if (!btn) {
          return;
        }
        if (state.operationsMode === btn.dataset.operationsMode) {
          return;
        }
        core.runAction({
          errorPrefix: "Ошибка переключения режима операций",
          action: () => actions.setOperationsMode(btn.dataset.operationsMode),
        });
      });
    }
    if (el.operationsCurrencyScopeTabs && actions.setOperationsCurrencyScope) {
      el.operationsCurrencyScopeTabs.addEventListener("click", (event) => {
        const btn = event.target.closest("button[data-operations-currency-scope]");
        if (!btn) {
          return;
        }
        if (state.operationsCurrencyScope === btn.dataset.operationsCurrencyScope) {
          return;
        }
        core.runAction({
          errorPrefix: "Ошибка применения валютного среза",
          action: () => actions.setOperationsCurrencyScope(btn.dataset.operationsCurrencyScope),
        });
      });
    }
    if (el.operationsSortTabs && actions.setOperationsSortPreset) {
      el.operationsSortTabs.addEventListener("click", (event) => {
        const btn = event.target.closest("button[data-op-sort]");
        if (!btn) {
          return;
        }
        if (state.operationSortPreset === btn.dataset.opSort) {
          return;
        }
        core.runAction({
          errorPrefix: "Ошибка применения сортировки",
          action: () => actions.setOperationsSortPreset(btn.dataset.opSort),
        });
      });
    }
    if (el.selectVisibleOperationsBtn && actions.selectVisibleOperations) {
      el.selectVisibleOperationsBtn.addEventListener("click", () => {
        actions.selectVisibleOperations();
      });
    }
    if (el.clearVisibleOperationsSelectionBtn && actions.clearVisibleOperationsSelection) {
      el.clearVisibleOperationsSelectionBtn.addEventListener("click", () => {
        actions.clearVisibleOperationsSelection();
      });
    }
    if (el.quickFilterExpenseBtn && actions.setOperationsKindFilter) {
      el.quickFilterExpenseBtn.addEventListener("click", () => {
        core.runAction({
          errorPrefix: "Ошибка применения фильтра расходов",
          action: () => actions.setOperationsKindFilter("expense"),
        });
      });
    }
    if (el.quickFilterIncomeBtn && actions.setOperationsKindFilter) {
      el.quickFilterIncomeBtn.addEventListener("click", () => {
        core.runAction({
          errorPrefix: "Ошибка применения фильтра доходов",
          action: () => actions.setOperationsKindFilter("income"),
        });
      });
    }
    if (el.quickCustomRangeBtn && actions.openPeriodCustomModal) {
      el.quickCustomRangeBtn.addEventListener("click", () => {
        actions.openPeriodCustomModal();
      });
    }

    el.filterQ.addEventListener("input", () => {
      if (el.filterQ.value.trim()) el.resetOperationsFiltersBtn.disabled = false;
      if (filterDebounceId) {
        clearTimeout(filterDebounceId);
      }
      filterDebounceId = setTimeout(() => {
        core.runAction({
          errorPrefix: "Ошибка поиска",
          action: () => actions.applyRealtimeSearch(),
        });
      }, 300);
    });

    el.createKindSwitch.addEventListener("click", (event) => {
      const btn = event.target.closest("button[data-kind]");
      if (!btn) {
        return;
      }
      actions.setOperationKind("create", btn.dataset.kind);
    });

    if (el.createEntryModeSwitch) {
      el.createEntryModeSwitch.addEventListener("click", async (event) => {
        const btn = event.target.closest("button[data-entry-mode]");
        if (!btn || !actions.setCreateEntryMode) {
          return;
        }
        await actions.setCreateEntryMode(btn.dataset.entryMode);
      });
    }

    function bindFormatSwitch(control, setMode, list) {
      control?.addEventListener("click", event => {
        const button = event.target.closest("button[data-operation-mode]");
        if (!button || !setMode || button.classList.contains("active")) return;
        const addItem = button.dataset.operationMode === "receipt" && Boolean(button.closest(".is-simple-operation"));
        setMode(button.dataset.operationMode, addItem);
        if (addItem) list?.querySelector('.receipt-item-row:last-child [data-receipt-field="name"]')?.focus({preventScroll: true});
      });
    }
    bindFormatSwitch(el.createOperationModeSwitch, actions.setCreateOperationMode, el.receiptItemsList);
    bindFormatSwitch(el.editOperationModeSwitch, actions.setEditOperationMode, el.editReceiptItemsList);

    const convertAmountToDiscountReceiptBtn = el.convertAmountToDiscountReceiptBtn
      || document.getElementById("convertAmountToDiscountReceiptBtn");
    if (convertAmountToDiscountReceiptBtn) {
      convertAmountToDiscountReceiptBtn.addEventListener("click", () => {
        getOperationModal().convertCreateAmountToDiscountReceipt?.();
      });
    }

    if (el.createDebtDirectionSwitch) {
      el.createDebtDirectionSwitch.addEventListener("click", (event) => {
        const btn = event.target.closest("button[data-debt-direction]");
        if (!btn || !actions.setDebtDirection) {
          return;
        }
        actions.setDebtDirection(btn.dataset.debtDirection);
      });
    }

    if (el.createCurrencySideSwitch) {
      el.createCurrencySideSwitch.addEventListener("click", async (event) => {
        const btn = event.target.closest("button[data-currency-side]");
        if (!btn || !actions.setCurrencySide) {
          return;
        }
        await actions.setCurrencySide(btn.dataset.currencySide);
      });
    }

    el.editKindSwitch.addEventListener("click", (event) => {
      const btn = event.target.closest("button[data-kind]");
      if (!btn) {
        return;
      }
      actions.setOperationKind("edit", btn.dataset.kind);
    });

    el.operationsBody.addEventListener("click", (event) => {
      const menuTrigger = event.target.closest("button[data-table-menu-trigger]");
      if (menuTrigger) {
        toggleTableMenu(menuTrigger);
        return;
      }
      if (handleOperationActionClick(event)) {
        return;
      }

      const row = event.target.closest("tr[data-money-flow-row-id], tr[data-operation-row-id]");
      if (!row) {
        return;
      }
      if (event.target.closest("button, a, input, select, textarea, label, .app-popover")) {
        return;
      }
      const receiptButton = row.dataset.receiptSearch && row.querySelector("button[data-receipt-view-id]");
      if (receiptButton) {
        openReceipt(receiptButton);
        return;
      }
      const item = JSON.parse(row.dataset.item || "{}");
      const operationId = Number(row.dataset.operationRowId || item?.id || 0);
      const moneyFlowSource = String(row.dataset.moneyFlowSource || item?.source_kind || "");
      const moneyFlowSourceId = Number(row.dataset.moneyFlowSourceId || item?.source_id || 0);
      if (row.dataset.moneyFlowRowId && moneyFlowSourceId > 0 && actions.openMoneyFlowSource) {
        actions.openMoneyFlowSource({
          sourceKind: moneyFlowSource || "operation",
          sourceId: moneyFlowSourceId,
          flowId: row.dataset.moneyFlowRowId,
          mode: "edit",
        }).catch((err) => core.setStatus(String(err)));
        return;
      }
      if (item?.id) {
        editOperation(operationId, item);
      }
    });

    document.addEventListener("click", (event) => {
      if (!event.target.closest(".table-kebab-popover[data-table-menu^=\"money-flow-\"], .table-kebab-popover[data-table-menu^=\"operation-\"]")) {
        return;
      }
      handleOperationActionClick(event);
    });

    el.editModalReceiptBtn?.addEventListener("click", handleOperationActionClick);

    if (el.operationsInfiniteSentinel && "IntersectionObserver" in window) {
      const existingObserver = getOperationsObserver();
      if (existingObserver) {
        existingObserver.disconnect();
      }
      const observer = new IntersectionObserver(
        (entries) => {
          const entry = entries[0];
          if (!entry?.isIntersecting) {
            return;
          }
          if (state.activeSection !== "operations") {
            return;
          }
          if (!state.operationsHasMore || state.operationsLoading) {
            return;
          }
          actions.loadMoreOperations().catch((err) => core.setStatus(String(err)));
        },
        {
          root: null,
          rootMargin: "240px 0px",
          threshold: 0,
        },
      );
      observer.observe(el.operationsInfiniteSentinel);
      setOperationsObserver(observer);
    }
  }

  const api = {
    bindOperationsFeatureHandlers,
  };

  window.App.initFeatureOperations = api;
  window.App.registerFeatureInitModule?.("operations", api);
})();
