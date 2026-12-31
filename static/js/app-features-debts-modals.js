(() => {
  function createDebtModalsFeature(deps) {
    const { state, el, core, debtUi, refreshDebtViews, findDebtById, ensureDebtLoaded, syncDebtsControls } = deps;
    const formatMoney = debtUi.formatMoney;
    const parseAmount = debtUi.parseAmount;
    const parseIsoDate = debtUi.parseIsoDate;

    function formatDebtMoney(value, currency = "BYN") {
      return core.formatMoney(value, { currency });
    }

    function getDashboardData() {
      return window.App.getRuntimeModule?.("dashboard-data") || {};
    }

    function getOperationModal() {
      return window.App.getRuntimeModule?.("operation-modal") || {};
    }

    function invalidateDebtCaches() {
      for (const key of ["debts", "operations", "analytics", "dashboard"]) core.invalidateUiRequestCache(key);
      state.debtCounterpartyCardsCache = null;
      state.debtCounterpartyCardsCacheLoaded = false;
    }

    const paymentNode = (name) => document.getElementById("repayment" + name);
    let quoteSequence = 0;

    function setupMerge(card, debt) {
      const eligible = row => Number(row.principal) > 0 && Number(row.principal) === Number(row.outstanding_total)
        && row.direction === debt.direction && row.currency === debt.currency
        && row.base_currency === debt.base_currency && row.due_date === debt.due_date;
      const candidates = eligible(debt) ? card.debts.filter(row => row.id !== debt.id && eligible(row)) : [];
      const host = paymentNode("Merge");
      const options = paymentNode("MergeOptions");
      const button = paymentNode("MergeBtn");
      host.open = false;
      host.classList.toggle("hidden", !candidates.length);
      options.innerHTML = candidates.map(row => `<label class="repayment-option">
        <input type="checkbox" value="${Number(row.id)}"><span>${core.formatDateRu(row.start_date)} ·
        ${formatDebtMoney(row.principal, row.currency)} ${core.highlightText(row.note || "", "")}</span></label>`).join("");
      const selected = () => [...options.querySelectorAll("input:checked")].map(input => Number(input.value));
      options.onchange = () => {
        const ids = selected();
        button.disabled = !ids.length;
        const total = candidates.filter(row => ids.includes(Number(row.id))).reduce((a, b) => a + Number(b.principal), Number(debt.principal));
        button.textContent = `Объединить · ${formatDebtMoney(total, debt.currency)}`;
      };
      options.onchange();
      button.onclick = () => {
        const ids = selected();
        if (!ids.length) return;
        core.runDestructiveAction({
          confirmTitle: "Объединить долги?",
          confirmMessage: "Все выдачи и чеки останутся в одной карточке. Разделить её обратно автоматически нельзя.",
          confirmLabel: "Объединить", cancelLabel: "Отмена",
          doDelete: async () => {
            await core.requestJson(`/api/v1/debts/${debt.id}/merge`, {
              method: "POST", headers: core.authHeaders(), body: JSON.stringify({other_ids: ids}),
            });
            invalidateDebtCaches();
            getDashboardData().invalidateReadCaches?.();
          },
          onAfterDelete: async () => {
            closeDebtRepaymentModal();
            await refreshDebtViews();
            await openDebtRepaymentModal(debt.id);
          },
          onDeleteError: "Не удалось объединить долги",
        });
      };
    }

    function paymentTerms(debt) {
      const currency = paymentNode("Currency").value || debt.currency || "BYN";
      const converted = currency !== (debt.currency || "BYN");
      const scale = debt.currency === "RUB" ? 100 : 1;
      const value = paymentNode("Rate").value.trim().replace(",", ".");
      const rate = !converted ? 1 : /^\d+(?:\.\d+)?$/.test(value) ? Number(value) / scale : 0;
      const valid = rate > 0 && Number.isFinite(rate) && rate <= 999999 && rate.toFixed(8) > 0;
      return { currency, converted, scale, rate: valid ? Number(rate.toFixed(8)) : 0 };
    }

    function setupPaymentCurrency(debt) {
      const request = ++quoteSequence;
      const picker = paymentNode("Currency");
      const input = paymentNode("Rate");
      const check = paymentNode("Forgive");
      const base = debt.base_currency || "BYN";
      const original = debt.currency || base;
      picker.replaceChildren(new Option(original, original));
      if (base !== original) picker.add(new Option(base, base));
      picker.disabled = base === original;
      picker.value = original;
      input.value = "";
      check.checked = false;
      paymentNode("Quote").classList.add("hidden");
      paymentNode("RateInfo").textContent = "Укажите курс";
      const scale = original === "RUB" ? 100 : 1;
      paymentNode("RateLabel").textContent = `${scale} ${original} в ${base}`;
      picker.onchange = () => {
        check.checked = false;
        el.repaymentAmount.value = "";
        paymentNode("Quote").classList.toggle("hidden", picker.value === original);
        updateRepaymentDeltaHint();
        el.repaymentAmount.focus();
      };
      input.oninput = () => {
        check.checked = false;
        paymentNode("RateInfo").textContent = "Ваш курс";
        updateRepaymentDeltaHint();
      };
      check.onchange = updateRepaymentDeltaHint;
      if (base === original) return;
      paymentNode("RateInfo").textContent = "Загрузка курса…";
      core.requestJson(`/api/v1/debts/${debt.id}/repayment-rate`, {headers: core.authHeaders()})
        .catch(() => null).then(data => {
          if (request !== quoteSequence || input.value) return;
          const value = Number(data?.rate);
          if (value > 0) input.value = String(Number((scale * value).toFixed(8))).replace(".", ",");
          paymentNode("RateInfo").textContent = value > 0 ? "По датам выдачи · можно изменить" : "Укажите курс вручную";
          updateRepaymentDeltaHint();
        });
    }

    async function openDebtRepaymentModal(debtId) {
      const found = await (ensureDebtLoaded ? ensureDebtLoaded(debtId) : Promise.resolve(findDebtById(debtId)));
      if (!found) {
        core.setStatus("Долг не найден");
        return;
      }
      const { card, debt } = found;
      const principal = Number(debt.principal || 0);
      const repaid = Number(debt.repaid_total || 0);
      const outstanding = Number(debt.outstanding_total || 0);
      const progress = principal > 0 ? Math.max(0, Math.min(100, (repaid / principal) * 100)) : 0;
      el.repaymentDebtId.value = String(debtId);
      if (el.repaymentCounterparty) {
        el.repaymentCounterparty.textContent = card.counterparty || "Контрагент";
      }
      if (el.repaymentDirection) {
        const isBorrow = debt.direction === "borrow";
        el.repaymentDirection.textContent = debtUi.debtDirectionActionLabel(debt.direction);
        el.repaymentDirection.classList.remove("debt-direction-pill-lend", "debt-direction-pill-borrow");
        el.repaymentDirection.classList.add(isBorrow ? "debt-direction-pill-borrow" : "debt-direction-pill-lend");
        if (el.forgiveDebtFromRepaymentBtn) {
          el.forgiveDebtFromRepaymentBtn.textContent = isBorrow ? "Мне простили" : "Простить остаток";
        }
      }
      if (el.repaymentOutstanding) {
        el.repaymentOutstanding.textContent = formatDebtMoney(outstanding, debt.currency || "BYN");
      }
      if (el.repaymentProgressBar) {
        el.repaymentProgressBar.style.width = `${progress}%`;
      }
      core.syncDateFieldValue(el.repaymentDate, core.getTodayIso());
      setupMerge(card, debt);
      setupPaymentCurrency(debt);
      el.repaymentAmount.value = "";
      el.repaymentNote.value = "";
      updateRepaymentDeltaHint();
      el.debtRepaymentModal.classList.remove("hidden");
    }

    function closeDebtRepaymentModal() {
      ++quoteSequence;
      el.debtRepaymentModal.classList.add("hidden");
      el.repaymentDebtId.value = "";
    }

    async function openDebtIssuanceModal(debtId) {
      const found = await (ensureDebtLoaded ? ensureDebtLoaded(debtId) : Promise.resolve(findDebtById(debtId)));
      if (!found) {
        core.setStatus("Долг не найден");
        return;
      }
      const { card, debt } = found;
      const outstanding = Number(debt.outstanding_total || 0);
      el.issuanceDebtId.value = String(debtId);
      if (el.issuanceCounterparty) {
        el.issuanceCounterparty.textContent = card.counterparty || "Контрагент";
      }
      if (el.issuanceDirection) {
        const isBorrow = debt.direction === "borrow";
        el.issuanceDirection.textContent = debtUi.debtDirectionActionLabel(debt.direction);
        el.issuanceDirection.classList.remove("debt-direction-pill-lend", "debt-direction-pill-borrow");
        el.issuanceDirection.classList.add(isBorrow ? "debt-direction-pill-borrow" : "debt-direction-pill-lend");
      }
      if (el.issuanceOutstanding) {
        el.issuanceOutstanding.textContent = formatDebtMoney(outstanding, debt.currency || "BYN");
      }
      if (!el.issuanceDate.value) {
        core.syncDateFieldValue(el.issuanceDate, core.getTodayIso());
      }
      el.issuanceAmount.value = "";
      el.issuanceNote.value = "";
      updateIssuanceDeltaHint();
      el.debtIssuanceModal.classList.remove("hidden");
    }

    function closeDebtIssuanceModal() {
      el.debtIssuanceModal.classList.add("hidden");
      el.issuanceDebtId.value = "";
    }

    async function openDebtForgivenessModal(debtId) {
      const found = await (ensureDebtLoaded ? ensureDebtLoaded(debtId) : Promise.resolve(findDebtById(debtId)));
      if (!found) {
        core.setStatus("Долг не найден");
        return;
      }
      const { debt } = found;
      const outstanding = Number(debt.outstanding_total || 0);
      if (!Number.isFinite(outstanding) || outstanding <= 0) {
        core.setStatus("Долг уже закрыт");
        return;
      }
      await confirmDebtForgiveness({
        debtId,
        debt: found.debt,
        repaymentDate: core.getTodayIso(),
        note: null,
        closeAfter: null,
      });
    }

    function closeDebtForgivenessModal() {
      el.debtForgivenessModal.classList.add("hidden");
      el.forgivenessDebtId.value = "";
    }

    function updateRepaymentDeltaHint() {
      const debtId = Number(el.repaymentDebtId.value || 0);
      const enteredState = core.resolveMoneyInput(el.repaymentAmount?.value ?? "");
      const entered = !enteredState.empty ? enteredState.previewValue : 0;
      const found = debtId ? findDebtById(debtId) : null;
      if (!found) {
        if (el.repaymentBeforeValue) {
          el.repaymentBeforeValue.textContent = formatMoney(0);
        }
        if (el.repaymentAfterValue) {
          el.repaymentAfterValue.textContent = formatMoney(0);
        }
        if (el.repaymentCarryValue) {
          el.repaymentCarryValue.textContent = formatMoney(0);
        }
        if (el.repaymentCarryRow) {
          el.repaymentCarryRow.classList.add("hidden");
        }
        return;
      }
      const { debt } = found;
      const outstanding = parseAmount(debt.outstanding_total);
      const original = debt.currency || "BYN";
      const {currency, converted, rate} = paymentTerms(debt);
      const cents = n => Math.round(n * 100 + 1e-8);
      const full = cents(outstanding * rate);
      const cash = enteredState.valid ? Math.max(0, cents(entered)) : 0;
      const credit = !rate ? 0 : cash >= full ? cents(outstanding) : Math.round(cash / rate + 1e-8);
      const left = Math.max(0, cents(outstanding) - credit) / 100;
      const extra = rate ? Math.max(0, cash - full) / 100 : 0;
      const check = paymentNode("Forgive");
      const canForgive = cash > 0 && credit > 0 && left > 0;
      if (!canForgive) check.checked = false;
      paymentNode("ForgiveRow").classList.toggle("hidden", !canForgive);
      paymentNode("ForgiveLabel").textContent = (debt.direction === "borrow" ? "Мне простили " : "Простить остаток ")
        + formatDebtMoney(left, original) + (converted ? ` (≈ ${formatDebtMoney((full - cash) / 100, currency)})` : "");
      el.repaymentBeforeValue.textContent = formatDebtMoney(outstanding, original)
        + (converted && rate ? ` ≈ ${formatDebtMoney(full / 100, currency)}` : "");
      el.repaymentAfterValue.textContent = formatDebtMoney(check.checked ? 0 : left, original);
      paymentNode("Credit").classList.toggle("hidden", !(converted && cash && rate));
      paymentNode("Credit").textContent = `В счёт долга · ${formatDebtMoney(credit / 100, original)}`;
      el.repaymentCarryRow.classList.toggle("hidden", !extra);
      el.repaymentCarryValue.textContent = extra ? `Сверх долга · ${formatDebtMoney(extra, currency)}` : "";
      el.repaymentPresetRow.dataset.rate = String(rate);
      for (const btn of el.repaymentPresetRow.querySelectorAll("button")) btn.disabled = !rate;
      el.forgiveDebtFromRepaymentBtn?.classList.toggle("hidden", !enteredState.empty);
      paymentNode("Merge").classList.toggle("hidden", !enteredState.empty || !paymentNode("MergeOptions").childElementCount);
    }

    function updateIssuanceDeltaHint() {
      const debtId = Number(el.issuanceDebtId?.value || 0);
      const enteredState = core.resolveMoneyInput(el.issuanceAmount?.value || 0);
      const entered = !enteredState.empty ? enteredState.previewValue : 0;
      const found = debtId ? findDebtById(debtId) : null;
      const outstanding = found ? parseAmount(found.debt?.outstanding_total) : 0;
      const currency = found?.debt?.currency || "BYN";
      if (el.issuanceBeforeValue) {
        el.issuanceBeforeValue.textContent = formatDebtMoney(outstanding, currency);
      }
      if (el.issuanceAfterValue) {
        el.issuanceAfterValue.textContent = formatDebtMoney(outstanding + Math.max(0, entered), currency);
      }
    }

    async function submitDebtIssuance(event) {
      event.preventDefault();
      const debtId = Number(el.issuanceDebtId.value || 0);
      if (!debtId) {
        return;
      }
      const issuanceDate = core.parseDateInputValue(el.issuanceDate.value);
      if (!issuanceDate) {
        core.setStatus("Проверь дату добавления");
        return;
      }
      const amount = core.resolveMoneyInput(el.issuanceAmount.value);
      if (!amount.valid || amount.value <= 0) {
        core.setStatus("Проверь сумму добавления");
        return;
      }
      await core.requestJson(`/api/v1/debts/${debtId}/issuances`, {
        method: "POST",
        headers: core.authHeaders(),
        body: JSON.stringify({
          amount: amount.formatted,
          issuance_date: issuanceDate,
          note: el.issuanceNote.value || null,
        }),
      });
      invalidateDebtCaches();
      getDashboardData().invalidateReadCaches?.();
      closeDebtIssuanceModal();
      await refreshDebtViews();
    }

    async function submitDebtRepayment(event) {
      event.preventDefault();
      const debtId = Number(el.repaymentDebtId.value || 0);
      if (!debtId) {
        return;
      }
      const repaymentDate = core.parseDateInputValue(el.repaymentDate.value);
      if (!repaymentDate) {
        core.setStatus("Проверь дату платежа");
        return;
      }
      const amount = core.resolveMoneyInput(el.repaymentAmount.value);
      if (!amount.valid || amount.value <= 0) {
        core.setStatus("Проверь сумму погашения");
        return;
      }
      const currentDebt = findDebtById(debtId)?.debt;
      if (!currentDebt) throw new Error("Откройте долг заново");
      const {currency, converted, rate} = paymentTerms(currentDebt);
      if (!rate) throw new Error("Укажите курс платежа");
      await core.requestJson(`/api/v1/debts/${debtId}/repayments`, {
        method: "POST",
        headers: core.authHeaders(),
        body: JSON.stringify({
          amount: amount.formatted,
          expected_outstanding: currentDebt.outstanding_total,
          ...(converted ? { payment_currency: currency, payment_rate: rate.toFixed(8) } : {}),
          ...(paymentNode("Forgive").checked ? { forgive_rest: true } : {}),
          repayment_date: repaymentDate,
          note: el.repaymentNote.value || null,
        }),
      });
      invalidateDebtCaches();
      getDashboardData().invalidateReadCaches?.();
      closeDebtRepaymentModal();
      await refreshDebtViews();
    }

    async function forgiveDebtFromRepaymentFlow() {
      const debtId = Number(el.repaymentDebtId.value || 0);
      if (!debtId) {
        return;
      }
      const repaymentDate = core.parseDateInputValue(el.repaymentDate.value);
      if (!repaymentDate) {
        core.setStatus("Проверь дату прощения");
        return;
      }
      const found = findDebtById(debtId);
      if (!found) {
        core.setStatus("Долг не найден");
        return;
      }
      const outstanding = parseAmount(found.debt?.outstanding_total);
      if (!Number.isFinite(outstanding) || outstanding <= 0) {
        core.setStatus("Долг уже закрыт");
        return;
      }
      await confirmDebtForgiveness({
        debtId,
        debt: found.debt,
        repaymentDate,
        note: el.repaymentNote.value || null,
        closeAfter: async () => {
          closeDebtRepaymentModal();
          await refreshDebtViews();
        },
      });
    }

    async function confirmDebtForgiveness({ debtId, debt, repaymentDate, note, closeAfter }) {
      const outstanding = parseAmount(debt?.outstanding_total);
      const currency = String(debt?.currency || "BYN").toUpperCase();
      const isBorrow = debt?.direction === "borrow";
      const amountLabel = formatDebtMoney(outstanding, currency);
      core.runDestructiveAction({
        confirmTitle: isBorrow ? "Подтвердить списание" : "Подтвердить прощение",
        confirmMessage: isBorrow
          ? `Подтвердить, что мне простили остаток ${amountLabel}?`
          : `Простить остаток ${amountLabel} без возврата денег?`,
        confirmLabel: isBorrow ? "Подтвердить списание" : "Простить остаток",
        cancelLabel: isBorrow ? "Оставить долг" : "Не прощать",
        confirmTone: "danger",
        doDelete: async () => {
          await core.requestJson(`/api/v1/debts/${debtId}/forgivenesses`, {
            method: "POST",
            headers: core.authHeaders(),
            body: JSON.stringify({
              amount: outstanding.toFixed(2),
              forgiven_date: repaymentDate,
              note,
            }),
          });
          invalidateDebtCaches();
          getDashboardData().invalidateReadCaches?.();
        },
        onAfterDelete: async () => {
          if (typeof closeAfter === "function") {
            await closeAfter();
            return;
          }
          await refreshDebtViews();
        },
        onDeleteError: isBorrow ? "Не удалось подтвердить списание долга" : "Не удалось простить долг",
      });
    }

    async function openDebtHistoryModal(debtId) {
      if (!el.debtHistoryModal) {
        core.setStatus("Модалка истории недоступна");
        return;
      }
      const found = await (ensureDebtLoaded ? ensureDebtLoaded(debtId) : Promise.resolve(findDebtById(debtId)));
      if (!found) {
        core.setStatus("Долг не найден");
        return;
      }
      const { card, debt } = found;
      const isBorrow = debt.direction === "borrow";
      if (el.debtHistoryCounterparty) {
        el.debtHistoryCounterparty.textContent = card.counterparty || "Контрагент";
      }
      if (el.debtHistoryDirection) {
        el.debtHistoryDirection.textContent = debtUi.debtDirectionActionLabel(debt.direction);
        el.debtHistoryDirection.classList.remove("debt-direction-pill-lend", "debt-direction-pill-borrow");
        el.debtHistoryDirection.classList.add(isBorrow ? "debt-direction-pill-borrow" : "debt-direction-pill-lend");
      }
      if (el.debtHistoryOutstanding) {
        el.debtHistoryOutstanding.textContent = formatDebtMoney(debt.outstanding_total, debt.currency || "BYN");
      }
      if (el.debtHistoryItems) {
        const issuances = debt.issuances || [];
        const events = [];
        for (const issuance of issuances) {
          events.push({
            type: "issuance",
            date: issuance.issuance_date || "",
            amount: Number(issuance.amount || 0),
            receiptId: issuance.receipt_operation_id,
            note: issuance.note || "",
            id: Number(issuance.id || 0),
            created_at: issuance.created_at || "",
          });
        }
        for (const repayment of debt.repayments || []) {
          events.push({
            type: "repayment",
            date: repayment.repayment_date || "",
            amount: Number(repayment.amount || 0),
            extra: Number(repayment.extra_amount || 0),
            settlement: repayment.settlement,
            note: repayment.note || "",
            id: Number(repayment.id || 0),
            created_at: repayment.created_at || "",
          });
        }
        for (const forgiveness of debt.forgivenesses || []) {
          events.push({
            type: "forgiveness",
            date: forgiveness.forgiven_date || "",
            amount: Number(forgiveness.amount || 0),
            note: forgiveness.note || "",
            id: Number(forgiveness.id || 0),
            created_at: forgiveness.created_at || "",
          });
        }
        events.sort((a, b) => {
          const aTs = parseIsoDate(a.date)?.getTime() || 0;
          const bTs = parseIsoDate(b.date)?.getTime() || 0;
          if (aTs !== bTs) {
            return aTs - bTs;
          }
          const aCreated = Date.parse(a.created_at || "") || 0;
          const bCreated = Date.parse(b.created_at || "") || 0;
          if (aCreated !== bCreated) {
            return aCreated - bCreated;
          }
          if (a.type !== b.type) {
            const rank = { issuance: 0, repayment: 1, forgiveness: 2 };
            return (rank[a.type] || 9) - (rank[b.type] || 9);
          }
          return a.id - b.id;
        });
        state.debtHistoryEvents = events;
        state.debtHistoryMeta = {
          isBorrow,
          currency: String(debt.currency || "BYN").toUpperCase(),
        };
        state.debtHistoryVisibleLimit = Number(state.debtHistoryPageSize || 20);
        renderDebtHistoryEvents();
      }
      el.debtHistoryModal.classList.remove("hidden");
    }

    function renderDebtHistoryEvents() {
      if (!el.debtHistoryItems) {
        return;
      }
      const events = state.debtHistoryEvents || [];
      const pageSize = Number(state.debtHistoryPageSize || 20);
      const visibleLimit = Number(state.debtHistoryVisibleLimit || pageSize);
      const visibleEvents = events.slice(0, Math.max(pageSize, visibleLimit));
      state.debtHistoryHasMore = visibleEvents.length < events.length;
      if (el.debtHistoryInfiniteSentinel) {
        el.debtHistoryInfiniteSentinel.classList.toggle("hidden", !state.debtHistoryHasMore);
      }
      if (!visibleEvents.length) {
        el.debtHistoryItems.innerHTML = '<div class="muted-small">Событий пока нет</div>';
        return;
      }
      const isBorrow = state.debtHistoryMeta?.isBorrow === true;
      const currency = String(state.debtHistoryMeta?.currency || "BYN").toUpperCase();
      const firstEvent = events[0];
      let runningOutstanding = 0;
      const eventBlocks = [];
      for (const event of visibleEvents) {
        if (event.type === "issuance") {
          runningOutstanding += Number(event.amount || 0);
        } else {
          runningOutstanding -= Number(event.amount || 0);
        }
        if (runningOutstanding < 0) {
          runningOutstanding = 0;
        }
        const isStart = event.type === "issuance" && event.id === firstEvent.id && event.date === firstEvent.date;
        const eventClass = isStart
          ? "debt-history-event-start"
          : (event.type === "repayment" || event.type === "forgiveness"
            ? "debt-history-event-repayment"
            : "debt-history-event-issuance");
        const eventTitle = event.receiptId ? `Доля чека №${Number(event.receiptId)}` : isStart
          ? (isBorrow ? "Начальная сумма: я взял в долг" : "Начальная сумма: я дал в долг")
          : (event.type === "repayment"
            ? debtUi.debtRepaymentEventLabel(isBorrow ? "borrow" : "lend")
            : (event.type === "forgiveness"
              ? (isBorrow ? "Прощение: мне простили долг" : "Прощение: я простил долг")
              : debtUi.debtIssuanceEventLabel(isBorrow ? "borrow" : "lend")));
        const eventChip = isStart
          ? '<span class="meta-chip debt-meta-chip debt-meta-chip-start">Старт</span>'
          : (event.type === "repayment"
            ? '<span class="meta-chip debt-meta-chip debt-meta-chip-repaid">Погашение</span>'
            : (event.type === "forgiveness"
              ? '<span class="meta-chip debt-meta-chip debt-meta-chip-forgiven">Прощено</span>'
              : '<span class="meta-chip debt-meta-chip debt-meta-chip-neutral">Добавление</span>'));
        eventBlocks.push(`<article class="debt-history-event ${eventClass}">
      <div class="row between">
        <div class="row" style="gap:8px; align-items:center;"><strong>${eventTitle}</strong>${eventChip}</div>
        <span class="muted-small">${event.date ? core.formatDateRu(event.date) : "-"}</span>
      </div>
      <div class="debt-history-amount">${event.settlement
        ? formatDebtMoney(event.settlement.amount, event.settlement.currency)
        : formatDebtMoney(event.amount + (event.extra || 0), currency)}</div>
      ${event.settlement ? `<div class="muted-small">В счёт долга ${formatDebtMoney(event.amount, currency)} ·
        ${currency === "RUB" ? 100 : 1} ${currency} = ${Number((Number(event.settlement.rate) * (currency === "RUB" ? 100 : 1)).toFixed(8)).toLocaleString("ru-RU", { maximumFractionDigits: 8 })} ${event.settlement.currency}
        ${Number(event.settlement.extra) ? " · сверх долга " + formatDebtMoney(event.settlement.extra, event.settlement.currency) : ""}</div>` : event.extra ? `<div class="muted-small">В счёт долга ${formatDebtMoney(event.amount, currency)} · сверх долга ${formatDebtMoney(event.extra, currency)}</div>` : ""}
      <div class="muted-small">Остаток после шага: ${formatDebtMoney(runningOutstanding, currency)}</div>
      ${event.note ? `<div class="muted-small">${core.highlightText(event.note, "")}</div>` : ""}
    </article>`);
      }
      el.debtHistoryItems.innerHTML = eventBlocks.join("");
    }

    function closeDebtHistoryModal() {
      if (!el.debtHistoryModal) {
        return;
      }
      el.debtHistoryModal.classList.add("hidden");
      state.debtHistoryEvents = [];
      state.debtHistoryMeta = null;
      state.debtHistoryVisibleLimit = Number(state.debtHistoryPageSize || 20);
      state.debtHistoryHasMore = false;
      if (el.debtHistoryItems) {
        el.debtHistoryItems.innerHTML = "";
      }
      if (el.debtHistoryInfiniteSentinel) {
        el.debtHistoryInfiniteSentinel.classList.add("hidden");
      }
    }

    function loadMoreDebtHistoryEvents() {
      if (!state.debtHistoryHasMore) {
        return;
      }
      state.debtHistoryVisibleLimit += Number(state.debtHistoryPageSize || 20);
      renderDebtHistoryEvents();
    }

    async function openEditDebtModal(debtId) {
      const found = await (ensureDebtLoaded ? ensureDebtLoaded(debtId) : Promise.resolve(findDebtById(debtId)));
      if (!found) {
        core.setStatus("Долг не найден");
        return;
      }
      const { card, debt } = found;
      const operationModal = getOperationModal();
      if (operationModal.openCreateModalForDebtEdit) {
        operationModal.openCreateModalForDebtEdit({
          id: debt.id,
          counterparty: card.counterparty || "",
          direction: debt.direction || "lend",
          principal: debt.principal || "",
          currency: debt.currency || "BYN",
          start_date: debt.start_date || "",
          due_date: debt.due_date || "",
          note: debt.note || "",
        });
        return;
      }
      core.setStatus("Редактирование долга недоступно");
    }

    function deleteDebtFlow(debtId) {
      const found = findDebtById(debtId);
      const debt = found?.debt;
      const direction = debt?.direction === "borrow" ? "Я должен" : "Мне должны";
      const balance = Number(debt?.outstanding_total);
      const summary = !debt ? "" : balance > 0 ? direction + " " + formatDebtMoney(balance, debt.currency)
        : "Закрыт · " + formatDebtMoney(debt.principal, debt.currency);
      core.runDestructiveAction({
        confirmTitle: "Удалить долг?",
        confirmMessage: debt ? [found.card?.counterparty, summary].filter(Boolean).join(" · ") : "Долг №" + debtId,
        doDelete: async () => {
          await core.requestJson(`/api/v1/debts/${debtId}`, {
            method: "DELETE",
            headers: core.authHeaders(),
          });
          invalidateDebtCaches();
          getDashboardData().invalidateReadCaches?.();
        },
        onAfterDelete: async () => {
          await refreshDebtViews();
        },
        onDeleteError: "Не удалось удалить долг",
      });
    }

    async function submitDebtForgiveness(event) {
      event.preventDefault();
      const debtId = Number(el.forgivenessDebtId.value || 0);
      if (!debtId) {
        return;
      }
      const forgivenDate = core.parseDateInputValue(el.forgivenessDate.value);
      if (!forgivenDate) {
        core.setStatus("Проверь дату прощения");
        return;
      }
      const amount = core.resolveMoneyInput(el.forgivenessAmount.value);
      if (!amount.valid || amount.value <= 0) {
        core.setStatus("Проверь сумму прощения");
        return;
      }
      await core.requestJson(`/api/v1/debts/${debtId}/forgivenesses`, {
        method: "POST",
        headers: core.authHeaders(),
        body: JSON.stringify({
          amount: amount.formatted,
          forgiven_date: forgivenDate,
          note: el.forgivenessNote.value || null,
        }),
      });
      invalidateDebtCaches();
      getDashboardData().invalidateReadCaches?.();
      closeDebtForgivenessModal();
      await refreshDebtViews();
    }

    function deleteAllDebtsFlow() {
      const ids = deps.getCurrentDebtIds();
      if (!ids.length) {
        syncDebtsControls();
        return;
      }
      const scopeLabel = state.debtStatusFilter === "closed"
        ? "все закрытые долги"
        : state.debtStatusFilter === "all"
          ? "все долги"
          : "все активные долги";
      core.runDestructiveAction({
        confirmMessage: `Удалить ${scopeLabel} текущего фильтра (${ids.length})?`,
        doDelete: async () => {
          for (const id of ids) {
            await core.requestJson(`/api/v1/debts/${id}`, {
              method: "DELETE",
              headers: core.authHeaders(),
            });
          }
          invalidateDebtCaches();
          getDashboardData().invalidateReadCaches?.();
        },
        onAfterDelete: async () => {
          await refreshDebtViews();
        },
        onDeleteError: "Не удалось удалить долги",
      });
    }

    return {
      openDebtRepaymentModal,
      closeDebtRepaymentModal,
      updateRepaymentDeltaHint,
      submitDebtRepayment,
      forgiveDebtFromRepaymentFlow,
      openDebtIssuanceModal,
      closeDebtIssuanceModal,
      updateIssuanceDeltaHint,
      submitDebtIssuance,
      openDebtForgivenessModal,
      closeDebtForgivenessModal,
      submitDebtForgiveness,
      openDebtHistoryModal,
      renderDebtHistoryEvents,
      closeDebtHistoryModal,
      loadMoreDebtHistoryEvents,
      openEditDebtModal,
      deleteDebtFlow,
      deleteAllDebtsFlow,
    };
  }

  window.App = window.App || {};
  window.App.createDebtModalsFeature = createDebtModalsFeature;
})();
