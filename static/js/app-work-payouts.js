(() => {
  const { core, state } = window.App;
  const endpoint = "/api/v1/work/payouts";
  const escape = v => core.escapeHtml(String(v ?? ""));
  const money = row => core.formatMoney(row.amount, { currency: row.currency });
  const header = "Премии и отпускные";
  const api = (path = "", method = "GET", payload) => core.requestJson(endpoint + path, {
    method, headers: core.authHeaders(), ...(payload ? { body: JSON.stringify(payload) } : {}),
  });
  const pending = data => data.items.filter(row => !row.operation_id);
  const sortedHistory = data => data.items.filter(row => row.operation_id)
    .sort((a, b) => b.received_date.localeCompare(a.received_date) || b.id - a.id);

  function expected(row) {
    if (row.scheduled_date) return core.formatDateRu(row.scheduled_date);
    if (row.period) return `${row.period.endsWith("07") ? "Июль" : "Декабрь"} ${row.period.slice(0, 4)}`;
    return "Дата выплаты не задана";
  }

  function payoutRow(row) {
    return `<div class="payout-row">
      <div><strong>${escape(row.title)}</strong><div class="muted-small">${expected(row)} · сумма уточняется</div></div>
      <div class="payout-actions">
        <button type="button" class="btn btn-secondary btn-xs" data-pay-edit="${row.id}" aria-label="Изменить даты">Даты</button>
        <button type="button" class="btn btn-secondary btn-xs" data-pay-confirm="${row.id}">Получено</button>
      </div></div>`;
  }

  function historyRow(row, index, history) {
    const previous = history.slice(index + 1).find(other => other.kind === row.kind && other.currency === row.currency);
    const diff = previous ? Math.round((row.amount - previous.amount) * 100) / 100 : null;
    const change = diff == null ? "" : diff === 0 ? "Столько же, как в прошлый раз"
      : `${diff > 0 ? "+" : "−"}${money({currency: row.currency, amount: Math.abs(diff)})} к прошлой выплате`;
    return `<div class="payout-row payout-paid">
      <div><strong>${escape(row.title)}</strong><div class="muted-small">${core.formatDateRu(row.received_date)} · №${row.operation_id}</div></div>
      <div><strong>${money(row)}</strong><div class="muted-small">${change}</div></div>
    </div>`;
  }

  function renderWork(host, data, snapshot) {
    const history = sortedHistory(data);
    const upcoming = pending(data);
    const nextBonus = upcoming.some(row => row.kind === "bonus");
    host.innerHTML = `<div class="payout-heading"><strong>${header}</strong>
      <div class="payout-actions">
        ${nextBonus ? "" : '<button type="button" class="btn btn-secondary btn-xs" data-pay-new="bonus">+ Премия</button>'}
        <button type="button" class="btn btn-secondary btn-xs" data-pay-new="vacation">+ Отпускные</button>
      </div></div>
      ${upcoming.map(payoutRow).join("")}
      ${history.length ? `<details class="payout-history"><summary>История выплат (${history.length}) · ${core.formatDateRu(history[0].received_date)} · ${money(history[0])}</summary>
        ${history.map(historyRow).join("")}</details>` : ""}`;
    host.classList.remove("hidden");
    bind(host, data, snapshot);
  }

  let generation = 0;
  async function load(snapshot = null) {
    const request = ++generation;
    if (!state.isAdmin) return;
    try {
      const result = await api();
      if (request !== generation || !state.isAdmin) return;
      if (!Array.isArray(result?.items)) throw new Error("Нет данных");
      state.workPayouts = result;
      if (snapshot) renderWork(document.getElementById("workPayouts"), result, snapshot);
      if (state.activeSection === "plans") await window.App.getRuntimeModule("plans").renderPlansSection({refreshForecast: false});
    } catch {
      if (request !== generation) return;
      state.workPayouts = null;
      const host = document.getElementById(snapshot ? "workPayouts" : "plansPayouts");
      host.classList.remove("hidden");
      host.innerHTML = '<button type="button" class="btn btn-secondary btn-xs">Загрузить выплаты повторно</button>';
      host.onclick = () => load(snapshot);
    }
  }

  function plans({dateFrom, dateTo}, filter) {
    const host = document.getElementById("plansPayouts");
    const data = state.workPayouts;
    host.classList.add("hidden");
    if (!state.isAdmin || !data || state.plansTab === "history") return [];
    const items = filter(pending(data).map(row => {
      const day = row.scheduled_date;
      const status = day ? (day < dateFrom ? "overdue" : day > dateFrom ? "upcoming" : "due") : "upcoming";
      return { ...row, kind: "income", recurrence_enabled: row.kind === "bonus", status, note: expected(row) };
    }).filter(row => !dateTo || (row.scheduled_date ? row.scheduled_date <= dateTo
      : row.period && row.period <= dateTo.slice(0, 7))));
    const status = state.plansStatusFilter || "all";
    const shown = status === "all" ? items : items.filter(row => row.status === status);
    if (shown.length) {
      host.innerHTML = `<div class="payout-heading"><strong>${header}</strong>
        <span class="muted-small">Без суммы в прогнозе</span></div>${shown.map(payoutRow).join("")}`;
      host.classList.remove("hidden");
      bind(host, data);
    }
    return items;
  }

  function bind(host, data, snapshot) {
    host.onclick = event => {
      const button = event.target.closest("button");
      if (!button) return;
      const {payNew, payEdit, payConfirm} = button.dataset;
      const item = data.items.find(row => row.id === Number(payEdit || payConfirm));
      if (payNew || item) editor(data, item || { kind: payNew }, Boolean(payConfirm), snapshot);
    };
  }

  function periodChoices() {
    const today = core.getTodayIso();
    const year = Number(today.slice(0, 4));
    const next = today.slice(5, 7) <= "07" ? "07" : "12";
    return [year - 1, year, year + 1].flatMap(y => ["07", "12"].map(m =>
      `<option value="${y}-${m}" ${y === year && m === next ? "selected" : ""}>${m === "07" ? "Июль · I" : "Декабрь · II"} полугодие ${y}</option>`)).join("");
  }

  function vacationRanges(days) {
    const ranges = [];
    for (const day of (days || []).filter(day => day.status === "vacation")) {
      const last = ranges.at(-1);
      if (last && Date.parse(day.date) - Date.parse(last.end) === 86400000) last.end = day.date;
      else ranges.push({start: day.date, end: day.date});
    }
    return ranges;
  }

  function editor(data, row, confirm, snapshot) {
    const dialog = document.createElement("dialog");
    dialog.className = "payout-dialog";
    dialog.setAttribute("aria-labelledby", "payoutTitle");
    const today = core.getTodayIso();
    const bonus = row.kind === "bonus";
    const ranges = vacationRanges(snapshot?.days);
    const last = sortedHistory(data).find(item => item.kind === row.kind);
    const dateField = (name, caption, value, required = false) =>
      `<label class="field"><span>${caption}</span><input class="input" name="${name}" type="date" value="${escape(value)}" ${required ? `required max="${today}"` : ""}></label>`;
    const schedule = bonus ? (row.id ? "" : `<label class="field"><span>Первая премия</span>
      <select name="period">${periodChoices()}</select></label>`)
      : `<div class="payout-dates">${dateField("vacation_start", "Начало отпуска", row.vacation_start)}
        ${dateField("vacation_end", "Конец отпуска", row.vacation_end)}</div>
        ${ranges.map((r, index) => `<button type="button" class="btn btn-secondary btn-xs" data-range="${index}">
          Из табеля · ${core.formatDateRu(r.start)} – ${core.formatDateRu(r.end)}</button>`).join("")}`;
    dialog.innerHTML = `<form>
      <div class="payout-heading"><h3 id="payoutTitle">${escape(row.title || (bonus ? "Полугодовая премия" : "Отпускные"))}</h3>
        <button type="button" data-close class="btn btn-secondary btn-icon" aria-label="Закрыть">${window.App.icons.svg("close")}</button></div>
      ${confirm ? `<label class="field"><span>Получено, ${escape(data.currency)}</span>
        <input name="amount" inputmode="decimal" required autocomplete="off" autofocus placeholder="Сумма на руки"></label>
        ${last ? `<div class="muted-small">В прошлый раз · ${money(last)} · ${core.formatDateRu(last.received_date)}</div>` : ""}
        ${dateField("received_date", "Дата получения", today, true)}`
        : `${schedule}${dateField("scheduled_date", "Ожидаемая дата выплаты", row.scheduled_date)}
          <div class="muted-small">${bonus ? "После получения появится следующая премия. Выплаты в июле и декабре." :
            "Даты можно указать позже. План выплаты не меняет рабочие дни в табеле."} Сумму укажешь при получении.</div>`}
      <span class="payout-error" role="alert"></span>
      <div class="payout-actions">${!confirm && row.id ? '<button type="button" data-remove class="btn btn-secondary">Убрать план</button>' : ""}
        <button class="btn btn-cta" type="submit">${confirm ? "Записать доход" : "Сохранить"}</button></div>
    </form>`;
    document.body.append(dialog);
    let busy = false;
    const form = dialog.querySelector("form");
    const error = dialog.querySelector("[role=alert]");
    const remove = dialog.querySelector("[data-remove]");
    dialog.oncancel = ev => { if (busy) ev.preventDefault(); };
    dialog.onclose = () => dialog.remove();
    dialog.querySelector("[data-close]").onclick = () => { if (!busy) dialog.close(); };
    dialog.querySelectorAll("[data-range]").forEach(btn => {
      btn.onclick = () => {
        const range = ranges[Number(btn.dataset.range)];
        form.elements.vacation_start.value = range.start;
        form.elements.vacation_end.value = range.end;
      };
    });
    async function save(cancel) {
      if (busy) return;
      busy = true;
      form.querySelectorAll("button").forEach(button => button.disabled = true);
      error.textContent = "";
      const values = Object.fromEntries(new FormData(form));
      const path = row.id ? "/" + row.id : "";
      try {
        if (cancel) await api(path, "DELETE");
        else if (confirm) {
          const amount = core.resolveMoneyInput(values.amount);
          if (!amount.valid || amount.value <= 0) throw new Error("Укажи полученную сумму");
          await api(path + "/confirm", "POST", {amount: amount.formatted, received_date: values.received_date});
        } else {
          const start = values.vacation_start || null;
          const end = values.vacation_end || null;
          if (Boolean(start) !== Boolean(end) || (start && end < start)) throw new Error("Проверь даты отпуска");
          await api(path, row.id ? "PUT" : "POST", {
            kind: row.kind, period: values.period || row.period || null,
            vacation_start: start, vacation_end: end, scheduled_date: values.scheduled_date || null,
          });
        }
      } catch (err) {
        error.textContent = err.message;
        busy = false;
        form.querySelectorAll("button").forEach(button => button.disabled = false);
        return;
      }
      dialog.close();
      for (const key of ["operations", "analytics", "plans", "dashboard"]) core.invalidateUiRequestCache(key);
      window.App.getRuntimeModule("dashboard-data")?.invalidateSummaryCache?.();
      state.workPayouts = null;
      core.setStatus(cancel ? "План удалён" : confirm ? "Доход записан" : "Выплата запланирована");
      if (confirm && bonus) {
        core.invalidateUiRequestCache("categories");
        await window.App.getRuntimeModule("category-actions").loadCategoryCatalog().catch(err => core.setStatus(err.message));
      }
      if (state.activeSection === "work") {
        await window.App.getRuntimeModule("work").loadWorkSection({refresh: true}).catch(err => core.setStatus(err.message));
      } else await load();
    }
    if (remove) remove.onclick = () => {
      if (remove.dataset.sure) void save(true);
      else { remove.dataset.sure = "1"; remove.textContent = "Подтвердить удаление"; }
    };
    form.onsubmit = e => { e.preventDefault(); void save(false); };
    dialog.showModal();
  }

  function reset() {
    ++generation;
    state.workPayouts = null;
    document.querySelector("dialog.payout-dialog")?.close();
    for (const host of document.querySelectorAll(".work-payouts")) {
      host.replaceChildren();
      host.classList.add("hidden");
      host.onclick = null;
    }
  }

  window.App.registerRuntimeModule("work-payouts", {load, plans, reset});
})();
