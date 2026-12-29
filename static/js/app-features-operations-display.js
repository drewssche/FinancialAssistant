(() => {
  function createOperationsDisplayFeature(deps) {
    const { el, core, getCategoryMetaById } = deps;
    let activeReceiptItem = null;
    let activeReceiptQuery = "";

    function getOperationDisplayCategories(item) {
      const categories = core.getReceiptCategoryMetas
        ? core.getReceiptCategoryMetas(item?.receipt_items, item?.category_id, getCategoryMetaById)
        : [];
      if (categories.length) {
        return categories;
      }
      if (item?.category_name) {
        return [{
          id: item?.category_id ? Number(item.category_id) : null,
          name: item.category_name,
          icon: item.category_icon || null,
          accent_color: item.category_accent_color || null,
        }];
      }
      const fallback = getCategoryMetaById(item?.category_id);
      return fallback?.name ? [fallback] : [];
    }

    function getOperationDisplayCategory(item) {
      return getOperationDisplayCategories(item)[0] || null;
    }

    function receiptDiscountLabel(row, subtotal, total) {
      if (!row?.is_discounted) {
        return "";
      }
      const typeLabel = {
        promo: "Акция",
        coupon: "Купон",
        loyalty_points: "Баллы",
      }[row.discount_type] || "Скидка";
      if (subtotal > 0 && total > 0 && total < subtotal) {
        const percent = Math.round(((subtotal - total) / subtotal) * 100);
        return `${typeLabel} -${percent}%`;
      }
      return typeLabel;
    }

    function openOperationReceiptModal(item, options = {}) {
      if (!item || !Array.isArray(item.receipt_items) || item.receipt_items.length === 0) {
        return;
      }
      if (!el.operationReceiptModal || !el.operationReceiptItems) {
        return;
      }
      const share = document.getElementById("showReceiptShares");
      if (share && options.bringToFront !== false) {
        const external = item.flow_direction === "noncash" || item.receipt_payer;
        const available = options.operationId && (external || item.kind === "expense" || item.flow_direction === "outflow");
        share.classList.toggle("hidden", !available);
        share.textContent = external ? "Доли чека" : "Разделить чек";
        share.onclick = available ? () => window.App.receiptShares.open(options.operationId, share) : null;
      }
      activeReceiptItem = item;
      const query = options.query || "";
      activeReceiptQuery = query;
      const esc = core.escapeHtml;
      const shops = [...new Set(item.receipt_items.map(r => r.shop_name || ""))];
      const commonShop = shops.length === 1 ? shops[0] : "";
      if (el.operationReceiptMeta) {
        const note = item.note ? ` · ${item.note}` : "";
        const money = item.flow_direction === "noncash"
          ? core.formatMoney(item.receipt_total, { currency: item.currency })
          : item.currency && item.base_currency && item.currency !== item.base_currency
          ? `${core.formatMoney(item.original_amount || item.amount, { currency: item.currency })} · ≈ ${core.formatMoney(item.amount, { currency: item.base_currency })}`
          : core.formatMoney(item.amount, { currency: item.base_currency || item.currency || undefined });
        const number = core.renderOperationNumber(options.operationId ?? item.id);
        el.operationReceiptMeta.innerHTML = number + core.highlightText(`${core.formatDateRu(item.operation_date)} · ${money}${commonShop ? ` · ${commonShop}` : ""}${note}`, query);
      }
      el.operationReceiptItems.innerHTML = item.receipt_items.map((row) => {
        const qty = Number(row.quantity || 0);
        const price = Number(row.unit_price || 0);
        const {total, subtotal} = window.App.receiptPricing.savedAmounts(row);
        const receiptCurrency = String(item.receipt_currency || item.currency || item.base_currency || core.getCurrencyConfig?.().code || "BYN").toUpperCase();
        const media = window.App.getRuntimeModule?.("catalog-media") || {};
        const shopChip = row.shop_name && !commonShop
          ? `<div class="operation-receipt-shop catalog-source-identity">${media.renderThumb?.(row.source_image_id, { kind: "source", size: "chip", alt: row.shop_name, fallback: String(row.shop_name).slice(0, 1) }) || ""}${core.renderCategoryChip({ name: row.shop_name, icon: null, accent_color: null }, query)}</div>`
          : "";
        const categoryChip = row.category_id
          ? `<div class="operation-receipt-shop">${core.renderCategoryChip(getCategoryMetaById(row.category_id), "")}</div>`
          : "";
        const brandRenderer = window.App.getRuntimeModule?.("item-brands")?.renderBrandChip;
        const brandChip = row.brand_name && !String(row.product_name || row.name || "").toLowerCase().includes(String(row.brand_name).toLowerCase())
          ? `<span class="operation-receipt-brand">${typeof brandRenderer === "function" ? brandRenderer({ name: row.brand_name, accent_color: row.brand_accent_color || null, image_id: row.brand_image_id || null }) : core.renderCategoryChip({ name: row.brand_name, icon: null, accent_color: row.brand_accent_color || null }, "")}</span>`
          : "";
        const discountLabel = receiptDiscountLabel(row, subtotal, total);
        const discountChip = discountLabel
          ? `<span class="operation-receipt-discount-chip">${esc(discountLabel)}</span>`
          : "";
        const regularPrice = row.is_discounted && Number(row.regular_unit_price || 0) > 0
          ? ` · обычная цена ${core.formatMoney(row.regular_unit_price, { currency: receiptCurrency })}`
          : "";
        const unit = window.App.measurements.units[row.sale_unit];
        const quantityLabel = window.App.measurements.formatQuantity(qty) + (unit ? ' ' + unit : '');
        const weightSummary = window.App.measurements.weightDiscountSummary(row, row.regular_unit_price, subtotal, subtotal - total, receiptCurrency);
        const priceDetail = weightSummary || `${quantityLabel} × ${core.formatMoney(price, {currency: receiptCurrency})}${regularPrice}`;
        const itemThumb = media.renderThumb?.(row.product_image_id || row.item_image_id, {
          kind: "item",
          size: "receipt",
          alt: row.name || "Позиция",
          fallback: String(row.name || "П").slice(0, 1),
        }) || "";
        const matchedName = window.App.search.matchingReceiptProduct(row, query);
        const displayName = matchedName || row.product_name || row.name || "Без названия";
        const titleHtml = `${itemThumb}<strong title="${esc(displayName)}">${core.highlightText(displayName, query)}</strong>`;
        const itemName = row.product_id
          ? `<button class="operation-receipt-item-open" type="button" data-open-receipt-product-card="${Number(row.product_id)}" title="Открыть карточку ${esc(displayName)}">${titleHtml}</button>`
          : row.template_id
          ? `<button class="operation-receipt-item-open" type="button" data-open-receipt-template-card="${Number(row.template_id)}" title="Открыть карточку ${esc(displayName)}">${titleHtml}</button>`
          : `<span class="operation-receipt-item-identity">${titleHtml}</span>`;
        return `
          <article class="operation-receipt-item"${matchedName ? ' data-matched-product tabindex="-1"' : ""}>
            <div class="operation-receipt-head">
              <div class="operation-receipt-title">
                ${brandChip}
                ${itemName}
              </div>
              <div class="receipt-price-stack"><strong class="operation-receipt-total">${core.formatMoney(total, { currency: receiptCurrency })}</strong>${discountChip}</div>
            </div>
            ${shopChip}
            ${categoryChip}
            ${window.App.purchaseTags.chips(row.tags)}
            <div class="operation-receipt-meta muted-small">
              ${esc(priceDetail)}
            </div>
            ${row.note && !/^OCR:\s/.test(row.note) ? `<div class="muted-small">${esc(row.note)}</div>` : ""}
          </article>
        `;
      }).join("");
      if (item.receipt_adjustments) {
        const currency = item.receipt_currency || item.currency;
        const breakdown = document.createElement("div");
        breakdown.className = "bill-breakdown";
        const amounts = [["Товары", item.receipt_total], ...Object.entries(item.receipt_adjustments)
          .map(([key, value]) => [window.App.receiptPayment.labels[key], -Number(value)]),
          ["За свои", item.original_amount]];
        for (const [label, value] of amounts) {
          const row = document.createElement("div"), sum = document.createElement("span");
          row.textContent = label;
          sum.textContent = core.formatMoney(value, {currency});
          row.append(sum);
          breakdown.append(row);
        }
        el.operationReceiptItems.append(breakdown);
      }
      el.operationReceiptModal.classList.remove("hidden");
      if (options.bringToFront !== false) {
        core.bringModalToFront?.(el.operationReceiptModal, options.opener);
        const card = el.operationReceiptModal.querySelector(".modal-card");
        card.scrollTop = 0;
        const match = el.operationReceiptItems.querySelector("[data-matched-product]");
        if (match) {
          match.focus({ preventScroll: true });
          match.scrollIntoView({ block: "nearest" });
        } else {
          el.closeOperationReceiptModalBtn?.focus({ preventScroll: true });
        }
      }
    }

    function closeOperationReceiptModal() {
      activeReceiptItem = null;
      activeReceiptQuery = "";
      el.operationReceiptModal?.classList.add("hidden");
      core.markModalClosed?.(el.operationReceiptModal);
    }

    function refreshOpenReceiptTemplate(template) {
      const templateId = Number(template?.id || 0);
      if (!templateId || !activeReceiptItem || el.operationReceiptModal?.classList.contains("hidden")) {
        return false;
      }
      let changed = false;
      activeReceiptItem.receipt_items = (activeReceiptItem.receipt_items || []).map((row) => {
        if (Number(row?.template_id || 0) !== templateId) {
          return row;
        }
        changed = true;
        return {
          ...row,
          product_id: template?.product_id || row.product_id || null,
          product_name: template?.product_name || row.product_name || null,
          product_image_id: template?.product_image_id || row.product_image_id || null,
          item_image_id: template?.product_image_id || template?.image_id || null,
          shop_name: template?.source_name || template?.shop_name || null,
          source_id: template?.source_id || null,
          source_image_id: template?.source_image_id || null,
          category_id: template?.last_category_id || null,
          brand_id: template?.brand_id || null,
          brand_name: template?.brand_name || null,
          brand_accent_color: template?.brand_accent_color || null,
          brand_image_id: template?.brand_image_id || null,
          brand_is_archived: Boolean(template?.brand_is_archived),
        };
      });
      if (!changed) {
        return false;
      }
      const card = el.operationReceiptModal?.querySelector?.(".modal-card");
      const scrollTop = card?.scrollTop || 0;
      openOperationReceiptModal(activeReceiptItem, { bringToFront: false, query: activeReceiptQuery });
      if (card) card.scrollTop = scrollTop;
      return true;
    }

    return {
      getOperationDisplayCategory,
      getOperationDisplayCategories,
      openOperationReceiptModal,
      closeOperationReceiptModal,
      refreshOpenReceiptTemplate,
    };
  }

  window.App.registerRuntimeModule?.("operations-display-factory", createOperationsDisplayFeature);
})();
