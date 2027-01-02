// The form is the source of truth, even when there are no tiles.
const form = document.getElementById("placement");
const field = name => form.elements.namedItem(name);
const same = field("same_as_camera");
const container = form.querySelector("[data-map]");
const advanced = form.querySelector("details");
advanced.addEventListener("invalid", () => { advanced.open = true; }, true);
let redraw = () => {};
let suggestPoint = () => {};

const revision = field("placement_revision");
const status = form.querySelector("[data-save-status]");
const error = form.querySelector("[data-save-error]");
const retry = form.querySelector("[data-retry]");
const latest = form.querySelector("[data-latest]");
const queue = [];
let timer;
let editing = false;
let sending = false;
let unavailable = false;

function warn(event) {
  event.preventDefault();
  event.returnValue = true;
}

function pending() {
  if (!revision || unavailable) return;
  clearTimeout(timer);
  editing = true;
  window.addEventListener("beforeunload", warn);
  if (status.textContent !== status.dataset.saving) status.textContent = status.dataset.saving;
  error.replaceChildren();
  retry.hidden = latest.hidden = true;
}

function save() {
  if (!revision || unavailable) return;
  pending();
  if (!form.checkValidity()) {
    status.textContent = "";
    error.textContent = form.querySelector(":invalid").validationMessage;
    return;
  }
  editing = false;
  queue.push(new URLSearchParams(new FormData(form)));
  if (!sending) sendChanges();
}

// Capture each completed edit immediately, but use the previous response's
// revision when sending it. Never write a response back over the live fields.
async function sendChanges() {
  sending = true;
  try {
    while (queue.length) {
      const body = queue.shift();
      body.set("placement_revision", revision.value);
      const response = await fetch(form.action, {
        method: "POST", body, redirect: "error", headers: { Accept: "application/json" },
      });
      if (response.status === 404 || response.status === 409) {
        queue.length = 0;
        status.textContent = "";
        unavailable = response.status === 404;
        if (unavailable) {
          clearTimeout(timer);
          for (const button of form.querySelectorAll('button[type="submit"]')) button.hidden = true;
        }
        error.textContent = unavailable ? error.dataset.unavailable : error.dataset.conflict;
        latest.hidden = unavailable;
        return;
      }
      const result = await response.json();
      if (response.status === 422) {
        if (queue.length || editing) continue;
        status.textContent = "";
        for (const [name, message] of Object.entries(result.errors)) {
          if (advanced.contains(field(name))) advanced.open = true;
          const link = document.createElement("a");
          link.href = "#" + field(name).id;
          link.textContent = message;
          error.append(link, " ");
        }
        return;
      }
      if (!response.ok || !result.revision) throw new Error();
      revision.value = result.revision;
    }
    if (!editing) {
      // A successful correction also resolves errors from a manual submission.
      document.querySelector(".error-summary")?.remove();
      for (const input of form.querySelectorAll('[aria-invalid="true"]')) {
        input.removeAttribute("aria-invalid");
        const wrapper = input.closest(".form__field");
        wrapper.classList.remove("form__field--error");
        wrapper.querySelector(".field-error").remove();
        const hint = wrapper.querySelector(".form__hint");
        if (hint) input.setAttribute("aria-describedby", hint.id);
        else input.removeAttribute("aria-describedby");
      }
      status.textContent = status.dataset.saved;
      window.removeEventListener("beforeunload", warn);
    }
  } catch {
    // Retry from the current form, including any changes made during the request.
    queue.length = 0;
    status.textContent = "";
    error.textContent = error.dataset.failed;
    retry.hidden = false;
  } finally {
    sending = false;
  }
}

retry?.addEventListener("click", save);
form.addEventListener("submit", event => {
  if (unavailable) {
    event.preventDefault();
    return;
  }
  // A native submission must not race a save with the same revision.
  if (sending) {
    event.preventDefault();
    if (editing) save();
    return;
  }
  clearTimeout(timer);
  window.removeEventListener("beforeunload", warn);
});

function point(name) {
  const lat = field(name + "_lat").valueAsNumber;
  const lng = field(name + "_lng").valueAsNumber;
  return Math.abs(lat) <= 90 && Math.abs(lng) <= 180 ? [lng, lat] : null;
}

function copyCamera() {
  for (const axis of ["lat", "lng"]) {
    field("viewing_spot_" + axis).value = field("camera_" + axis).value;
  }
}

function setPoint(name, position) {
  if (name === "viewing_spot" || (name === "camera" && !position)) same.checked = false;
  field(name + "_lat").value = position ? position.lat.toFixed(7) : "";
  field(name + "_lng").value = position ? position.wrap().lng.toFixed(7) : "";
  if (name === "camera" && same.checked) copyCamera();
  redraw();
}

form.addEventListener("input", ({ target }) => {
  if (!target.name) return;
  if (target.name.startsWith("viewing_spot_")) same.checked = false;
  if (same.checked && target === same) copyCamera();
  if (same.checked && target.name.startsWith("camera_")) {
    if (point("camera")) copyCamera();
    if (!field("camera_lat").value && !field("camera_lng").value) same.checked = false;
  }
  redraw();
  if (/^(subject|camera)_/.test(target.name)) suggestPoint();
  if (target.type === "number") {
    pending();
    timer = setTimeout(save, 600);
  } else {
    save();
  }
});

for (const button of form.querySelectorAll("[data-clear]")) {
  button.hidden = false;
  button.addEventListener("click", () => {
    setPoint(button.dataset.clear, null);
    suggestPoint();
    save();
  });
}

const radians = Math.PI / 180;
const normalize = angle => ((angle % 360) + 360) % 360;

container?.addEventListener("map:ready", ({ detail: { map, maplibregl } }) => {
  // Keep compass angles true on the flat map. Allow overzoom for close points.
  map.setMaxPitch(0);
  map.setMaxZoom(20);
  const tools = form.querySelectorAll("[data-place]");
  const prompt = form.querySelector("[data-prompt]");
  let active;
  function choose(name) {
    active = name;
    for (const button of tools) {
      button.setAttribute("aria-pressed", String(name === button.dataset.place));
    }
    map.getCanvas().style.cursor = active ? "crosshair" : "";
    prompt.textContent = prompt.getAttribute("data-" + (name || "idle").replace("_", "-"));
  }
  suggestPoint = () => {
    if (!point("subject")) choose("subject");
    else if (!point("camera")) choose("camera");
    else choose(null);
  };
  for (const button of tools) {
    const name = button.dataset.place;
    button.addEventListener("click", () => choose(active === name ? null : name));
  }
  map.on("click", event => {
    if (!active || event.originalEvent.target.closest(".maplibregl-marker")) return;
    setPoint(active, event.lngLat);
    suggestPoint();
    save();
  });
  suggestPoint();

  const markers = new Map();
  function marker(name, position, drag) {
    let pin = markers.get(name);
    if (!position) {
      pin?.remove();
      markers.delete(name);
      return;
    }
    if (!pin) {
      const element = document.createElement("div");
      element.className = "placement-pin point-key--" + name;
      element.dataset.pin = name;
      element.setAttribute("aria-hidden", "true");
      pin = new maplibregl.Marker({ element, draggable: true })
        .setLngLat(position).addTo(map);
      pin.on("dragstart", pending);
      pin.on("drag", () => drag(pin.getLngLat()));
      pin.on("dragend", () => {
        redraw();
        save();
      });
      markers.set(name, pin);
    } else {
      pin.setLngLat(position);
    }
  }

  const detailZoom = 15.7;
  const cone = document.getElementById("cone").content.firstElementChild.cloneNode(true);
  const zoomHint = form.querySelector("[data-cone-zoom]");
  // Store reach in zoom-16 pixels so the cone covers the same ground at every zoom.
  const zoomScale = () => 2 ** (map.getZoom() - 16);
  let reach = 120;

  function direction(position) {
    const origin = map.project(point("camera"));
    const { x, y } = map.project(position);
    return Math.atan2(x - origin.x, origin.y - y) / radians + map.getBearing();
  }
  function turn(position) {
    const distance = map.project(point("camera")).dist(map.project(position));
    reach = Math.max(120, distance / zoomScale());
    field("bearing").value = Math.round(normalize(direction(position))) % 360;
    drawOverlays();
  }
  function resize(position) {
    const bearing = normalize(field("bearing").valueAsNumber || 0);
    const difference = normalize(direction(position) - bearing + 180) - 180;
    field("field_of_view").value = Math.min(120, Math.max(10, Math.round(2 * difference)));
    drawOverlays();
  }

  function drawOverlays() {
    const camera = point("camera");
    const wide = map.getZoom() < detailZoom;
    for (const name of ["camera", "viewing_spot"]) {
      const pin = markers.get(name);
      if (pin) pin.getElement().hidden = wide;
    }
    zoomHint.hidden = !wide || (!camera && !markers.has("viewing_spot"));
    if (!camera || wide) {
      if (!camera) reach = 120;
      cone.remove();
      marker("bearing", null);
      marker("width", null);
      return;
    }
    if (!cone.isConnected) markers.get("camera").getElement().append(cone);
    const origin = map.project(camera);
    const bearing = normalize(field("bearing").valueAsNumber || 0);
    const width = field("field_of_view").valueAsNumber || 60;
    const preview = !field("bearing").value || !field("field_of_view").value;
    const rotation = bearing - map.getBearing();
    const half = Math.max(10, Math.min(120, width)) / 2;
    const x = 80 * Math.sin(half * radians);
    const y = -80 * Math.cos(half * radians);
    cone.querySelector("path").setAttribute("d", `M0 0 L${-x} ${y} A80 80 0 0 1 ${x} ${y} Z`);
    const scale = reach / 120 * zoomScale();
    cone.style.transform = `rotate(${rotation}deg) scale(${scale})`;
    cone.classList.toggle("is-preview", preview);

    function handle(angle, radius) {
      return map.unproject([origin.x + radius * Math.sin(angle * radians),
                            origin.y - radius * Math.cos(angle * radians)]);
    }
    marker("bearing", handle(rotation, 120 * scale), turn);
    marker("width", handle(rotation + half, 80 * scale), resize);
  }

  redraw = () => {
    for (const button of tools) {
      const name = button.dataset.place;
      const position = name === "viewing_spot" && same.checked ? null : point(name);
      marker(name, position, value => setPoint(name, value));
    }
    drawOverlays();
  };
  map.on("move", drawOverlays);
  form.querySelector("[data-tools]").hidden = false;
  form.querySelector("[data-help]").hidden = false;
  form.querySelector("[data-map-wait]").hidden = true;
  redraw();
});
