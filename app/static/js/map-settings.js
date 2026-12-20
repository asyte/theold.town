// The drawing tools of a municipality's map settings page
// (app/templates/admin/municipality_map.html, app/admin/map_settings.py).
//
// The form works without this script: the tile areas are GeoJSON in a text box,
// the default view three numbers. This script adds, once the map has loaded
// (map.js's "map:ready"):
//   - Terra Draw (app/static/vendor/terra-draw-*, scripts/mapvendor.py) with the
//     tile areas in it: "Draw an area" adds one, "Change an area" selects one to
//     reshape or move, and "Delete the selected area" (or the Delete key) removes
//     it. Every change is written back to the text box as a MultiPolygon, and an
//     edit of the text box redraws the map.
//   - The estimated size of the tiles, as app/tiles/estimate.py works it out:
//     keep the two in step.
//   - "Use the map's view", which copies the map's centre and zoom into the fields;
//     and the saved default view, drawn as a dashed frame.
//
// Terra Draw edits polygons without holes, so an area with holes is edited as its
// outer ring. Until something changes, the text box keeps the areas as the page
// gave them, so saving without a change changes nothing.

const DECIMALS = 6;
const CONTEXT_MAX_ZOOM = 9; // app/tiles/estimate.py
const CONTEXT_MARGIN_DEGREES = 0.5;
const AVERAGE_CONTEXT_TILE_BYTES = 55_000;
const AVERAGE_DETAIL_TILE_BYTES = 5_000;
const MAX_LATITUDE = 85.0511;
const MAX_VIEW_ZOOM = 15; // VIEW_MAX_ZOOM, app/places/boundary.py
const AREA_COLOUR = "#1d5f8a"; // .map-legend__key--areas in base.css
const VIEW_COLOUR = "#2b2b2b"; // .map-legend__key--view

function round(value) {
  const scale = 10 ** DECIMALS;
  return Math.round(value * scale) / scale;
}

function validRing(ring) {
  if (!Array.isArray(ring) || ring.length < 4) return false;
  for (const position of ring) {
    if (!Array.isArray(position)) return false;
    const [lng, lat] = position;
    if (!Number.isFinite(lng) || Math.abs(lng) > 180 || !Number.isFinite(lat) || Math.abs(lat) > 90) return false;
  }
  const last = ring[ring.length - 1];
  return ring[0][0] === last[0] && ring[0][1] === last[1];
}

// A blank field clears the map. Reject a malformed paste as a whole so it
// cannot replace the previous drawing with only part of a MultiPolygon.
function outerRings(text) {
  if (!text.trim()) return [];
  let geometry;
  try {
    geometry = JSON.parse(text);
  } catch {
    return null;
  }
  if (!geometry || !Array.isArray(geometry.coordinates)) return null;
  const polygons = geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates;
  if (geometry.type !== "Polygon" && geometry.type !== "MultiPolygon") return null;
  if (!polygons.length) return null;
  for (const polygon of polygons) {
    if (!Array.isArray(polygon) || !polygon.length || !polygon.every(validRing)) return null;
  }
  return polygons.map((polygon) => polygon[0]);
}

// The estimate, as in app/tiles/estimate.py.

function tileX(longitude, zoom) {
  const count = 2 ** zoom;
  return Math.min(count - 1, Math.max(0, Math.floor(((longitude + 180) / 360) * count)));
}

function tileY(latitude, zoom) {
  const count = 2 ** zoom;
  const clamped = Math.max(Math.min(latitude, MAX_LATITUDE), -MAX_LATITUDE);
  const sin = Math.sin((clamped * Math.PI) / 180);
  const y = 0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI);
  return Math.min(count - 1, Math.max(0, Math.floor(y * count)));
}

function tileCount(west, south, east, north, minZoom, maxZoom) {
  let tiles = 0;
  for (let zoom = minZoom; zoom <= maxZoom; zoom++) {
    tiles += (tileX(east, zoom) - tileX(west, zoom) + 1) * (tileY(south, zoom) - tileY(north, zoom) + 1);
  }
  return tiles;
}

function estimateBytes(rings, maxZoom) {
  const [[west, south], [east, north]] = bounds(rings);
  const context = tileCount(
    Math.max(-180, west - CONTEXT_MARGIN_DEGREES),
    Math.max(-90, south - CONTEXT_MARGIN_DEGREES),
    Math.min(180, east + CONTEXT_MARGIN_DEGREES),
    Math.min(90, north + CONTEXT_MARGIN_DEGREES),
    0, Math.min(CONTEXT_MAX_ZOOM, maxZoom),
  );
  let detail = 0;
  for (const ring of rings) {
    const [[left, bottom], [right, top]] = bounds([ring]);
    detail += tileCount(left, bottom, right, top, CONTEXT_MAX_ZOOM + 1, maxZoom);
  }
  return context * AVERAGE_CONTEXT_TILE_BYTES + detail * AVERAGE_DETAIL_TILE_BYTES;
}

function bounds(rings) {
  let west = 180, south = 90, east = -180, north = -90;
  for (const ring of rings) {
    for (const [lng, lat] of ring) {
      west = Math.min(west, lng);
      east = Math.max(east, lng);
      south = Math.min(south, lat);
      north = Math.max(north, lat);
    }
  }
  return [[west, south], [east, north]];
}

function drawSavedView(map, text) {
  if (!text) return;
  map.addSource("saved-view", { type: "geojson", data: JSON.parse(text) });
  map.addLayer({
    id: "saved-view-line",
    type: "line",
    source: "saved-view",
    paint: { "line-color": VIEW_COLOUR, "line-width": 2, "line-dasharray": [3, 2] },
  });
}

async function setUp(container, map) {
  const data = container.dataset;
  const module = await import(data.terraDraw);
  const { TerraDraw, TerraDrawMapLibreGLAdapter, TerraDrawPolygonMode, TerraDrawSelectMode } = module;
  const field = document.getElementById("tile-areas");
  const estimate = document.querySelector("[data-estimate]");
  const tools = document.querySelector("[data-draw-tools]");
  const modeButtons = tools.querySelectorAll("[data-mode]");
  const deleteButton = tools.querySelector("[data-delete]");
  const language = document.documentElement.lang || undefined;
  const megabytes = new Intl.NumberFormat(language, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const maxZoom = Number(data.maxZoom);

  drawSavedView(map, data.savedView);

  const draw = new TerraDraw({
    adapter: new TerraDrawMapLibreGLAdapter({ map }),
    modes: [
      new TerraDrawPolygonMode({
        styles: { fillColor: AREA_COLOUR, fillOpacity: 0.15, outlineColor: AREA_COLOUR, outlineWidth: 2 },
      }),
      new TerraDrawSelectMode({
        flags: {
          polygon: {
            feature: {
              draggable: true,
              coordinates: { midpoints: true, draggable: true, deletable: true },
            },
          },
        },
        styles: { selectedPolygonColor: AREA_COLOUR, selectedPolygonOutlineColor: AREA_COLOUR },
      }),
    ],
  });
  draw.start();

  let loading = false;
  // Selection also fires change events for properties and handles. Compare only
  // completed outer rings, since the original field can contain holes and more digits.
  let lastDrawing = "";
  // Rings Terra Draw refused to load (it checks shapes): kept as they are, so a
  // change elsewhere does not drop them.
  let kept = [];

  function showEstimate(rings) {
    if (rings === null) {
      estimate.textContent = estimate.dataset.invalid;
      field.setAttribute("aria-invalid", "true");
      field.setAttribute("aria-errormessage", estimate.id);
      return;
    }
    if (field.hasAttribute("aria-errormessage")) {
      field.removeAttribute("aria-invalid");
      field.removeAttribute("aria-errormessage");
    }
    if (rings.length === 0) {
      estimate.textContent = estimate.dataset.empty;
      return;
    }
    const size = megabytes.format(estimateBytes(rings, maxZoom) / 1e6);
    estimate.textContent = estimate.dataset.template.replace("{size}", size);
  }

  function load(text) {
    const rings = outerRings(text);
    showEstimate(rings);
    if (rings === null) return [];
    const features = rings.map((ring) => ({
      id: draw.getFeatureId(),
      type: "Feature",
      geometry: { type: "Polygon", coordinates: [ring.map(([lng, lat]) => [round(lng), round(lat)])] },
      properties: { mode: "polygon" },
    }));
    loading = true;
    try {
      draw.clear();
      const results = draw.addFeatures(features);
      kept = features.filter((_feature, index) => !results[index]?.valid).map((feature) => feature.geometry.coordinates[0]);
      lastDrawing = serialize(drawnRings());
      deleteButton.disabled = true;
    } finally {
      loading = false;
    }
    return rings;
  }

  function drawnRings() {
    const drawn = draw
      .getSnapshot()
      .filter((feature) => feature.geometry.type === "Polygon" && feature.properties.mode === "polygon" && !feature.properties.currentlyDrawing)
      .map((feature) => feature.geometry.coordinates[0].map(([lng, lat]) => [round(lng), round(lat)]));
    return [...kept, ...drawn];
  }

  function serialize(rings) {
    return rings.length ? JSON.stringify({ type: "MultiPolygon", coordinates: rings.map((ring) => [ring]) }) : "";
  }

  function save() {
    if (loading) return;
    const rings = drawnRings();
    const current = serialize(rings);
    if (current === lastDrawing) return;
    lastDrawing = current;
    field.value = current;
    showEstimate(rings);
  }

  function setMode(mode) {
    draw.setMode(mode);
    for (const button of modeButtons) {
      button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
    }
    deleteButton.disabled = true;
  }

  draw.on("change", (_ids, type) => {
    if (type !== "styling") save();
  });
  draw.on("finish", save);
  draw.on("select", () => { deleteButton.disabled = false; });
  draw.on("deselect", () => { deleteButton.disabled = true; });

  for (const button of modeButtons) {
    button.addEventListener("click", () => {
      setMode(button.getAttribute("aria-pressed") === "true" ? "static" : button.dataset.mode);
    });
  }
  deleteButton.addEventListener("click", () => {
    const selected = draw.getSnapshot().filter((feature) => feature.properties.selected);
    for (const feature of selected) draw.deselectFeature(feature.id);
    draw.removeFeatures(selected.map((feature) => feature.id));
    save();
  });
  field.addEventListener("change", () => load(field.value));
  map.getContainer().addEventListener("keydown", (event) => {
    if (event.key === "Escape" && draw.getMode() === "polygon") setMode("static");
  });

  const rings = load(field.value);
  if (!data.savedView && rings.length) map.fitBounds(bounds(rings), { padding: 32, animate: false });

  const useView = document.querySelector("[data-use-view]");
  useView.addEventListener("click", () => {
    const centre = map.getCenter();
    document.getElementById("latitude").value = round(centre.lat).toFixed(DECIMALS);
    document.getElementById("longitude").value = round(centre.lng).toFixed(DECIMALS);
    document.getElementById("zoom").value = String(Math.min(MAX_VIEW_ZOOM, Math.max(0, Math.round(map.getZoom()))));
  });

  tools.hidden = false;
  document.querySelector("[data-draw-help]").hidden = false;
  document.querySelector("[data-use-view-wrap]").hidden = false;
  container.dataset.drawReady = "true";
}

for (const container of document.querySelectorAll("[data-map-settings]")) {
  const element = container.querySelector("[data-map]");
  element.addEventListener("map:ready", (event) => {
    setUp(container, event.detail.map).catch((error) => {
      container.dataset.drawError = String(error?.message ?? error);
    });
  });
}
