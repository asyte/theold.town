// Read headers locally. Never decode a scan onto a canvas or change its bytes.
"use strict";

async function dimensions(file) {
  const read = async (offset, size) =>
    new DataView(await file.slice(offset, offset + size).arrayBuffer());
  const header = await read(0, 32);
  const magic = header.getUint32(0);
  if (magic === 0x89504e47) { // PNG IHDR
    return [header.getUint32(16), header.getUint32(20)];
  }
  if (magic === 0x52494646 && header.getUint32(8) === 0x57454250) { // RIFF WEBP
    switch (header.getUint32(12)) {
      case 0x56503820: // VP8
        return [header.getUint16(26, true) & 16383, header.getUint16(28, true) & 16383];
      case 0x5650384c: { // VP8L
        const bits = header.getUint32(21, true);
        return [1 + (bits & 16383), 1 + ((bits >>> 14) & 16383)];
      }
      case 0x56503858: // VP8X, two 24-bit lengths
        const length = (at) => header.getUint16(at, true) + 65536 * header.getUint8(at + 2);
        return [1 + length(24), 1 + length(27)];
    }
  }
  if (header.getUint16(0) === 0xffd8) { // JPEG, skip EXIF and other segments
    let offset = 2;
    for (let i = 0; i < 512 && offset < file.size; i++) {
      const segment = await read(offset, 9);
      if (segment.getUint8(0) !== 0xff) break;
      const marker = segment.getUint8(1);
      if (marker === 0xff) {
        offset++;
        continue;
      }
      if (marker === 0xda || marker === 0xd9) break;
      if (marker >= 0xc0 && marker <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(marker)) {
        return [segment.getUint16(7), segment.getUint16(5)];
      }
      offset += 2 + segment.getUint16(2);
    }
  }
  if ([0x49492a00, 0x4d4d002a, 0x49492b00, 0x4d4d002b].includes(magic)) {
    // TIFF's first image directory can be at the end of a very large scan.
    const le = header.getUint8(0) === 0x49;
    const big = header.getUint16(2, le) === 43;
    const offset = big ? Number(header.getBigUint64(8, le)) : header.getUint32(4, le);
    const directory = await read(offset, 65536);
    const count = big ? Number(directory.getBigUint64(0, le)) : directory.getUint16(0, le);
    const size = [];
    for (let i = 0; i < count; i++) {
      const entry = big ? 8 + 20 * i : 2 + 12 * i;
      const tag = directory.getUint16(entry, le);
      if (tag !== 256 && tag !== 257) continue;
      const value = entry + (big ? 12 : 8);
      const type = directory.getUint16(entry + 2, le);
      size[tag - 256] = type === 3 ? directory.getUint16(value, le) :
        type === 16 ? Number(directory.getBigUint64(value, le)) : directory.getUint32(value, le);
      if (size[0] && size[1]) return size;
    }
  }
  if (header.getUint32(4) === 0x66747970) { // HEIF image spatial extents, including tiles
    const meta = await read(0, 256 * 1024);
    let largest = [0, 0];
    for (let i = 4; i + 16 <= meta.byteLength; i++) {
      if (meta.getUint32(i) !== 0x69737065 || meta.getUint32(i - 4) !== 20) continue;
      const width = meta.getUint32(i + 8), height = meta.getUint32(i + 12);
      if (width * height > largest[0] * largest[1]) largest = [width, height];
    }
    if (largest[0]) return largest;
  }
  return null;
}

function setUpUpload(form) {
  const input = form.elements.image;
  const button = form.querySelector("button");
  const warning = document.getElementById("resize-warning");
  const error = document.getElementById("upload-error");
  const status = document.getElementById("upload-status");
  const text = form.dataset;
  const edge = Number(text.edge);
  const { made_by_project: project, rights_status: rights, license } = form.elements;
  const options = project ? Array.from(license.options) : [];
  const allowed = project ? license.dataset.allowed.split(" ") : [];

  function showRights() {
    if (!rights) return;
    const own = project?.checked;
    rights.closest(".form__field").hidden = !!own;
    rights.disabled = !!own;
    rights.required = !own;
    const licensed = own || rights.value === "creative_commons";
    license.closest(".form__field").hidden = !licensed;
    license.disabled = !licensed;
    license.required = licensed;
    if (project) {
      const value = license.value;
      license.replaceChildren(...(own ? options.filter(o => allowed.includes(o.value)) : options));
      license.value = own && !allowed.includes(value) ? license.dataset.default : value;
      if (own) license.setAttribute("aria-describedby", "made-by-project-hint");
      else license.removeAttribute("aria-describedby");
    }
  }
  project?.addEventListener("change", () => {
    showRights();
    license.value = project.checked ? license.dataset.default : "";
  });
  rights?.addEventListener("change", showRights);
  showRights();

  input.addEventListener("change", async () => {
    const file = input.files[0];
    button.disabled = true;
    warning.textContent = error.textContent = "";
    if (!file) return;
    if (file.size > Number(text.maxBytes)) {
      error.textContent = text.tooLarge;
      return;
    }
    const size = await dimensions(file).catch(() => null);
    if (file !== input.files[0]) return;
    if (!size) {
      warning.textContent = text.unknown;
    } else if (Math.max(...size) > edge) {
      warning.textContent = text.resize.replaceAll("%(width)s", size[0])
        .replaceAll("%(height)s", size[1]).replaceAll("%(limit)s", edge);
    }
    button.disabled = false;
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (button.disabled) return;
    const fields = new FormData(form);
    const url = new URL(form.action);
    url.searchParams.set("municipality", fields.get("municipality"));
    // Keep credits out of URLs and send the scan unchanged.
    const details = new URLSearchParams();
    for (const key of ["credit", "label", "capture_date", "made_by_project", "rights_status", "license"]) {
      if (fields.has(key)) details.set(key, fields.get(key));
    }
    for (const control of form.elements) control.disabled = true;
    status.textContent = text.busy;
    error.textContent = "";
    try {
      const response = await fetch(url, {
        method: "POST",
        headers: {
          "Accept": "application/json",
          "Content-Type": "application/octet-stream",
          "X-CSRF-Token": fields.get("csrf_token"),
          "X-Sharing-Confirmed": fields.get("confirmed") || "",
          "X-Version-Details": details.toString(),
        },
        body: fields.get("image"),
      });
      if (response.redirected) {
        location.assign(response.url);
        return;
      }
      if (response.status === 201) {
        location.assign(response.headers.get("Location"));
        return;
      }
      const message = await response.json();
      error.textContent = typeof message === "string" ? message : text.failed;
    } catch {
      error.textContent = text.failed;
    }
    status.textContent = "";
    for (const control of form.elements) control.disabled = false;
    showRights();
    error.focus();
  });
}

const uploadForm = document.getElementById("photo-upload");
if (uploadForm) setUpUpload(uploadForm);
