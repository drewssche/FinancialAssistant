(() => {
  const {state, core, icons} = window.App;
  const byId = id => document.getElementById(id);
  const esc = value => core.escapeHtml(String(value ?? ''));
  const money = (value, currency) => Number(value).toLocaleString('ru-RU', {
    minimumFractionDigits:2, maximumFractionDigits:2,
  }) + ' ' + currency;
  const shortDate = date => core.formatDateRu(date);
  const prefix = mode => mode === 'edit' ? 'edit' : 'op';
  const stores = new WeakMap();
  const queued = new Set();
  const waiting = new Map();
  const visibleRows = window.IntersectionObserver && new IntersectionObserver(entries => {
    for (const {target, isIntersecting} of entries) {
      if (!isIntersecting) continue;
      const rec = waiting.get(target);
      stopWatching(target);
      if (rec && current(rec)) queued.add(rec);
    }
    drain();
  }, {rootMargin:'100px'});
  let running = 0;

  function stopWatching(row) {
    if (waiting.delete(row)) visibleRows.unobserve(row);
  }

  // Bound concurrent lookups. A large scan should only load rows the user opens.
  function drain() {
    while (queued.size && running < 2) {
      const rec = queued.values().next().value;
      queued.delete(rec);
      if (!current(rec)) continue;
      running++;
      load(rec).finally(() => { running--; drain(); });
    }
  }
  function current(rec) {
    return !rec.controller.signal.aborted && rec.token === state.token && rec.host.isConnected
      && stores.get(rec.host) === rec && !rec.host.closest('.modal.hidden, dialog:not([open])');
  }
  function clear(host) {
    const rec = stores.get(host);
    if (!rec) return;
    clearTimeout(rec.timer);
    stopWatching(host.parentElement);
    queued.delete(rec);
    rec.controller.abort();
    stores.delete(host);
    host.replaceChildren();
    host.hidden = true;
  }
  async function load(rec) {
    try {
      const rows = await core.requestJson('/api/v1/operations/entry-history', {
        method:'POST', headers:core.authHeaders(), body:rec.key, signal:rec.controller.signal, timeoutMs:6000,
      });
      if (!current(rec) || !Array.isArray(rows) || !rows.length) return;
      rec.rows = rows;
      render(rec);
    } catch {
      // Optional reference data must not block editing or saving a receipt.
      if (current(rec)) stores.delete(rec.host);
    }
  }
  function bind(host, query, opts) {
    const old = stores.get(host);
    const key = JSON.stringify(query);
    if (old?.key === key && old.token === state.token) return;
    clear(host);
    host.hidden = true;
    if (!query?.as_of || !state.token) return;
    const rec = {
      ...opts, host, key, token:state.token, controller:new AbortController(),
      opened:false, selected:0, rows:[], undo:null,
    };
    stores.set(host, rec);
    rec.timer = setTimeout(() => {
      if (!current(rec)) return;
      if (!opts.product || opts.scan || !visibleRows) {
        queued.add(rec);
        drain();
        return;
      }
      // A long manual receipt can contain up to 150 rows. Watch their visible
      // containers, since the history section itself starts out hidden.
      const row = host.parentElement;
      waiting.set(row, rec);
      visibleRows.observe(row);
    }, 180);
  }
  function buildHost(parent, after) {
    let host = parent.querySelector(':scope > .entry-history');
    if (host) return host;
    host = document.createElement('section');
    host.className = 'entry-history';
    host.hidden = true;
    if (after) after.after(host); else parent.append(host);
    host.addEventListener('click', event => {
      const action = event.target.closest('[data-past]')?.dataset.past;
      const rec = stores.get(host);
      if (!action || !rec || !current(rec)) return;
      event.stopPropagation();
      if (action === 'toggle') rec.opened = !rec.opened;
      else if (action.startsWith('row:')) {
        const index = Number(action.slice(4));
        rec.selected = index === rec.selected ? -1 : index;
      } else if (action === 'undo') undo(rec);
      else apply(rec, action);
      if (!current(rec)) return;
      render(rec);
      const focus = action === 'note' ? byId(prefix(rec.mode)+'Note') :
        host.querySelector(`[data-past="${action}"]`) || host.querySelector('[data-past="toggle"]');
      focus?.focus({preventScroll:true});
    });
    return host;
  }

  function setField(node, value) {
    node.value = value;
    node.dispatchEvent(new Event(node.matches('select') ? 'change' : 'input', {bubbles:true}));
  }
  function undo(rec) {
    if (rec.undo?.every(({node, applied}) => node.isConnected && node.value === applied)) {
      rec.undo.forEach(({node, before}) => setField(node, before));
    }
    rec.undo = null;
  }
  function apply(rec, action) {
    const row = rec.rows[rec.selected];
    if (!row || rec.scan) return;
    const p = prefix(rec.mode);
    const changes = [];
    if (action === 'take' && !rec.product) {
      const currency = byId(p+'Currency');
      if (!Array.from(currency.options).some(o => o.value === row.currency && !o.disabled)) return;
      if (currency.value !== row.currency) changes.push([currency, row.currency]);
      changes.push([byId(p+'Amount'), Number(row.amount).toFixed(2)]);
    } else if (action === 'note' && row.note) {
      const note = byId(p+'Note');
      const text = row.note.trim().replace(/[\r\n]+/g, ' ');
      if (!note.value.includes(text)) changes.push([note, [note.value, text].filter(Boolean).join(' · ')]);
      const details = note.closest('details');
      if (details) details.open = true;
    } else return;
    rec.undo = changes.map(([node]) => ({node, before:node.value}));
    changes.forEach(([node, value]) => setField(node, value));
    rec.undo.forEach(change => { change.applied = change.node.value; });
    rec.opened = false;
  }
  const actionIcons = {
    take:'<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
    note:'<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M15 5V3H4v13h1"/>',
    undo:'<path d="M8 4 3 9l5 5M3 9h10a7 7 0 0 1 7 7v3"/>',
  };
  const actionButton = (id, text) => `<button type="button" data-past="${id}" class="entry-history-action">
    <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${actionIcons[id]}</svg>${text}</button>`;
  function display(row, product) {
    if (!product) return money(row.amount, row.currency);
    if (!row.sale_unit || !Number(row.quantity)) return money(row.amount, row.currency);
    const unit = window.App.measurements.units[row.sale_unit];
    return money(Number(row.amount) / Number(row.quantity), row.currency) + '/' + unit;
  }
  function render(rec) {
    const {host, rows, product, scan, opened} = rec;
    const first = rows[0];
    const label = product ? 'В прошлый раз' : 'Ранее в категории';
    const heading = opened ? (product ? 'История позиции' : 'История категории') : label;
    const when = [first.shop_name, shortDate(first.operation_date)].filter(Boolean).join(' · ');
    const summary = `<button type="button" class="entry-history-toggle" data-past="toggle" aria-expanded="${opened}">
      ${icons.svg('history')}<span><b>${heading}</b>${opened?'':`<small>${esc(when)}</small>`}</span>
      ${opened?'':`<strong>${esc(display(first,product))}</strong>`}<i aria-hidden="true"></i></button>`;
    const past = opened ? rows.map((row,index) => {
      const selected = index === rec.selected;
      const date = [shortDate(row.operation_date), row.shop_name || (!product ? row.name : '')].filter(Boolean).join(' · ');
      const info = [];
      if (row.base_currency !== row.currency && row.base_amount != null) info.push('≈ ' + money(row.base_amount, row.base_currency));
      if (product && Number(row.quantity)) {
        const unit = window.App.measurements.units[row.sale_unit] || 'ед.';
        info.push('За '+window.App.measurements.formatQuantity(row.quantity)+' '+unit+' — '+money(row.amount,row.currency));
      }
      if (row.discount) info.push('Скидка на позицию '+money(row.discount,row.currency));
      if (!product && row.name && row.shop_name) info.push(row.name);
      const take = !product && Number(row.amount)>0 && Array.from(byId(prefix(rec.mode)+'Currency').options).some(o => o.value===row.currency && !o.disabled);
      const actions = (take ? actionButton('take','Взять сумму') : '') +
        (row.note && !scan ? actionButton('note','Вставить комментарий') : '');
      return `<div class="entry-history-event"><button type="button" data-past="row:${index}" aria-expanded="${selected}">
        <span>${esc(date)}</span><b>${esc(display(row,product))}</b><i aria-hidden="true"></i></button>
        ${selected ? `<div class="entry-history-info">
          ${info.length?`<small>${esc(info.join(' · '))}</small>`:''}
          ${row.note?`<div>${esc(row.note)}</div>`:''}
          ${actions?`<div class="entry-history-actions">${actions}</div>`:''}
        </div>`:''}</div>`;
    }).join('') : '';
    const applied = rec.undo?.some(c => c.node.id.endsWith('Note')) ? 'Комментарий добавлен' : 'Сумма подставлена';
    host.innerHTML = summary + past + (rec.undo?.length && !opened
      ? `<div class="entry-history-actions"><small role="status">${applied}</small>${actionButton('undo','Отменить')}</div>` : '');
    host.hidden = false;
  }

  function itemQuery(item, template, shop, base) {
    const templateId = Number(template?.template_id);
    if (!templateId || !base.as_of) return null;
    const measurements = window.App.measurements.snapshot(item);
    if (Boolean(measurements.package_quantity) !== Boolean(measurements.package_unit)) return null;
    return {...base, template_id:templateId, shop_name:shop || null, ...measurements,
      variant_id:Number(item.variant_id || item.variant_snapshot?.variant_id || template.variant_id) || null};
  }
  function scan(el, row, mode) {
    if (!el.open) { clear(el.querySelector('.entry-history')); return; }
    const host = buildHost(el.querySelector('.scan-row-fields'), el.querySelector('.scan-row-calculation'));
    const query = itemQuery(row, row.catalog, nodeValue('scanShop'), {
      kind:'expense', as_of:nodeValue('scanDate'),
      exclude_operation_id:mode==='edit'? Number(state.editOperationId)||null : null,
    });
    bind(host, query, {scan:true,product:true,mode});
  }
  const nodeValue = id => byId(id)?.value || '';
  const scheduled = new Set();
  function editor(mode) {
    if (scheduled.has(mode)) return;
    scheduled.add(mode);
    queueMicrotask(() => { scheduled.delete(mode); refresh(mode); });
  }
  function refresh(mode) {
    for (const row of waiting.keys()) if (!row.isConnected) stopWatching(row);
    const modal = byId(mode+'Modal'), p = prefix(mode);
    if (!modal || modal.classList.contains('hidden')) return;
    const form = byId(mode+'OperationForm');
    const enabled = !modal.classList.contains('editing-debt-movement') && (mode==='edit'||nodeValue('opEntryMode')==='operation');
    const receipt = enabled && nodeValue(p+'OperationMode')==='receipt';
    const categoryId = Number(nodeValue(p+'Category'));
    const category = state.categories?.find(c=>Number(c.id)===categoryId);
    const items = receipt ? state[mode+'ReceiptItems'] || [] : [];
    window.App.operationSources.syncHeader(mode, category, items, enabled);
    const fields = form.querySelector('.operation-basic-fields');
    const base = {kind:nodeValue(p+'Kind') || 'expense', as_of:core.parseDateInputValue(nodeValue(p+'Date')),
      exclude_operation_id:mode==='edit'? Number(state.editOperationId)||null : null};
    if (mode === 'create' && state.createFlowMode === 'plan' && !base.as_of) base.as_of = core.getTodayIso();
    if (fields) {
      const host = buildHost(fields);
      const simple = enabled && !receipt && !fields.hidden && categoryId && base.as_of;
      bind(host, simple?{...base, category_id:categoryId}:null, {mode,product:false});
    }
    if (!receipt) {
      form.querySelectorAll('[data-receipt-item-id] .entry-history').forEach(clear);
      return;
    }
    const map = new Map(items.map(item => [String(item.draft_id),item]));
    form.querySelectorAll('.receipt-item-row[data-receipt-item-id]').forEach(row => {
      const item = map.get(row.dataset.receiptItemId);
      if (!item) return;
      const query = itemQuery(item, item, item.shop_name, base);
      if (!query && !row.querySelector('.entry-history')) return;
      const host = buildHost(row);
      bind(host, query, {mode,product:true});
    });
  }
  for (const mode of ['create','edit']) {
    const modal = byId(mode+'Modal');
    if (!modal) continue;
    new MutationObserver(() => {
      if (modal.classList.contains('hidden')) modal.querySelectorAll('.entry-history').forEach(clear);
      else editor(mode);
    }).observe(modal,{attributes:true,attributeFilter:['class']});
    for (const type of ['change','input']) modal.addEventListener(type, e=>{
      const p = prefix(mode);
      if (e.target.id===p+'Date' || e.target.id===p+'Category') editor(mode);
      if ([p+'Note',p+'Currency',p+'Amount'].includes(e.target.id) && e.isTrusted) {
        for (const host of modal.querySelectorAll('.entry-history')) {
          const rec = stores.get(host);
          if (rec?.undo) { rec.undo = null; render(rec); }
        }
      }
    });
  }
  window.App.entryHistory = {editor, scan};
})();
