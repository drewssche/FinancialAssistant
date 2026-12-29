(() => {
  const { core, state } = window.App;

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function highlightText(value, query) {
    const text = String(value ?? "");
    let cursor = 0;
    let html = "";
    for (const [start, end] of window.App.search.highlightRanges(text, query)) {
      html += escapeHtml(text.slice(cursor, start));
      html += `<mark class="search-highlight">${escapeHtml(text.slice(start, end))}</mark>`;
      cursor = end;
    }
    return html + escapeHtml(text.slice(cursor));
  }

  function categoryIcon(category) {
    return category?.icon || category?.group_icon || "";
  }

  function categoryLabel(category) {
    return [categoryIcon(category), category?.name].filter(Boolean).join(" ");
  }

  function categoryMetaForLabel(name, kind) {
    const matches = state.categories.filter(category => category.name === name && category.kind === kind);
    return matches.length === 1 ? matches[0] : {name};
  }

  function createCategoryOption(category) {
    const option = new Option(categoryLabel(category), String(category.id));
    option.dataset.categoryId = String(category.id);
    return option;
  }

  function setCategoryInputIcon(input, category) {
    if (!input) return;
    const icon = input.value === category?.name ? categoryIcon(category) : "";
    let wrapper = input.parentElement;
    if (!wrapper?.classList.contains("category-input-control")) {
      if (!icon) return;
      wrapper = document.createElement("div");
      wrapper.className = "category-input-control";
      const marker = document.createElement("span");
      marker.className = "category-field-icon";
      marker.setAttribute("aria-hidden", "true");
      input.before(wrapper); wrapper.append(marker, input);
      input.addEventListener("input", () => setCategoryInputIcon(input, null));
    }
    wrapper.querySelector(".category-field-icon").textContent = icon;
    wrapper.classList.toggle("has-category-icon", Boolean(icon));
  }

  function renderCategoryChip(category, searchQuery = "") {
    if (!category?.name) {
      return "<span class='muted-small'>Без категории</span>";
    }
    const style = category.accent_color
      ? ` style="border-color:${escapeHtml(category.accent_color)}66;background:${escapeHtml(category.accent_color)}22;"`
      : "";
    const title = ` title="${escapeHtml(category.name)}"`;
    const icon = categoryIcon(category) ? `<span class="category-chip-icon" aria-hidden="true">${escapeHtml(categoryIcon(category))}</span>` : "";
    return `<span class="category-chip"${style}${title}>${icon}<span class="category-chip-text">${highlightText(category.name, searchQuery)}</span></span>`;
  }

  function renderCategoryOverflowChip(hiddenItems) {
    const hidden = Array.isArray(hiddenItems) ? hiddenItems.filter((item) => item?.name) : [];
    if (!hidden.length) {
      return "";
    }
    const title = hidden.map((item) => String(item.name || "").trim()).filter(Boolean).join(", ");
    return `<span class="category-chip category-chip-overflow" title="${escapeHtml(title)}">+${hidden.length}</span>`;
  }

  function renderCategoryChipList(categories, searchQuery = "", options = {}) {
    const items = Array.isArray(categories) ? categories.filter((item) => item?.name) : [];
    if (!items.length) {
      return "<span class='muted-small'>Без категории</span>";
    }
    const maxVisible = Number(options.maxVisible || 0);
    const hasLimit = Number.isFinite(maxVisible) && maxVisible > 0;
    const visibleItems = hasLimit ? items.slice(0, maxVisible) : items;
    const hiddenItems = hasLimit ? items.slice(maxVisible) : [];
    const stackClass = items.length > 1 ? " category-chip-list-stack" : "";
    return `<div class="category-chip-list${stackClass}">${visibleItems.map((item) => renderCategoryChip(item, searchQuery)).join("")}${renderCategoryOverflowChip(hiddenItems)}</div>`;
  }

  function getReceiptCategoryMetas(receiptItems, fallbackCategoryId, getCategoryMetaById) {
    const byKey = new Map();
    const fallbackId = Number(fallbackCategoryId || 0);
    for (const row of Array.isArray(receiptItems) ? receiptItems : []) {
      const explicitCategoryId = Number(row?.category_id || 0);
      const categoryId = explicitCategoryId > 0 ? explicitCategoryId : fallbackId;
      let meta = null;
      if (categoryId > 0 && typeof getCategoryMetaById === "function") {
        meta = getCategoryMetaById(categoryId);
      }
      if (!meta?.name && row?.category_name) {
        meta = {
          id: categoryId || null,
          name: row.category_name,
          icon: row.category_icon || null,
          accent_color: row.category_accent_color || null,
        };
      }
      if (!meta?.name) {
        continue;
      }
      const key = meta.id ? `id:${meta.id}` : `name:${String(meta.name).toLowerCase()}`;
      if (!byKey.has(key)) {
        byKey.set(key, meta);
      }
    }
    if (byKey.size > 0) {
      return Array.from(byKey.values());
    }
    if (fallbackId > 0 && typeof getCategoryMetaById === "function") {
      const fallbackMeta = getCategoryMetaById(fallbackId);
      return fallbackMeta?.name ? [fallbackMeta] : [];
    }
    return [];
  }

  function renderMetaChip(label, tone = "neutral") {
    return `<span class="meta-chip meta-chip-${escapeHtml(tone)}">${escapeHtml(label)}</span>`;
  }

  function getReceiptDiscountSummary(receiptItems, adjustments) {
    let hasDiscount = false;
    let paidCents = 0;
    let regularCents = 0;
    for (const row of Array.isArray(receiptItems) ? receiptItems : []) {
      const {total, subtotal} = window.App.receiptPricing.savedAmounts(row);
      if (!(row.quantity > 0 && total > 0)) {
        continue;
      }
      hasDiscount = hasDiscount || Boolean(row.is_discounted);
      paidCents += Math.round(total * 100);
      regularCents += Math.round(Math.max(total, subtotal ?? total) * 100);
    }
    const receiptDiscount = Object.entries(adjustments || {}).reduce((sum, [key, value]) =>
      key === "certificate" ? sum : sum + Math.round(Number(value) * 100), 0);
    paidCents -= receiptDiscount;
    if (!hasDiscount && !receiptDiscount) {
      return null;
    }
    if (regularCents <= paidCents) {
      return { percent: null, savings: 0 };
    }
    return {
      percent: ((regularCents - paidCents) / regularCents) * 100,
      savings: (regularCents - paidCents) / 100,
    };
  }

  function renderOperationContextChips(item, receiptMatch = false) {
    const chips = [];
    const hasReceiptItems = Array.isArray(item?.receipt_items) && item.receipt_items.length > 0;
    const operationId = Number(item?.source_id || item?.id || 0);
    if (hasReceiptItems && operationId > 0) {
      chips.push(
        `<button class="meta-chip-btn meta-chip-btn-neutral" type="button" data-receipt-view-id="${operationId}">${receiptMatch ? "Открыть чек" : "Чек"}</button>`,
      );
      if (item.receipt_adjustments?.certificate) {
        const amount = core.formatMoney(item.receipt_adjustments.certificate, {currency: item.receipt_currency || item.currency});
        chips.push(renderMetaChip("🎁 " + amount, "neutral"));
      }
      const discount = getReceiptDiscountSummary(item.receipt_items, item.receipt_adjustments);
      if (discount) {
        const percentLabel = discount.percent === null
          ? "Есть скидка"
          : `Скидка чека −${Number(discount.percent.toFixed(1))}%`;
        chips.push(renderMetaChip(percentLabel, "positive"));
      }
    }
    return chips.join("");
  }

  function renderInlineKebabMenu(menuId, itemsHtml, ariaLabel = "Действия", extraClass = "") {
    if (!menuId || !String(itemsHtml || "").trim()) {
      return "";
    }
    return `
      <div class="table-kebab-wrap ${escapeHtml(extraClass)}">
        <button class="btn btn-secondary table-kebab-trigger" type="button" data-table-menu-trigger="${escapeHtml(menuId)}" aria-label="${escapeHtml(ariaLabel)}">
          <span aria-hidden="true">⋮</span>
        </button>
        <div class="app-popover hidden table-kebab-popover" data-table-menu="${escapeHtml(menuId)}">
          <div class="table-kebab-menu">
            ${itemsHtml}
          </div>
        </div>
      </div>
    `;
  }

  function parseAmount(value) {
    const amount = Number(value || 0);
    return Number.isFinite(amount) ? amount : 0;
  }

  function formatMoney(value) {
    return core.formatMoney(parseAmount(value));
  }

  function formatOperationAmountHtml(item, kindClass = "expense") {
    const originalAmount = parseAmount(item?.original_amount ?? item?.amount);
    const currency = String(item?.currency || "BYN").toUpperCase();
    const baseAmount = parseAmount(item?.amount);
    const baseCurrency = String(item?.base_currency || "BYN").toUpperCase();
    const originalMoney = core.formatMoney(originalAmount, { currency });
    if (currency === baseCurrency) {
      return `<span class="amount-${kindClass}">${originalMoney}</span>`;
    }
    const provenance = window.App.getRuntimeModule?.("fx-policy-display")?.formatFxPolicyProvenance?.(item) || "";
    return `<span class="amount-${kindClass}">${originalMoney}</span><div class="muted-small">≈ ${core.formatMoney(baseAmount, { currency: baseCurrency })}</div>${provenance ? `<div class="muted-small fx-policy-provenance">${escapeHtml(provenance)}</div>` : ""}`;
  }

  function formatFlowAmountHtml(item) {
    const flowDirection = String(item?.flow_direction || "outflow");
    if (flowDirection === "noncash") {
      return `<span class="muted-small">Чек · ${escapeHtml(core.formatMoney(item.receipt_total, { currency: item.currency }))}</span>`;
    }
    const kindClass = flowDirection === "inflow" ? "income" : "expense";
    const primary = formatOperationAmountHtml(item, kindClass);
    if (String(item?.source_kind || "") !== "fx") {
      return primary;
    }
    const quantity = Number(item?.asset_quantity || 0);
    const assetCurrency = String(item?.asset_currency || "").toUpperCase();
    const tradeSide = String(item?.trade_side || "buy") === "sell" ? "Продано" : "Куплено";
    const quantityText = Number.isFinite(quantity) && quantity > 0
      ? `${tradeSide} ${quantity.toFixed(2).replace(/\.00$/, "").replace(/(\.\d*[1-9])0+$/, "$1")} ${assetCurrency}`
      : "";
    return `${primary}${quantityText ? `<div class="muted-small">${escapeHtml(quantityText)}</div>` : ""}`;
  }

  function parseIsoDate(value) {
    if (!value) {
      return null;
    }
    const dt = new Date(`${value}T00:00:00`);
    return Number.isNaN(dt.getTime()) ? null : dt;
  }

  function parseIsoDateEnd(value) {
    if (!value) {
      return null;
    }
    const dt = new Date(`${value}T23:59:59`);
    return Number.isNaN(dt.getTime()) ? null : dt;
  }

  function debtDueState(debt, now = new Date()) {
    const outstanding = parseAmount(debt?.outstanding_total);
    if (outstanding <= 0) {
      return "closed";
    }
    const due = parseIsoDateEnd(debt?.due_date);
    if (!due) {
      return "none";
    }
    const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const diffDays = Math.floor((due.getTime() - todayStart.getTime()) / 86400000);
    if (diffDays < 0) {
      return "overdue";
    }
    if (diffDays <= 7) {
      return "soon";
    }
    return "future";
  }

  function debtDueProgress(debt, dueState, now = new Date()) {
    if (!debt?.due_date) {
      return null;
    }
    const due = parseIsoDateEnd(debt.due_date);
    const start = parseIsoDate(debt.start_date);
    if (!due || !start) {
      return null;
    }
    const totalMs = Math.max(86400000, due.getTime() - start.getTime());
    const elapsedMs = Math.max(0, now.getTime() - start.getTime());
    let percent = Math.round((elapsedMs / totalMs) * 100);
    percent = Math.max(0, Math.min(100, percent));
    let tone = "ok";
    if (dueState === "overdue") {
      tone = "danger";
      percent = 100;
    } else if (dueState === "soon" || percent >= 85) {
      tone = "warn";
    }
    return { percent, tone };
  }

  function debtDueDaysBadge(debt, dueState, now = new Date()) {
    if (!debt?.due_date) {
      return "";
    }
    const due = parseIsoDateEnd(debt.due_date);
    if (!due) {
      return "";
    }
    const diff = due.getTime() - now.getTime();
    const days = Math.ceil(diff / 86400000);
    if (dueState === "overdue") {
      return `Просрочено: ${Math.abs(days)} д.`;
    }
    if (dueState === "closed") {
      return "Закрыт";
    }
    return `Осталось: ${Math.max(0, days)} д.`;
  }

  function debtRepaymentProgress(debt) {
    const principal = parseAmount(debt?.principal);
    const repaid = parseAmount(debt?.repaid_total);
    const forgiven = parseAmount(debt?.forgiven_total);
    const settled = repaid + forgiven;
    const direction = debt?.direction === "borrow" ? "borrow" : "lend";
    if (principal <= 0) {
      return { percent: 0, tone: direction === "borrow" ? "borrow-danger" : "lend-ok" };
    }
    const percent = Math.max(0, Math.min(100, Math.round((settled / principal) * 100)));
    if (direction === "borrow") {
      if (percent >= 100) {
        return { percent, tone: "borrow-ok" };
      }
      if (percent >= 40) {
        return { percent, tone: "borrow-warn" };
      }
      return { percent, tone: "borrow-danger" };
    }
    if (percent >= 100) {
      return { percent, tone: "lend-ok" };
    }
    if (percent >= 40) {
      return { percent, tone: "lend-warn" };
    }
    return { percent, tone: "lend-muted" };
  }

  function debtDirectionActionLabel(direction) {
    return direction === "borrow" ? "Я взял" : "Я дал";
  }

  function debtDirectionBalanceLabel(direction) {
    return direction === "borrow" ? "Я должен" : "Мне должны";
  }

  function debtRepaymentEventLabel(direction) {
    return direction === "borrow" ? "Погашение: я вернул" : "Погашение: мне вернули";
  }

  function debtIssuanceEventLabel(direction) {
    return direction === "borrow" ? "Добавление: я взял в долг" : "Добавление: я дал в долг";
  }

  function renderReceiptSearchMatches(item, query) {
    if (!query.trim()) return "";
    const products = new Map();
    const shops = new Map();
    const { matchingReceiptProduct, matches, normalize } = window.App.search;
    for (const row of item.receipt_items || []) {
      const product = matchingReceiptProduct(row, query);
      if (product) products.set(normalize(product), product);
      const shop = String(row.shop_name || "").trim();
      if (shop && (product || matches(shop, query))) shops.set(normalize(shop), shop);
    }
    function preview(label, names) {
      if (!names.size) return "";
      const visible = Array.from(names.values()).slice(0, 2).map(name => highlightText(name, query));
      const more = names.size > visible.length ? ` · ещё ${names.size - visible.length}` : "";
      return `<div class="muted-small receipt-search-preview">${label} · ${visible.join(", ")}${more}</div>`;
    }
    return preview("Магазин", shops) + preview("В чеке", products);
  }

  function renderOperationNote(value, query) {
    const text = String(value || "").trim();
    if (!text) return "";
    if (/^https?:\/\/[^\s\\]+$/i.test(text)) {
      try {
        const url = new URL(text);
        if (!url.username && !url.password) {
          const { matches } = window.App.search;
          const showFull = query && matches(text, query) && !matches(url.host, query);
          return `<a class="operation-comment-link" href="${escapeHtml(url.href)}" title="${escapeHtml(text)}" target="_blank" rel="noopener noreferrer">${highlightText(showFull ? text : url.host, query)} ${window.App.icons.svg("external")}</a>`;
        }
      } catch {
        // An incomplete address is still a readable note.
      }
    }
    return `<span class="operation-comment-text">${highlightText(text, query)}</span>`;
  }

  function renderOperationComment(item, query, receiptPreview = renderReceiptSearchMatches(item, query)) {
    const note = renderOperationNote(item.note, query);
    const tags = window.App.purchaseTags.chips(window.App.purchaseTags.all(item));
    const thread = window.App.cardTimeline.countButton(item.source_kind || "operation",
      item.source_kind ? item.source_id : item.id, item.timeline_note_count, Boolean(item.note));
    return `<div class="operation-comment">${[note, thread, tags, receiptPreview].filter(Boolean).join(" ")}</div>`;
  }

  function renderOperationNumber(id) {
    const number = Number(id);
    if (!Number.isSafeInteger(number) || number <= 0) return "";
    return `<button type="button" class="operation-number" data-copy-operation-id="${number}"
      title="Скопировать номер операции" aria-label="Скопировать номер операции №${number}">
      <span>№<span class="operation-number-value">${number}</span></span>${window.App.icons.svg("copy")}
    </button>`;
  }

  function renderOperationDate(date, id) {
    const dateText = core.formatDateRu(date);
    const number = renderOperationNumber(id);
    return number ? `<span class="operation-date-number"><span>${dateText}</span>${number}</span>` : dateText;
  }

  function createOperationRow(item, options = {}) {
    const preview = options.preview === true;
    const compact = options.compact === true;
    const selectable = options.selectable === true;
    const selected = options.selected === true;
    const searchQuery = options.searchQuery || "";
    const category = options.category || null;
    const kindClass = item.kind === "income" ? "income" : "expense";
    const kindText = core.kindLabel(item.kind);
    const commentHtml = renderOperationComment(item, searchQuery);
    const hasReceiptItems = Array.isArray(item.receipt_items) && item.receipt_items.length > 0;
    const categories = Array.isArray(options.categories) && options.categories.length
      ? options.categories
      : (category?.name ? [category] : []);
    const sourceMarks = window.App.operationSources?.render(item.receipt_items, categories[0]) || "";
    const categoryHtml = sourceMarks + renderCategoryChipList(categories, searchQuery, preview ? {} : { maxVisible: 3 });
    const contextChipsHtml = renderOperationContextChips(item);
    const categoryCellHtml = contextChipsHtml
      ? `<div class="operation-category-stack">${categoryHtml}${contextChipsHtml}</div>`
      : categoryHtml;
    const row = document.createElement("tr");
    row.classList.add(`kind-row-${kindClass}`);

    if (compact) {
      const selectCell = selectable
        ? `<td class="select-col" data-label="Выбор"><input class="table-checkbox" type="checkbox" aria-label="Выбрать операцию ${item.id}" data-select-operation-id="${item.id}" ${selected ? "checked" : ""} /></td>`
        : "";
      row.innerHTML = `
        ${selectCell}
        <td data-label="Дата">${renderOperationDate(item.operation_date, item.id)}</td>
        <td data-label="Тип"><span class="kind-pill kind-pill-${kindClass}">${highlightText(kindText, searchQuery)}</span></td>
        <td data-label="Категория">${categoryCellHtml}</td>
        <td data-label="Сумма">${formatOperationAmountHtml(item, kindClass)}</td>
        <td class="mobile-note-cell" data-label="Комментарий">${commentHtml}</td>
      `;
      row.dataset.item = JSON.stringify(item);
      row.dataset.operationRowId = String(item.id);
      row.classList.add("table-record-open-row");
      if (selected) {
        row.classList.add("row-selected");
      }
      return row;
    }

    if (preview) {
      const previewCategoryCellHtml = contextChipsHtml
        ? `<div class="operation-category-stack">${categoryHtml}${contextChipsHtml}</div>`
        : categoryHtml;
      row.innerHTML = `
        <td>${core.formatDateRu(item.operation_date)}</td>
        <td><span class="kind-pill kind-pill-${kindClass}">${highlightText(kindText, searchQuery)}</span></td>
        <td>${previewCategoryCellHtml}</td>
        <td>${formatOperationAmountHtml(item, kindClass)}</td>
        <td class="mobile-note-cell">${commentHtml}</td>
        <td><span class="muted-small">—</span></td>
      `;
      row.classList.add("preview-row");
      return row;
    }

    const selectCell = selectable
      ? `<td class="select-col" data-label="Выбор"><input class="table-checkbox" type="checkbox" aria-label="Выбрать операцию ${item.id}" data-select-operation-id="${item.id}" ${selected ? "checked" : ""} /></td>`
      : "";

    const receiptCellHtml = hasReceiptItems
      ? `<button class="btn btn-secondary btn-icon" type="button" data-receipt-view-id="${item.id}" aria-label="Чек" title="Чек">${window.App.icons.svg("receipt")}</button>`
      : "<span class='muted-small'>—</span>";
    const menuItems = `
      <button class="btn btn-secondary btn-icon" type="button" data-activity-entity-type="operation" data-activity-entity-id="${item.id}" aria-label="Заметки и изменения" title="Заметки и изменения">${window.App.icons.svg("history")}</button>
      <button class="btn btn-secondary btn-icon" type="button" data-edit-id="${item.id}" aria-label="Редактировать" title="Редактировать">${window.App.icons.svg("edit")}</button>
      <button class="btn btn-danger btn-icon" type="button" data-delete-id="${item.id}" aria-label="Удалить" title="Удалить">${window.App.icons.svg("trash")}</button>
    `;
    row.innerHTML = `
      ${selectCell}
      <td data-label="Дата">${renderOperationDate(item.operation_date, item.id)}</td>
      <td data-label="Тип"><span class="kind-pill kind-pill-${kindClass}">${highlightText(kindText, searchQuery)}</span></td>
      <td data-label="Категория">${contextChipsHtml ? `<div class="operation-category-stack">${categoryHtml}${contextChipsHtml}</div>` : categoryHtml}</td>
      <td data-label="Чек" class="operation-receipt-chip-cell">${receiptCellHtml}</td>
      <td data-label="Сумма">${formatOperationAmountHtml(item, kindClass)}</td>
      <td class="mobile-note-cell" data-label="Комментарий">${commentHtml}</td>
      <td class="mobile-actions-cell table-kebab-cell" data-label="Действия">
        <div class="record-icon-actions">${menuItems}</div>
      </td>
    `;
    row.dataset.item = JSON.stringify(item);
    row.dataset.operationRowId = String(item.id);
    row.classList.add("table-record-open-row");
    if (selected) {
      row.classList.add("row-selected");
    }
    return row;
  }

  function createMoneyFlowRow(item, options = {}) {
    const searchQuery = options.searchQuery || "";
    const selectable = options.selectable === true;
    const selected = options.selected === true;
    const flowDirection = String(item?.flow_direction || "outflow");
    const kindClass = flowDirection === "noncash" ? "neutral" : flowDirection === "inflow" ? "income" : "expense";
    const sourceKind = String(item?.source_kind || "operation");
    const directionLabel = flowDirection === "noncash" ? "За меня" : flowDirection === "inflow" ? "Пришло" : "Ушло";
    const sourceLabel = sourceKind === "debt"
      ? "Долг"
      : sourceKind === "fx"
        ? "Валюта"
        : "Операция";
    const title = item?.title || "Событие";
    const subtitle = sourceKind === "debt" && Number(item.extra_amount) > 0
      ? `${item.subtitle} · сверх долга ${core.formatMoney(item.extra_amount, { currency: item.currency })}`
      : item?.subtitle || "";
    const eventTone = sourceKind === "debt"
      ? (flowDirection === "inflow" ? "positive" : "negative")
      : sourceKind === "fx"
        ? (String(item?.trade_side || "") === "sell" ? "positive" : "negative")
        : "neutral";
    const sourceTone = sourceKind === "debt" ? "warning" : sourceKind === "fx" ? "info" : "neutral";
    const receiptCategories = sourceKind === "operation"
      ? getReceiptCategoryMetas(item?.receipt_items, item?.category_id, null)
      : [];
    const eventChips = [];
    if (sourceKind === "debt" && item?.category_name) {
      eventChips.push(renderMetaChip(title, eventTone));
    } else if (sourceKind === "fx" && item?.category_name) {
      eventChips.push(renderMetaChip(`${String(item?.trade_side || "") === "sell" ? "Продажа" : "Покупка"} ${item.asset_currency || "валюты"}`, eventTone));
    } else {
      if (Number(item?.source_plan_id || 0) > 0) {
        eventChips.push(
          `<button class="meta-chip-btn meta-chip-btn-neutral" type="button" data-open-source-kind="plan" data-open-source-id="${Number(item.source_plan_id)}">Из плана #${Number(item.source_plan_id)}</button>`,
        );
      }

    }
    if (item?.counterparty_name && sourceKind !== "debt") {
      eventChips.push(renderMetaChip(item.counterparty_name, "neutral"));
    }
    if (sourceKind !== "fx" && item?.asset_currency && item?.quote_currency) {
      eventChips.push(renderMetaChip(`${item.asset_currency}/${item.quote_currency}`, "info"));
    }
    const categoryMeta = item?.category_name
      ? {
        id: item.category_id || null,
        name: item.category_name,
        icon: item.category_icon || null,
        accent_color: item.category_accent_color || null,
      }
      : null;
    const receiptCategoryHtml = receiptCategories.length
      ? renderCategoryChipList(receiptCategories, searchQuery, { maxVisible: 3 })
      : "";
    const receiptPreview = sourceKind === "operation" ? renderReceiptSearchMatches(item, searchQuery) : "";
    const operationContextChipsHtml = sourceKind === "operation"
      ? renderOperationContextChips(item, Boolean(receiptPreview))
      : "";
    const contextTitleHtml = `<div class="money-flow-title">${highlightText(title, searchQuery)}</div>`;
    const contextSubtitleHtml = subtitle
      ? `<div class="muted-small money-flow-subtitle">${highlightText(subtitle, searchQuery)}</div>`
      : "";
    const operationCategoryHtml = receiptCategoryHtml
      || (categoryMeta ? renderCategoryChip(categoryMeta, searchQuery) : "");
    const operationContextHtml = operationCategoryHtml || contextTitleHtml;
    const categoryCellHtml = sourceKind === "operation"
      ? (operationContextChipsHtml
        ? `<div class="operation-category-stack">${operationContextHtml}${operationContextChipsHtml}</div>`
        : operationContextHtml)
      : categoryMeta
        ? renderCategoryChip(categoryMeta, searchQuery)
      : receiptCategoryHtml
        ? `<div class="money-flow-context">${receiptCategoryHtml}${contextSubtitleHtml}</div>`
        : `<div class="money-flow-context">${contextTitleHtml}${contextSubtitleHtml}</div>`;
    const sourceCellHtml = `
      <div class="operation-category-stack money-flow-source-stack">
        ${sourceKind === "operation" ? window.App.operationSources?.render(item.receipt_items, categoryMeta) || "" : ""}
        ${eventChips.join("")}
      </div>
    `;
    let menuItems = "";
    const hasReceiptItems = sourceKind === "operation" && Array.isArray(item?.receipt_items) && item.receipt_items.length > 0;
    if (sourceKind === "operation" && item?.source_id) {
      menuItems = [

        `<button class="btn btn-secondary btn-icon" type="button" data-activity-entity-type="operation" data-activity-entity-id="${item.source_id || ""}" aria-label="Заметки и изменения" title="Заметки и изменения">${window.App.icons.svg("history")}</button>`,
        `<button class="btn btn-secondary btn-icon" type="button" data-open-source-kind="operation" data-open-source-id="${item.source_id || ""}" aria-label="Редактировать" title="Редактировать">${window.App.icons.svg("edit")}</button>`,
        `<button class="btn btn-danger btn-icon" type="button" data-delete-operation-source-id="${item.source_id || ""}" aria-label="Удалить" title="Удалить">${window.App.icons.svg("trash")}</button>`,
      ].join("");
    } else if (sourceKind === "debt" && item?.source_id) {
      menuItems = [
        `<button class="btn btn-secondary btn-icon" type="button" data-activity-entity-type="debt" data-activity-entity-id="${item.source_id || ""}" aria-label="Заметки и изменения" title="Заметки и изменения">${window.App.icons.svg("history")}</button>`,
        `<button class="btn btn-secondary btn-icon" type="button" data-open-source-kind="debt" data-open-source-id="${item.source_id || ""}" data-money-flow-id="${escapeHtml(item.id)}" data-open-source-mode="edit" aria-label="Редактировать" title="Редактировать">${window.App.icons.svg("edit")}</button>`,
        `<button class="btn btn-secondary btn-icon" type="button" data-open-source-kind="debt" data-open-source-id="${item.source_id || ""}" data-open-source-mode="history" aria-label="Движения" title="Движения">${window.App.icons.svg("receipt")}</button>`,
        `<button class="btn btn-danger btn-icon" type="button" data-delete-debt-source-id="${item.source_id || ""}" aria-label="Удалить" title="Удалить">${window.App.icons.svg("trash")}</button>`,
      ].join("");
    } else if (sourceKind === "fx" && item?.source_id) {
      menuItems = [
        `<button class="btn btn-secondary btn-icon" type="button" data-activity-entity-type="currency_trade" data-activity-entity-id="${item.source_id || ""}" aria-label="Журнал" title="Журнал">${window.App.icons.svg("history")}</button>`,
        `<button class="btn btn-secondary btn-icon" type="button" data-open-source-kind="fx" data-open-source-id="${item.source_id || ""}" data-open-source-mode="edit" aria-label="Редактировать" title="Редактировать">${window.App.icons.svg("edit")}</button>`,
        `<button class="btn btn-danger btn-icon" type="button" data-delete-fx-source-id="${item.source_id || ""}" aria-label="Удалить" title="Удалить">${window.App.icons.svg("trash")}</button>`,
      ].join("");
    } else if (item?.can_open_source) {
      menuItems = `<button class="btn btn-secondary" type="button" data-open-source-kind="${sourceKind}" data-open-source-id="${item.source_id || ""}" data-open-source-mode="edit">${escapeHtml(item?.open_label || "Редактировать")}</button>`;
    }
    const row = document.createElement("tr");
    row.classList.add(`kind-row-${kindClass}`);
    row.classList.add(`money-flow-row-source-${sourceKind}`);
    if (sourceKind === "fx") {
      row.classList.add(`money-flow-row-fx-${String(item?.trade_side || "buy") === "sell" ? "sell" : "buy"}`);
    }
    row.innerHTML = `
      <td data-label="Дата">${renderOperationDate(item.event_date, sourceKind === "operation" ? item.source_id : null)}</td>
      <td data-label="Тип"><span class="kind-pill kind-pill-${kindClass}">${highlightText(directionLabel, searchQuery)}</span></td>
      <td data-label="Контекст">${categoryCellHtml}</td>
      <td data-label="Источник">${sourceCellHtml}</td>
      <td data-label="Сумма">${formatFlowAmountHtml(item)}</td>
      <td class="mobile-note-cell" data-label="Комментарий">${renderOperationComment(item, searchQuery, receiptPreview)}</td>
      <td class="mobile-actions-cell table-kebab-cell" data-label="Действия">
        ${menuItems ? `<div class="record-icon-actions">${menuItems}</div>` : "<span class='muted-small'>—</span>"}
      </td>
    `;
    row.dataset.item = JSON.stringify(item);
    if (receiptPreview) row.dataset.receiptSearch = searchQuery;
    row.dataset.moneyFlowRowId = String(item.id || "");
    row.dataset.moneyFlowSourceId = String(item?.source_id || "");
    if (sourceKind === "operation" && item?.source_id) {
      row.dataset.operationRowId = String(item.source_id);
    }
    if (item?.source_id || item?.can_open_source) {
      row.classList.add("table-record-open-row");
    }
    if (selected) {
      row.classList.add("row-selected");
    }
    row.dataset.moneyFlowSource = sourceKind;
    return row;
  }

  function renderPlansForecastKpi(data, { showDates = true } = {}) {
    const net = Number(data.income_total) - Number(data.expense_total);
    const tone = net > 0 ? "amount-income" : net < 0 ? "amount-expense" : "";
    const period = showDates && data.date_from && data.date_to
      ? `${core.formatDateRu(data.date_from)} — ${core.formatDateRu(data.date_to)} · ` : "";
    return `<article class="analytics-kpi-card analytics-kpi-income"><span class="muted-small">Ожидается получить</span><strong class="amount-income">${core.formatMoney(data.income_total)}</strong></article>
      <article class="analytics-kpi-card analytics-kpi-expense"><span class="muted-small">Ожидается заплатить</span><strong class="amount-expense">${core.formatMoney(data.expense_total)}</strong></article>
      <article class="analytics-kpi-card" data-plans-net title="Ожидается получить минус ожидается заплатить за выбранный период"><span class="muted-small">Итог планов</span><strong class="${tone}">${core.formatMoney(net)}</strong></article>
      <p class="muted-small">${period}${Number(data.occurrences_count)} платежей${data.unpriced_count ? ` · Без курса: ${Number(data.unpriced_count)}, не включены в суммы` : ""}${data.overdue_count ? ` · Просрочено планов: ${Number(data.overdue_count)}` : ""}</p>`;
  }

  function renderDebtSummaryKpi({ lendTotal = 0, borrowTotal = 0, baseCurrency } = {}, { dashboard = false } = {}) {
    const net = Number(lendTotal) - Number(borrowTotal);
    const money = value => core.formatMoney(value, baseCurrency ? { currency: baseCurrency } : {});
    const netTone = net > 0 ? "amount-income" : net < 0 ? "amount-expense" : "";
    return `<article class="analytics-kpi-card analytics-kpi-negative" ${dashboard ? 'id="dashboardDebtBorrowKpi"' : ""}>
        <span class="muted-small">Я должен</span><strong class="amount-expense" ${dashboard ? 'id="debtBorrowTotal"' : ""}>${money(borrowTotal)}</strong>
      </article>
      <article class="analytics-kpi-card analytics-kpi-positive" ${dashboard ? 'id="dashboardDebtLendKpi"' : ""}>
        <span class="muted-small">Мне должны</span><strong class="amount-income" ${dashboard ? 'id="debtLendTotal"' : ""}>${money(lendTotal)}</strong>
      </article>
      <article class="analytics-kpi-card" data-debts-net title="Мне должны минус я должен по выбранным долгам" ${dashboard ? 'id="dashboardDebtNetKpi"' : ""}>
        <span class="muted-small">Итог по долгам</span><strong class="${netTone}" ${dashboard ? 'id="debtNetTotal"' : ""}>${money(net)}</strong>
      </article>`;
  }

  Object.assign(core, {
    renderPlansForecastKpi,
    renderDebtSummaryKpi,
    escapeHtml,
    highlightText,
    categoryIcon,
    categoryLabel,
    categoryMetaForLabel,
    createCategoryOption,
    setCategoryInputIcon,
    renderCategoryChip,
    renderCategoryChipList,
    getReceiptCategoryMetas,
    getReceiptDiscountSummary,
    renderMetaChip,
    renderInlineKebabMenu,
    renderOperationNumber,
    createOperationRow,
    createMoneyFlowRow,
    debtUi: {
      parseAmount,
      formatMoney,
      parseIsoDate,
      parseIsoDateEnd,
      debtDueState,
      debtDueProgress,
      debtDueDaysBadge,
      debtRepaymentProgress,
      debtDirectionActionLabel,
      debtDirectionBalanceLabel,
      debtRepaymentEventLabel,
      debtIssuanceEventLabel,
    },
  });
})();
