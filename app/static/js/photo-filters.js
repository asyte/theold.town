"use strict";

const filters = document.getElementById("photo-filters");
const trigger = document.querySelector('[aria-controls="photo-filters"]');

trigger.addEventListener("click", () => {
  // Start with the server-rendered values, even after dismissing unsaved edits.
  filters.querySelector("form").reset();
  filters.showModal();
});

// A search field can otherwise consume Escape to clear its text.
filters.querySelector('input[type="search"]').addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !event.isComposing) {
    event.preventDefault();
    filters.close();
  }
});
