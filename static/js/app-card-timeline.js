(() => {
  const {core, state} = window.App;
  const labels = {operation: "операции", debt: "долга", plan: "плана"};
  const drafts = new Map();
  const counts = new Map();
  let current = null;
  const element = id => document.getElementById(id);
  const escape = value => core.escapeHtml(String(value ?? ""));
  const key = (kind, id) => [state.currentUserId, kind, id].join("/");
  const time = value => core.formatDateTimeRu(value && /T[\d:.]+$/.test(value) ? value + "Z" : value);
  const countText = (count, hasComment) => hasComment ? `Ещё ${count}` : `Заметки · ${count}`;

  function countButton(kind, id, count, hasComment) {
    if (!labels[kind] || !Number(id)) return "";
    const total = Math.max(Number(count) || 0, counts.get(key(kind,id)) || 0);
    return `<button type="button" class="timeline-count${total ? "" : " hidden"}" data-timeline-count
      data-activity-entity-type="${kind}" data-activity-entity-id="${Number(id)}" data-has-comment="${hasComment ? 1 : 0}"
      aria-label="Лента ${labels[kind]}, заметок ${total}">${countText(total, hasComment)}</button>`;
  }

  function syncCount(view, count) {
    counts.set(view.key, count);
    const selector = `[data-timeline-count][data-activity-entity-type="${view.kind}"][data-activity-entity-id="${view.id}"]`;
    for (const button of document.querySelectorAll(selector)) {
      button.classList.toggle("hidden", !count);
      button.textContent = countText(count, button.dataset.hasComment === "1");
      button.setAttribute("aria-label", `Лента ${labels[view.kind]}, заметок ${count}`);
    }
  }

  function changedFields(item) {
    return (item.changes || []).map(change => {
      const before = escape(change.old_display), after = escape(change.new_display);
      if (change.field === "note") return `<div class="timeline-body">${after}</div>
        <details class="timeline-versions"><summary>Изменено</summary><div class="timeline-body">${before}</div></details>`;
      return `<div class="timeline-change"><span>${escape(change.label)}</span>
        <del>${before}</del><span aria-label="изменено на">→</span><strong>${after}</strong></div>`;
    }).join("");
  }

  function entry(item) {
    const note = item.event_type === "note_added", m = item.metadata || {};
    const date = m.effective_date || m.date;
    const movement = ["issued", "repaid", "forgiven", "confirmed", "skipped"].includes(item.event_type);
    const details = movement ? [m.amount != null ? core.formatMoney(m.amount, m.currency ? {currency:m.currency} : {withCurrency:false}) : "",
      date && core.formatDateRu(date), m.note].filter(Boolean).map(escape).join(" · ") : "";
    const versions = item.versions || [];
    const revisions = versions.length ? `<details class="timeline-versions">
      <summary>Изменено <time datetime="${escape(item.edited_at)}">${escape(time(item.edited_at))}</time></summary>
      ${[...versions].reverse().map(v => `<div><time datetime="${escape(v.at)}">${escape(time(v.at))}</time><p class="timeline-body">${escape(v.text)}</p></div>`).join("")}</details>` : "";
    const edit = note && !item.inherited ? `<button type="button" class="timeline-edit btn btn-secondary btn-icon"
      data-edit-note="${Number(item.id)}" title="Исправить заметку" aria-label="Исправить заметку">${window.App.icons.svg("edit")}</button>` : "";
    return `<li class="timeline-entry${note || item.text ? " timeline-entry-note" : ""}" data-entry-id="${Number(item.id)}">
      <div class="timeline-head"><strong>${escape(note ? "Заметка" : item.title)}</strong>
      ${item.inherited ? '<span class="timeline-origin">Из плана</span>' : ""}<time datetime="${escape(item.created_at)}">${escape(time(item.created_at))}</time>${edit}</div>
      ${item.text ? `<p class="timeline-body">${escape(item.text)}</p>` : ""}${revisions}${changedFields(item)}
      ${details ? `<p class="timeline-detail">${details}</p>` : ""}
      ${(item.metadata_display || []).map(detail => `<p class="timeline-detail">${escape(detail)}</p>`).join("")}</li>`;
  }

  function renderForm(view) {
    const box = element("timelineInput"), submit = element("timelineSubmit");
    box.value = view.edit ? view.edit.text : view.draft.text;
    box.disabled = view.saving;
    box.setAttribute("aria-label", view.edit ? "Исправить заметку" : "Добавить заметку");
    submit.textContent = view.edit ? "Сохранить" : "Добавить";
    submit.disabled = view.saving || Boolean(view.edit?.conflict) || !box.value.trim();
    element("timelineCancel").hidden = !view.edit || view.saving;
  }

  async function load(view, earlier = false) {
    const pane = element("timelineScroll"), list = element("timelineEntries"), more = element("timelineEarlier");
    const token = ++view.loadToken;
    more.disabled = true;
    const path = view.path + "/timeline" + (earlier ? "?before=" + view.before : "");
    const data = await core.requestJson(path, {headers:core.authHeaders()});
    if (current !== view || token !== view.loadToken) return;
    const first = earlier && list.firstElementChild;
    const offset = first ? first.getBoundingClientRect().top : 0;
    if (!earlier) { list.replaceChildren(); view.entries.clear(); }
    for (const item of data.items) view.entries.set(item.id, item);
    list.insertAdjacentHTML(earlier ? "afterbegin" : "beforeend", data.items.map(entry).join(""));
    element("activityModalSubtitle").textContent = data.summary;
    element("timelineEmpty").textContent = "Здесь пока нет записей.";
    element("timelineEmpty").hidden = view.entries.size > 0;
    view.before = data.next_before;
    more.hidden = !view.before;
    more.disabled = false;
    if (view.edit?.conflict) {
      const updated = view.entries.get(view.edit.id);
      if (updated) {
        view.edit.revision = updated.versions.length;
        view.edit.conflict = false;
        element("timelineError").textContent = "Сверьте вашу правку с обновлённой заметкой.";
        list.querySelector(`[data-entry-id="${updated.id}"]`)?.scrollIntoView({block:"nearest"});
      } else {
        element("timelineError").textContent = "Нажмите «Показать раньше», чтобы сверить заметку.";
      }
      renderForm(view);
    }
    syncCount(view, data.note_count);
    element("timelineForm").hidden = false;
    if (!view.edit) {
      if (first) pane.scrollTop += first.getBoundingClientRect().top - offset;
      else pane.scrollTop = pane.scrollHeight;
    }
  }

  function showError(view, error, prefix = "") {
    if (view !== current) return;
    if (!view.entries.size) element("timelineEmpty").hidden = true;
    const message = typeof error.detail === "string" ? error.detail : String(error.message || error);
    element("timelineError").textContent = prefix + message;
    element("timelineRetry").hidden = false;
  }

  async function open(kind, id) {
    const userKey = key(kind, id);
    if (!drafts.has(userKey)) drafts.set(userKey, {text:"", requestId:null});
    const view = {kind, id, key:userKey, path:`/api/v1/activity/${kind}/${id}`, draft:drafts.get(userKey),
      edit:null, entries:new Map(), loadToken:0, saving:false, before:null};
    current = view;
    element("cardTimeline").hidden = false;
    element("activityList").hidden = true;
    element("timelineEntries").replaceChildren();
    for (const id of ["timelineEarlier","timelineForm","timelineRetry"]) element(id).hidden = true;
    element("timelineEmpty").textContent = "Загрузка…";
    element("timelineEmpty").hidden = false;
    element("timelineError").textContent = "";
    renderForm(view);
    try { await load(view); }
    catch (error) {
      if (current === view && error.status === 404) return false;
      showError(view, error);
    }
    return true;
  }

  function close() {
    current = null;
    element("cardTimeline").hidden = true;
    element("activityList").hidden = false;
  }

  async function save(event) {
    event.preventDefault();
    const view = current;
    if (!view || view.saving || view.edit?.conflict) return;
    const edit = view.edit, draft = view.draft;
    const text = element("timelineInput").value.trim();
    if (!text) return;
    if (!edit && !draft.requestId) draft.requestId = crypto.randomUUID();
    const path = view.path + "/notes" + (edit ? "/" + edit.id : "");
    const body = edit ? {revision:edit.revision, text} : {request_id:draft.requestId, text};
    view.saving = true;
    renderForm(view);
    element("timelineError").textContent = "";
    element("timelineRetry").hidden = true;
    let saved = false;
    try {
      await core.requestJson(path, {method:edit ? "PATCH" : "POST", headers:core.authHeaders(), body:JSON.stringify(body)});
      saved = true;
      if (!edit && draft.requestId === body.request_id) { draft.text = ""; draft.requestId = null; }
      if (current !== view) {
        if (current?.key === view.key) {
          const active = current;
          renderForm(active);
          await load(active).catch(error => showError(active, error));
        }
        return;
      }
      view.edit = null;
      await load(view);
    } catch (error) {
      if (!saved && edit && error.status === 409) edit.conflict = true;
      showError(view, error, saved ? "Заметка сохранена. " : "");
    }
    finally {
      view.saving = false;
      if (current === view) { renderForm(view); element("timelineInput").focus({preventScroll:true}); }
    }
  }

  function bind() {
    const box = element("timelineInput");
    element("timelineForm").addEventListener("submit", save);
    box.addEventListener("input", () => {
      if (!current) return;
      if (current.edit) current.edit.text = box.value;
      else { current.draft.text = box.value; current.draft.requestId = null; }
      element("timelineSubmit").disabled = !box.value.trim() || current.saving || Boolean(current.edit?.conflict);
    });
    box.addEventListener("keydown", event => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") { event.preventDefault(); element("timelineForm").requestSubmit(); }
    });
    element("timelineEntries").addEventListener("click", event => {
      const button = event.target.closest("[data-edit-note]");
      const item = current?.entries.get(Number(button?.dataset.editNote));
      if (!button || !item || current.saving) return;
      current.edit = {id:item.id, revision:item.versions.length, text:item.text};
      renderForm(current); box.focus();
    });
    element("timelineCancel").onclick = () => {
      current.edit = null;
      element("timelineError").textContent = "";
      element("timelineRetry").hidden = true;
      renderForm(current);
      box.focus();
    };
    element("timelineEarlier").onclick = () => { const view = current; load(view,true).catch(error => showError(view,error)); };
    element("timelineRetry").onclick = () => {
      const view = current;
      element("timelineError").textContent = "";
      element("timelineRetry").hidden = true;
      load(view).catch(error => showError(view,error));
    };
  }

  window.App.cardTimeline = {supports:kind => Object.hasOwn(labels,kind), open, close, bind, countButton};
})();
