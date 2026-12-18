(() => {
  const { core, state, search, purchaseTags } = window.App;
  const picker = window.App.getRuntimeModule("picker-utils");

  // Request names only when a tag field is used. Edits refresh the next lookup.
  async function loadTags(signal) {
    const owner = state.currentUserId;
    const key = "purchase-tags:" + owner;
    const cached = core.getUiRequestCache(key, 30000);
    if (cached) return cached;
    const result = await core.requestJson("/api/v1/operations/purpose-tags", {
      headers: core.authHeaders(), signal, timeoutMs: 5000,
    });
    if (signal.aborted || owner !== state.currentUserId || !Array.isArray(result.items)) return [];
    core.setUiRequestCache(key, result.items);
    return result.items;
  }

  document.addEventListener("app:activity-changed", () => core.invalidateUiRequestCache("purchase-tags"));

  // Receipt rows can be replaced while the editor stays open. Scope listeners to this focus.
  document.addEventListener("focusin", event => {
    const input = event.target;
    if (!input.matches("input[data-tag-picker]")) return;
    const controller = new AbortController();
    const { signal } = controller;
    const popup = document.createElement("div");
    popup.id = "purchaseTagOptions";
    popup.className = "app-popover app-popover-floating receipt-store-options hidden";
    popup.dataset.popoverAlign = "start";
    popup.dataset.popoverMaxHeight = "264";
    popup.setAttribute("role", "listbox");
    popup.setAttribute("aria-label", "Существующие теги");
    input.after(popup);
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-controls", popup.id);
    let names = [];
    let options = [];
    let active = -1;
    let editing = -1;
    let dismissed = false;

    function close() {
      dismissed = true;
      active = -1;
      picker.setPopoverOpen(popup, false);
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
    }

    function render() {
      if (dismissed || signal.aborted || document.activeElement !== input) return;
      const used = new Set(purchaseTags.parse(input.value));
      const query = purchaseTags.parse(input.value.split(",")[editing])[0] || "";
      options = names.filter(name => !used.has(name) && search.matches(name, query));
      if (query) options.sort((a, b) => search.compare(query, [a], [b])
        || Number(b.startsWith(query)) - Number(a.startsWith(query)));
      active = -1;
      input.removeAttribute("aria-activedescendant");
      popup.replaceChildren();
      for (const [index, tag] of options.entries()) {
        const button = document.createElement("button");
        button.type = "button";
        button.tabIndex = -1;
        button.className = "chip-btn receipt-store-option";
        button.id = popup.id + "-" + index;
        button.setAttribute("role", "option");
        button.setAttribute("aria-selected", "false");
        const label = document.createElement("span");
        const hash = document.createElement("span");
        hash.className = "tag-hash";
        hash.textContent = "#";
        label.append(hash, tag);
        button.append(label);
        button.addEventListener("pointerdown", e => e.preventDefault());
        button.addEventListener("click", () => choose(tag));
        popup.append(button);
      }
      popup.scrollTop = 0;
      picker.setPopoverOpen(popup, !!options.length, { owners: [input], onClose: close });
      input.setAttribute("aria-expanded", String(!!options.length));
    }

    const selection = new Event("input", { bubbles: true });
    function choose(tag) {
      // Focus alone appends. Typing replaces only the comma-separated part being edited.
      const parts = input.value.split(",");
      if (editing < 0) parts.push(tag);
      else parts[editing] = tag;
      input.value = purchaseTags.parse(parts.join(",")).join(", ");
      editing = -1;
      close();
      input.dispatchEvent(selection);
    }

    input.addEventListener("input", event => {
      if (event === selection) return;
      editing = input.value.slice(0, input.selectionStart).split(",").length - 1;
      dismissed = false;
      render();
    }, { signal });
    input.addEventListener("click", () => {
      if (!dismissed && options.length) return;
      editing = -1;
      dismissed = false;
      render();
    }, { signal });
    input.addEventListener("keydown", e => {
      if (e.isComposing) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        if (dismissed) { dismissed = false; render(); }
        if (!options.length) return;
        e.preventDefault();
        const step = e.key === "ArrowDown" ? 1 : -1;
        active = active < 0 ? (step > 0 ? 0 : options.length - 1)
          : (active + step + options.length) % options.length;
        for (const [index, button] of [...popup.children].entries()) {
          button.setAttribute("aria-selected", String(index === active));
        }
        const button = popup.children[active];
        input.setAttribute("aria-activedescendant", button.id);
        button.scrollIntoView({ block: "nearest" });
      } else if (e.key === "Enter") {
        e.preventDefault();
        if (active >= 0) choose(options[active]);
        else close();
      } else if (e.key === "Escape" && !dismissed && options.length) {
        e.preventDefault();
        e.stopPropagation();
        close();
      }
    }, { signal });
    input.addEventListener("blur", () => {
      controller.abort();
      close();
      input.removeAttribute("aria-controls");
      popup.remove();
    }, { once: true });
    // A failed lookup must leave manual input usable.
    loadTags(signal).catch(() => []).then(items => {
      names = items;
      render();
    });
  });
})();
