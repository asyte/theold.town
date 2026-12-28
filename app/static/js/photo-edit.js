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

  // Ordinary saves use the native form. Multipart requests need the CSRF header.
  if (!field("edit_revision")) return;
  document.getElementById("attachments").hidden = false;
  const documents = field("documents");
  documents.addEventListener("change", () => documents.setCustomValidity(""));
  form.addEventListener("submit", async event => {
    const files = Array.from(documents.files);
    if (!files.length) return;
    event.preventDefault();
    const bytes = files.reduce((total, file) => total + file.size, 0);
    if (files.length > 10 || files.some(file => !file.size) || bytes > Number(documents.dataset.limit)) {
      documents.closest("details").open = true;
      documents.setCustomValidity(documents.dataset.error);
      documents.reportValidity();
      return;
    }
    // Disabled controls are omitted from FormData. Freeze the draft only after
    // capturing it, and keep it frozen until the replacement page takes over.
    const body = new FormData(form);
    const controls = Array.from(form.elements).filter(control => !control.disabled);
    for (const control of controls) control.disabled = true;
    const error = document.getElementById("save-error");
    error.textContent = "";
    try {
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
      } else if (response.ok) {
        location.assign((await response.json()).location);
      } else {
        throw new Error();
      }
    } catch {
      for (const control of controls) control.disabled = false;
      error.textContent = form.dataset.failed;
      error.scrollIntoView();
    }
  });
}
startEditor();
