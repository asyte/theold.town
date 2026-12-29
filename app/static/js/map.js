// Maps drawn with MapLibre GL JS from the self-hosted basemap
// (app/templates/components/map.html). Everything is loaded from this site or its
// storage: the library and its worker (app/static/vendor/), the style, fonts and
// sprites (app/static/map/), and the tiles (a PMTiles file, read with range
// requests). Nothing comes from a third party.
//
// Each element with data-map gets a map. Its data attributes say where things are:
//   data-maplibre  the MapLibre module (a static_url, so it is cached by version)
//   data-style     the style (app/static/map/style.json)
//   data-tiles     the PMTiles file, omitted for an outline without a basemap
//   data-locale    MapLibre's interface strings, translated (JSON)
//   data-bounds    optional limits on the map centre, with data-min-zoom
//   data-outline   optional: a GeoJSON Polygon or MultiPolygon to draw; the map
//                  opens fitted to it, unless data-fit is "false"
// When the map has loaded, the element gets data-map-ready="true" and a "map:ready"
// event whose detail holds the map and the MapLibre module, for the page's own
// script (drawing tools). If it fails, data-map-error holds the reason (and the
// page's text explains the map).

// The style's source URL until the page sets it (scripts/mapvendor.py).
const SOURCE_PLACEHOLDER = "pmtiles://set-by-the-page";

function sameOrigin(path) {
  // Style URLs keep their {fontstack} and {range} templates, which new URL()
  // would percent-encode: only prefix the origin.
  return path.startsWith("/") ? window.location.origin + path : path;
}

async function loadStyle(url, tilesUrl) {
  if (!tilesUrl) return { version: 8, sources: {}, layers: [] };
  const response = await fetch(url);
  if (!response.ok) throw new Error(`style: ${response.status}`);
  // The vendored style uses name:en with local-name fallbacks.
  const language = document.documentElement.lang.split("-")[0];
  const style = language && language !== "en"
    ? JSON.parse(await response.text(), (_, value) => (
        value === "name:en" ? "name:" + language : value
      ))
    : await response.json();
  style.glyphs = sameOrigin(style.glyphs);
  style.sprite = sameOrigin(style.sprite);
  const tiles = new URL(tilesUrl, window.location.href).href;
  for (const source of Object.values(style.sources)) {
    if (source.url === SOURCE_PLACEHOLDER) source.url = `pmtiles://${tiles}`;
  }
  return style;
}

const OUTLINE_COLOUR = "#7a3a12"; // --color-link in base.css

function outlineBounds(geometry) {
  const polygons = geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates;
  let west = 180, south = 90, east = -180, north = -90;
  let wrappedWest = 360, wrappedEast = 0;
  for (const polygon of polygons) {
    for (const [lng, lat] of polygon[0]) {
      west = Math.min(west, lng);
      east = Math.max(east, lng);
      // Parts on opposite sides of the date line can be neighbours.
      const wrapped = lng < 0 ? lng + 360 : lng;
      wrappedWest = Math.min(wrappedWest, wrapped);
      wrappedEast = Math.max(wrappedEast, wrapped);
      south = Math.min(south, lat);
      north = Math.max(north, lat);
    }
  }
  if (wrappedEast - wrappedWest < east - west && east - west > 180) {
    return [[wrappedWest, south], [wrappedEast, north]];
  }
  return [[west, south], [east, north]];
}

function drawOutline(map, geometry) {
  map.addSource("outline", { type: "geojson", data: geometry });
  map.addLayer({
    id: "outline-fill",
    type: "fill",
    source: "outline",
    paint: { "fill-color": OUTLINE_COLOUR, "fill-opacity": 0.12 },
  });
  map.addLayer({
    id: "outline-line",
    type: "line",
    source: "outline",
    paint: { "line-color": OUTLINE_COLOUR, "line-width": 2.5 },
  });
}

function mapLimits(data, maplibregl) {
  const maxZoom = 15;
  if (!data.bounds) return { maxZoom };

  // MapLibre's maxBounds constrains the whole viewport and can change the
  // opening zoom on wide screens. Limit just the centre to the extracted region,
  // allowing the saved centre even when it sits outside the tile areas.
  const [west, south, east, north] = JSON.parse(data.bounds);
  const minZoom = Number(data.minZoom);
  const clamp = (low, high) => value => Math.max(low, Math.min(value, high));
  const longitude = clamp(Math.min(west, data.lng), Math.max(east, data.lng));
  const latitude = clamp(Math.min(south, data.lat), Math.max(north, data.lat));
  const zoomLevel = clamp(minZoom, maxZoom);
  return {
    minZoom, maxZoom,
    transformConstrain(center, zoom) {
      return {
        center: new maplibregl.LngLat(longitude(center.lng), latitude(center.lat)),
        zoom: zoomLevel(zoom),
      };
    },
  };
}

async function showMap(element) {
  const data = element.dataset;
  const module = await import(data.maplibre);
  const maplibregl = module.default ?? module;
  if (data.tiles && !showMap.protocol) {
    // pmtiles.js (loaded before this script) reads the archive with range requests.
    showMap.protocol = new window.pmtiles.Protocol();
    maplibregl.addProtocol("pmtiles", showMap.protocol.tile);
  }
  const outline = data.outline ? JSON.parse(data.outline) : null;
  const fit = outline && data.fit !== "false";
  const map = new maplibregl.Map({
    container: element,
    style: await loadStyle(data.style, data.tiles),
    ...(fit
      ? { bounds: outlineBounds(outline), fitBoundsOptions: { padding: 32 } }
      : { center: [Number(data.lng ?? 0), Number(data.lat ?? 20)], zoom: Number(data.zoom ?? 1) }),
    ...mapLimits(data, maplibregl),
    // Keyboard navigation is on by default. MapLibre follows the browser's
    // reduced-motion preference for zoom and pan when reduceMotion is unset.
    attributionControl: { compact: false },
    locale: data.locale ? JSON.parse(data.locale) : {},
  });
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }));
  map.on("load", () => {
    if (outline) drawOutline(map, outline);
    element.dataset.mapReady = "true";
    element.dispatchEvent(new CustomEvent("map:ready", { detail: { map, maplibregl } }));
  });
  map.on("error", (event) => {
    element.dataset.mapError = String(event.error?.message ?? event.error ?? "error");
  });
}

for (const element of document.querySelectorAll("[data-map]")) {
  showMap(element).catch((error) => {
    element.dataset.mapError = String(error?.message ?? error);
  });
}
