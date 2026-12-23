"use strict";

const filters = document.getElementById("photo-filters");
const trigger = document.querySelector('[aria-controls="photo-filters"]');
const statuses = filters.querySelector(".photo-statuses");
const all = statuses.querySelector("[data-all]");
const boxes = Array.from(statuses.querySelectorAll('input[name="status"]'));

function syncAllStatuses() {
  const count = boxes.filter(box => box.checked).length;
  all.checked = count === boxes.length;
  all.indeterminate = count > 0 && !all.checked;
}

statuses.addEventListener("change", event => {
  if (event.target === all) {
    for (const box of boxes) box.checked = all.checked;
  }
  syncAllStatuses();
});

trigger.addEventListener("click", () => {
  // Start with the server-rendered values, even after dismissing unsaved edits.
  filters.querySelector("form").reset();
  syncAllStatuses();
  filters.showModal();
});

// A search field can otherwise consume Escape to clear its text.
filters.querySelector('input[type="search"]').addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !event.isComposing) {
    event.preventDefault();
    filters.close();
  }
});
