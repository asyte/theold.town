// Keep native GET navigation, including back/forward and the no-script list.
const form = document.querySelector(".date-filters");
const start = form.elements.namedItem("from");
const end = form.elements.namedItem("to");
const undated = form.querySelector('input[type="checkbox"]');

function checkRange() {
  end.min = start.validity.valid && start.value ? start.value : "1";
  if (end.hasAttribute("aria-invalid") && !end.validity.rangeUnderflow) {
    form.querySelector("#year-error").remove();
    end.removeAttribute("aria-invalid");
    end.removeAttribute("aria-describedby");
  }
}
start.addEventListener("input", checkRange);
end.addEventListener("input", checkRange);
checkRange();

// The hidden input supplies 0 for an unchecked checkbox without JavaScript.
// Leave defaults and blank years out of shared URLs.
form.addEventListener("formdata", ({ formData }) => {
  if (!start.value) formData.delete("from");
  if (!end.value) formData.delete("to");
  if (undated.checked) formData.delete("undated");
});

// A decade replaces the years but keeps the current checkbox choice.
undated.addEventListener("change", () => {
  for (const chip of form.querySelectorAll(".decades a")) {
    const url = new URL(chip.href);
    if (undated.checked) url.searchParams.delete("undated");
    else url.searchParams.set("undated", "0");
    chip.href = url;
  }
});
