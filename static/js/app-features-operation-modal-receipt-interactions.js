(() => {
  function createOperationModalReceiptInteractionsFeature(deps) {
    const {
      state,
      el,
      core,
      receiptUiState,
      priceHints,
      normalizeReceiptName,
      getReceiptModeFromNode,
      getReceiptItemByDraftId,
      getReceiptContext,
      updateReceiptItemField,
      inheritReceiptShopFromFirstRow,
      ensureTrailingReceiptRow,
      renderReceiptItems,
      renderReceiptSummary,
      receiptLineTotal,
      receiptDiscountToggleLabel,
      receiptPricingExplanation,
      formatReceiptMoney,
      applyOfferPrice,
      getReceiptCurrency,
      referenceHint,
      resizeReceiptNameTextarea,
      removeReceiptItem,
      updateCreatePreview,
      updateEditPreview,
      RECEIPT_TEMPLATES_CACHE_TTL_MS,
    } = deps;
    function getReceiptPickerFactory() {
      return window.App.getRuntimeModule?.("operation-modal-receipt-picker-factory");
    }

    const createOperationModalReceiptPickerFeature = getReceiptPickerFactory();
    const pickerFeature = createOperationModalReceiptPickerFeature
      ? createOperationModalReceiptPickerFeature({
        state,
        el,
        core,
        receiptUiState,
        normalizeReceiptName,
        getReceiptModeFromNode,
        RECEIPT_TEMPLATES_CACHE_TTL_MS,
      })
      : {};
    const getReceiptCategoriesSorted = pickerFeature.getReceiptCategoriesSorted || (() => []);
    const getReceiptTemplateMatch = pickerFeature.getReceiptTemplateMatch || (() => null);
    const getReceiptTemplateSuggestions = pickerFeature.getReceiptTemplateSuggestions || (() => []);
    const getReceiptBrandSuggestions = pickerFeature.getReceiptBrandSuggestions || (() => []);
    const getReceiptShopSuggestions = pickerFeature.getReceiptShopSuggestions || (() => []);
    const upsertLocalReceiptTemplate = pickerFeature.upsertLocalReceiptTemplate || (() => null);
    const hideAllReceiptPickers = pickerFeature.hideAllReceiptPickers || (() => {});
    const renderReceiptShopPickerForRow = pickerFeature.renderReceiptShopPickerForRow || (() => {});
    const renderReceiptBrandPickerForRow = pickerFeature.renderReceiptBrandPickerForRow || (() => {});
    const renderReceiptNamePickerForRow = pickerFeature.renderReceiptNamePickerForRow || (() => {});
    const openCreateCategoryFromReceipt = pickerFeature.openCreateCategoryFromReceipt || (() => {});
    const renderReceiptCategoryPickerForRow = pickerFeature.renderReceiptCategoryPickerForRow || (() => {});
    const loadReceiptTemplateHints = pickerFeature.loadReceiptTemplateHints || (async () => {});

    function resolveOffer(product, rowItem) {
      const offers = Array.isArray(product?.offers) ? product.offers : [];
      const sourceId = Number(rowItem?.source_id || 0);
      if (sourceId) {
        const byId = offers.find((offer) => Number(offer.source_id || 0) === sourceId);
        if (byId) return byId;
      }
      const shopCi = normalizeReceiptName(rowItem?.shop_name || "").toLowerCase();
      if (shopCi) {
        const byName = offers.find((offer) => normalizeReceiptName(offer.source_name || offer.shop_name || "").toLowerCase() === shopCi);
        if (byName) return byName;
        return null;
      }
      return sourceId ? null : (offers.length === 1 ? offers[0] : null);
    }

    function getDraftBrandPayload(item) {
      return {
        brand_id: item?.brand_id ? Number(item.brand_id) : null,
        brand_name: normalizeReceiptName(item?.brand_name || "") || null,
        brand_accent_color: item?.brand_accent_color || null,
        brand_image_id: item?.brand_image_id || null,
        brand_is_archived: Boolean(item?.brand_is_archived),
      };
    }

    function applyReceiptTemplateToItem(rowItem, template, mode) {
      if (!rowItem || !template) {
        return;
      }
      rowItem.catalog_name_touched=false;rowItem.catalog_measurement_touched=false;rowItem.catalog_edit_variant_id=null;
      rowItem.code_errors=[];
      rowItem.code_match_label="";
      rowItem.details_expanded = false;
      const productId = Number(template.product_id || 0) || null;
      const product = productId
        ? (state.receiptProductHints || []).find((item) => Number(item.id) === productId) || template
        : null;
      if (!rowItem.tags_touched && (Number(rowItem.product_id) !== Number(productId) || rowItem.tags_input == null)) rowItem.tags_input = product?.tags?.join(", ") ?? null;
      const offer = template.matched_code ? template.selected_offer
        : product ? (template.selected_offer || resolveOffer(product, rowItem)) : template;
      rowItem.source_serving = Boolean(offer?.source_serving);
      if (Number(rowItem.product_id) !== Number(productId)) {
        rowItem.variant_id = null;
        rowItem.variant_snapshot = null;
        rowItem.variant_options = null;
        rowItem.variant_status = "";
      }
      if (!rowItem.measurement_touched) {
        Object.assign(rowItem, window.App.measurements.snapshot(offer?.measurement_source ? offer : template.measurement_source ? template : product || template));
        if (template.matched_variant) Object.assign(rowItem, window.App.measurements.snapshot(template.matched_variant));
        rowItem.variant_id = template.matched_variant?.id || offer?.variant_id || template.variant_id || null;
        rowItem.variant_snapshot = null;
      }
      rowItem.site_selection=null;rowItem.site_name="";
      rowItem.product_id = productId;
      rowItem.product_name = normalizeReceiptName(template.product_name || product?.name || template.name || "");
      rowItem.product_image_id = template.product_image_id || product?.image_id || null;
      rowItem.name = normalizeReceiptName(offer?.name || rowItem.product_name || template.name || "");
      rowItem.template_id = Number(offer?.template_id || offer?.id || 0) || null;
      rowItem.item_image_id = rowItem.product_image_id || offer?.image_id || template.image_id || null;
      if (offer) {
        rowItem.source_id = offer.source_id || rowItem.source_id || null;
        rowItem.source_image_id = offer.source_image_id || rowItem.source_image_id || null;
        rowItem.shop_name = normalizeReceiptName(offer.source_name || offer.shop_name || rowItem.shop_name || "");
      }
      rowItem.brand_id = template.brand_id ? Number(template.brand_id) : null;
      rowItem.brand_name = normalizeReceiptName(template.brand_name || "");
      rowItem.brand_accent_color = template.brand_accent_color || null;
      rowItem.brand_image_id = template.brand_image_id || null;
      rowItem.brand_is_archived = Boolean(template.brand_is_archived);
      rowItem.brand_touched = false;
      rowItem.catalog_price = offer?.catalog_price || null;
      if (!rowItem.category_id && (template.category_id || template.last_category_id)) {
        rowItem.category_id = Number(template.category_id || template.last_category_id);
        rowItem.category_touched = false;
      }
      if (mode) applyOfferPrice(rowItem, offer, mode);
    }
    function commitReceiptRowMutation(mode) {
      hideAllReceiptPickers();
      ensureTrailingReceiptRow(mode);
      renderReceiptItems(mode);
      renderReceiptSummary(mode);
      if (mode === "create") {
        updateCreatePreview();
      } else {
        updateEditPreview();
      }
    }
    function handleReceiptItemsListInput(event) {
      const row = event.target.closest("[data-receipt-item-id]");
      if (!row) {
        return;
      }
      const draftId = Number(row.dataset.receiptItemId || 0);
      const field = event.target.dataset.receiptField;
      if (!field) {
        return;
      }
      const mode = getReceiptModeFromNode(row);
      const cursorPos = typeof event.target.selectionStart === "number" ? event.target.selectionStart : null;
      const updated = updateReceiptItemField(draftId, field, event.target.value, mode);
      if (!updated?.item) {
        return;
      }
      if (field === "tags_input") return;
      if (field === "unit_price" || field === "regular_unit_price" || field === "discount_value") updated.item.price_touched = true;
      if (field === "variant_id") {
        updated.item.variant_picker_open = true;
        commitReceiptRowMutation(mode);
        return;
      }
      if (field === "discount_mode") {
        renderReceiptItems(mode);
        renderReceiptSummary(mode);
        if (mode === "create") updateCreatePreview(); else updateEditPreview();
        getReceiptContext(mode).listNode?.querySelector(`[data-receipt-item-id="${draftId}"] [data-receipt-field="discount_value"]`)?.focus();
        return;
      }
      const explanation = row.querySelector(".receipt-pricing-explanation");
      if (explanation) explanation.textContent = receiptPricingExplanation(updated.item, mode);
      if (updated.item.discount_mode) {
        const derivedPrice = row.querySelector('[data-receipt-field="unit_price"]');
        if (derivedPrice) derivedPrice.value = core.formatAmount(updated.item.is_discounted ? receiptLineTotal(updated.item) / (updated.item.quantity || 1) : updated.item.unit_price);
      }
      if (window.App.measurements.fields.includes(field)) {
        row.querySelector('[data-receipt-price-label]').textContent = window.App.measurements.priceLabel(updated.item, Boolean(updated.item.is_discounted));
        row.querySelector('.receipt-quantity-cell > span').textContent = window.App.measurements.quantityLabel(updated.item);
        const summary = row.querySelector(".receipt-measurements summary");
        if (summary) summary.textContent = window.App.measurements.summary(updated.item);
        const selector = row.querySelector('[data-receipt-field="variant_id"]');
        if (selector) selector.value = "";
        const label = row.querySelector('[data-receipt-variant-snapshot]');
        if (label) label.textContent = "";
        const status = row.querySelector('.receipt-variant-controls [role="status"]');
        if (status) status.textContent = updated.item.variant_status;
      }
      if (field === "name") {
        event.target.title = updated.item.name || "Позиция";
      } else if (field === "shop_name") {
        event.target.title = updated.item.shop_name || "Источник";
      } else if (field === "brand_search") {
        event.target.title = normalizeReceiptName(event.target.value) || "Бренд не выбран";
      }
      if (field === "name") {
        const token = normalizeReceiptName(event.target.value).toLowerCase();
        const matched = getReceiptTemplateMatch(token, updated.item.shop_name || "", updated.item.brand_id, updated.item.source_id);
        if (updated.item.catalog_editable && updated.item.product_id) {
          updated.item.catalog_name_touched=true;updated.item.site_selection=null;
        } else if (matched) {
          applyReceiptTemplateToItem(updated.item, matched, mode);
          // Typing an exact name must keep its picker/editor open until selection.
          updated.item.details_expanded = true;
          if (event.target.value !== updated.item.name) {
            event.target.value = updated.item.name;
            event.target.title = updated.item.name || "Позиция";
          }
          upsertLocalReceiptTemplate(updated.item.name, updated.item.unit_price, updated.item.shop_name || "",
            getDraftBrandPayload(updated.item), getReceiptCurrency(mode), updated.item.source_id);
        } else {
          updated.item.template_id = null;
          updated.item.product_id = null;
          if (!updated.item.tags_touched) updated.item.tags_input = null;
          updated.item.variant_id = null;
          updated.item.variant_snapshot = null;
          updated.item.variant_options = null;
          updated.item.product_name = "";
          updated.item.product_image_id = null;
        }
        const variantButton = row.querySelector('[data-receipt-variants-load]');
        if (variantButton) variantButton.hidden = !updated.item.product_id;
        if (!updated.item.variant_snapshot) {
          const label = row.querySelector('[data-receipt-variant-snapshot]');
          if (label) label.textContent = "Фасовка не выбрана";
          const selector = row.querySelector('[data-receipt-field="variant_id"]');
          if (selector) selector.value = "";
        }
        resizeReceiptNameTextarea?.(event.target);
      }
      if ((field === "shop_name" || field === "name") && !updated.item.price_touched) {
        const rowPriceInput = row.querySelector('[data-receipt-field="unit_price"]');
        if (rowPriceInput) rowPriceInput.value = updated.item.unit_price ? core.formatAmount(updated.item.unit_price) : "";
      }
      if (field === "shop_name" && updated.item.product_id) {
        const rowNameInput = row.querySelector('[data-receipt-field="name"]');
        if (rowNameInput) {
          rowNameInput.value = updated.item.name || "";
          rowNameInput.title = updated.item.name || "Позиция";
          resizeReceiptNameTextarea?.(rowNameInput);
        }
      }
      if (field === "shop_name" || field === "name") {
        inheritReceiptShopFromFirstRow(draftId, mode);
      }
      let structureChanged = false;
      if (field === "name" && updated.hadName !== updated.hasName) {
        if (!updated.hadName && updated.hasName && !updated.item.quantity) updated.item.quantity = 1;
        commitReceiptRowMutation(mode);
        structureChanged = true;
      } else {
        if (field === "shop_name" || field === "name") {
          const hint = row.querySelector(".receipt-foreign-price");
          hint.textContent = referenceHint(updated.item, mode);
          hint.hidden = !hint.textContent;
        }
        const totalCell = row.querySelector(".receipt-line-total");
        if (totalCell) {
          totalCell.querySelector("strong").innerHTML = formatReceiptMoney(receiptLineTotal(updated.item), mode);
        }
        const discountToggle = row.querySelector("button[data-receipt-discount-toggle]");
        if (discountToggle && receiptDiscountToggleLabel) {
          discountToggle.classList.toggle("is-active", Boolean(updated.item.is_discounted));
          discountToggle.setAttribute("aria-pressed", String(Boolean(updated.item.is_discounted)));
          row.classList.toggle("receipt-item-row-discounted", Boolean(updated.item.is_discounted));
          row.querySelector('[data-receipt-price-label]').textContent = window.App.measurements.priceLabel(updated.item, Boolean(updated.item.is_discounted));
          discountToggle.title = receiptDiscountToggleLabel(updated.item);
          discountToggle.setAttribute("aria-label", discountToggle.title);
        }
      }
      if (field === "category_search") {
        updated.item.category_id = null;
        updated.item.category_touched = false;
      }
      if (field === "shop_name") {
        renderReceiptShopPickerForRow(row, updated.item, event.target.value);
      }
      if (field === "brand_search") {
        renderReceiptBrandPickerForRow(row, updated.item, event.target.value);
      }
      if (field === "name") {
        renderReceiptNamePickerForRow(row, updated.item, event.target.value);
      }
      if (field === "category_search") {
        renderReceiptCategoryPickerForRow(row, updated.item, event.target.value);
      }
      if (!structureChanged) {
        renderReceiptSummary(mode);
        if (mode === "create") {
          updateCreatePreview();
        } else {
          updateEditPreview();
        }
      }
      if (structureChanged) {
        const listNode = getReceiptContext(mode).listNode;
        const restoredInput = listNode?.querySelector(
          `[data-receipt-item-id="${draftId}"] [data-receipt-field="${field}"]`,
        );
        if (restoredInput) {
          restoredInput.focus();
          if ((field === "name" || field === "shop_name") && cursorPos !== null && typeof restoredInput.setSelectionRange === "function") {
            restoredInput.setSelectionRange(cursorPos, cursorPos);
          }
          if (field === "shop_name") {
            const restoredRow = restoredInput.closest("[data-receipt-item-id]");
            const restoredItem = getReceiptItemByDraftId(draftId, mode);
            if (restoredRow && restoredItem) {
              renderReceiptShopPickerForRow(restoredRow, restoredItem, restoredInput.value);
            }
          }
          if (field === "name") {
            const restoredRow = restoredInput.closest("[data-receipt-item-id]");
            const restoredItem = getReceiptItemByDraftId(draftId, mode);
            if (restoredRow && restoredItem) {
              renderReceiptNamePickerForRow(restoredRow, restoredItem, restoredInput.value);
            }
          }
          if (field === "brand_search") {
            const restoredRow = restoredInput.closest("[data-receipt-item-id]");
            const restoredItem = getReceiptItemByDraftId(draftId, mode);
            if (restoredRow && restoredItem) {
              renderReceiptBrandPickerForRow(restoredRow, restoredItem, restoredInput.value);
            }
          }
          if (field === "category_search") {
            const restoredRow = restoredInput.closest("[data-receipt-item-id]");
            const restoredItem = getReceiptItemByDraftId(draftId, mode);
            if (restoredRow && restoredItem) {
              renderReceiptCategoryPickerForRow(restoredRow, restoredItem, restoredInput.value);
            }
          }
        }
      }
    }
    function handleReceiptItemsListFocusOut(event) {
      const brandInput = event.target.closest('[data-receipt-field="brand_search"]');
      if (brandInput) {
        const row = brandInput.closest("[data-receipt-item-id]");
        const draftId = Number(row?.dataset.receiptItemId || 0);
        const mode = getReceiptModeFromNode(row);
        window.setTimeout(() => {
          const item = getReceiptItemByDraftId(draftId, mode);
          const currentInput = getReceiptContext(mode).listNode?.querySelector(
            `[data-receipt-item-id="${draftId}"] [data-receipt-field="brand_search"]`,
          );
          if (currentInput) {
            currentInput.value = normalizeReceiptName(item?.brand_name || "");
            currentInput.title = currentInput.value || "Бренд не выбран";
          }
        }, 0);
        return;
      }
      const input = event.target.closest('[data-receipt-field="unit_price"], [data-receipt-field="regular_unit_price"], [data-receipt-field="discount_value"]');
      if (!input) {
        return;
      }
      const row = input.closest("[data-receipt-item-id]");
      if (!row) {
        return;
      }
      const draftId = Number(row.dataset.receiptItemId || 0);
      const field = input.dataset.receiptField;
      const mode = getReceiptModeFromNode(row);
      if (input.readOnly || (field === "discount_value" && getReceiptItemByDraftId(draftId, mode)?.discount_mode === "percent")) return;
      const resolved = core.resolveMoneyInput?.(input.value || "");
      if (!resolved || resolved.empty) {
        return;
      }
      if (!resolved.valid) {
        input.classList.add("input-invalid");
        return;
      }
      input.classList.remove("input-invalid");
      input.value = resolved.formatted;
      updateReceiptItemField(draftId, field, resolved.formatted, mode);
      renderReceiptSummary(mode);
      if (mode === "create") {
        updateCreatePreview();
      } else {
        updateEditPreview();
      }
    }
    function handleReceiptItemsListFocusIn(event) {
      const input = event.target.closest('[data-receipt-field="name"], [data-receipt-field="shop_name"], [data-receipt-field="brand_search"], [data-receipt-field="category_search"]');
      if (!input) return;
      const row = input.closest("[data-receipt-item-id]");
      if (!row) return;
      const draftId = Number(row.dataset.receiptItemId || 0);
      const mode = getReceiptModeFromNode(row);
      const rowItem = getReceiptItemByDraftId(draftId, mode);
      if (!rowItem) return;
      const field = input.dataset.receiptField;
      if (field === "shop_name") {
        renderReceiptShopPickerForRow(row, rowItem, input.value);
        return;
      }
      if (field === "brand_search") {
        renderReceiptBrandPickerForRow(row, rowItem, input.value);
        return;
      }
      if (field === "category_search") {
        renderReceiptCategoryPickerForRow(row, rowItem, input.value);
        return;
      }
      renderReceiptNamePickerForRow(row, rowItem, input.value);
    }
    function handleReceiptItemsListKeydown(event) {
      const input = event.target.closest('[data-receipt-field="name"], [data-receipt-field="shop_name"], [data-receipt-field="brand_search"], [data-receipt-field="category_search"]');
      if (!input) return;
      const row = input.closest("[data-receipt-item-id]");
      if (!row) return;
      const draftId = Number(row.dataset.receiptItemId || 0);
      const mode = getReceiptModeFromNode(row);
      const rowItem = getReceiptItemByDraftId(draftId, mode);
      if (!rowItem) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        hideAllReceiptPickers();
        if (input.dataset.receiptField === "brand_search") {
          input.value = normalizeReceiptName(rowItem.brand_name || "");
          input.title = input.value || "Бренд не выбран";
        }
        return;
      }
      if (event.key !== "Enter") return;
      event.preventDefault();
      const query = normalizeReceiptName(input.value);
      if (!query) return;
      const field = input.dataset.receiptField;
      if (field === "shop_name") {
        const shops = getReceiptShopSuggestions(query, 1);
        const firstShop = shops[0] || query;
        updateReceiptItemField(draftId, "shop_name", firstShop, mode);
        inheritReceiptShopFromFirstRow(draftId, mode);
        commitReceiptRowMutation(mode);
        return;
      }
      if (field === "brand_search") {
        const normalizedQuery = query.toLowerCase();
        const brands = getReceiptBrandSuggestions(query);
        const selected = brands.find((brand) => normalizeReceiptName(brand.name).toLowerCase() === normalizedQuery) || brands[0] || null;
        updateReceiptItemField(draftId, "brand_id", selected?.id || null, mode);
        commitReceiptRowMutation(mode);
        return;
      }
      if (field === "category_search") {
        const categories = getReceiptCategoriesSorted(
          mode === "edit" ? (el.editKind?.value || "expense") : (el.opKind?.value || "expense"),
          query,
        );
        if (categories.length) {
          updateReceiptItemField(draftId, "category_id", categories[0].id, mode);
        } else {
          openCreateCategoryFromReceipt(row, rowItem, query);
          return;
        }
        commitReceiptRowMutation(mode);
        return;
      }
      const exact = getReceiptTemplateMatch(query, rowItem.shop_name || "", rowItem.brand_id, rowItem.source_id);
      const suggestions = exact ? [exact] : getReceiptTemplateSuggestions(query, rowItem.shop_name || "", 2, rowItem.brand_id, rowItem.source_id);
      if (suggestions[0]?.code_rank === 0 && suggestions[1]?.code_rank === 0) {
        row.querySelector(".receipt-template-suggestion")?.focus();
        return;
      }
      const first = suggestions[0];
      if (first) {
        applyReceiptTemplateToItem(rowItem, first, mode);
      } else {
        rowItem.name = query;
        rowItem.template_id = null;
      }
      inheritReceiptShopFromFirstRow(draftId, mode);
      commitReceiptRowMutation(mode);
      const nextInput = getReceiptContext(mode).listNode?.querySelector(
        `[data-receipt-item-id="${rowItem.draft_id}"] [data-receipt-field="name"]`,
      );
      nextInput?.blur();
    }
    async function loadReceiptVariants(button) {
      const row = button.closest('[data-receipt-item-id]'), mode = getReceiptModeFromNode(row);
      const draftId = Number(row.dataset.receiptItemId), item = getReceiptItemByDraftId(draftId, mode);
      const productId = Number(item?.product_id);
      if (!productId || item.variant_loading) return;
      item.variant_loading = true;
      item.variant_picker_open = true;
      item.variant_status = "";
      commitReceiptRowMutation(mode);
      const stillCurrent = () => getReceiptItemByDraftId(draftId, mode) === item && Number(item.product_id) === productId;
      try {
        const data = await core.requestJson(`/api/v1/operations/catalog-products/${productId}/identity`, {headers: core.authHeaders()});
        if (!stillCurrent()) return;
        item.variant_options = (data.variants || []).filter(v => !v.is_archived &&
          (!v.source_id || Number(v.source_id) === Number(item.source_id)));
        // Refreshing choices must never silently replace an existing historical snapshot.
        item.variant_status = item.variant_options.length ? "" : "Других размеров нет — укажите размер ниже.";
      } catch (error) {
        if (stillCurrent()) item.variant_status = `Не удалось загрузить фасовки: ${error.message}. Можно повторить загрузку.`;
      } finally {
        item.variant_loading = false;
        if (stillCurrent()) commitReceiptRowMutation(mode);
      }
    }
    function handleReceiptItemsListClick(event) {
      const hintButton = event.target.closest('[data-receipt-price-hint]');
      if (hintButton) { priceHints?.load(hintButton); return; }
      const variantButton = event.target.closest('[data-receipt-variants-load]');
      if (variantButton) { loadReceiptVariants(variantButton); return; }
      const detailsButton = event.target.closest("[data-receipt-details-toggle]");
      if (detailsButton) {
        const row = detailsButton.closest(".receipt-item-row"), mode = getReceiptModeFromNode(row);
        const id = Number(detailsButton.dataset.receiptDetailsToggle), item = getReceiptItemByDraftId(id, mode);
        if (item) {
          item.details_expanded = !item.details_expanded;
          // A visibility change must not normalize away the empty trailing draft.
          hideAllReceiptPickers();
          renderReceiptItems(mode);
          getReceiptContext(mode).listNode?.querySelector(`[data-receipt-details-toggle="${id}"]`)?.focus({preventScroll: true});
        }
        return;
      }
      const brandThumbButton = event.target.closest("button[data-receipt-brand-thumb]");
      if (brandThumbButton) {
        const row = brandThumbButton.closest("[data-receipt-item-id]");
        const draftId = Number(row?.dataset.receiptItemId || 0);
        const mode = getReceiptModeFromNode(row);
        const rowItem = getReceiptItemByDraftId(draftId, mode);
        const brandId = Number(rowItem?.brand_id || 0);
        const itemBrands = window.App.getRuntimeModule?.("item-brands") || {};
        if (brandId && itemBrands.openItemBrandDetail) {
          hideAllReceiptPickers();
          const brand = (state.itemBrands || []).find((entry) => Number(entry?.id || 0) === brandId) || {
            id: brandId,
            name: rowItem?.brand_name || "Бренд",
            accent_color: rowItem?.brand_accent_color || null,
            image_id: rowItem?.brand_image_id || null,
            is_archived: Boolean(rowItem?.brand_is_archived),
          };
          core.runAction({
            errorPrefix: "Не удалось открыть карточку бренда",
            action: () => itemBrands.openItemBrandDetail(brand),
          });
          return;
        }
        const input = row?.querySelector('[data-receipt-field="brand_search"]');
        const wasFocused = document.activeElement === input;
        input?.focus();
        if (wasFocused && row && rowItem && input) {
          renderReceiptBrandPickerForRow(row, rowItem, input.value);
        }
        return;
      }
      const productCardButton = event.target.closest("button[data-open-receipt-product-card]");
      if (productCardButton) {
        hideAllReceiptPickers();
        core.runAction({
          errorPrefix: "Не удалось открыть карточку товара",
          action: () => window.App.getRuntimeModule?.("catalog-media")?.openCatalogProductCard?.(
            Number(productCardButton.dataset.openReceiptProductCard || 0),
          ),
        });
        return;
      }
      const cardButton = event.target.closest("button[data-open-receipt-template-card]");
      if (cardButton) {
        hideAllReceiptPickers();
        core.runAction({
          errorPrefix: "Не удалось открыть карточку позиции",
          action: () => window.App.getRuntimeModule?.("catalog-media")?.openItemTemplateCard?.(
            Number(cardButton.dataset.openReceiptTemplateCard || 0),
          ),
        });
        return;
      }
      const shopBtn = event.target.closest("button[data-receipt-shop-name], button[data-receipt-create-shop]");
      if (shopBtn) {
        const draftId = Number(shopBtn.dataset.receiptItemId || 0);
        const row = shopBtn.closest("[data-receipt-item-id]");
        const mode = getReceiptModeFromNode(row);
        const rowItem = getReceiptItemByDraftId(draftId, mode);
        if (rowItem) {
          updateReceiptItemField(
            draftId,
            "shop_name",
            shopBtn.dataset.receiptShopName || shopBtn.dataset.receiptCreateShop || "",
            mode,
          );
          inheritReceiptShopFromFirstRow(draftId, mode);
          receiptUiState.activePicker = null;
          commitReceiptRowMutation(mode);
        }
        return;
      }
      const brandBtn = event.target.closest("button[data-receipt-brand-id], button[data-receipt-brand-clear]");
      if (brandBtn) {
        const draftId = Number(brandBtn.dataset.receiptItemId || 0);
        const row = brandBtn.closest("[data-receipt-item-id]");
        const mode = getReceiptModeFromNode(row);
        const rowItem = getReceiptItemByDraftId(draftId, mode);
        if (rowItem) {
          updateReceiptItemField(draftId, "brand_id", brandBtn.dataset.receiptBrandId || null, mode);
          receiptUiState.activePicker = null;
          commitReceiptRowMutation(mode);
        }
        return;
      }
      const templateBtn = event.target.closest("button[data-receipt-template-id]");
      if (templateBtn) {
        const draftId = Number(templateBtn.dataset.receiptItemId || 0);
        const templateId = Number(templateBtn.dataset.receiptTemplateId || 0);
        const row = templateBtn.closest("[data-receipt-item-id]");
        const mode = getReceiptModeFromNode(row);
        const rowItem = getReceiptItemByDraftId(draftId, mode);
        const template = (state.receiptTemplateHints || []).find((item) => Number(item.id) === templateId);
        if (rowItem && template) {
          applyReceiptTemplateToItem(rowItem, template, mode);
          if (!rowItem.quantity || Number(rowItem.quantity) <= 0) {
            rowItem.quantity = 1;
          }
          inheritReceiptShopFromFirstRow(draftId, mode);
          upsertLocalReceiptTemplate(rowItem.name, rowItem.unit_price, rowItem.shop_name || "",
            getDraftBrandPayload(rowItem), getReceiptCurrency(mode), rowItem.source_id);
          receiptUiState.activePicker = null;
          commitReceiptRowMutation(mode);
        }
        return;
      }
      const productBtn = event.target.closest("button[data-receipt-product-id]");
      if (productBtn) {
        const draftId = Number(productBtn.dataset.receiptItemId || 0);
        const row = productBtn.closest("[data-receipt-item-id]");
        const mode = getReceiptModeFromNode(row);
        const rowItem = getReceiptItemByDraftId(draftId, mode);
        const product = (state.receiptProductHints || []).find((item) => Number(item.id) === Number(productBtn.dataset.receiptProductId));
        if (rowItem && product) {
          const selected = { ...product, product_id: product.id, product_name: product.name, product_image_id: product.image_id };
          if (productBtn.hasAttribute("data-code-offer")) {
            selected.matched_code = true;
            selected.selected_offer = product.offers.find(o => Number(o.id) === Number(productBtn.dataset.codeOffer)) || null;
            selected.matched_variant = product.barcode_variants?.find(v => Number(v.id) === Number(productBtn.dataset.codeVariant));
          }
          applyReceiptTemplateToItem(rowItem, selected, mode);
          if (!rowItem.quantity || Number(rowItem.quantity) <= 0) rowItem.quantity = 1;
          inheritReceiptShopFromFirstRow(draftId, mode);
          receiptUiState.activePicker = null;
          commitReceiptRowMutation(mode);
        }
        return;
      }
      const createBtn = event.target.closest("button[data-receipt-create-name]");
      if (createBtn) {
        const draftId = Number(createBtn.dataset.receiptItemId || 0);
        const row = createBtn.closest("[data-receipt-item-id]");
        const mode = getReceiptModeFromNode(row);
        const rowItem = getReceiptItemByDraftId(draftId, mode);
        if (rowItem) {
          rowItem.name = normalizeReceiptName(createBtn.dataset.receiptCreateName || "");
          const createdTemplate = upsertLocalReceiptTemplate(rowItem.name, rowItem.unit_price, rowItem.shop_name || "",
            getDraftBrandPayload(rowItem), getReceiptCurrency(mode), rowItem.source_id);
          rowItem.template_id = createdTemplate?.id || null;
          rowItem.product_id = null;
          if (!rowItem.quantity || Number(rowItem.quantity) <= 0) {
            rowItem.quantity = 1;
          }
          receiptUiState.activePicker = null;
          commitReceiptRowMutation(mode);
        }
        return;
      }
      const categoryBtn = event.target.closest("button[data-receipt-category-id], button[data-receipt-create-category]");
      if (categoryBtn) {
        const draftId = Number(categoryBtn.dataset.receiptItemId || 0) || Number(categoryBtn.closest("[data-receipt-item-id]")?.dataset.receiptItemId || 0);
        const row = categoryBtn.closest("[data-receipt-item-id]");
        const mode = getReceiptModeFromNode(row);
        const rowItem = getReceiptItemByDraftId(draftId, mode);
        if (!rowItem || !row) {
          return;
        }
        if (categoryBtn.dataset.receiptCreateCategory) {
          openCreateCategoryFromReceipt(row, rowItem, categoryBtn.dataset.receiptCreateCategory || "");
          return;
        }
        updateReceiptItemField(
          draftId,
          "category_id",
          categoryBtn.dataset.receiptCategoryId || null,
          mode,
        );
        receiptUiState.activePicker = null;
        commitReceiptRowMutation(mode);
        return;
      }
      const removeDiscount = event.target.closest('[data-receipt-discount-remove]');
      if (removeDiscount) {
        const row = removeDiscount.closest('[data-receipt-item-id]'), mode = getReceiptModeFromNode(row);
        const id = Number(removeDiscount.dataset.receiptDiscountRemove);
        updateReceiptItemField(id, 'is_discounted', false, mode);
        const item = getReceiptItemByDraftId(id, mode);
        if (item) item.discount_expanded = false;
        commitReceiptRowMutation(mode);
        getReceiptContext(mode).listNode?.querySelector(`[data-receipt-discount-toggle="${id}"]`)?.focus({preventScroll:true});
        return;
      }
      const discountBtn = event.target.closest("button[data-receipt-discount-toggle]");
      if (discountBtn) {
        const draftId = Number(discountBtn.dataset.receiptDiscountToggle || 0);
        const row = discountBtn.closest("[data-receipt-item-id]");
        const mode = getReceiptModeFromNode(row);
        const rowItem = getReceiptItemByDraftId(draftId, mode);
        if (rowItem) {
          if (rowItem.discount_expanded) {
            updateReceiptItemField(draftId, "is_discounted", false, mode);
            rowItem.discount_expanded = false;
          } else {
            if (!rowItem.is_discounted) {
              rowItem.regular_unit_price = rowItem.unit_price || 0;
              rowItem.discount_mode = "amount";
              rowItem.discount_value = 0;
            }
            rowItem.discount_expanded = true;
          }
          commitReceiptRowMutation(mode);
          getReceiptContext(mode).listNode?.querySelector(`[data-receipt-discount-toggle="${draftId}"]`)?.focus({preventScroll:true});
        }
        return;
      }
      const discountTypeBtn = event.target.closest("button[data-receipt-discount-type]");
      if (discountTypeBtn) {
        const draftId = Number(discountTypeBtn.dataset.receiptItemId || 0);
        const row = discountTypeBtn.closest("[data-receipt-item-id]");
        const mode = getReceiptModeFromNode(row);
        if (getReceiptItemByDraftId(draftId, mode)) {
          updateReceiptItemField(draftId, "discount_type", discountTypeBtn.dataset.receiptDiscountType || "promo", mode);
          commitReceiptRowMutation(mode);
        }
        return;
      }
      const removeBtn = event.target.closest("button[data-receipt-remove-id]");
      if (!removeBtn) return;
      const row = removeBtn.closest("[data-receipt-item-id]");
      const mode = getReceiptModeFromNode(row);
      removeReceiptItem(Number(removeBtn.dataset.receiptRemoveId || 0), mode);
    }
    function handleReceiptOutsidePointer(event) {
      const insideShopCell = event.target.closest(".receipt-shop-cell");
      const insideShopPicker = event.target.closest(".receipt-shop-picker");
      const insideBrandCell = event.target.closest(".receipt-brand-cell");
      const insideBrandPicker = event.target.closest(".receipt-brand-picker");
      const insideActiveNameCell = event.target.closest(".receipt-name-cell");
      const insidePicker = event.target.closest(".receipt-name-picker");
      const insideCategoryCell = event.target.closest(".receipt-category-cell");
      const insideCategoryPicker = event.target.closest(".receipt-category-picker");
      if (insideShopCell || insideShopPicker || insideBrandCell || insideBrandPicker || insideActiveNameCell || insidePicker || insideCategoryCell || insideCategoryPicker) {
        return;
      }
      hideAllReceiptPickers();
    }
    return {
      receiptCatalog: {
        // OCR compares every row with the catalog, including abbreviated and misspelled names.
        load: () => loadReceiptTemplateHints({ allPages: true }),
        searchCategories: pickerFeature.searchCategoryProducts,
        suggestions: pickerFeature.getReceiptScanSuggestions,
        renderOptions: pickerFeature.renderReceiptProductOptions,
        status: pickerFeature.getReceiptCatalogStatus,
        identity(template, shop) {
          // Explicit catalog choice uses the selected source size; OCR money remains untouched.
          const item = {shop_name: shop, price_touched: true, measurement_touched: false};
          applyReceiptTemplateToItem(item, template);
          const keys = ['name', 'template_id', 'product_id', 'product_name', 'product_image_id', 'item_image_id', 'source_id', 'source_image_id', 'brand_id', 'brand_name', 'brand_accent_color', 'brand_image_id', 'category_id', 'catalog_price', 'shop_name'];
          return {...Object.fromEntries(keys.map(key => [key, item[key] ?? null])), ...window.App.measurements.snapshot(item), variant_id:item.variant_id||null, source_serving:item.source_serving};
        },
      },
      loadReceiptTemplateHints,
      hideAllReceiptPickers,
      handleReceiptItemsListInput,
      handleReceiptItemsListFocusOut,
      handleReceiptItemsListFocusIn,
      handleReceiptItemsListKeydown,
      handleReceiptItemsListClick,
      handleReceiptOutsidePointer,
    };
  }
  window.App = window.App || {};
  window.App.registerRuntimeModule?.("operation-modal-receipt-interactions-factory", createOperationModalReceiptInteractionsFeature);
})();
