// The admin panel shell (app/templates/admin/base.html). Every page works without
// it; it only helps screen readers notice what changed when a page loads.
"use strict";

document.addEventListener("DOMContentLoaded", () => {
  // Flash messages are in the page from the start, and screen readers announce a
  // live region only when its content changes. Take the messages out and put them
  // back, so the role="status" region announces them.
  for (const region of document.querySelectorAll("[data-announce]")) {
    const messages = Array.from(region.childNodes);
    if (!region.textContent.trim()) continue;
    region.replaceChildren();
    window.setTimeout(() => region.replaceChildren(...messages), 100);
  }

  // A form's error summary: move focus to it, so it is read before anything else.
  const summary = document.querySelector("[data-focus-on-load]");
  if (summary instanceof HTMLElement) summary.focus();
});
