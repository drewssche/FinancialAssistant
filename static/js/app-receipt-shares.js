(() => {
  const { core, state, icons } = window.App;
  const esc = core.escapeHtml;
  const units = window.App.measurements.units;
  const cents = value => Math.round(Number(value) * 100);
  const milli = value => Math.round(Number(value) * 1000);
  // Match the server's half-up rounding, including the last cent of a shared discount.
  function prorate(amount, part, total) {
    return Number((BigInt(amount) * BigInt(part) * 2n + BigInt(total)) / (BigInt(total) * 2n));
  }
  function calculate(items, people) {
    const remaining = items.map(row => milli(row.quantity));
    const shares = people.map(person => {
      let sum = 0;
      const parts = [];
      items.forEach((row, i) => {
        const qty = person.qty[i] || 0;
        if (!qty) return;
        const total = milli(row.quantity), before = total - remaining[i];
        sum += prorate(cents(row.total), before + qty, total) - prorate(cents(row.total), before, total);
        remaining[i] -= qty;
        parts.push({item_id: row.id, quantity: (qty / 1000).toFixed(3)});
      });
      return {counterparty: person.name, amount: (sum / 100).toFixed(2), parts};
    });
    return {shares, remaining};
  }

  let active;
  async function open(id, opener) {
    if (active?.open || !Number.isSafeInteger(Number(id)) || !id) return;
    const owner = state.currentUserId;
    const url = '/api/v1/operations/' + Number(id) + '/shares';
    const dialog = document.createElement('dialog');
    active = dialog;
    dialog.id = 'receiptShares';
    dialog.setAttribute('aria-labelledby', 'receiptSharesTitle');
    dialog.innerHTML = `<header><div><h3 id="receiptSharesTitle">Разделить чек</h3><div class="muted-small" data-meta></div></div>
      <button class="btn btn-secondary btn-icon" type="button" aria-label="Закрыть">${icons.svg('close')}</button></header>
      <main><div class="muted-small">Загружаем чек…</div></main>
      <footer hidden><div role="status"></div><button type="button" class="btn btn-cta">Записать долги</button></footer>`;
    document.body.append(dialog);
    const find = selector => dialog.querySelector(selector);
    const body = find('main'), footer = find('footer'), save = find('footer button'), close = find('header button');
    const people = [];
    let current = 0, receipt, busy = false;
    const alive = () => dialog.open && owner === state.currentUserId;
    const money = value => core.formatMoney(Number(value), {currency: receipt.currency});
    close.onclick = () => dialog.close();
    dialog.oncancel = event => { if (busy) event.preventDefault(); };
    dialog.onclose = () => { dialog.remove(); if (active === dialog) active = null; };
    dialog.showModal();

    function showResult() {
      find('h3').textContent = 'Доли чека';
      if (opener) opener.textContent = 'Доли чека';
      footer.hidden = true;
      body.innerHTML = `<div class="rs-line"><strong>Моя часть</strong><strong>${money(receipt.personal)}</strong></div>`
        + (receipt.payer ? `<div class="rs-line"><span>Кто оплатил</span><strong>${esc(receipt.payer.name)}</strong></div>
          <div class="muted-small">По категориям доля распределена пропорционально ценам. В движении денег учитывается возврат по долгу №${Number(receipt.payer.debt_id)}.</div>` : '')
        + receipt.shares.map(share => `<section><div class="rs-line"><strong>${esc(share.counterparty)}</strong><strong>${money(share.amount)}</strong></div>
          ${share.parts.map(row => `<div class="rs-line muted-small"><span>${esc(row.name)} × ${Number(row.quantity)}</span><span>${money(row.amount)}</span></div>`).join('')}
        </section>`).join('');
    }

    function render() {
      const {shares, remaining} = calculate(receipt.items, people);
      const person = people[current];
      const own = cents(receipt.total) - shares.reduce((sum, share) => sum + cents(share.amount), 0);
      body.innerHTML = `<form><input aria-label="Кто вернёт деньги" list="receiptShareContacts" placeholder="Кто вернёт деньги" autocomplete="off" maxlength="120" required>
        <datalist id="receiptShareContacts">${receipt.contacts.map(name => `<option value="${esc(name)}"></option>`).join('')}</datalist>
        <button type="submit" class="btn btn-secondary" aria-label="Добавить участника">Добавить</button></form>
        <div class="rs-people">${shares.map((share, index) => `<button type="button" data-person="${index}" class="btn btn-secondary" aria-pressed="${index===current}">${esc(share.counterparty)} · ${money(share.amount)}</button>`).join('')}</div>
        <div role="alert"></div>
        ${person ? `<div class="rs-line"><strong>${esc(person.name)}</strong><button type="button" class="btn btn-secondary btn-xs" data-remove>Убрать</button></div>` : ''}
        <div data-items>${receipt.items.map((row, i) => {
          const qty = person?.qty[i] || 0, max = remaining[i] + qty;
          const unit = units[row.unit] || 'шт.';
          const suggested = max > 1000 && max % 1000 === 0 ? 1000 : max;
          return `<div class="rs-line" data-line="${i}">
            <div><div>${esc(row.name)}</div><small class="muted-small">${Number(row.quantity)} ${esc(unit)} · ${money(row.total)}${!max?' · распределено':''}</small></div>
            ${!person || !max ? '' : qty ? `<div class="rs-quantity">
              <button class="btn btn-secondary" type="button" data-step="-1000" aria-label="Уменьшить количество">−</button>
              <input aria-label="Количество для ${esc(person.name)}" inputmode="decimal" value="${qty/1000}" data-max="${max}">
              <button class="btn btn-secondary" type="button" data-step="1000" aria-label="Увеличить количество" ${qty>=max?'disabled':''}>+</button>
              </div>` : `<button type="button" class="btn btn-secondary" data-set="${suggested}">+ ${suggested/1000} ${esc(unit)}</button>`}
          </div>`;
        }).join('')}</div>`;
      footer.hidden = false;
      find('footer div').innerHTML = `<span class="muted-small">Моя часть</span><strong>${money(own/100)}</strong>`;
      const form = find('form'), input = find('form input');
      function validate(next = shares) {
        const typing = !!input.value.trim();
        const invalid = !!body.querySelector('[data-items] input:invalid');
        save.disabled = !person || typing || invalid || next.some(item => !cents(item.amount));
        // Avoid assigning a product to the previous person while the new name is unfinished.
        find('[data-items]').inert = typing;
      }
      validate();
      form.onsubmit = e => {
        e.preventDefault();
        if (body.querySelector('[data-items] input:invalid')) return;
        const name = input.value.trim().replace(/\s+/g, ' ');
        if (!name) return input.focus();
        const found = people.findIndex(p => p.name.toLowerCase() === name.toLowerCase());
        if (found < 0) {
          if (people.length >= 30) { find('[role=alert]').textContent = 'До 30 участников'; return; }
          current = people.push({name, qty: []}) - 1;
        } else current = found;
        render();
        find('[data-person][aria-pressed=true]')?.focus({preventScroll:true});
      };
      input.oninput = () => validate();
      body.querySelectorAll('[data-person]').forEach(btn => {
        btn.onclick = () => { current = Number(btn.dataset.person); render(); };
      });
      if (!person) return;
      find('[data-remove]').onclick = () => { people.splice(current,1); current = 0; render(); };
      body.querySelectorAll('[data-line]').forEach(line => {
        const i = Number(line.dataset.line);
        line.querySelectorAll('[data-set],[data-step]').forEach(button => {
          button.onclick = () => {
            if (body.querySelector('[data-items] input:invalid')) return;
            const field = line.querySelector('input');
            const value = person.qty[i] || 0;
            person.qty[i] = !field ? Number(button.dataset.set)
              : Math.max(0, Math.min(Number(field.dataset.max), value + Number(button.dataset.step)));
            render();
            find(`[data-line="${i}"] button:not(:disabled)`)?.focus({preventScroll:true});
          };
        });
        const field = line.querySelector('input');
        if (!field) return;
        field.oninput = () => {
          const raw = field.value.trim().replace(',', '.');
          const qty = milli(raw);
          if (!/^\d+(\.\d{1,3})?$/.test(raw) || qty > Number(field.dataset.max)) {
            save.disabled = true;
            field.setCustomValidity('От 0 до ' + Number(field.dataset.max)/1000);
            field.reportValidity();
          } else {
            field.setCustomValidity('');
            person.qty[i] = qty;
            const updated = calculate(receipt.items, people);
            const left = cents(receipt.total) - updated.shares.reduce((n,s) => n+cents(s.amount),0);
            updated.shares.forEach((s, index) => {
              find(`[data-person="${index}"]`).textContent = s.counterparty + ' · ' + money(s.amount);
            });
            find('footer strong').textContent = money(left/100);
            line.querySelector('[data-step="1000"]').disabled = qty >= Number(field.dataset.max);
            validate(updated.shares);
          }
        };
        field.onkeydown = event => { if (event.key === 'Enter') field.blur(); };
      });
    }

    async function load() {
      const data = await core.requestJson(url, {headers: core.authHeaders()});
      if (!alive()) return;
      receipt = data;
      find('[data-meta]').textContent = [data.shop, core.formatDateRu(data.operation_date), money(data.total)].filter(Boolean).join(' · ');
      if (data.payer || data.shares.length) showResult();
      else { render(); find('form input').focus(); }
    }
    save.onclick = async () => {
      if (busy || !alive() || save.disabled) return;
      busy = true;
      save.disabled = close.disabled = body.inert = true;
      const {shares} = calculate(receipt.items, people);
      try {
        const result = await core.requestJson(url, {method:'POST', headers:core.authHeaders(),
          body:JSON.stringify({shares, currency:receipt.currency, operation_date:receipt.operation_date})});
        if (!alive()) return;
        receipt = result;
        showResult();
        for (const key of ['operations','dashboard','debts','analytics']) core.invalidateUiRequestCache(key);
        state.debtsSectionHydrated = state.debtCounterpartyCardsCacheLoaded = false;
        window.App.getRuntimeModule('dashboard-data')?.invalidateReadCaches?.();
        window.App.getRuntimeModule('operations')?.refreshAfterDebtMutation?.().catch(() => {
          core.notify('Доли сохранены. Обновите список долгов.', {type:'error'});
        });
      } catch(error) {
        if (!alive()) return;
        const message = find('[role=alert]');
        if (message) {
          message.textContent = error.message || 'Проверьте доли чека';
          message.scrollIntoView({block:'nearest'});
        }
        if (error.status === 409) await load().catch(() => {});
      } finally {
        busy = false;
        close.disabled = body.inert = false;
        save.disabled = footer.hidden || !people.length || calculate(receipt.items, people).shares.some(s => !cents(s.amount));
      }
    };
    try { await load(); }
    catch(error) { if (alive()) body.textContent = error.message || 'Не удалось открыть чек'; }
  }
  window.App.receiptShares = {open, cents, milli, prorate};
})();
