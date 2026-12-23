// The admin panel shell (app/templates/admin/base.html).
"use strict";

document.addEventListener("DOMContentLoaded", () => {
  const menu = document.getElementById("municipality-switcher");
  if (menu) setupMunicipalityMenu(menu);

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

function setupMunicipalityMenu(menu) {
  const badge = document.querySelector('[aria-controls="municipality-switcher"]');
  const items = Array.from(menu.querySelectorAll('[role="menuitemradio"]'));

  function open(item) {
    menu.hidden = false;
    badge.setAttribute("aria-expanded", "true");
    item.focus();
  }

  function close() {
    menu.hidden = true;
    badge.setAttribute("aria-expanded", "false");
    badge.focus({ preventScroll: true });
  }

  badge.addEventListener("click", () => open(menu.querySelector('[aria-checked="true"]')));
  badge.addEventListener("keydown", event => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    open(event.key === "ArrowDown" ? items[0] : items.at(-1));
  });

  document.addEventListener("pointerdown", event => {
    if (!menu.hidden && !menu.contains(event.target)) close();
  });

  menu.addEventListener("keydown", event => {
    const index = items.indexOf(document.activeElement);
    switch (event.key) {
      case "Escape":
        event.preventDefault();
        close();
        return;
      case "Tab":
        // Let the browser continue from the badge in either direction.
        close();
        return;
      case "Home": items[0].focus(); break;
      case "End": items.at(-1).focus(); break;
      case "ArrowDown": items[(index + 1) % items.length].focus(); break;
      case "ArrowUp": items.at(index - 1).focus(); break;
      default:
        // Enter and Space submit the focused choice through the form.
        if (event.key.length !== 1 || event.key === " " || event.ctrlKey || event.altKey || event.metaKey) return;
        const ordered = items.slice(index + 1).concat(items.slice(0, index + 1));
        ordered.find(item => item.textContent.toLowerCase().startsWith(event.key.toLowerCase()))?.focus();
    }
    event.preventDefault();
  });
}
