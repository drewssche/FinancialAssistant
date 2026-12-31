(() => {
  // Only opt in fixed lists. The original select remains the single form value.
  const groups = new WeakMap();
  function sync(select) {
    if (!select?.hasAttribute("data-choices")) return;
    let group = groups.get(select);
    if (!group) {
      group = document.createElement("div");
      group.className = "choice-strip";
      group.dataset.choiceFor = select.id || select.name || select.dataset.scanField || select.dataset.receiptField || select.dataset.choices;
      group.setAttribute("role", "group");
      group.setAttribute("aria-label", select.dataset.choices);
      const strip = document.createElement("div");
      strip.className = "segmented";
      for (const option of select.options) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "segmented-btn";
        button.dataset.choice = option.value;
        button.textContent = option.dataset.short || option.label;
        if (button.textContent.length > 7) strip.classList.add("wide-labels");
        if (button.textContent.length > 4) strip.classList.add("text-labels");
        if (option.dataset.short) {
          button.dataset.quickTip = option.label;
          button.setAttribute("aria-label", option.label);
        }
        strip.append(button);
      }
      group.append(strip);
      group.addEventListener("click", (event) => {
        const button = event.target.closest("button[data-choice]");
        if (!button || button.disabled || select.disabled || select.value === button.dataset.choice) return;
        select.value = button.dataset.choice;
        sync(select);
        select.dispatchEvent(new Event("input", { bubbles: true }));
        select.dispatchEvent(new Event("change", { bubbles: true }));
      });
      select.addEventListener("change", () => sync(select));
      select.after(group);
      select.hidden = true;
      groups.set(select, group);
    }
    group.querySelectorAll("button").forEach((button, i) => {
      const option = select.options[i];
      button.disabled = select.disabled || option.disabled;
      button.classList.toggle("active", option.selected);
      button.setAttribute("aria-pressed", String(option.selected));
    });
  }
  document.querySelectorAll("select[data-choices]").forEach(sync);
  document.addEventListener("reset", (event) => {
    const form = event.target;
    queueMicrotask(() => form.querySelectorAll("select[data-choices]").forEach(sync));
  }, true);
  window.App.fixedChoices = { sync };

  // Share the receipt hint's motion. Mount outside scrollable panels and inside native dialogs.
  const tip = document.createElement("div");
  tip.className = "receipt-entity-tooltip quick-tip";
  tip.setAttribute("role", "tooltip");
  const tipTarget = [
    "[data-quick-tip]", "button.btn-icon[aria-label]",
    ":is(.modal,dialog) button:is(.modal-head-icon-btn,.date-input-trigger,.date-step-btn,.bill-toggle)[aria-label]",
    ":is(.modal,dialog) button[aria-label]:has(> svg:only-child)",
  ].join(", ");
  let current, originalTitle;
  function hide() {
    if (originalTitle && current && !current.hasAttribute("title")) current.title = originalTitle;
    originalTitle = null;
    current = null;
    tip.classList.remove("is-visible");
  }
  function show(target) {
    const text = target.dataset.quickTip || target.title || target.getAttribute("aria-label");
    if (!text || target.disabled || target === current) return;
    if (current) hide();
    const parent = target.closest("dialog[open]") || document.body;
    if (tip.parentElement !== parent) parent.append(tip);
    current = target;
    // Suppress the browser's delayed duplicate only while showing this hint.
    originalTitle = target.title;
    if (originalTitle) target.removeAttribute("title");
    tip.textContent = text;
    const rect = target.getBoundingClientRect();
    const left = Math.min(innerWidth - tip.offsetWidth - 8, rect.left + (rect.width - tip.offsetWidth) / 2);
    const anchor = target.closest(".operations-control-card, .operations-period-section")?.getBoundingClientRect() || rect;
    const above = anchor.top >= tip.offsetHeight + 16;
    tip.style.left = Math.max(8, left) + "px";
    tip.style.top = (above ? anchor.top - tip.offsetHeight - 7 : anchor.bottom + 7) + "px";
    tip.dataset.placement = above ? "top" : "bottom";
    tip.classList.add("is-visible");
  }
  document.addEventListener("pointerover", (event) => {
    if (event.pointerType === "touch") return;
    const target = event.target.closest(tipTarget);
    if (target) show(target);
  });
  document.addEventListener("pointerout", (event) => {
    if (current?.contains(event.target) && !current.contains(event.relatedTarget)) hide();
  });
  document.addEventListener("focusin", (event) => {
    if (event.target.matches(tipTarget) && event.target.matches(":focus-visible")) show(event.target);
  });
  document.addEventListener("focusout", (event) => { if (event.target === current) hide(); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") hide(); });
  document.addEventListener("click", hide, true);
  document.addEventListener("scroll", hide, true);
  window.addEventListener("resize", hide);
  window.addEventListener("blur", hide);
})();
