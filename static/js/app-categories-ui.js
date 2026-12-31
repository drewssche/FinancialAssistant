(() => {
  const { state, el, core } = window.App;

  function updateIconToggleLabel(toggleNode, iconValue) {
    if (window.App.categoryIconUi?.updateIconToggleLabel) {
      window.App.categoryIconUi.updateIconToggleLabel(toggleNode, iconValue);
    }
  }

  function closeIconPopovers() {
    if (window.App.categoryIconUi?.closeIconPopovers) {
      window.App.categoryIconUi.closeIconPopovers();
    }
  }

  function toggleIconPopover(mode = "create") {
    if (window.App.categoryIconUi?.toggleIconPopover) {
      window.App.categoryIconUi.toggleIconPopover(mode);
    }
  }

  function setupCategoryIconPickers() {
    if (window.App.categoryIconUi?.setupCategoryIconPickers) {
      window.App.categoryIconUi.setupCategoryIconPickers();
    }
  }

  function fillGroupSelect(selectNode, kind, emptyLabel = "Без группы") {
    if (!selectNode) {
      return;
    }
    const current = selectNode.value;
    selectNode.innerHTML = "";
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent = emptyLabel;
    selectNode.appendChild(empty);

    const groups = state.categoryGroups.filter((group) => !kind || group.kind === kind);
    for (const group of groups) {
      const option = document.createElement("option");
      option.value = String(group.id);
      option.textContent = group.name;
      selectNode.appendChild(option);
    }

    if (current && Array.from(selectNode.options).some((item) => item.value === current)) {
      selectNode.value = current;
    }
    if (selectNode === el.categoryGroup) {
      renderCreateGroupPicker();
    }
  }

  function getCreateSelectedGroupId() {
    return el.categoryGroup.value ? Number(el.categoryGroup.value) : null;
  }

  function getEditSelectedGroupId() {
    return el.editCategoryGroup.value ? Number(el.editCategoryGroup.value) : null;
  }

  function getCreateGroupsSorted(kind, query = "") {
    const normalizedQuery = query.trim().toLowerCase();
    return state.categoryGroups
      .filter((group) => !kind || group.kind === kind)
      .filter((group) => {
        if (!normalizedQuery) {
          return true;
        }
        return window.App.search.matches(group.name, normalizedQuery);
      })
      .sort((a, b) => window.App.search.compare(query, a.name, b.name) || String(a.name || "").localeCompare(String(b.name || ""), "ru"));
  }

  function openCreateGroupPopover() {
    if (!el.createCategoryGroupPickerBlock) {
      return;
    }
    const pickerUtils = window.App.getPickerUtils?.();
    if (pickerUtils?.setPopoverOpen) {
      pickerUtils.setPopoverOpen(el.createCategoryGroupPickerBlock, true, {
        owners: [el.createCategoryGroupField].filter(Boolean),
      });
      return;
    }
    el.createCategoryGroupPickerBlock.classList.remove("hidden");
  }

  function closeCreateGroupPopover() {
    if (!el.createCategoryGroupPickerBlock) {
      return;
    }
    const pickerUtils = window.App.getPickerUtils?.();
    if (pickerUtils?.setPopoverOpen) {
      pickerUtils.setPopoverOpen(el.createCategoryGroupPickerBlock, false, {
        owners: [el.createCategoryGroupField].filter(Boolean),
      });
      return;
    }
    el.createCategoryGroupPickerBlock.classList.add("hidden");
  }

  function openEditGroupPopover() {
    if (!el.editCategoryGroupPickerBlock) {
      return;
    }
    const pickerUtils = window.App.getPickerUtils?.();
    if (pickerUtils?.setPopoverOpen) {
      pickerUtils.setPopoverOpen(el.editCategoryGroupPickerBlock, true, {
        owners: [el.editCategoryGroupField].filter(Boolean),
      });
      return;
    }
    el.editCategoryGroupPickerBlock.classList.remove("hidden");
  }

  function closeEditGroupPopover() {
    if (!el.editCategoryGroupPickerBlock) {
      return;
    }
    const pickerUtils = window.App.getPickerUtils?.();
    if (pickerUtils?.setPopoverOpen) {
      pickerUtils.setPopoverOpen(el.editCategoryGroupPickerBlock, false, {
        owners: [el.editCategoryGroupField].filter(Boolean),
      });
      return;
    }
    el.editCategoryGroupPickerBlock.classList.add("hidden");
  }

  function renderCreateGroupPicker() {
    if (!el.categoryGroupAll) {
      return;
    }
    const kind = el.categoryKind.value || "expense";
    const selectedId = getCreateSelectedGroupId();
    const query = el.categoryGroupSearch?.value?.trim() || "";
    const groups = getCreateGroupsSorted(kind, query);
    el.categoryGroupAll.innerHTML = "";

    const noneBtn = document.createElement("button");
    noneBtn.type = "button";
    noneBtn.className = "chip-btn";
    if (!selectedId) {
      noneBtn.classList.add("active");
    }
    noneBtn.dataset.groupId = "";
    noneBtn.innerHTML = "<span class='muted-small'>Без группы</span>";
    el.categoryGroupAll.appendChild(noneBtn);

    for (const group of groups) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip-btn";
      if (selectedId === group.id) {
        btn.classList.add("active");
      }
      btn.dataset.groupId = String(group.id);
      btn.innerHTML = core.renderCategoryChip({ name: group.name, icon: null, accent_color: group.accent_color || null }, query);
      el.categoryGroupAll.appendChild(btn);
    }

    if (!groups.length && query) {
      const empty = document.createElement("span");
      empty.className = "muted-small";
      empty.textContent = "Группы не найдены";
      el.categoryGroupAll.appendChild(empty);
    }
  }

  function renderEditGroupPicker() {
    if (!el.editCategoryGroupAll) {
      return;
    }
    const kind = el.editCategoryKind.value || "expense";
    const selectedId = getEditSelectedGroupId();
    const query = el.editCategoryGroupSearch?.value?.trim() || "";
    const groups = getCreateGroupsSorted(kind, query);
    el.editCategoryGroupAll.innerHTML = "";

    const noneBtn = document.createElement("button");
    noneBtn.type = "button";
    noneBtn.className = "chip-btn";
    if (!selectedId) {
      noneBtn.classList.add("active");
    }
    noneBtn.dataset.groupId = "";
    noneBtn.innerHTML = "<span class='muted-small'>Без группы</span>";
    el.editCategoryGroupAll.appendChild(noneBtn);

    for (const group of groups) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip-btn";
      if (selectedId === group.id) {
        btn.classList.add("active");
      }
      btn.dataset.groupId = String(group.id);
      btn.innerHTML = core.renderCategoryChip({ name: group.name, icon: null, accent_color: group.accent_color || null }, query);
      el.editCategoryGroupAll.appendChild(btn);
    }

    if (!groups.length && query) {
      const empty = document.createElement("span");
      empty.className = "muted-small";
      empty.textContent = "Группы не найдены";
      el.editCategoryGroupAll.appendChild(empty);
    }
  }

  function selectCreateGroup(groupId, options = {}) {
    const value = groupId ? String(groupId) : "";
    el.categoryGroup.value = value;
    const selected = state.categoryGroups.find((group) => String(group.id) === value);
    if (!options.keepSearch && el.categoryGroupSearch) {
      el.categoryGroupSearch.value = selected?.name || "";
    }
    renderCreateGroupPicker();
    closeCreateGroupPopover();
  }

  function selectEditGroup(groupId, options = {}) {
    const value = groupId ? String(groupId) : "";
    el.editCategoryGroup.value = value;
    const selected = state.categoryGroups.find((group) => String(group.id) === value);
    if (!options.keepSearch && el.editCategoryGroupSearch) {
      el.editCategoryGroupSearch.value = selected?.name || "";
    }
    renderEditGroupPicker();
    closeEditGroupPopover();
  }

  function handleCreateGroupSearchFocus() {
    openCreateGroupPopover();
    renderCreateGroupPicker();
  }

  function handleCreateGroupSearchInput() {
    if (el.categoryGroup.value) {
      el.categoryGroup.value = "";
    }
    openCreateGroupPopover();
    renderCreateGroupPicker();
  }

  function handleCreateGroupSearchBlur() {
    // Selection on touch devices can temporarily move focus to the document
    // before the option click fires. Outside-pointer handling owns dismissal.
  }

  function handleEditGroupSearchFocus() {
    openEditGroupPopover();
    renderEditGroupPicker();
  }

  function handleEditGroupSearchInput() {
    if (el.editCategoryGroup.value) {
      el.editCategoryGroup.value = "";
    }
    openEditGroupPopover();
    renderEditGroupPicker();
  }

  function handleEditGroupSearchBlur() {
    // Keep the picker open until selection, Escape, or an outside pointer.
  }

  function handleCreateGroupSearchKeydown(event) {
    if (event.key === "Escape") {
      closeCreateGroupPopover();
      return;
    }
    if (event.key !== "Enter") {
      return;
    }
    event.preventDefault();
    const query = el.categoryGroupSearch.value.trim();
    const kind = el.categoryKind.value || "expense";
    const groups = getCreateGroupsSorted(kind, query);
    if (groups.length) {
      selectCreateGroup(groups[0].id);
    }
  }

  function handleCreateGroupPickerClick(event) {
    const btn = event.target.closest("button[data-group-id]");
    if (!btn) {
      return;
    }
    const groupId = btn.dataset.groupId ? Number(btn.dataset.groupId) : null;
    selectCreateGroup(groupId);
  }

  function handleEditGroupSearchKeydown(event) {
    if (event.key === "Escape") {
      closeEditGroupPopover();
      return;
    }
    if (event.key !== "Enter") {
      return;
    }
    event.preventDefault();
    const query = el.editCategoryGroupSearch.value.trim();
    const kind = el.editCategoryKind.value || "expense";
    const groups = getCreateGroupsSorted(kind, query);
    if (groups.length) {
      selectEditGroup(groups[0].id);
    }
  }

  function handleEditGroupPickerClick(event) {
    const btn = event.target.closest("button[data-group-id]");
    if (!btn) {
      return;
    }
    const groupId = btn.dataset.groupId ? Number(btn.dataset.groupId) : null;
    selectEditGroup(groupId);
  }

  function handleCreateGroupOutsidePointer(event) {
    const path = typeof event.composedPath === "function" ? event.composedPath() : [];
    const isInside = (node) => {
      if (!node) {
        return false;
      }
      if (path.length) {
        return path.includes(node);
      }
      return node.contains(event.target);
    };
    if (
      el.createCategoryGroupPickerBlock &&
      !el.createCategoryGroupPickerBlock.classList.contains("hidden") &&
      !isInside(el.createCategoryGroupField) &&
      !isInside(el.createCategoryGroupPickerBlock)
    ) {
      closeCreateGroupPopover();
    }
    if (
      el.editCategoryGroupPickerBlock &&
      !el.editCategoryGroupPickerBlock.classList.contains("hidden") &&
      !isInside(el.editCategoryGroupField) &&
      !isInside(el.editCategoryGroupPickerBlock)
    ) {
      closeEditGroupPopover();
    }
  }

  function setCategoryKind(mode, kind) {
    const bucket = mode === "create" ? el.categoryIncomeBucket : el.editCategoryIncomeBucket;
    bucket.closest(".field").classList.toggle("hidden", kind !== "income");
    window.App.fixedChoices.sync(bucket);
    if (mode === "create") {
      el.categoryKind.value = kind;
      core.syncSegmentedActive(el.createCategoryKind, "cat-create-kind", kind);
      fillGroupSelect(el.categoryGroup, kind, "Без группы");
      const selected = state.categoryGroups.find((group) => String(group.id) === el.categoryGroup.value);
      if (el.categoryGroup.value && (!selected || selected.kind !== kind)) {
        el.categoryGroup.value = "";
        if (el.categoryGroupSearch) {
          el.categoryGroupSearch.value = "";
        }
      }
      renderCreateGroupPicker();
      return;
    }
    if (mode === "edit") {
      el.editCategoryKind.value = kind;
      core.syncSegmentedActive(el.editCategoryKindSwitch, "cat-edit-kind", kind);
      fillGroupSelect(el.editCategoryGroup, kind, "Без группы");
      const selected = state.categoryGroups.find((group) => String(group.id) === el.editCategoryGroup.value);
      if (el.editCategoryGroup.value && (!selected || selected.kind !== kind)) {
        el.editCategoryGroup.value = "";
        if (el.editCategoryGroupSearch) {
          el.editCategoryGroupSearch.value = "";
        }
      }
      renderEditGroupPicker();
    }
  }

  let creationCallback = null, creationOwner = null, creationHome = null;
  function captureCategoryCreation() {
    const callback = creationCallback;
    return category => {
      if (callback && creationCallback === callback) {
        creationCallback = null; callback(category);
      }
    };
  }
  function openCreateCategoryModal(options = {}) {
    creationCallback = options.onCreated || null;
    if (options.ownerDialog?.open) {
      creationOwner = options.ownerDialog;
      creationHome = {parent: el.createCategoryModal.parentNode, next: el.createCategoryModal.nextSibling};
      creationOwner.append(el.createCategoryModal);
      creationOwner.addEventListener('close', cancelOwnedCreation, {once: true});
    }
    const kind = options.kind || "expense";
    const prefillName = typeof options.prefillName === "string" ? options.prefillName.trim() : "";
    const preselectGroupId = options.groupId ? String(options.groupId) : "";
    const resetForm = options.reset !== false;

    if (resetForm) {
      el.categoryName.value = prefillName;
      el.categoryIncomeBucket.value = "";
      el.categoryGroup.value = "";
      if (el.categoryGroupSearch) {
        el.categoryGroupSearch.value = "";
      }
      el.categoryIcon.value = "";
      updateIconToggleLabel(el.categoryIconToggle, "");
      closeIconPopovers();
      closeCreateGroupPopover();
    } else if (prefillName) {
      el.categoryName.value = prefillName;
    }

    setCategoryKind("create", kind);
    if (preselectGroupId) {
      const selected = state.categoryGroups.find((group) => String(group.id) === preselectGroupId && (!kind || group.kind === kind));
      if (selected) {
        el.categoryGroup.value = preselectGroupId;
        if (el.categoryGroupSearch) {
          el.categoryGroupSearch.value = selected.name || "";
        }
      }
    }
    renderCreateGroupPicker();
    el.createCategoryModal.classList.remove("hidden");
    if (creationOwner) el.categoryName.focus({preventScroll: true});
  }

  function cancelOwnedCreation() { closeCreateCategoryModal(); }
  function closeCreateCategoryModal(clearPending = true) {
    closeIconPopovers();
    closeCreateGroupPopover();
    el.createCategoryModal.classList.add("hidden");
    if (creationHome) {
      creationHome.parent.insertBefore(el.createCategoryModal, creationHome.next?.parentNode === creationHome.parent ? creationHome.next : null);
      creationOwner.removeEventListener('close', cancelOwnedCreation);
      creationOwner = null; creationHome = null;
    }
    if (clearPending) {
      creationCallback = null;
      state.pendingCreateCategoryFromOperation = "";
      state.pendingCreateCategoryFromReceipt = null;
    }
  }

  function openCreateGroupModal() {
    if (el.groupKind) {
      el.groupKind.value = "expense";
    }
    if (el.createGroupKind) {
      core.syncSegmentedActive(el.createGroupKind, "group-create-kind", "expense");
    }
    if (el.groupName) {
      el.groupName.value = "";
    }
    if (el.groupAccentColor) {
      el.groupAccentColor.value = "#ff8a3d";
    }
    if (el.groupAccentColorHex) {
      el.groupAccentColorHex.value = "#ff8a3d";
    }
    el.createGroupModal?.classList.remove("hidden");
  }

  function closeCreateGroupModal() {
    el.createGroupModal?.classList.add("hidden");
  }

  function populateCategorySelect(selectNode, selectedId, kind) {
    selectNode.innerHTML = "";
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent = "Без категории";
    selectNode.appendChild(empty);

    const filtered = state.categories.filter((item) => item.kind === kind);
    for (const item of filtered) {
      selectNode.appendChild(core.createCategoryOption(item));
    }

    selectNode.value = selectedId ? String(selectedId) : "";
  }

  function updateCategoriesBulkUi() {
    if (window.App.categoryTableUi?.updateCategoriesBulkUi) {
      window.App.categoryTableUi.updateCategoriesBulkUi();
    }
  }

  function openEditGroupModal(group) {
    if (window.App.categoryTableUi?.openEditGroupModal) {
      window.App.categoryTableUi.openEditGroupModal(group);
    }
  }

  function closeEditGroupModal() {
    if (window.App.categoryTableUi?.closeEditGroupModal) {
      window.App.categoryTableUi.closeEditGroupModal();
    }
  }

  function openEditCategoryModal(item) {
    if (window.App.categoryTableUi?.openEditCategoryModal) {
      window.App.categoryTableUi.openEditCategoryModal(item);
    }
  }

  function closeEditCategoryModal() {
    if (window.App.categoryTableUi?.closeEditCategoryModal) {
      window.App.categoryTableUi.closeEditCategoryModal();
    }
  }

  function groupCategoryIds(groupId) {
    if (window.App.categoryTableUi?.groupCategoryIds) {
      return window.App.categoryTableUi.groupCategoryIds(groupId);
    }
    return [];
  }

  function renderCategories() {
    if (window.App.categoryTableUi?.renderCategories) {
      window.App.categoryTableUi.renderCategories();
    }
  }

  function handleCategoriesGroupToggleClick(event) {
    if (window.App.categoryTableUi?.handleCategoriesGroupToggleClick) {
      return window.App.categoryTableUi.handleCategoriesGroupToggleClick(event);
    }
    return false;
  }

  function collapseAllCategoryGroups() {
    if (window.App.categoryTableUi?.collapseAllCategoryGroups) {
      window.App.categoryTableUi.collapseAllCategoryGroups();
    }
  }

  function expandAllCategoryGroups() {
    if (window.App.categoryTableUi?.expandAllCategoryGroups) {
      window.App.categoryTableUi.expandAllCategoryGroups();
    }
  }

  const api = {
    updateIconToggleLabel,
    closeIconPopovers,
    toggleIconPopover,
    setupCategoryIconPickers,
    openCreateCategoryModal,
    captureCategoryCreation,
    closeCreateCategoryModal,
    openCreateGroupModal,
    closeCreateGroupModal,
    fillGroupSelect,
    setCategoryKind,
    populateCategorySelect,
    renderCreateGroupPicker,
    renderEditGroupPicker,
    handleCreateGroupSearchFocus,
    handleCreateGroupSearchInput,
    handleCreateGroupSearchBlur,
    handleCreateGroupSearchKeydown,
    handleEditGroupSearchFocus,
    handleEditGroupSearchInput,
    handleEditGroupSearchBlur,
    handleEditGroupSearchKeydown,
    handleCreateGroupPickerClick,
    handleEditGroupPickerClick,
    handleCreateGroupOutsidePointer,
    selectCreateGroup,
    selectEditGroup,
    updateCategoriesBulkUi,
    openEditGroupModal,
    closeEditGroupModal,
    openEditCategoryModal,
    closeEditCategoryModal,
    groupCategoryIds,
    renderCategories,
    handleCategoriesGroupToggleClick,
    collapseAllCategoryGroups,
    expandAllCategoryGroups,
  };

  window.App.categoryUi = api;
  window.App.registerRuntimeModule?.("category-ui", api);
})();
