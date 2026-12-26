// The form is the source of truth, even when there are no tiles.
const form = document.getElementById("placement");
const field = name => form.elements.namedItem(name);
const same = field("same_as_camera");
const container = form.querySelector("[data-map]");
let redraw = () => {};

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
  if (target.name.startsWith("viewing_spot_")) same.checked = false;
  if (same.checked && target === same) copyCamera();
  if (same.checked && target.name.startsWith("camera_")) {
    if (point("camera")) copyCamera();
    if (!field("camera_lat").value && !field("camera_lng").value) same.checked = false;
  }
  redraw();
});

for (const button of form.querySelectorAll("[data-clear]")) {
  button.hidden = false;
  button.addEventListener("click", () => setPoint(button.dataset.clear, null));
}

const radians = Math.PI / 180;
const normalize = angle => ((angle % 360) + 360) % 360;

container?.addEventListener("map:ready", ({ detail: { map, maplibregl } }) => {
  // Keep compass angles true on the flat map. Allow overzoom for close points.
  map.setMaxPitch(0);
  map.setMaxZoom(20);
  const tools = form.querySelectorAll("[data-place]");
  let active;
  function choose(name) {
    active = name;
    for (const button of tools) {
      button.setAttribute("aria-pressed", String(name === button.dataset.place));
    }
    map.getCanvas().style.cursor = active ? "crosshair" : "";
  }
  for (const button of tools) {
    const name = button.dataset.place;
    button.addEventListener("click", () => choose(active === name ? null : name));
  }
  map.on("click", event => {
    if (!active || event.originalEvent.target.closest(".maplibregl-marker")) return;
    setPoint(active, event.lngLat);
    choose(null);
  });
  choose(null);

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
      pin.on("drag", () => drag(pin.getLngLat()));
      pin.on("dragend", redraw);
      markers.set(name, pin);
    } else {
      pin.setLngLat(position);
    }
  }

  const detailZoom = 15.7;
  const cone = document.getElementById("cone").content.firstElementChild.cloneNode(true);
  const info = form.querySelector("[data-cone-info]");
  const zoomHint = info.querySelector("[data-cone-zoom]");
  const previewHint = info.querySelector("[data-preview]");
  const angles = info.querySelector("[data-angles]");
  function direction(position) {
    const origin = map.project(point("camera"));
    const { x, y } = map.project(position);
    return Math.atan2(x - origin.x, origin.y - y) / radians + map.getBearing();
  }
  function turn(position) {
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
    info.hidden = !camera && !(wide && markers.has("viewing_spot"));
    zoomHint.hidden = !wide;
    angles.hidden = wide;
    if (!camera || wide) {
      cone.remove();
      previewHint.hidden = true;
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
    // Keep the cone at its full editing size from zoom 16 onward.
    const scale = Math.min(1, 2 ** (map.getZoom() - 16));
    cone.style.transform = `rotate(${rotation}deg) scale(${scale})`;
    cone.classList.toggle("is-preview", preview);
    previewHint.hidden = !preview;
    angles.textContent = angles.dataset.format
      .replace("{bearing}", Number(bearing.toFixed(2)) % 360).replace("{width}", width);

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
