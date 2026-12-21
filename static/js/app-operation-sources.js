(() => {
  const {state, core} = window.App;
  const key = value => String(value || '').trim().replace(/\s+/g, ' ').toLowerCase();
  const labels = new Map([
    ['ggsel', ['GG', 'ggsel']], ['ggsell', ['GG', 'ggsel']],
    ['wildberries', ['WB', 'wb']], ['ozon', ['OZ', 'ozon']], ['green', ['G', 'green']],
    ['21vek', ['21', 'vek']], ['21vek.by', ['21', 'vek']], ['корона', ['К', 'korona']],
    ['евроопт', ['Е', 'euroopt']], ['маяк', ['М', 'mayak']], ['prowine', ['PW', 'wine']],
  ]);
  const steam = '<svg viewBox="0 0 48 48" aria-hidden="true"><path fill="white" d="M16 26 23 16 32 25 21 33z"/><circle cx="31.3" cy="16.7" r="9.2" fill="white"/><circle cx="31.3" cy="16.7" r="6.5" fill="#123453"/><circle cx="31.3" cy="16.7" r="4.9" fill="white"/><circle cx="17.1" cy="32.6" r="6.9" fill="white"/><circle cx="17.1" cy="32.6" r="5.2" fill="#165882"/><path d="M-1 25 17 32.6" stroke="white" stroke-linecap="round" stroke-width="7.7"/></svg>';
  const openai = '<svg viewBox="-22 -22 44 44" aria-hidden="true"><g fill="none" stroke="white" stroke-width="2.45" stroke-linejoin="round">' +
    Array.from({length:6}, (_, i) => `<path transform="rotate(${i*60})" d="M-5 2.887V-7.8L3.7-12.8A8.2 8.2 0 0 1 16-5.7Q16-3.4 14.7-1.4"/>`).join('') + '</g></svg>';

  function symbol({name, imageId, icon}) {
    const id = key(name);
    if (imageId) {
      const media = window.App.getRuntimeModule('catalog-media');
      if (media) return media.renderThumb(imageId, {kind:'source', size:'row', alt:name, className:'op-source-mark'});
    }
    const [abbr, style] = labels.get(id) || [Array.from(name)[0].toUpperCase(), 'default'];
    const logo = id === 'steam' ? 'steam' : id === 'openai' ? 'openai' : '';
    const body = logo === 'steam' ? steam : logo === 'openai' ? openai : core.escapeHtml(icon || abbr);
    return `<span class="op-source-mark op-mark-${logo || style}" aria-hidden="true">${body}</span>`;
  }

  function render(items = [], category = null, header = false) {
    const sources = new Map();
    for (const item of items || []) {
      const name = String(item.source_name || item.shop_name || '').trim();
      if (!name) continue;
      const id = key(name);
      const imageId = item.source_image_id || (header && state.itemSources?.find(s => key(s.name) === id)?.image_id);
      if (!sources.has(id) || imageId) sources.set(id, {name, imageId});
    }
    if (!sources.size && category?.name && (header || key(category.name) === 'steam')) {
      sources.set(key(category.name), {name:category.name, icon:category.icon || category.group_icon});
    }
    if (!sources.size) return '';
    const list = [...sources.values()];
    const isSteam = header && sources.size === 1 && (sources.has('ggsel') || sources.has('ggsell'))
      && (key(category?.name) === 'steam' || items.some(r => /\bsteam\b/i.test(r.name || '')));
    const title = core.escapeHtml((isSteam ? 'Steam · ' : '') + list.map(v => v.name).join(' · '));
    const steamImage = isSteam && items.find(r => key(r.name) === 'пополнение steam')?.product_image_id;
    const visible = isSteam ? [{name:'Steam', imageId:steamImage}] : list.slice(0,3);
    const more = list.length > 3 ? `<span class="op-source-mark op-mark-more">+${list.length - 3}</span>` : '';
    return `<span class="op-source-marks" title="${title}" role="img" aria-label="${title}">${visible.map(symbol).join('')}${more}</span>`;
  }

  function syncHeader(mode, category, items, enabled) {
    const title = document.getElementById(mode + 'Title');
    if (!title) return;
    let host = title.parentNode.querySelector('.op-source-heading');
    const html = enabled ? render(items, category, true) : '';
    if (!host && !html) return;
    if (!host) {
      host = document.createElement('div');
      host.className = 'op-source-heading';
      title.before(host);
    }
    host.hidden = !html;
    if (host.dataset.rendered !== html) {
      host.innerHTML = html;
      host.dataset.rendered = html;
    }
  }
  window.App.operationSources = {render, syncHeader};
})();
