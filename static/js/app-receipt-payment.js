(()=>{
  const labels = {promo: 'Акция', coupon: 'Купон', loyalty_points: 'Баллы', certificate: 'Сертификат'};
  const keys = Object.keys(labels);
  const controllers = new Map();
  const asText = value => (value / 100).toFixed(2).replace('.', ',');
  const payload = values => Object.fromEntries(Object.entries(values || {})
    .filter(([,value]) => value > 0).map(([key, value]) => [key, (value / 100).toFixed(2)]));
  const cents = values => Object.fromEntries(keys.filter(key => Number(values?.[key]) > 0)
    .map(key => [key, Math.round(Number(values[key]) * 100)]));

  // Mirror allocate_largest_remainder on the server. Equal fractions use
  // receipt order. All values, including the result, are integer cents.
  function paidLines(lines, adjustments) {
    if (!adjustments || !Object.keys(adjustments).length) return lines;
    if (!lines.every(n => Number.isSafeInteger(n) && n >= 0)) return lines;
    const gross = lines.reduce((sum, n) => sum + n, 0);
    const {own, error} = window.App.receiptScanParser.payment(adjustments, gross);
    if (!gross || error) return lines;
    const numerators = lines.map(n => BigInt(n) * BigInt(own));
    const parts = numerators.map(n => Number(n / BigInt(gross)));
    const rest = own - parts.reduce((sum, n) => sum + n, 0);
    const order = numerators.map((n, i) => ({i, rem: Number(n % BigInt(gross))}));
    order.sort((a, b) => b.rem - a.rem || a.i - b.i);
    for (const {i} of order.slice(0, rest)) parts[i]++;
    return parts;
  }

  // One editor per form. Switching tabs never throws away another reduction.
  function mount(scope, anchor, changed) {
    if (controllers.has(scope)) return controllers.get(scope);
    const scan = scope === 'scan';
    const heading = document.createElement('div');
    heading.className = 'bill-heading';
    anchor.before(heading);
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'btn btn-secondary bill-toggle';
    toggle.title = 'Скидки и оплата всего чека';
    toggle.setAttribute('aria-label', toggle.title);
    toggle.setAttribute('aria-controls', scope + 'PaymentPanel');
    toggle.innerHTML = window.App.icons.svg('discount');
    heading.append(anchor, toggle);
    const editor = document.createElement('div');
    editor.className = 'bill-editor';
    (scan ? heading.closest('.scan-meta') : heading).after(editor);
    editor.innerHTML = `
      <div class="bill-recap" hidden></div>
      <div class="bill-panel" id="${scope}PaymentPanel" hidden>
        <div class="bill-title">Скидки и оплата <button type="button" class="bill-done">Готово</button></div>
        <div class="bill-types" role="group" aria-label="Весь чек">${keys.map(key =>
          `<button type="button" data-payment-kind="${key}">${key === 'certificate' ? '🎁 ' : ''}${labels[key]}</button>`).join('')}</div>
        <div class="bill-entry"><label class="field"><span></span>
          <input type="text" inputmode="decimal" autocomplete="off" placeholder="0,00" maxlength="15">
        </label><button type="button" class="btn btn-secondary bill-clear" title="Убрать" aria-label="Убрать">${window.App.icons.svg('trash')}</button></div>
        <div class="bill-breakdown"></div>
      </div>
      <div class="bill-alert" role="status" hidden></div>`;
    const find = css => editor.querySelector(css);
    const panel = find('.bill-panel'), recap = find('.bill-recap'), input = find('input');
    const tabs = [...editor.querySelectorAll('[data-payment-kind]')];
    const clear = find('.bill-clear'), alert = find('.bill-alert');
    let values = {}, active = 'promo', expanded = false, review = false, currency = '', goods = null, enabled = true;

    function draw() {
      const {own, error} = window.App.receiptScanParser.payment(values, goods);
      const selected = keys.filter(key => key in values);
      const money = n => n == null ? '—' : asText(n) + ' ' + currency;
      const visible = enabled && (expanded || selected.length || review);
      toggle.hidden = !enabled;
      toggle.classList.toggle('is-active', Boolean(visible));
      toggle.setAttribute('aria-expanded', String(expanded && enabled));
      editor.hidden = !visible;
      if (!visible) return;
      panel.hidden = !expanded;
      recap.hidden = expanded || !selected.length;
      alert.hidden = !error && !review;
      alert.textContent = review ? 'Сверьте оплату с чеком. Укажите сумму сертификата или уберите его.' : error;
      if (!expanded) {
        recap.replaceChildren(...selected.map(key => {
          const badge = document.createElement('button');
          badge.type = 'button';
          badge.className = 'bill-badge';
          badge.textContent = (key === 'certificate' ? '🎁 ' : labels[key] + ' ') + '−' + money(values[key]);
          badge.title = 'Изменить · ' + labels[key];
          badge.setAttribute('aria-label', labels[key] + ' ' + money(values[key]) + ' · изменить');
          badge.onclick = () => select(key);
          return badge;
        }));
        const net = document.createElement('strong');
        net.textContent = 'За свои ' + (error ? '—' : money(own));
        recap.append(net);
        return;
      }
      for (const tab of tabs) {
        const key = tab.dataset.paymentKind;
        tab.setAttribute('aria-pressed', String(active === key));
        tab.classList.toggle('has-value', Boolean(values[key]));
      }
      const label = active === 'certificate' ? 'Сумма сертификата' : 'Скидка на весь чек';
      find('label span').textContent = label + ', ' + currency;
      input.setAttribute('aria-invalid', String(values[active] === null || Boolean(error)));
      clear.hidden = !(active in values) && !(review && active === 'certificate');
      clear.setAttribute('aria-label', 'Убрать · ' + labels[active]);
      const lines = [['Товары', money(goods)], ...selected.map(key => [labels[key], '−' + money(values[key])]),
        ['За свои', error ? '—' : money(own)]];
      find('.bill-breakdown').replaceChildren(...lines.map(([title, amount]) => {
        const row = document.createElement('div');
        row.textContent = title;
        const sum = document.createElement('span');
        sum.textContent = amount;
        row.append(sum);
        return row;
      }));
    }
    function select(key, focus = true) {
      active = key;
      expanded = true;
      input.value = values[active] == null ? '' : asText(values[active]);
      draw();
      if (focus) {input.focus({preventScroll:true}); input.select();}
    }
    function close() {
      if (review || Object.values(values).includes(null)) {
        select(review ? 'certificate' : keys.find(key => values[key] === null));
        return;
      }
      expanded = false;
      draw();
      toggle.focus({preventScroll:true});
    }
    function update() {
      const value = input.value.trim().replace(',', '.');
      const amount = /^\d{1,12}(?:\.\d{0,2})?$/.test(value) ? Math.round(Number(value) * 100) : null;
      if (!value || amount === 0) delete values[active];
      else values[active] = amount;
      if (active === 'certificate') review = false;
      changed({...values}, review);
      draw();
    }
    toggle.onclick = () => expanded ? close() : select(active);
    find('.bill-done').onclick = close;
    for (const tab of tabs) tab.onclick = () => select(tab.dataset.paymentKind);
    input.oninput = update;
    input.onkeydown = event => {
      if (event.key === 'Enter') {event.preventDefault(); event.stopPropagation(); close();}
    };
    clear.onclick = () => {input.value = ''; update(); input.focus();};
    const controller = {
      reset(next = {}, needsReview = false) {
        values = {...next};
        review = needsReview;
        active = (review || 'certificate' in values) ? 'certificate' : keys.find(key => key in values) || 'promo';
        expanded = Boolean(review || Object.values(values).includes(null));
        input.value = values[active] == null ? '' : asText(values[active]);
        draw();
      },
      render(total, code, show = true) {
        goods = total;
        currency = code;
        enabled = show;
        draw();
        return window.App.receiptScanParser.payment(enabled ? values : {}, goods);
      },
      read() {return enabled ? {...values} : {};},
      serialize() {
        const info = window.App.receiptScanParser.payment(values, goods);
        if (enabled && info.error) throw new Error(info.error);
        return payload(enabled ? values : {});
      }
    };
    controllers.set(scope, controller);
    return controller;
  }

  window.App.receiptPayment = {mount, paidLines, cents, labels, get: scope => controllers.get(scope)};
})();
