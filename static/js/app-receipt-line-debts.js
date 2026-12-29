(() => {
  const {core, state, icons, receiptShares} = window.App;
  const {cents, milli, prorate} = receiptShares;
  const normalize = s => String(s || '').trim().replace(/\s+/g, ' ');
  const number = q => String(q / 1000).replace('.', ',');
  const money = (n, currency) => core.formatMoney(n / 100, {currency});
  const qtyOf = value => milli(String(value).replace(',', '.'));
  const unitOf = row => window.App.measurements.units[row.sale_unit] || 'шт.';
  const active = rows => rows.some(row => row.debt_shares?.length);

  function calculate(entries, quantity, total) {
    const parts = [], names = new Set();
    let used = 0, assigned = 0;
    const fail = error => ({error, parts});
    if (entries.length && !(quantity > 0 && total > 0)) return fail('Укажите количество и цену позиции');
    for (const entry of entries) {
      const name = normalize(entry.counterparty), key = name.toLowerCase();
      if (!name) return fail('Укажите, кто вернёт деньги');
      if (names.has(key)) return fail('Этот человек уже есть в списке');
      names.add(key);
      const raw = String(entry.quantity).trim();
      const qty = qtyOf(raw);
      if (!/^\d+([.,]\d{1,3})?$/.test(raw) || !qty) return fail('Укажите количество больше нуля');
      used += qty;
      if (used > quantity) return fail('Распределено больше, чем куплено');
      const end = prorate(total, used, quantity);
      const amount = end - assigned;
      if (amount <= 0) return fail('Доля должна быть хотя бы 0,01');
      if (entry.locked && cents(entry.amount) !== amount) return fail('Сумма уже погашаемой доли изменилась');
      parts.push({counterparty: name, quantity: (qty / 1000).toFixed(3), amount: (amount / 100).toFixed(2)});
      assigned = end;
    }
    return {parts, assigned, left: quantity - used};
  }

  function choose(row, options, opener) {
    const {total, currency, rows, changed} = options;
    const quantity = qtyOf(row.quantity), unit = unitOf(row);
    const people = structuredClone(row.debt_shares || []);
    const dialog = document.createElement('dialog');
    dialog.id = 'receiptLineDebts';
    dialog.setAttribute('aria-labelledby', 'lineDebtsTitle');
    dialog.innerHTML = `<header><div><h3 id="lineDebtsTitle">В долг</h3><div data-product></div>
      <div class="muted-small" data-line-info></div></div>
      <button type="button" class="btn btn-icon btn-secondary" aria-label="Закрыть">${icons.svg('close')}</button></header>
      <form novalidate><section><div data-people></div><datalist id="lineDebtNames"></datalist>
      <button class="btn btn-secondary" type="button" data-more>${icons.svg('plus')}Ещё человек</button>
      <div role="alert"></div></section>
      <footer><div aria-live="polite"><span class="muted-small">Себе</span><strong></strong></div>
      <button class="btn btn-cta" type="submit">Готово</button></footer></form>`;
    const find = selector => dialog.querySelector(selector);
    const more = find('[data-more]'), list = find('[data-people]'), submit = find('[type=submit]');
    const owner = state.currentUserId;
    find('[data-product]').textContent = row.name;
    find('[data-line-info]').textContent = number(quantity) + ' ' + unit + ' · ' + money(total, currency)
      + (options.adjusted ? ' · с учётом скидок и оплаты чека' : '');
    const names = new Set(rows.flatMap(item => (item.debt_shares || []).map(p => p.counterparty)));
    const suggest = () => find('datalist').replaceChildren(...[...names].map(name => new Option(name, name)));
    suggest();
    core.requestJson('/api/v1/debts/contacts', {headers:core.authHeaders()}).then(contacts => {
      if (!dialog.open || state.currentUserId !== owner) return;
      for (const name of contacts) names.add(name);
      suggest();
    }).catch(() => {}); // Free text also works when contacts cannot be loaded.

    function update(showError = true) {
      const result = calculate(people, quantity, total);
      const {parts, error, left, assigned} = result;
      find('[role=alert]').textContent = showError ? error || '' : '';
      list.querySelectorAll('output').forEach((out, i) => {
        const part = parts[i];
        out.textContent = part ? money(cents(part.amount), currency) : '';
      });
      more.disabled = !!error || !left || people.length >= 30;
      more.hidden = !people.length || (!error && !left);
      find('footer strong').textContent = error ? '—' : number(left) + ' ' + unit + ' · ' + money(total - assigned, currency);
      submit.disabled = !!error;
      submit.textContent = people.length ? 'Готово' : 'Оставить себе';
      return result;
    }
    function render(focusIndex) {
      list.replaceChildren();
      people.forEach((person, index) => {
        const block = document.createElement('div');
        block.className = 'ld-person';
        block.innerHTML = `<label>Кто вернёт деньги<input type="text" placeholder="Имя" list="lineDebtNames" maxlength="120" autocomplete="off" required></label>
          <label><span></span><input inputmode="decimal" maxlength="15" required></label>
          <button class="btn btn-secondary btn-icon" type="button" aria-label="Убрать участника" title="Убрать участника">${icons.svg('close')}</button>
          <output></output>`;
        const [name, qty] = block.querySelectorAll('input');
        const remove = block.querySelector('button');
        block.querySelector('span').textContent = 'Кол-во, ' + unit;
        name.value = person.counterparty;
        qty.value = number(qtyOf(person.quantity));
        name.disabled = qty.disabled = !!person.locked;
        remove.hidden = !!person.locked;
        if (person.locked) {
          const hint = document.createElement('small');
          hint.textContent = 'По долгу есть движения. Доля зафиксирована.';
          block.append(hint);
        }
        name.oninput = () => { person.counterparty = name.value; update(); };
        qty.oninput = () => { person.quantity = qty.value; update(); };
        qty.onfocus = () => qty.select();
        remove.onclick = () => {
          people.splice(index, 1);
          if (!people.length && !row.debt_shares?.length) { dialog.close(); return; }
          render();
          submit.focus();
        };
        list.append(block);
      });
      update(focusIndex == null);
      list.children[focusIndex]?.querySelector('input')?.focus();
    }
    function add() {
      const {left} = calculate(people, quantity, total);
      if (!left) return;
      const suggested = left > 1000 && left % 1000 === 0 && ['piece','pack',null,undefined,''].includes(row.sale_unit) ? 1000 : left;
      people.push({counterparty: '', quantity: number(suggested)});
      render(people.length - 1);
    }
    more.onclick = add;
    find('header button').onclick = () => dialog.close();
    dialog.onkeydown = event => event.stopPropagation();
    find('form').onsubmit = event => {
      event.preventDefault();
      const {parts, error} = update();
      if (error || state.currentUserId !== owner || !rows.includes(row)) return;
      row.debt_shares = parts.map((p, i) => ({...p, locked: !!people[i].locked}));
      dialog.close();
      changed();
    };
    dialog.onclose = () => {
      dialog.remove();
      if (opener.isConnected && !opener.hidden) opener.focus({preventScroll:true});
    };
    document.body.append(dialog);
    if (people.length) render();
    dialog.showModal();
    if (!people.length) add();
  }

  function render(button, row, options) {
    const {total, currency, available} = options;
    const entries = row.debt_shares || [];
    button.hidden = !available || (!normalize(row.name) && !entries.length);
    if (button.hidden) return;
    const result = calculate(entries, qtyOf(row.quantity), total);
    const label = result.error || result.parts.map(part =>
      part.counterparty + ' · ' + money(cents(part.amount), currency)).join(' / ') || 'В долг';
    const desc = 'В долг · ' + row.name + (entries.length ? ' · ' + label : '');
    if (button.title !== desc) {
      button.title = desc;
      button.setAttribute('aria-label', desc);
      button.innerHTML = icons.svg('person') + '<span></span>';
      button.querySelector('span').textContent = label;
    }
    button.classList.toggle('has-debt', !!entries.length);
    button.classList.toggle('has-error', !!result.error);
    button.onclick = event => {
      event.stopPropagation();
      event.preventDefault();
      if (!entries.length && !(total > 0 && qtyOf(row.quantity) > 0)) {
        core.notify('Сначала укажите цену и количество', {type:'error'});
        return;
      }
      choose(row, options, button);
    };
    return result;
  }

  function fields(row, paidCents) {
    if (!row.debt_shares?.length) return {};
    const result = calculate(row.debt_shares, qtyOf(row.quantity), paidCents ?? cents(window.App.receiptPricing.calculate(row).total));
    if (result.error || !normalize(row.name)) throw new Error((row.name || 'Позиция') + ' · ' + (result.error || 'Укажите название товара'));
    return {debt_shares:result.parts};
  }

  function summary(host, assigned, total, currency) {
    host.hidden = !assigned;
    host.textContent = assigned ? 'В долг ' + money(assigned, currency) +
      (total >= assigned ? ' · Себе ' + money(total - assigned, currency) : '') : '';
  }

  function invalidate() {
    core.invalidateUiRequestCache('debts');
    state.debtsSectionHydrated = state.debtCounterpartyCardsCacheLoaded = false;
  }

  function rememberSplit(item) {
    state.editSplitVersion = item.receipt_split_version || null;
    state.editSplitReadonly = !!item.receipt_split_readonly;
    state.editReceiptPayer = item.receipt_payer || null;
    state.editSplitNames = [...new Set((item.receipt_items || []).flatMap(row =>
      (row.debt_shares || []).map(part => part.counterparty)))];
  }
  window.App.receiptLineDebts = {render, fields, active, invalidate, summary, rememberSplit};
})();
