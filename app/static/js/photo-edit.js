"use strict";

function startEditor() {
  const form = document.getElementById("photo-edit");
  const field = name => form.elements.namedItem(name);
  const token = field("csrf_token").value;
  function showFields() {
    document.getElementById("known-date").hidden = field("date_mode").value === "unknown";
    document.getElementById("range-end").hidden = field("date_mode").value !== "range";
    document.getElementById("new-source").hidden = field("source").value !== "new";
    document.getElementById("cc-license").hidden = field("rights_status").value !== "creative_commons";
    for (const hint of form.querySelectorAll("[data-basis]")) {
      hint.hidden = hint.dataset.basis !== field("basis").value;
    }
  }
  showFields();
  form.addEventListener("change", showFields);

  const preview = document.getElementById("preview");
  const output = document.getElementById("rendered-text");
  let timer, controller;
  function schedulePreview() {
    clearTimeout(timer);
    controller?.abort();
    if (!preview.open) return;
    const request = new AbortController();
    controller = request;
    timer = setTimeout(async () => {
      try {
        const response = await fetch(preview.dataset.url, {
          method: "POST", redirect: "error", signal: request.signal,
          body: new URLSearchParams({csrf_token: token, text: field("text").value}),
        });
        if (!response.ok) throw new Error();
        // The server returns only the allowlisted Markdown fragment.
        const html = await response.text();
        if (!request.signal.aborted) output.innerHTML = html;
      } catch {
        if (!request.signal.aborted) output.textContent = preview.dataset.error;
      }
    }, 300);
  }
  preview.addEventListener("toggle", schedulePreview);
  field("text").addEventListener("input", schedulePreview);

  if (!field("edit_revision")) return;
  document.getElementById("attachments").hidden = false;
  document.getElementById("autosave-help").hidden = false;
  const documents = field("documents");
  const grantDate = field("granted_on");
  const revision = field("edit_revision");
  const status = form.querySelector("[data-save-status]");
  const error = document.getElementById("save-error");
  const retry = form.querySelector("[data-retry]");
  const latest = form.querySelector("[data-latest]");
  const unsaved = form.querySelector("[data-unsaved]");
  const apply = form.querySelector("[data-apply]");
  const explicit = ["documents", "remove_document", "municipality_id"];
  let pending = Boolean(document.querySelector(".error-summary"));
  let saving = null;
  let manual = false;
  let uncertain = null;
  let delay;

  function showStatus(saved = false) {
    const files = documents.files.length || form.querySelector("[name=remove_document]:checked");
    const transfer = field("municipality_id") &&
      field("municipality_id").value !== field("original_municipality_id").value;
    apply.hidden = !latest.hidden || !(files || transfer);
    if (!apply.hidden) {
      apply.textContent = transfer ? (files ? apply.dataset.both : apply.dataset.transfer) : apply.dataset.documents;
    }
    const dirty = pending || saving || manual || files || transfer || uncertain || !latest.hidden;
    unsaved.hidden = !dirty;
    if (dirty) {
      window.addEventListener("beforeunload", warn);
    } else {
      window.removeEventListener("beforeunload", warn);
    }
    if (saved && !dirty) {
      status.textContent = status.dataset.saved;
    } else {
      status.textContent = manual || (saving && !pending) ? status.dataset.saving : "";
    }
  }
  showStatus();

  function clearErrors() {
    error.replaceChildren();
    retry.hidden = true;
    document.querySelector(".error-summary")?.remove();
    for (const input of form.querySelectorAll('[aria-invalid="true"]')) {
      input.removeAttribute("aria-invalid");
      const wrapper = input.closest(".form__field");
      wrapper.classList.remove("form__field--error");
      wrapper.querySelector(".field-error")?.remove();
      const hint = wrapper.querySelector(".form__hint");
      if (hint) input.setAttribute("aria-describedby", hint.id);
      else input.removeAttribute("aria-describedby");
    }
  }

  function invalid(errors) {
    error.textContent = error.dataset.invalid;
    for (const [name, message] of Object.entries(errors)) {
      const input = field(name);
      input.closest(".photo-section").open = true;
      const link = document.createElement("a");
      link.href = "#" + input.id;
      link.textContent = message;
      error.append(" ", link);
      const detail = document.createElement("p");
      detail.className = "field-error";
      detail.id = input.id + "-error";
      detail.textContent = message;
      input.before(detail);
      input.closest(".form__field").classList.add("form__field--error");
      input.setAttribute("aria-invalid", "true");
      input.setAttribute("aria-describedby", [input.getAttribute("aria-describedby"), detail.id].filter(Boolean).join(" "));
    }
  }

  function metadata() {
    const body = new FormData(form);
    for (const name of explicit) body.delete(name);
    for (const doc of form.querySelectorAll("[name=remove_document]")) {
      body.append("existing_document", doc.value);
    }
    return body;
  }

  async function send(body) {
    const response = await fetch(form.action + "/autosave", {
      method: "POST", redirect: "error", body,
      headers: {"X-CSRF-Token": token, Accept: "application/json"},
    });
    const result = await response.json();
    if (response.status === 409 && !result.source) {
      error.textContent = error.dataset.conflict;
      latest.hidden = false;
      return false;
    }
    if (response.status === 409 || response.status === 422) {
      // A source created by autosave wasn't in the original list of choices.
      if (result.source) {
        const [id, label] = result.source;
        const picker = field("source");
        if (!Array.from(picker.options).some(option => option.value === id)) {
          picker.add(new Option(label, id), picker.options.length - 1);
        }
      }
      if (!pending && !manual) invalid(result.errors);
      return false;
    }
    if (!response.ok || !result.revision) throw new Error();
    revision.value = result.revision;
    return true;
  }

  // A lost response can mean the transaction committed. Check the last
  // snapshot without writing it over newer input or another editor's work.
  async function recover() {
    if (!uncertain) return true;
    uncertain.set("verify", "1");
    if (!await send(uncertain)) return false;
    uncertain = null;
    return true;
  }

  async function saveMetadata(body) {
    if (!await recover()) return false;
    body.set("edit_revision", revision.value);
    uncertain = body;
    const ok = await send(body);
    uncertain = null;
    return ok;
  }

  async function autosave() {
    delay = undefined;
    if (saving || manual || !latest.hidden) return;
    clearErrors();
    // A partially entered native date serializes as an empty string too.
    if (grantDate.validity.badInput) {
      invalid({granted_on: grantDate.validationMessage});
      showStatus();
      return;
    }
    pending = false;
    saving = saveMetadata(metadata());
    showStatus();
    let saved = false;
    try {
      saved = await saving;
    } catch {
      if (!manual && !pending) {
        error.textContent = form.dataset.failed;
        retry.hidden = false;
      }
    } finally {
      saving = null;
    }
    if (manual) return;
    if (pending && latest.hidden) {
      if (delay === undefined) autosave();
      return;
    }
    pending = !saved;
    showStatus(saved);
  }

  form.addEventListener("input", event => {
    document.querySelector(".flash--success")?.remove();
    if (explicit.includes(event.target.name)) {
      showStatus();
      return;
    }
    if (!latest.hidden) return;
    clearTimeout(delay);
    pending = true;
    showStatus();
    const completed = event.target.matches("select, [type=checkbox]");
    delay = setTimeout(autosave, completed ? 0 : 600);
  });
  retry.addEventListener("click", () => {
    clearTimeout(delay);
    autosave();
  });
  // An implicit Enter in a text field must not transfer a draft or remove files.
  form.addEventListener("keydown", event => {
    if (event.key === "Enter" && event.target.matches("input:not([type=file])") && !event.isComposing) {
      event.preventDefault();
    }
  });

  documents.addEventListener("change", () => documents.setCustomValidity(""));
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (manual || apply.hidden || !latest.hidden) return;
    if (grantDate.validity.badInput) {
      grantDate.closest("details").open = true;
      grantDate.reportValidity();
      return;
    }
    const files = Array.from(documents.files);
    const bytes = files.reduce((total, file) => total + file.size, 0);
    if (files.length > 10 || files.some(file => !file.size) || bytes > Number(documents.dataset.limit)) {
      documents.closest("details").open = true;
      documents.setCustomValidity(documents.dataset.error);
      documents.reportValidity();
      return;
    }
    clearTimeout(delay);
    manual = true;
    clearErrors();
    // Freeze only an explicit submission, after capturing the current controls.
    const body = new FormData(form);
    const controls = Array.from(form.elements).filter(control => !control.disabled);
    for (const control of controls) control.disabled = true;
    showStatus();
    try {
      await saving?.catch(() => {});
      if (latest.hidden && await recover()) {
        body.set("edit_revision", revision.value);
        const response = await fetch(form.action, {
          method: "POST", redirect: "error", body,
          headers: {"X-CSRF-Token": token, Accept: "application/json"},
        });
        if (response.status === 422 || response.status === 409) {
          const page = new DOMParser().parseFromString(await response.text(), "text/html");
          const main = page.getElementById("main");
          main.querySelector("#documents").files = documents.files;
          document.getElementById("main").replaceWith(main);
          startEditor();
          main.querySelector("[data-focus-on-load]").focus();
          return;
        }
        if (!response.ok) throw new Error();
        const {location: path} = await response.json();
        window.removeEventListener("beforeunload", warn);
        location.assign(path);
        return;
      }
    } catch {
      error.textContent = form.dataset.failed;
    }
    manual = false;
    pending = true;
    for (const control of controls) control.disabled = false;
    showStatus();
  });
}

function warn(event) {
  event.preventDefault();
  event.returnValue = true;
}

startEditor();
