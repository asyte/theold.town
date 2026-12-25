// Place suggestions while typing, on the "new municipality" search step
// (app/templates/admin/municipality_find.html). The page works without this
// script: the Search button lists the same places.
//
// For the United States only, it asks this site's own search (/places/search,
// the local Census list) as the admin types, and shows the places under the field
// as an ARIA combobox: up and down arrows move through them, Enter or a click picks
// one, Escape closes the list. Picking opens the form for that place. Nothing is
// sent to any other site; for other countries the Search button is used.
"use strict";

const DELAY_MS = 200;
const MIN_LENGTH = 2;

function setUp(container) {
  const input = container.querySelector("input");
  const status = container.querySelector("[data-place-search-status]");
  const country = document.getElementById("country");
  const list = document.createElement("ul");
  list.id = `${input.id}-suggestions`;
  list.className = "place-search__list";
  list.setAttribute("role", "listbox");
  list.setAttribute("aria-label", container.dataset.listLabel);
  list.hidden = true;
  container.append(list);
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", list.id);
  input.setAttribute("aria-expanded", "false");

  let results = [];
  let active = -1;
  let timer = 0;
  let request = null;

  const isUS = () => !country || country.value === "US";

  function close() {
    window.clearTimeout(timer);
    request?.abort();
    request = null;
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    active = -1;
  }

  // Escape and blur keep completed results for ArrowDown. Edits invalidate them.
  function resetSearch() {
    close();
    results = [];
    list.replaceChildren();
    status.textContent = "";
  }

  function highlight(index) {
    active = index;
    for (const [i, option] of Array.from(list.children).entries()) {
      option.setAttribute("aria-selected", String(i === active));
      if (i === active) option.scrollIntoView({ block: "nearest" });
    }
    if (active >= 0) input.setAttribute("aria-activedescendant", list.children[active].id);
    else input.removeAttribute("aria-activedescendant");
  }

  function pick(index) {
    const chosen = results[index];
    if (chosen) window.location.assign(container.dataset.pick + encodeURIComponent(chosen.id));
  }

  function show(found) {
    results = found;
    list.replaceChildren(
      ...found.map((place, index) => {
        const option = document.createElement("li");
        option.id = `${list.id}-${index}`;
        option.setAttribute("role", "option");
        option.setAttribute("aria-selected", "false");
        option.textContent = place.label;
        // Keep focus on the field so blur doesn't hide the option before click.
        option.addEventListener("mousedown", (event) => {
          if (event.button === 0) event.preventDefault();
        });
        option.addEventListener("click", () => pick(index));
        return option;
      }),
    );
    active = -1;
    input.removeAttribute("aria-activedescendant");
    list.hidden = found.length === 0;
    input.setAttribute("aria-expanded", String(!list.hidden));
    status.textContent = found.length ? container.dataset.found : container.dataset.none;
  }

  async function suggest() {
    const text = input.value.trim();
    if (!isUS() || text.length < MIN_LENGTH) return;
    request = new AbortController();
    const { signal } = request;
    const url = `${container.dataset.placeSearch}?q=${encodeURIComponent(text)}`;
    try {
      const response = await fetch(url, {
        headers: { Accept: "application/json" },
        signal,
      });
      if (!response.ok) return;
      const data = await response.json();
      if (!signal.aborted) show(data.results);
    } catch {
      if (!signal.aborted) close();
    }
  }

  input.addEventListener("input", () => {
    resetSearch();
    timer = window.setTimeout(suggest, DELAY_MS);
  });
  input.addEventListener("keydown", (event) => {
    if (list.hidden) {
      if (event.key === "ArrowDown" && results.length) {
        list.hidden = false;
        input.setAttribute("aria-expanded", "true");
        highlight(0);
        event.preventDefault();
      }
      return;
    }
    if (event.key === "ArrowDown") {
      highlight((active + 1) % results.length);
    } else if (event.key === "ArrowUp") {
      highlight(active <= 0 ? results.length - 1 : active - 1);
    } else if (event.key === "Enter" && active >= 0) {
      pick(active);
    } else if (event.key === "Escape") {
      close();
    } else {
      return;
    }
    event.preventDefault();
  });
  input.addEventListener("blur", close);
  country?.addEventListener("change", resetSearch);
}

for (const container of document.querySelectorAll("[data-place-search]")) setUp(container);
