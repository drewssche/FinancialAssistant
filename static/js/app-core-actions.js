(() => {
  const { state, el, core } = window.App;

  function getSessionFeature() {
    return window.App.getRuntimeModule?.("session") || {};
  }

  function isAbortError(err) {
    if (!err) {
      return false;
    }
    if (err.name === "AbortError") {
      return true;
    }
    return String(err).toLowerCase().includes("abort");
  }

  function errorMessage(err, fallback = "Неизвестная ошибка") {
    if (err instanceof Error) {
      return String(err.message || fallback).trim() || fallback;
    }
    if (typeof err === "string") {
      const trimmed = err.trim();
      return trimmed || fallback;
    }
    try {
      const serialized = JSON.stringify(err);
      return serialized && serialized !== "{}" ? serialized : fallback;
    } catch {
      return fallback;
    }
  }

  // A single host for normal, error and undo notices, above every modal layer.
  // Native modal dialogs make outside nodes inert, so the host must belong to
  // the foremost dialog as well as being in the browser's top layer.
  const toastHost = el.toastArea;
  const toastPopover = typeof toastHost?.showPopover === "function";
  let toastDialogs = [];
  let lastPress = null;
  if (toastHost) {
    toastHost.setAttribute("role", "status");
    toastHost.setAttribute("aria-live", "polite");
    toastHost.setAttribute("aria-relevant", "additions text");
    if (toastPopover) toastHost.setAttribute("popover", "manual");
    document.addEventListener("pointerdown", event => {
      lastPress = { x: event.clientX, y: event.clientY, at: performance.now() };
    }, true);
  }

  function placeToastStack() {
    // An error under the cursor would pause itself and cover the button needed to retry.
    if (toastHost.childElementCount === 1) toastHost.classList.remove("toast-area-top");
    if (toastHost.classList.contains("toast-area-top") || toastHost.contains(document.activeElement)) return;
    const bounds = toastHost.getBoundingClientRect();
    const overlaps = (x, y) => x >= bounds.left - 12 && x <= bounds.right + 12
      && y >= bounds.top - 12 && y <= bounds.bottom + 12;
    const focused = document.activeElement?.closest("button, input, textarea, select")?.getBoundingClientRect();
    if ((lastPress && performance.now() - lastPress.at < 6000 && overlaps(lastPress.x, lastPress.y))
        || (focused && overlaps(focused.x + focused.width / 2, focused.y + focused.height / 2))) {
      toastHost.classList.add("toast-area-top");
    }
  }
  function syncToastLayer() {
    if (!toastHost) return;
    const dialogs = [...document.querySelectorAll('dialog[open]')].filter(dialog => dialog.matches(':modal'));
    toastDialogs = toastDialogs.filter(dialog => dialogs.includes(dialog));
    dialogs.forEach(dialog => {if (!toastDialogs.includes(dialog)) toastDialogs.push(dialog);});
    const owner = toastHost.childElementCount ? toastDialogs.at(-1) || document.body : document.body;
    if (toastHost.parentElement !== owner) owner.append(toastHost);
    // Fallback for WebViews without Popover API; native dialogs still own the host.
    const modal = core.getTopVisibleModal?.();
    toastHost.style.zIndex = String(Math.max(1000, Number(modal?.style.zIndex || 0) + 1));
    if (toastPopover) {
      if (toastHost.childElementCount && !toastHost.matches(':popover-open')) toastHost.showPopover();
      else if (!toastHost.childElementCount && toastHost.matches(':popover-open')) toastHost.hidePopover();
    }
  }
  if (toastHost) {
    new MutationObserver(mutations => {
      let changed = false;
      for (const mutation of mutations) {
        const target = mutation.target;
        if (mutation.type === 'attributes' && target.matches('dialog') && mutation.attributeName === 'open') {
          toastDialogs = toastDialogs.filter(dialog => dialog !== target);
          if (target.open && target.matches(':modal')) toastDialogs.push(target);
          changed = true;
        } else if (mutation.type === 'attributes' && target.matches('.modal, [data-modal-layer]')) {
          changed = true;
        } else if (mutation.type === 'childList' && (target === toastHost ||
          [...mutation.addedNodes, ...mutation.removedNodes].some(node => node.nodeType === 1 &&
            (node === toastHost || node.matches('dialog') || node.querySelector('dialog, #toastArea'))))) {
          changed = true;
        }
      }
      if (changed) syncToastLayer();
    }).observe(document.body, {subtree:true, childList:true, attributes:true, attributeFilter:['open','class']});
  }

  function dismissToast(toastId) {
    const item = state.toasts.get(toastId);
    if (!item) return;
    state.toasts.delete(toastId);
    item.countdown.cancel();
    item.toast.remove();
  }

  function startToastCountdown(id, toast, progressBar, duration, onUndo) {
    // One clock drives both the indicator and dismissal. Pauses can overlap.
    const countdown = progressBar.animate(
      [{ transform: "scaleX(1)" }, { transform: "scaleX(0)" }],
      { duration, easing: "linear", fill: "forwards" },
    );
    countdown.onfinish = () => dismissToast(id);
    const holds = new Set();
    const pause = (reason, value) => {
      if (!state.toasts.has(id)) return;
      if (value) holds.add(reason);
      else holds.delete(reason);
      if (holds.size) countdown.pause();
      else if (countdown.playState === "paused") countdown.play();
    };
    state.toasts.set(id, { toast, countdown, pause, onUndo });
    toast.addEventListener("pointerenter", event => {
      if (event.pointerType === "mouse") pause("hover", true);
    });
    toast.addEventListener("pointerleave", event => {
      if (event.pointerType === "mouse") pause("hover", false);
    });
    toast.addEventListener("pointerdown", event => {
      if (event.pointerType !== "mouse") pause(event.pointerId, true);
    });
    for (const eventName of ["pointerup", "pointercancel", "lostpointercapture"]) {
      toast.addEventListener(eventName, event => pause(event.pointerId, false));
    }
    toast.addEventListener("focusin", () => pause("focus", true));
    toast.addEventListener("focusout", event => pause("focus", toast.contains(event.relatedTarget)));
    if (document.hidden) pause("hidden", true);
    if (matchMedia("(hover: hover)").matches && toast.matches(":hover")) pause("hover", true);
  }

  document.addEventListener("visibilitychange", () => {
    for (const item of state.toasts.values()) item.pause("hidden", document.hidden);
  });

  function showToast(message, options = {}) {
    const type = options.type || "info";
    const durationMs = options.durationMs ?? (type === "error" ? 6000 : 3200);
    const id = `toast_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    const toast = document.createElement("div");
    toast.className = `toast toast-${type}`;
    const header = document.createElement("div");
    header.className = "toast-header";
    const mark = document.createElement("span");
    mark.className = "toast-mark";
    const icons = window.App.icons;
    mark.innerHTML = icons.svg(options.onUndo ? "trash" : type === "success" ? "save" : type === "error" ? "warning" : "info");
    const textNode = document.createElement("div");
    textNode.className = "toast-text";
    textNode.textContent = String(message ?? "");
    header.append(mark, textNode);
    const actions = document.createElement("div");
    actions.className = "toast-actions";
    if (options.onUndo) {
      const undoButton = document.createElement("button");
      undoButton.type = "button";
      undoButton.className = "toast-undo";
      undoButton.dataset.toastUndo = id;
      undoButton.innerHTML = icons.svg("undo");
      undoButton.append("Отменить");
      actions.appendChild(undoButton);
    } else if (type === "success" && !options.action && Date.now() - Number(state.lastActivityMutationAt || 0) < 2500) {
      const activityButton = document.createElement("button");
      activityButton.className = "toast-activity-btn";
      activityButton.type = "button";
      activityButton.dataset.toastActivity = id;
      icons.apply(activityButton, "history", "Открыть последние действия");
      actions.appendChild(activityButton);
    }
    const closeButton = document.createElement("button");
    closeButton.className = "toast-close";
    closeButton.type = "button";
    closeButton.dataset.toastClose = id;
    icons.apply(closeButton, "close", "Закрыть");
    actions.appendChild(closeButton);
    header.appendChild(actions);
    toast.appendChild(header);
    if (options.action) {
      const {label, onClick} = options.action;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn btn-secondary toast-action";
      button.textContent = label;
      button.addEventListener("click", () => runAction({button, pendingText: "Открываем…", action: async () => {
        const item = state.toasts.get(id);
        item?.pause("pending", true);
        try {
          await onClick();
          dismissToast(id);
        } finally {
          item?.pause("pending", false);
        }
      }}));
      toast.appendChild(button);
    }
    const progress = document.createElement("div");
    progress.className = "toast-progress";
    const progressBar = document.createElement("div");
    progressBar.className = "toast-progress-bar";
    progress.appendChild(progressBar);
    toast.appendChild(progress);
    el.toastArea.appendChild(toast);
    syncToastLayer();
    placeToastStack();
    startToastCountdown(id, toast, progressBar, durationMs, options.onUndo);
    return id;
  }

  function notify(message, options = {}) {
    const text = String(message || "").trim();
    if (!text) {
      return null;
    }
    const type = options.type || core.inferStatusType(text);
    if (type === "error") {
      const now = Date.now();
      const prev = state.lastErrorToast || { message: "", ts: 0 };
      if (prev.message === text && now - prev.ts < 3000) {
        return null;
      }
      state.lastErrorToast = { message: text, ts: now };
    }
    return showToast(text, { ...options, type });
  }

  async function requestJson(url, options = {}) {
    const { skipAuthRecovery = false, timeoutMs = 20000, ...fetchOptions } = options;
    const upstreamSignal = fetchOptions.signal;
    const requestController = new AbortController();
    let timedOut = false;
    const abortFromUpstream = () => requestController.abort(upstreamSignal?.reason);
    if (upstreamSignal?.aborted) {
      abortFromUpstream();
    } else {
      upstreamSignal?.addEventListener?.("abort", abortFromUpstream, { once: true });
    }
    fetchOptions.signal = requestController.signal;
    const normalizedTimeoutMs = Number(timeoutMs);
    const timeoutId = Number.isFinite(normalizedTimeoutMs) && normalizedTimeoutMs > 0
      ? setTimeout(() => {
          timedOut = true;
          requestController.abort();
        }, normalizedTimeoutMs)
      : null;
    let response;
    try {
      response = await fetch(url, fetchOptions);
    } catch (err) {
      if (timedOut) {
        throw new Error(`Сервер не ответил за ${Math.ceil(normalizedTimeoutMs / 1000)} сек.`);
      }
      if (isAbortError(err)) {
        throw err;
      }
      const path = (() => {
        try {
          return new URL(url, window.location.origin).pathname;
        } catch {
          return url;
        }
      })();
      const raw = errorMessage(err, "Сетевой запрос не выполнен");
      const normalized = raw.toLowerCase();
      if (
        normalized.includes("failed to fetch")
        || normalized.includes("networkerror")
        || normalized.includes("err_address_unreachable")
        || normalized.includes("load failed")
      ) {
        throw new Error(`Сеть недоступна: ${path}. Проверь домен, DNS и доступность сервера`);
      }
      throw new Error(`Сбой запроса: ${path}. ${raw}`);
    } finally {
      if (timeoutId !== null) {
        clearTimeout(timeoutId);
      }
      upstreamSignal?.removeEventListener?.("abort", abortFromUpstream);
    }
    const data = await response.json().catch(() => ({}));

    if (response.status === 401) {
      if (!skipAuthRecovery && state.token) {
        const recovered = await getSessionFeature().recoverUnauthorized?.();
        if (recovered) {
          return requestJson(url, {
            ...fetchOptions,
            headers: {
              ...(fetchOptions.headers || {}),
              Authorization: `Bearer ${state.token}`,
            },
            skipAuthRecovery: true,
          });
        }
      }
      throw Object.assign(new Error("Сессия истекла. Войдите снова через Telegram."), { status: 401 });
    }

    if (!response.ok) {
      const path = (() => {
        try {
          return new URL(url, window.location.origin).pathname;
        } catch {
          return url;
        }
      })();
      const detail = typeof data.detail === "string" ? data.detail.trim() : String(data.detail?.message || "");
      if (detail) {
        const error = new Error(`Ошибка запроса [${response.status}] ${path}: ${detail}`);
        error.detail = data.detail; error.status = response.status;
        throw error;
      }
      throw Object.assign(new Error(`Ошибка запроса [${response.status}] ${path}`), { status: response.status });
    }

    const method = String(fetchOptions.method || "GET").toUpperCase();
    let mutationPath = "";
    try {
      mutationPath = new URL(url, window.location.origin).pathname;
    } catch {
      mutationPath = String(url || "");
    }
    if (
      !["GET", "HEAD", "OPTIONS"].includes(method)
      && /^\/api\/v1\/(operations|categories|plans|debts|currency|activity)(?:\/|$)/.test(mutationPath)
      && !/^\/api\/v1\/plans\/\d+\/resume-preview$/.test(mutationPath)
    ) {
      state.lastActivityMutationAt = Date.now();
      document.dispatchEvent(new CustomEvent("app:activity-changed", {
        detail: { method, path: mutationPath },
      }));
    }

    return data;
  }

  function getUiRequestCache(cacheKey, maxAgeMs) {
    const key = String(cacheKey || "").trim();
    if (!key) {
      return null;
    }
    const item = state.uiRequestCache.get(key);
    if (!item) {
      return null;
    }
    const ttl = Number(maxAgeMs || 0);
    if (!Number.isFinite(ttl) || ttl <= 0) {
      state.uiRequestCache.delete(key);
      return null;
    }
    const age = Date.now() - Number(item.ts || 0);
    if (age < 0 || age > ttl) {
      state.uiRequestCache.delete(key);
      return null;
    }
    return item.payload;
  }

  function setUiRequestCache(cacheKey, payload) {
    const key = String(cacheKey || "").trim();
    if (!key) {
      return;
    }
    state.uiRequestCache.set(key, {
      ts: Date.now(),
      payload,
    });
    const maxEntries = 80;
    if (state.uiRequestCache.size > maxEntries) {
      const oldestKey = state.uiRequestCache.keys().next().value;
      if (oldestKey) {
        state.uiRequestCache.delete(oldestKey);
      }
    }
  }

  function invalidateUiRequestCache(prefix = "") {
    const normalized = String(prefix || "").trim();
    if (!normalized) {
      state.uiRequestCache.clear();
      return;
    }
    for (const key of Array.from(state.uiRequestCache.keys())) {
      if (key.startsWith(`${normalized}:`)) {
        state.uiRequestCache.delete(key);
      }
    }
  }

  function showConfirm(message, onConfirm, options = {}) {
    const {
      title = "Подтверждение удаления",
      confirmLabel = "Удалить",
      cancelLabel = "Отмена",
      confirmTone = "danger",
    } = options;
    if (el.confirmTitle) {
      el.confirmTitle.textContent = title;
    }
    el.confirmText.textContent = message;
    if (el.confirmDeleteBtn) {
      el.confirmDeleteBtn.textContent = confirmLabel;
      el.confirmDeleteBtn.classList.remove("btn-danger", "btn-primary", "btn-secondary");
      el.confirmDeleteBtn.classList.add(confirmTone === "primary" ? "btn-primary" : confirmTone === "secondary" ? "btn-secondary" : "btn-danger");
    }
    if (el.confirmCancelBtn) {
      el.confirmCancelBtn.textContent = cancelLabel;
    }
    state.pendingConfirm = onConfirm;
    el.confirmModal.classList.remove("hidden");
  }

  function closeConfirm() {
    state.pendingConfirm = null;
    if (el.confirmTitle) {
      el.confirmTitle.textContent = "Подтверждение удаления";
    }
    if (el.confirmText) {
      el.confirmText.textContent = "Вы уверены, что хотите удалить объект?";
    }
    if (el.confirmDeleteBtn) {
      el.confirmDeleteBtn.textContent = "Удалить";
      el.confirmDeleteBtn.classList.remove("btn-primary", "btn-secondary");
      el.confirmDeleteBtn.classList.add("btn-danger");
    }
    if (el.confirmCancelBtn) {
      el.confirmCancelBtn.textContent = "Отмена";
    }
    el.confirmModal.classList.add("hidden");
  }

  function showUndoToast(message, onUndo, durationMs = 8000) {
    return showToast(message, { type: "info", durationMs, onUndo });
  }

  function handleUndoClick(toastId) {
    const item = state.toasts.get(toastId);
    if (!item) {
      return;
    }

    dismissToast(toastId);

    item.onUndo()
      .then((message) => core.setStatus(message || "Изменение отменено"))
      .catch((err) => core.setStatus(`Не удалось отменить: ${err}`));
  }

  function runDestructiveAction(config) {
    const {
      confirmMessage,
      doDelete,
      onAfterDelete,
      toastMessage,
      undoAction,
      onDeleteError = "Не удалось выполнить удаление",
      confirmTitle,
      confirmLabel,
      cancelLabel,
      confirmTone,
    } = config;

    showConfirm(confirmMessage, async () => {
      try {
        await doDelete();
        if (onAfterDelete) {
          await onAfterDelete();
        }
      } catch (err) {
        core.setStatus(`${onDeleteError}: ${err}`);
        return;
      }

      if (toastMessage && undoAction) {
        showUndoToast(toastMessage, undoAction);
      }
    }, {
      title: confirmTitle,
      confirmLabel,
      cancelLabel,
      confirmTone,
    });
  }

  function setButtonLoading(button, isLoading, pendingText = "Сохранение...") {
    if (!button) {
      return true;
    }

    if (isLoading) {
      if (button.dataset.loading === "1") {
        return false;
      }
      button.dataset.loading = "1";
      button.__loadingSnapshot = { html: button.innerHTML, text: button.textContent, label: button.getAttribute("aria-label"), title: button.getAttribute("title") };
      button.dataset.originalText = button.textContent || "";
      if (button.classList.contains("btn-icon")) {
        button.setAttribute("aria-label", pendingText);
        button.title = pendingText;
      } else {
        button.textContent = pendingText;
      }
      button.setAttribute("aria-busy", "true");
      button.disabled = true;
      button.classList.add("is-loading");
      return true;
    }

    button.disabled = false;
    button.classList.remove("is-loading");
    const snapshot = button.__loadingSnapshot;
    if (snapshot && Object.prototype.hasOwnProperty.call(button.dataset, "originalText")) {
      // Editors may update the idle label while a request is pending.
      if (button.dataset.originalText !== snapshot.text) button.textContent = button.dataset.originalText ?? "";
      else button.innerHTML = snapshot.html;
      for (const [attribute, value] of [["aria-label", snapshot.label], ["title", snapshot.title]]) {
        if (value === null) button.removeAttribute(attribute);
        else button.setAttribute(attribute, value);
      }
    }
    button.removeAttribute("aria-busy");
    delete button.__loadingSnapshot;
    delete button.dataset.originalText;
    delete button.dataset.loading;
    return true;
  }

  async function runAction(config) {
    const {
      action,
      button = null,
      pendingText = "Сохранение...",
      successMessage = "",
      errorPrefix = "",
      shouldPrefixError = null,
      forLogin = false,
      rethrow = false,
    } = config;

    const canRun = setButtonLoading(button, true, pendingText);
    if (!canRun) {
      return null;
    }

    try {
      const result = await action();
      if (successMessage) {
        core.setStatus(successMessage, forLogin);
      }
      return result;
    } catch (err) {
      if (isAbortError(err)) {
        return null;
      }
      const message = errorMessage(err);
      const prefixAllowed = typeof shouldPrefixError === "function"
        ? shouldPrefixError(message, err) !== false
        : true;
      if (forLogin && typeof core.showLogin === "function") {
        core.showLogin(errorPrefix && prefixAllowed ? `${errorPrefix}: ${message}` : message);
      } else {
        core.setStatus(errorPrefix && prefixAllowed ? `${errorPrefix}: ${message}` : message, forLogin);
      }
      if (rethrow) {
        throw err;
      }
      return null;
    } finally {
      setButtonLoading(button, false);
    }
  }

  Object.assign(core, {
    isAbortError,
    errorMessage,
    dismissToast,
    notify,
    requestJson,
    getUiRequestCache,
    setUiRequestCache,
    invalidateUiRequestCache,
    showConfirm,
    closeConfirm,
    showUndoToast,
    handleUndoClick,
    runDestructiveAction,
    runAction,
  });
})();
