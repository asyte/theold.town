// The public map uses MapLibre's cluster index and native buttons for the
// points in view. Keep the same button across redraws so it can retain focus.
const container = document.querySelector(".photo-map [data-map]");
const template = document.getElementById("photo-marker");
const popup = document.querySelector(".photo-popup");
const labels = popup.dataset;
const link = popup.querySelector("a");
const next = popup.querySelector(".photo-popup__next");
const results = document.getElementById("search-results");

function fitSearch(map, maplibregl) {
  const center = JSON.parse(results.dataset.center);
  const bounds = new maplibregl.LngLatBounds();
  if (center) bounds.extend(center);
  // Keep distant text hits from pulling the map away from an address.
  const group = center ? "nearby" : "text";
  const rows = results.querySelectorAll(`[data-group="${group}"] [data-point]`);
  const limit = center ? Number(results.dataset.nearest) : rows.length;
  for (const row of Array.from(rows).slice(0, limit)) {
    bounds.extend(JSON.parse(row.dataset.point));
  }
  if (!bounds.isEmpty()) {
    map.fitBounds(bounds, { padding: 40, maxZoom: map.getMaxZoom(), animate: false });
  }
}

function dateLabel(photo) {
  const precision = photo.date_precision;
  if (!photo.date_start || precision === "unknown") return labels.unknown;
  function format(date) {
    if (precision === "decade") return labels.decade.replace("{year}", date.slice(0, 3) + "0");
    return date.slice(0, { day: 10, month: 7, year: 4 }[precision]);
  }
  const start = format(photo.date_start);
  const end = format(photo.date_end);
  const date = start === end ? start : labels.range.replace("{start}", start).replace("{end}", end);
  return photo.date_is_estimate ? labels.estimate.replace("{date}", date) : date;
}

function fillLink(anchor, photo) {
  const image = anchor.querySelector("img");
  anchor.href = photo.photo_url + labels.preview;
  image.hidden = !photo.thumbnail_url;
  if (photo.thumbnail_url) image.src = photo.thumbnail_url;
  else image.removeAttribute("src");
  anchor.querySelector(".photo-title").textContent = photo.title || labels.untitled;
  anchor.querySelector(".photo-date").textContent = dateLabel(photo);
  anchor.querySelector(".photo-subject").textContent =
    popup.getAttribute("data-subject-" + photo.subject_status) || "";
}

function showPhotoList(map, features) {
  const panel = document.getElementById("photos-in-view");
  const list = panel.querySelector("ul");
  const item = panel.querySelector("template").content.firstElementChild;
  const count = panel.querySelector("[role=status]");
  const toggle = document.querySelector(".map-toggle");
  const layout = toggle.closest(".map-layout");
  toggle.addEventListener("click", () => layout.classList.toggle("show-list"));
  document.querySelector('.site-nav a[href$="#map"]').addEventListener("click", () => {
    layout.classList.remove("show-list");
  });

  // Use each subject, even when it is inside a cluster whose centre lies
  // outside the viewport. Keep existing links in place across map movements.
  const rows = new Map();
  const ranks = new Map();
  if (results) {
    for (const row of results.querySelectorAll("[data-photo-id]")) {
      const id = row.dataset.photoId;
      if (!ranks.has(id)) ranks.set(id, ranks.size);
    }
    const rank = feature => ranks.get(feature.properties.id) ?? ranks.size;
    features = [...features].sort((a, b) => rank(a) - rank(b));
  }
  function updateList() {
    const { clientWidth, clientHeight } = container;
    const visible = new Set();
    let previous = null;
    for (const { geometry, properties } of features) {
      const { x, y } = map.project(geometry.coordinates);
      if (x < 0 || y < 0 || x > clientWidth || y > clientHeight) continue;
      const id = properties.id;
      visible.add(id);
      if (!rows.has(id)) {
        const row = item.cloneNode(true);
        fillLink(row.querySelector("a"), properties);
        if (ranks.has(id)) {
          const title = row.querySelector(".photo-title");
          const mark = document.createElement("mark");
          mark.textContent = title.textContent;
          title.replaceChildren(mark);
        }
        if (previous) previous.after(row);
        else list.prepend(row);
        rows.set(id, row);
      }
      previous = rows.get(id);
    }
    for (const [id, row] of rows) {
      if (!visible.has(id)) {
        row.remove();
        rows.delete(id);
      }
    }
    const label = `(${visible.size})`;
    if (count.textContent !== label) count.textContent = label;
    panel.querySelector("p").hidden = visible.size > 0;
    list.hidden = visible.size === 0;
  }
  updateList();
  map.on("moveend", updateList);
  map.on("resize", updateList);
  panel.hidden = toggle.hidden = false;
}

function positionCard(button) {
  // Prefer the space above the marker, keeping the card inside a phone map.
  const bounds = container.getBoundingClientRect();
  const pin = button.getBoundingClientRect();
  const left = pin.left + pin.width / 2 - bounds.left - popup.offsetWidth / 2;
  const above = pin.top - bounds.top - popup.offsetHeight - 8;
  const top = above >= 4 ? above : pin.bottom - bounds.top + 8;
  popup.style.left = Math.max(4, Math.min(left, bounds.width - popup.offsetWidth - 4)) + "px";
  popup.style.top = Math.min(top, bounds.height - popup.offsetHeight - 4) + "px";
}

function openCard(button, photos) {
  // MapLibre suppresses mouse-down focus. Reset the dialog's return target
  // even when clicking directly from one marker to another.
  popup.close();
  button.focus({ preventScroll: true });
  let index = 0;
  next.hidden = photos.length === 1;
  next.onclick = () => {
    index = (index + 1) % photos.length;
    fillLink(link, photos[index].properties);
    positionCard(button);
    link.focus({ preventScroll: true });
  };
  fillLink(link, photos[0].properties);
  popup.show();
  positionCard(button);
}

popup.querySelector(".photo-popup__close").addEventListener("click", () => popup.close());
popup.addEventListener("keydown", event => {
  if (event.key === "Escape") popup.close();
});
popup.addEventListener("focusout", event => {
  if (!popup.contains(event.relatedTarget)) popup.close();
});

container.addEventListener("map:ready", ({ detail: { map, maplibregl } }) => {
  if (results) fitSearch(map, maplibregl);
  const maxZoom = map.getMaxZoom();
  map.addSource("photos", {
    type: "geojson",
    data: labels.feed,
    cluster: true,
    clusterMaxZoom: maxZoom,
    maxzoom: maxZoom + 1,
  });
  // A layer keeps the source tiles loaded. The buttons supply the visuals.
  map.addLayer({
    id: "photos",
    type: "circle",
    source: "photos",
    paint: { "circle-opacity": 0 },
  });
  const source = map.getSource("photos");
  // A failed URL emits a source error without rejecting getData().
  const feedError = document.getElementById("photo-feed-error");
  function showFeedError() {
    feedError.hidden = false;
  }
  source.once("error", showFeedError);
  source.getData().then(data => {
    source.off("error", showFeedError);
    feedError.hidden = true;
    showPhotoList(map, data.features);
  });
  map.on("movestart", () => popup.close());
  map.on("click", event => {
    if (!event.originalEvent.target.closest(".photo-marker")) popup.close();
  });

  function addMarker(feature, atLimit) {
    const props = feature.properties;
    const point = feature.geometry.coordinates;
    const button = template.content.firstElementChild.cloneNode(true);
    if (props.cluster) {
      button.classList.add("photo-marker--cluster");
      button.textContent = props.point_count;
      const label = atLimit ? labels.group : labels.zoom;
      button.setAttribute("aria-label", label.replace("{count}", props.point_count));
      if (!atLimit) button.removeAttribute("aria-haspopup");
      button.addEventListener("click", async () => {
        if (atLimit) {
          // Coincident subjects may never separate, even at maximum zoom.
          const photos = await source.getClusterLeaves(props.cluster_id, props.point_count, 0);
          if (button.isConnected) openCard(button, photos);
        } else {
          const zoom = await source.getClusterExpansionZoom(props.cluster_id);
          if (!button.isConnected) return;
          map.getCanvas().focus({ preventScroll: true });
          map.easeTo({ center: point, zoom: Math.min(zoom, maxZoom) });
        }
      });
    } else {
      const title = props.title || labels.untitled;
      button.classList.toggle("photo-marker--ar", props.ar_ready);
      button.setAttribute("aria-label", props.ar_ready
        ? labels.ar.replace("{title}", () => title) : title);
      button.addEventListener("click", () => openCard(button, [feature]));
    }
    return new maplibregl.Marker({ element: button }).setLngLat(point).addTo(map);
  }

  const markers = new Map();
  map.on("idle", () => {
    const visible = new Set();
    const atLimit = map.getZoom() >= maxZoom;
    const { clientWidth, clientHeight } = container;
    for (const feature of map.querySourceFeatures("photos")) {
      const { x, y } = map.project(feature.geometry.coordinates);
      if (x < 0 || y < 0 || x > clientWidth || y > clientHeight) continue;
      const props = feature.properties;
      const key = props.cluster ? props.cluster_id + ":" + atLimit : props.id;
      // Tile buffers may include the same feature more than once.
      visible.add(key);
      if (!markers.has(key)) markers.set(key, addMarker(feature, atLimit));
    }
    for (const [key, marker] of markers) {
      if (!visible.has(key)) {
        marker.remove();
        markers.delete(key);
      }
    }
  });
});
