// Maps drawn with MapLibre GL JS from the self-hosted basemap
// (app/templates/components/map.html). Everything is loaded from this site or its
// storage: the library and its worker (app/static/vendor/), the style, fonts and
// sprites (app/static/map/), and the tiles (a PMTiles file, read with range
// requests). Nothing comes from a third party.
//
// Each element with data-map gets a map. Its data attributes say where things are:
//   data-maplibre  the MapLibre module (a static_url, so it is cached by version)
//   data-style     the style (app/static/map/style.json)
//   data-tiles     the PMTiles file
//   data-locale    MapLibre's interface strings, translated (JSON)
// When the map has loaded, the element gets data-map-ready="true"; if it fails,
// data-map-error holds the reason (and the page's text explains the map).

// The style's source URL until the page sets it (scripts/mapvendor.py).
const SOURCE_PLACEHOLDER = "pmtiles://set-by-the-page";

function sameOrigin(path) {
  // Style URLs keep their {fontstack} and {range} templates, which new URL()
  // would percent-encode: only prefix the origin.
  return path.startsWith("/") ? window.location.origin + path : path;
}

async function loadStyle(url, tilesUrl) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`style: ${response.status}`);
  const style = await response.json();
  style.glyphs = sameOrigin(style.glyphs);
  style.sprite = sameOrigin(style.sprite);
  const tiles = new URL(tilesUrl, window.location.href).href;
  for (const source of Object.values(style.sources)) {
    if (source.url === SOURCE_PLACEHOLDER) source.url = `pmtiles://${tiles}`;
  }
  return style;
}

async function showMap(element) {
  const data = element.dataset;
  const module = await import(data.maplibre);
  const maplibregl = module.default ?? module;
  if (!showMap.protocol) {
    // pmtiles.js (loaded before this script) reads the archive with range requests.
    showMap.protocol = new window.pmtiles.Protocol();
    maplibregl.addProtocol("pmtiles", showMap.protocol.tile);
  }
  const map = new maplibregl.Map({
    container: element,
    style: await loadStyle(data.style, data.tiles),
    center: [Number(data.lng ?? 0), Number(data.lat ?? 20)],
    zoom: Number(data.zoom ?? 1),
    maxZoom: 15,
    attributionControl: { compact: false },
    locale: data.locale ? JSON.parse(data.locale) : {},
  });
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }));
  map.on("load", () => {
    element.dataset.mapReady = "true";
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
