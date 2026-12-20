// Loaded before the first paint, including the login screen. Appearance is per device.
(() => {
  const key = "finasist.theme";
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  let preference = "light";

  function apply(value) {
    preference = ["light", "dark", "system"].includes(value) ? value : "light";
    const dark = preference === "system" ? system.matches : preference === "dark";
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    document.querySelector('meta[name="theme-color"]').content = dark ? "#080b12" : "#f4f6fa";
    document.querySelectorAll("[data-theme-choice]").forEach(button => {
      const selected = button.dataset.themeChoice === preference;
      button.classList.toggle("active", selected);
      button.setAttribute("aria-pressed", String(selected));
    });
    const toggle = document.getElementById("themeToggle");
    if (toggle) {
      toggle.title = dark ? "Включить светлую тему" : "Включить тёмную тему";
      toggle.setAttribute("aria-label", toggle.title);
    }
    window.App?.telegramWebApp?.applyTheme?.();
  }

  function choose(value) {
    apply(value);
    try { localStorage.setItem(key, preference); } catch { /* Session only. */ }
  }

  function bind() {
    document.getElementById("themeToggle")?.addEventListener("click", () => {
      choose(document.documentElement.dataset.theme === "light" ? "dark" : "light");
    });
    document.querySelectorAll("[data-theme-choice]").forEach(button => {
      button.addEventListener("click", () => choose(button.dataset.themeChoice));
    });
    apply(preference);
  }

  try { preference = localStorage.getItem(key); } catch { /* Storage can be disabled. */ }
  apply(preference);
  system.addEventListener?.("change", () => {
    if (preference === "system") apply(preference);
  });
  window.addEventListener("storage", event => {
    if (event.key === key || event.key === null) apply(event.newValue);
  });
  window.App = window.App || {};
  window.App.theme = { bind };
})();
