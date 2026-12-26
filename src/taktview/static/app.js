const state = {
  config: null,
  stations: null,
  cameraId: null,
  selectedId: null,
  drawing: false,
  draft: [],
  drag: null,
  image: null,
  authRequired: false,
  token: sessionStorage.getItem("taktview_token") || "",
};

const canvas = document.getElementById("zone-canvas");
const ctx = canvas.getContext("2d");

function $(id) {
  return document.getElementById(id);
}

function setStatus(text) {
  $("editor-status").textContent = text;
}

function csrfToken() {
  const match = document.cookie.split("; ").find((part) => part.startsWith("taktview_csrf="));
  return match ? decodeURIComponent(match.split("=")[1]) : "";
}

function authHeaders(extra) {
  const headers = { ...(extra || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const csrf = csrfToken();
  if (csrf) headers["X-CSRF-Token"] = csrf;
  return headers;
}

async function apiFetch(url, options) {
  const opts = { ...(options || {}) };
  opts.headers = authHeaders(opts.headers);
  const response = await fetch(url, opts);
  if (response.status === 401) {
    state.authRequired = true;
    $("auth-bar").hidden = false;
    $("auth-status").textContent = "API token required.";
    throw new Error("unauthorized");
  }
  return response;
}

async function fetchJson(url, options) {
  const response = await apiFetch(url, options);
  const raw = await response.text();
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const payload = JSON.parse(raw);
      detail = payload.detail || JSON.stringify(payload);
    } catch (_err) {
      detail = raw || response.statusText;
    }
    throw new Error(detail || response.statusText);
  }
  return raw ? JSON.parse(raw) : {};
}

function setAuthPill(required) {
  $("auth-label").textContent = required ? "on" : "off (local)";
  $("auth-bar").hidden = !required || Boolean(state.token);
}

function formatSeconds(value) {
  if (value == null || Number.isNaN(value)) return "—";
  if (value < 90) return `${Math.round(value)}s`;
  return `${(value / 60).toFixed(1)}m`;
}

function stationsForCamera() {
  if (!state.config) return [];
  return state.config.stations.filter((s) => s.camera_id === state.cameraId);
}

function selectedStation() {
  return stationsForCamera().find((s) => s.id === state.selectedId) || null;
}

function fillForm(station) {
  $("zone-name").value = station ? station.name : "";
  $("zone-type").value = station && station.zone_type ? station.zone_type : "workstation";
  $("zone-present").value = station ? station.present_after_s : "";
  $("zone-absent").value = station ? station.absent_after_s : "";
  $("zone-phone").value = station ? station.phone_after_s : "";
  $("zone-idle").value = station ? station.idle_after_s : "";
  $("zone-motion").value = station ? station.motion_threshold : "";
  $("zone-cooldown").value = station ? station.alert_cooldown_s : "";
  $("zone-empty-area").value = station && station.empty_area_threshold != null
    ? station.empty_area_threshold
    : 0.12;
  $("zone-empty-delta").value = station && station.empty_pixel_delta != null
    ? station.empty_pixel_delta
    : 28;
}

function canvasPoint(event) {
  const rect = canvas.getBoundingClientRect();
  const x = (event.clientX - rect.left) / rect.width;
  const y = (event.clientY - rect.top) / rect.height;
  return [Math.min(1, Math.max(0, x)), Math.min(1, Math.max(0, y))];
}

function hitRadiusNorm(event) {
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const touch = event && (event.pointerType === "touch" || event.pointerType === "pen");
  const px = (touch ? 22 : 12) * dpr;
  return Math.max(px / Math.max(rect.width, 1), px / Math.max(rect.height, 1));
}

function hitVertex(point, event) {
  const stations = stationsForCamera();
  const radius = hitRadiusNorm(event);
  for (const station of stations) {
    for (let i = 0; i < station.polygon.length; i += 1) {
      const [x, y] = station.polygon[i];
      const dx = x - point[0];
      const dy = y - point[1];
      if (Math.hypot(dx, dy) < radius) {
        return { station, index: i };
      }
    }
  }
  return null;
}

const STATE_GLYPH = {
  active: "▶ active",
  idle: "❚❚ idle",
  absent: "○ absent",
  phone: "▣ phone",
  intrusion: "⚠ danger",
  danger_zone_intrusion: "⚠ danger",
};

function draw() {
  ctx.fillStyle = "#0f1214";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  if (state.image) {
    ctx.drawImage(state.image, 0, 0, canvas.width, canvas.height);
  }
  for (const station of stationsForCamera()) {
    drawPolygon(
      station.polygon,
      station.id === state.selectedId,
      station.name,
      false,
      station.zone_type,
    );
  }
  if (state.draft.length) {
    drawPolygon(state.draft, true, "new zone", true);
  }
}

function zoneStroke(zoneType, selected) {
  if (zoneType === "danger_zone") return "#c4514a";
  if (zoneType === "dwell_zone") return "#3d9ad1";
  if (zoneType === "stack_light") return "#d0b03a";
  if (zoneType === "empty_zone") return "#7aa36d";
  return selected ? "#d7dee3" : "#6d8ea3";
}

function drawPolygon(polygon, selected, label, draft, zoneType) {
  if (!polygon.length) return;
  ctx.beginPath();
  polygon.forEach(([x, y], idx) => {
    const px = x * canvas.width;
    const py = y * canvas.height;
    if (idx === 0) ctx.moveTo(px, py);
    else ctx.lineTo(px, py);
  });
  if (!draft || polygon.length > 2) ctx.closePath();
  ctx.strokeStyle = selected ? "#d7dee3" : zoneStroke(zoneType, selected);
  ctx.lineWidth = selected ? 2.5 : 1.5;
  ctx.stroke();
  ctx.fillStyle = zoneType === "danger_zone"
    ? "rgba(196, 81, 74, 0.16)"
    : selected
      ? "rgba(109, 142, 163, 0.18)"
      : "rgba(109, 142, 163, 0.08)";
  if (!draft || polygon.length > 2) ctx.fill();
  polygon.forEach(([x, y]) => {
    ctx.fillStyle = "#e6eaed";
    ctx.fillRect(x * canvas.width - 3, y * canvas.height - 3, 6, 6);
  });
  if (label && polygon[0]) {
    ctx.fillStyle = "#e6eaed";
    ctx.font = "14px Liberation Sans, sans-serif";
    ctx.fillText(label, polygon[0][0] * canvas.width + 6, polygon[0][1] * canvas.height - 6);
  }
}

async function loadSnapshot() {
  if (!state.cameraId) return;
  const response = await apiFetch(`/api/cameras/${state.cameraId}/snapshot?t=${Date.now()}`);
  if (!response.ok) {
    setStatus("Waiting for the first camera frame.");
    return;
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const image = new Image();
  image.onload = () => {
    state.image = image;
    URL.revokeObjectURL(url);
    draw();
  };
  image.src = url;
}

function renderStations(payload) {
  const grid = $("station-grid");
  const seen = new Set();
  for (const station of payload.stations) {
    seen.add(station.station_id);
    let card = grid.querySelector(`[data-id="${station.station_id}"]`);
    if (!card) {
      card = document.createElement("article");
      card.className = "station-card";
      card.dataset.id = station.station_id;
      card.innerHTML = `
        <h3></h3>
        <span class="state-pill"></span>
        <p class="meta-line"></p>
      `;
      grid.appendChild(card);
    }
    card.dataset.state = station.state;
    card.querySelector("h3").textContent = station.name;
    card.querySelector(".state-pill").textContent = STATE_GLYPH[station.state] || station.state;
    const takt = station.takt_s == null ? "—" : formatSeconds(station.takt_s);
    const last = station.last_cycle_s == null ? "—" : formatSeconds(station.last_cycle_s);
    let extra = `takt ${takt} · last ${last}`;
    if (station.zone_type === "dwell_zone") {
      extra = `dwell ${formatSeconds(station.dwell_s || 0)}`;
    } else if (station.zone_type === "stack_light") {
      extra = `machine ${station.machine_state || station.state}`;
    } else if (station.zone_type === "empty_zone") {
      const area = station.area_fraction == null ? "—" : `${Math.round(station.area_fraction * 100)}%`;
      extra = `changed ${area} · ref ${station.has_reference ? "yes" : "no"}`;
    }
    card.querySelector(".meta-line").textContent =
      `${station.station_id} · ${station.zone_type || "workstation"} · ${formatSeconds(station.duration_s)} in state · ${extra}`;
  }
  for (const card of [...grid.querySelectorAll(".station-card")]) {
    if (!seen.has(card.dataset.id)) card.remove();
  }
  const totals = payload.summary.totals || {};
  $("kpi-util").textContent = `${totals.utilization_pct ?? 0}%`;
  $("kpi-active").textContent = formatSeconds(totals.active_s || 0);
  $("kpi-absent").textContent = formatSeconds(totals.absent_s || 0);
  $("kpi-idle").textContent = formatSeconds(totals.idle_s || 0);
  $("kpi-phone").textContent = String(totals.phone_events ?? 0);
}

function formatLocalTime(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    timeZoneName: "short",
  }).format(date);
}

function renderEvents(events) {
  const log = $("event-log");
  log.innerHTML = "";
  for (const event of events) {
    const item = document.createElement("li");
    item.innerHTML = `<div class="when"></div><div class="what"></div>`;
    const when = item.querySelector(".when");
    when.textContent = formatLocalTime(event.timestamp);
    when.title = event.timestamp;
    item.querySelector(".what").textContent =
      `${event.station_id} ${event.state} ${event.duration_s.toFixed(1)}s`;
    log.appendChild(item);
  }
}

function parseTime(value) {
  return Date.parse(value);
}

function formatTick(ms, spanMs) {
  const date = new Date(ms);
  const hh = String(date.getUTCHours()).padStart(2, "0");
  const mm = String(date.getUTCMinutes()).padStart(2, "0");
  if (spanMs > 2 * 3600 * 1000) return `${hh}:00`;
  return `${hh}:${mm}`;
}

function renderTimeline(payload) {
  const axis = $("timeline-axis");
  const rows = $("timeline-rows");
  const start = parseTime(payload.window_start);
  const end = parseTime(payload.window_end);
  const span = Math.max(1000, end - start);
  axis.innerHTML = "";
  const tickCount = span > 2 * 3600 * 1000 ? 6 : 5;
  for (let i = 0; i <= tickCount; i += 1) {
    const t = start + (span * i) / tickCount;
    const mark = document.createElement("span");
    mark.style.left = `${(i / tickCount) * 100}%`;
    mark.textContent = formatTick(t, span);
    axis.appendChild(mark);
  }
  rows.innerHTML = "";
  for (const station of payload.stations) {
    const row = document.createElement("div");
    row.className = "timeline-row";
    const name = document.createElement("div");
    name.className = "name";
    name.textContent = station.station_name;
    const track = document.createElement("div");
    track.className = "timeline-track";
    for (const segment of station.segments) {
      const segStart = Math.max(start, parseTime(segment.start));
      const segEnd = Math.min(end, parseTime(segment.end));
      if (segEnd <= segStart) continue;
      const bar = document.createElement("div");
      bar.className = `timeline-seg ${segment.state}`;
      bar.style.left = `${((segStart - start) / span) * 100}%`;
      bar.style.width = `${((segEnd - segStart) / span) * 100}%`;
      bar.tabIndex = 0;
      const tip = `${station.station_name} · ${segment.state}\n${segment.start} → ${segment.end}\n${segment.duration_s.toFixed(1)}s`;
      bar.title = tip;
      bar.addEventListener("pointerenter", (event) => showTooltip(event, tip));
      bar.addEventListener("pointermove", (event) => showTooltip(event, tip));
      bar.addEventListener("pointerleave", hideTooltip);
      track.appendChild(bar);
    }
    row.appendChild(name);
    row.appendChild(track);
    rows.appendChild(row);
  }
}

function showTooltip(event, text) {
  const tip = $("timeline-tooltip");
  tip.hidden = false;
  tip.textContent = text;
  tip.style.left = `${event.clientX + 12}px`;
  tip.style.top = `${event.clientY + 12}px`;
}

function hideTooltip() {
  $("timeline-tooltip").hidden = true;
}

async function refreshLive() {
  try {
    const health = await fetchJson("/api/status");
    $("auth-label").textContent = "on";
    $("health-label").textContent = health.ok ? "ok" : "degraded";
    $("privacy-label").textContent = health.privacy_mode ? "on" : "off";
    $("detector-label").textContent = health.detector;
    const recording = health.recording || {};
    const banner = recording.banner || "Recording OFF — no video stored";
    $("privacy-banner").textContent = banner;
    $("privacy-banner").dataset.state = recording.enabled ? "on" : "off";
    const [stations, events, timeline, objects, counts, oee] = await Promise.all([
      fetchJson("/api/stations"),
      fetchJson("/api/events?limit=40").catch(() => ({ events: [] })),
      fetchJson("/api/timeline").catch(() => ({ stations: [] })),
      fetchJson("/api/objects"),
      fetchJson("/api/object-counts"),
      fetchJson("/api/oee").catch(() => ({ availability: null })),
    ]);
    state.stations = stations;
    renderStations(stations);
    renderEvents(events.events);
    renderTimeline(timeline);
    renderObjects(objects.objects || [], counts);
    if ($("kpi-oee")) {
      $("kpi-oee").textContent = oee.availability == null
        ? "—"
        : `${Math.round(oee.availability * 100)}%`;
    }
  } catch (err) {
    $("health-label").textContent = "error";
    setStatus(String(err));
  }
}

async function loadConfig() {
  state.config = await fetchJson("/api/config");
  const select = $("camera-select");
  select.innerHTML = "";
  for (const camera of state.config.cameras) {
    const option = document.createElement("option");
    option.value = camera.id;
    option.textContent = camera.name;
    select.appendChild(option);
  }
  state.cameraId = state.config.cameras[0]?.id || null;
  const first = stationsForCamera()[0];
  state.selectedId = first ? first.id : null;
  fillForm(first || null);
  await loadSnapshot();
  draw();
}

function applyForm() {
  const station = selectedStation();
  if (!station) {
    setStatus("Select a zone first.");
    return;
  }
  station.name = $("zone-name").value.trim();
  station.zone_type = $("zone-type").value || "workstation";
  station.present_after_s = Number($("zone-present").value);
  station.absent_after_s = Number($("zone-absent").value);
  station.phone_after_s = Number($("zone-phone").value);
  station.idle_after_s = Number($("zone-idle").value);
  station.motion_threshold = Number($("zone-motion").value);
  station.alert_cooldown_s = Number($("zone-cooldown").value);
  station.empty_area_threshold = Number($("zone-empty-area").value);
  station.empty_pixel_delta = Number($("zone-empty-delta").value);
  draw();
  setStatus("Zone fields updated locally. Save to write config.");
}

function validateStations(stations) {
  const names = new Set();
  for (const station of stations) {
    const name = (station.name || "").trim();
    if (!name) return "Station name must not be empty.";
    const key = name.toLowerCase();
    if (names.has(key)) return `Duplicate station name: ${name}`;
    names.add(key);
    if (!station.polygon || station.polygon.length < 3) {
      return `${name}: polygon needs at least 3 vertices.`;
    }
    for (const [x, y] of station.polygon) {
      if (x < 0 || x > 1 || y < 0 || y > 1) {
        return `${name}: polygon coordinates must stay in 0..1.`;
      }
    }
  }
  return "";
}

async function saveZones() {
  applyForm();
  const stations = stationsForCamera();
  const problem = validateStations(stations);
  if (problem) {
    setStatus(problem);
    return;
  }
  await fetchJson("/api/stations", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ camera_id: state.cameraId, stations }),
  });
  setStatus("Zones saved to config.");
  await loadConfig();
}

function closeDraft() {
  if (state.draft.length < 3) {
    setStatus("A zone needs at least three points.");
    return;
  }
  const id = `station-${Date.now().toString(36)}`;
  const station = {
    id,
    name: $("zone-name").value.trim() || "New zone",
    camera_id: state.cameraId,
    zone_type: $("zone-type").value || "workstation",
    polygon: state.draft.map(([x, y]) => [x, y]),
    present_after_s: Number($("zone-present").value) || 2,
    absent_after_s: Number($("zone-absent").value) || 60,
    phone_after_s: Number($("zone-phone").value) || 12,
    idle_after_s: Number($("zone-idle").value) || 90,
    motion_threshold: Number($("zone-motion").value) || 0.02,
    alert_cooldown_s: Number($("zone-cooldown").value) || 120,
    empty_area_threshold: Number($("zone-empty-area").value) || 0.12,
    empty_pixel_delta: Number($("zone-empty-delta").value) || 28,
    stack_min_saturation: 70,
    stack_min_value: 70,
  };
  state.config.stations.push(station);
  state.selectedId = id;
  state.draft = [];
  state.drawing = false;
  fillForm(station);
  draw();
  setStatus("Zone added locally. Save to write config.");
}

canvas.addEventListener("pointerdown", (event) => {
  const point = canvasPoint(event);
  if (state.drawing) {
    state.draft.push(point);
    draw();
    return;
  }
  const hit = hitVertex(point, event);
  if (hit) {
    state.selectedId = hit.station.id;
    state.drag = hit;
    fillForm(hit.station);
    draw();
    canvas.setPointerCapture(event.pointerId);
    return;
  }
  const found = stationsForCamera().find((station) => pointInPoly(point, station.polygon));
  if (found) {
    state.selectedId = found.id;
    fillForm(found);
    draw();
  }
});

canvas.addEventListener("pointermove", (event) => {
  if (!state.drag) return;
  const point = canvasPoint(event);
  state.drag.station.polygon[state.drag.index] = point;
  draw();
});

canvas.addEventListener("pointerup", () => {
  state.drag = null;
});
canvas.addEventListener("pointercancel", () => {
  state.drag = null;
});

function pointInPoly(point, polygon) {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i, i += 1) {
    const [xi, yi] = polygon[i];
    const [xj, yj] = polygon[j];
    const intersects = yi > point[1] !== yj > point[1]
      && point[0] < ((xj - xi) * (point[1] - yi)) / ((yj - yi) || 1e-12) + xi;
    if (intersects) inside = !inside;
  }
  return inside;
}

$("btn-draw").addEventListener("click", () => {
  state.drawing = true;
  state.draft = [];
  setStatus("Click the frame to add vertices, then close the polygon.");
});
$("btn-close-poly").addEventListener("click", closeDraft);
$("btn-refresh").addEventListener("click", loadSnapshot);
$("btn-save").addEventListener("click", () => {
  saveZones().catch((err) => setStatus(String(err)));
});
$("btn-apply").addEventListener("click", applyForm);
$("btn-delete").addEventListener("click", () => {
  if (!state.selectedId) return;
  if (!window.confirm("Delete this zone?")) return;
  state.config.stations = state.config.stations.filter((s) => s.id !== state.selectedId);
  const next = stationsForCamera()[0] || null;
  state.selectedId = next ? next.id : null;
  fillForm(next);
  draw();
  setStatus("Zone removed locally. Save to write config.");
});
async function downloadBlob(url, filename) {
  const response = await apiFetch(url);
  if (!response.ok) throw new Error("Download failed");
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(objectUrl);
}

$("btn-csv").addEventListener("click", async () => {
  try {
    await downloadBlob("/api/events.csv", "taktview-events.csv");
  } catch (err) {
    setStatus(String(err));
  }
});
$("btn-shift-csv").addEventListener("click", async () => {
  try {
    await downloadBlob("/api/shift-report.csv", "taktview-shift-report.csv");
  } catch (err) {
    setStatus(String(err));
  }
});
$("btn-shift-html").addEventListener("click", async () => {
  try {
    await downloadBlob("/api/shift-report.html", "taktview-shift-report.html");
  } catch (err) {
    setStatus(String(err));
  }
});
$("btn-capture-empty").addEventListener("click", async () => {
  const station = selectedStation();
  if (!station || station.zone_type !== "empty_zone") {
    setStatus("Select an empty_zone first.");
    return;
  }
  try {
    await fetchJson(`/api/stations/${station.id}/empty-reference`, { method: "POST" });
    setStatus("Empty-zone reference captured from the current RAM snapshot.");
  } catch (err) {
    setStatus(String(err));
  }
});
$("empty-ref-file").addEventListener("change", async (event) => {
  const station = selectedStation();
  const file = event.target.files && event.target.files[0];
  if (!station || station.zone_type !== "empty_zone" || !file) {
    setStatus("Select an empty_zone and a JPEG/PNG reference.");
    return;
  }
  try {
    const body = new FormData();
    body.append("file", file);
    const response = await apiFetch(`/api/stations/${station.id}/empty-reference/upload`, {
      method: "POST",
      body,
    });
    if (!response.ok) throw new Error("Could not store empty-zone reference.");
    setStatus("Empty-zone reference uploaded.");
  } catch (err) {
    setStatus(String(err));
  }
});
$("btn-auth").addEventListener("click", async () => {
  state.token = $("api-token").value.trim();
  sessionStorage.setItem("taktview_token", state.token);
  $("auth-status").textContent = "";
  try {
    await loadConfig();
    await refreshLive();
    $("auth-bar").hidden = true;
  } catch (err) {
    $("auth-status").textContent = String(err);
  }
});
$("camera-select").addEventListener("change", async (event) => {
  state.cameraId = event.target.value;
  const first = stationsForCamera()[0];
  state.selectedId = first ? first.id : null;
  fillForm(first || null);
  await loadSnapshot();
  draw();
});

function renderObjects(objects, counts) {
  const list = $("object-list");
  const totals = $("object-totals");
  list.innerHTML = "";
  totals.innerHTML = "";
  for (const item of objects) {
    const row = document.createElement("li");
    const name = document.createElement("div");
    name.textContent = `${item.name} · ${item.reference_count} photos`;
    const del = document.createElement("button");
    del.type = "button";
    del.className = "btn danger";
    del.textContent = "Delete";
    del.addEventListener("click", async () => {
      if (!window.confirm("Delete this object and its photos?")) return;
      await fetchJson(`/api/objects/${item.id}`, { method: "DELETE" });
      refreshLive();
    });
    row.appendChild(name);
    row.appendChild(del);
    list.appendChild(row);
  }
  const grand = document.createElement("li");
  const value = document.createElement("span");
  value.className = "kpi-value";
  value.textContent = String(counts.grand_total || 0);
  const label = document.createElement("span");
  label.className = "kpi-label";
  label.textContent = "Completed objects";
  grand.appendChild(value);
  grand.appendChild(label);
  totals.appendChild(grand);
  const taktCard = document.createElement("li");
  const taktValue = document.createElement("span");
  taktValue.className = "kpi-value";
  const stations = (state.stations && state.stations.stations) || [];
  const taktValues = stations
    .filter((station) => station.zone_type !== "danger_zone" && station.takt_s != null)
    .map((station) => station.takt_s);
  taktValue.textContent = taktValues.length
    ? formatSeconds(taktValues.reduce((sum, item) => sum + item, 0) / taktValues.length)
    : "—";
  const taktLabel = document.createElement("span");
  taktLabel.className = "kpi-label";
  taktLabel.textContent = "Rolling takt";
  taktCard.appendChild(taktValue);
  taktCard.appendChild(taktLabel);
  totals.appendChild(taktCard);
  for (const row of counts.totals || []) {
    const item = document.createElement("li");
    const total = document.createElement("span");
    total.className = "kpi-value";
    total.textContent = String(row.total);
    const caption = document.createElement("span");
    caption.className = "kpi-label";
    caption.textContent = `${row.station_id} · ${row.object_name}`;
    item.appendChild(total);
    item.appendChild(caption);
    totals.appendChild(item);
  }
}

$("object-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const created = await fetchJson("/api/objects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("object-name").value,
        station_ids: $("object-stations").value.split(",").map((part) => part.trim()).filter(Boolean),
        operator_label: $("object-operator").value,
      }),
    });
    const files = $("object-files").files;
    if (files.length) {
      const body = new FormData();
      for (const file of files) body.append("files", file);
      const response = await apiFetch(`/api/objects/${created.id}/references`, { method: "POST", body });
      if (!response.ok) throw new Error("Could not save object photos.");
    }
    $("object-status").textContent = "Object saved.";
    refreshLive();
  } catch (err) {
    $("object-status").textContent = String(err);
  }
});

$("btn-count-csv").addEventListener("click", async () => {
  const response = await apiFetch("/api/object-counts.csv");
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "taktview-object-counts.csv";
  link.click();
  URL.revokeObjectURL(url);
});

$("btn-logout").addEventListener("click", async () => {
  await apiFetch("/api/auth/logout", { method: "POST" });
  window.location.href = "/login";
});

const wizard = {
  step: 1,
  source: "synthetic",
  stations: null,
};

function showWizard(open) {
  $("wizard").hidden = !open;
}

function demoWizardStations() {
  return [
    {
      id: "station-a",
      name: "Assembly A",
      camera_id: "cam-demo",
      zone_type: "workstation",
      polygon: [[0.06, 0.18], [0.48, 0.18], [0.48, 0.88], [0.06, 0.88]],
    },
    {
      id: "station-b",
      name: "Pack-out B",
      camera_id: "cam-demo",
      zone_type: "workstation",
      polygon: [[0.52, 0.18], [0.94, 0.18], [0.94, 0.88], [0.52, 0.88]],
    },
    {
      id: "danger-aisle",
      name: "Aisle danger zone",
      camera_id: "cam-demo",
      zone_type: "danger_zone",
      polygon: [[0.40, 0.74], [0.60, 0.74], [0.60, 0.98], [0.40, 0.98]],
      present_after_s: 1.0,
      absent_after_s: 2.0,
      alert_cooldown_s: 8.0,
    },
  ];
}

function drawWizardCanvas() {
  const canvas = $("wizard-canvas");
  const preview = $("wizard-preview");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const paint = (image) => {
    ctx.fillStyle = "#0f1214";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    if (image) ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    const zones = wizard.stations || demoWizardStations();
    for (const zone of zones) {
      ctx.beginPath();
      zone.polygon.forEach(([x, y], idx) => {
        const px = x * canvas.width;
        const py = y * canvas.height;
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.closePath();
      ctx.strokeStyle = zoneStroke(zone.zone_type, false);
      ctx.stroke();
      ctx.fillStyle = zone.zone_type === "danger_zone"
        ? "rgba(196, 81, 74, 0.16)"
        : "rgba(109, 142, 163, 0.12)";
      ctx.fill();
    }
  };
  if (!preview || !preview.src) {
    paint(null);
    return;
  }
  const image = new Image();
  image.onload = () => paint(image);
  image.src = preview.src;
}

function setWizardStep(step) {
  wizard.step = step;
  $("wizard-step-1").hidden = step !== 1;
  $("wizard-step-2").hidden = step !== 2;
  $("wizard-step-3").hidden = step !== 3;
  $("wizard-step-4").hidden = step !== 4;
  $("wizard-next").hidden = step === 4;
  $("wizard-start").hidden = step !== 4;
  if ($("wizard-progress")) $("wizard-progress").textContent = `${step}/5`;
  const demo = ($("wizard-source").value || "synthetic") === "synthetic";
  if ($("wizard-cam-user")) $("wizard-cam-user").closest("label").hidden = demo;
  if ($("wizard-cam-pass")) $("wizard-cam-pass").closest("label").hidden = demo;
  if (step === 2) drawWizardCanvas();
}

$("btn-wizard").addEventListener("click", () => {
  setWizardStep(1);
  showWizard(true);
});
$("wizard-back").addEventListener("click", () => setWizardStep(Math.max(1, wizard.step - 1)));
$("wizard-next").addEventListener("click", () => setWizardStep(Math.min(4, wizard.step + 1)));
$("btn-demo-desks").addEventListener("click", () => {
  wizard.stations = demoWizardStations();
  $("wizard-status").textContent = "Demo desks and danger aisle will be used.";
  drawWizardCanvas();
});
$("btn-test-camera").addEventListener("click", async () => {
  try {
    const result = await fetchJson("/api/setup/test-source", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source: $("wizard-source").value,
        username: $("wizard-cam-user").value,
        password: $("wizard-cam-pass").value,
      }),
    });
    $("wizard-status").textContent = result.message;
    if (result.preview_jpeg_b64) {
      $("wizard-preview").src = `data:image/jpeg;base64,${result.preview_jpeg_b64}`;
    }
  } catch (err) {
    $("wizard-status").textContent = String(err);
  }
});
$("btn-probe").addEventListener("click", async () => {
  const result = await fetchJson("/api/setup/cameras");
  $("wizard-status").textContent = result.message;
  if (result.cameras[0]) $("wizard-source").value = String(result.cameras[0].index);
});
document.querySelectorAll("[data-source]").forEach((button) => {
  button.addEventListener("click", () => {
    const kind = button.getAttribute("data-source");
    $("wizard-source").value = kind === "synthetic" ? "synthetic" : "";
  });
});
$("wizard-start").addEventListener("click", async () => {
  try {
    await fetchJson("/api/setup/complete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source: $("wizard-source").value || "synthetic",
        camera_name: "Bench camera",
        camera_username: $("wizard-cam-user").value,
        camera_password: $("wizard-cam-pass").value,
        operator_label: $("wizard-operator").value,
        stations: wizard.stations || [],
      }),
    });
    if ($("wizard-record").checked) {
      const current = await fetchJson("/api/recordings/settings");
      const recording = current.recording;
      recording.enabled = true;
      recording.mode = $("wizard-record-mode").value || "event";
      await fetchJson("/api/recordings/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ recording }),
      });
    }
    showWizard(false);
    await loadConfig();
    await refreshLive();
    await loadRecordings();
  } catch (err) {
    $("wizard-status").textContent = String(err);
  }
});
$("btn-skip-objects").addEventListener("click", () => setWizardStep(4));
$("wizard-close").addEventListener("click", () => showWizard(false));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    showWizard(false);
    $("preview-overlay").hidden = true;
  }
});

const wizardCanvas = $("wizard-canvas");
let wizardDrag = null;
function wizardPoint(event) {
  const rect = wizardCanvas.getBoundingClientRect();
  return [
    Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width)),
    Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height)),
  ];
}
wizardCanvas.addEventListener("pointerdown", (event) => {
  wizardDrag = wizardPoint(event);
  wizardCanvas.setPointerCapture(event.pointerId);
});
wizardCanvas.addEventListener("pointermove", (event) => {
  if (!wizardDrag) return;
  const now = wizardPoint(event);
  const x1 = Math.min(wizardDrag[0], now[0]);
  const y1 = Math.min(wizardDrag[1], now[1]);
  const x2 = Math.max(wizardDrag[0], now[0]);
  const y2 = Math.max(wizardDrag[1], now[1]);
  wizard.stations = [
    {
      id: "station-a",
      name: $("wizard-desk").value || "Bench 1",
      camera_id: "cam-demo",
      zone_type: "workstation",
      polygon: [[x1, y1], [x2, y1], [x2, y2], [x1, y2]],
    },
  ];
  drawWizardCanvas();
});
wizardCanvas.addEventListener("pointerup", () => {
  wizardDrag = null;
});
wizardCanvas.addEventListener("pointercancel", () => {
  wizardDrag = null;
});

if (new URLSearchParams(window.location.search).get("view") === "tv") {
  document.body.classList.add("tv-mode");
}

function startLiveStream() {
  if (!window.EventSource) return;
  try {
    const source = new EventSource("/api/v1/stream");
    source.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data);
        if (payload.status) {
          $("health-label").textContent = payload.status.ok ? "ok" : "degraded";
        }
        if (payload.stations) {
          renderStations({ stations: payload.stations, summary: (state.stations || {}).summary });
        }
      } catch (_err) {
        /* keep polling fallback */
      }
    };
  } catch (_err) {
    /* polling remains */
  }
}

function showTab(name) {
  $("dashboard-main").hidden = name !== "dashboard";
  $("recordings-main").hidden = name !== "recordings";
  $("tab-dashboard").classList.toggle("active", name === "dashboard");
  $("tab-recordings").classList.toggle("active", name === "recordings");
  if (name === "recordings") loadRecordings().catch((err) => {
    $("recording-status").textContent = String(err);
  });
}

function fillRecordingForm(payload) {
  const rec = payload.recording || {};
  const compression = rec.compression || {};
  const retention = rec.retention || {};
  const encryption = rec.encryption || {};
  $("rec-enabled").checked = Boolean(rec.enabled);
  $("rec-mode").value = rec.mode || "off";
  $("rec-pre").value = rec.pre_event_seconds ?? 10;
  $("rec-post").value = rec.post_event_seconds ?? 20;
  $("rec-segment").value = rec.segment_seconds ?? 60;
  $("rec-compress").checked = compression.enabled !== false;
  $("rec-codec").value = compression.codec || "h264";
  $("rec-preset").value = compression.preset || "veryfast";
  $("rec-crf").value = compression.crf ?? 28;
  $("rec-fps").value = compression.max_fps ?? "";
  $("rec-scale").value = compression.scale || "";
  $("rec-audio").checked = Boolean(compression.audio);
  $("rec-age").value = retention.max_age_hours ?? 168;
  $("rec-disk").value = retention.max_disk_mb ?? 10240;
  $("rec-encrypt").checked = Boolean(encryption.enabled);
  const stationSelect = $("rec-station");
  const filterSelect = $("rec-filter-station");
  const currentStation = stationSelect.value;
  stationSelect.innerHTML = "";
  filterSelect.innerHTML = '<option value="">all</option>';
  for (const station of payload.stations || []) {
    const option = document.createElement("option");
    option.value = station.id;
    option.textContent = station.name;
    stationSelect.appendChild(option);
    const filter = document.createElement("option");
    filter.value = station.id;
    filter.textContent = station.name;
    filterSelect.appendChild(filter);
  }
  if (currentStation) stationSelect.value = currentStation;
  $("recording-banner").textContent = payload.banner || "Recording OFF — no video stored";
  $("recording-banner").dataset.state = payload.enabled ? "on" : "off";
  $("privacy-banner").textContent = payload.banner || "Recording OFF — no video stored";
  $("privacy-banner").dataset.state = payload.enabled ? "on" : "off";
  $("recording-ffmpeg-status").textContent = payload.ffmpeg_available
    ? (payload.error || "")
    : "ffmpeg is not installed; clips cannot be encoded.";
  const warn = $("recording-key-warning");
  if (payload.key_warning) {
    warn.hidden = false;
    warn.textContent = payload.key_warning;
  } else {
    warn.hidden = true;
  }
  const used = payload.disk_bytes || 0;
  const quota = Math.max(1, (payload.max_disk_mb || 10240) * 1024 * 1024);
  $("disk-bar-fill").style.width = `${Math.min(100, (used / quota) * 100)}%`;
  $("disk-bar-label").textContent = `${payload.disk_human || "0 B"} used of ${payload.max_disk_mb || 10240} MB · ${payload.count || 0} clips`;
}

function collectRecordingPayload(current) {
  const recording = { ...(current.recording || {}) };
  recording.enabled = $("rec-enabled").checked;
  recording.mode = $("rec-mode").value;
  recording.pre_event_seconds = Number($("rec-pre").value);
  recording.post_event_seconds = Number($("rec-post").value);
  recording.segment_seconds = Number($("rec-segment").value);
  recording.compression = {
    ...(recording.compression || {}),
    enabled: $("rec-compress").checked,
    codec: $("rec-codec").value,
    preset: $("rec-preset").value,
    crf: Number($("rec-crf").value),
    max_fps: $("rec-fps").value ? Number($("rec-fps").value) : null,
    scale: $("rec-scale").value,
    audio: $("rec-audio").checked,
  };
  recording.retention = {
    ...(recording.retention || {}),
    max_age_hours: Number($("rec-age").value),
    max_disk_mb: Number($("rec-disk").value),
  };
  recording.encryption = {
    ...(recording.encryption || {}),
    enabled: $("rec-encrypt").checked,
    algorithm: "aes-256-gcm",
  };
  const stations = {};
  const stationId = $("rec-station").value;
  const stationMode = $("rec-station-mode").value;
  if (stationId && stationMode) {
    stations[stationId] = {
      enabled: stationMode !== "off",
      mode: stationMode,
    };
  }
  return { recording, stations };
}

function renderRecordingRows(items) {
  const body = $("recording-rows");
  body.innerHTML = "";
  if (!items.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 6;
    cell.textContent = "No clips stored.";
    row.appendChild(cell);
    body.appendChild(row);
    return;
  }
  for (const item of items) {
    const row = document.createElement("tr");
    const flags = [];
    if (item.compressed) flags.push("compressed");
    if (item.encrypted) flags.push("encrypted");
    row.innerHTML = `
      <td></td><td></td><td></td><td></td><td></td><td class="row-actions"></td>
    `;
    const cells = row.querySelectorAll("td");
    cells[0].textContent = item.station_id;
    cells[1].textContent = item.mode;
    cells[2].textContent = item.start_local;
    cells[2].title = item.start_utc;
    cells[3].textContent = item.size_human;
    cells[4].textContent = flags.join(" · ") || "plain";
    const play = document.createElement("button");
    play.type = "button";
    play.className = "btn";
    play.textContent = "Play";
    play.addEventListener("click", () => openPreview(item));
    const download = document.createElement("button");
    download.type = "button";
    download.className = "btn";
    download.textContent = "Download";
    download.addEventListener("click", () => downloadClip(item));
    const del = document.createElement("button");
    del.type = "button";
    del.className = "btn danger";
    del.textContent = "Delete";
    del.addEventListener("click", () => deleteClip(item.id));
    cells[5].appendChild(play);
    cells[5].appendChild(download);
    cells[5].appendChild(del);
    body.appendChild(row);
  }
}

async function loadRecordings() {
  const settings = await fetchJson("/api/recordings/settings");
  fillRecordingForm(settings);
  const params = new URLSearchParams();
  if ($("rec-filter-station").value) params.set("station", $("rec-filter-station").value);
  if ($("rec-filter-mode").value) params.set("mode", $("rec-filter-mode").value);
  const list = await fetchJson(`/api/recordings?${params.toString()}`);
  renderRecordingRows(list.items || []);
}

async function openPreview(item) {
  $("preview-title").textContent = `${item.station_id} · ${item.start_local}`;
  $("preview-video").src = `/api/recordings/${item.id}/stream`;
  $("preview-overlay").hidden = false;
}

async function downloadClip(item) {
  const link = document.createElement("a");
  link.href = `/api/recordings/${item.id}/download`;
  link.download = `${item.station_id}-${item.id}.mp4`;
  link.click();
}

async function deleteClip(id) {
  if (!window.confirm("Delete this clip?")) return;
  await fetchJson(`/api/recordings/${id}`, { method: "DELETE" });
  await loadRecordings();
}

$("tab-dashboard").addEventListener("click", () => showTab("dashboard"));
$("tab-recordings").addEventListener("click", () => showTab("recordings"));
$("btn-refresh-recordings").addEventListener("click", () => {
  loadRecordings().catch((err) => {
    $("recording-status").textContent = String(err);
  });
});
$("rec-filter-station").addEventListener("change", () => loadRecordings());
$("rec-filter-mode").addEventListener("change", () => loadRecordings());
$("recording-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const current = await fetchJson("/api/recordings/settings");
    await fetchJson("/api/recordings/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectRecordingPayload(current)),
    });
    $("recording-status").textContent = "Recording settings saved.";
    await loadRecordings();
  } catch (err) {
    $("recording-status").textContent = String(err);
  }
});
$("btn-close-preview").addEventListener("click", () => {
  $("preview-overlay").hidden = true;
  $("preview-video").removeAttribute("src");
});

fetchJson("/api/auth/status")
  .then((status) => {
    if (!status.authenticated) {
      window.location.href = "/login";
      return null;
    }
    if (status.must_change_password) {
      window.location.href = "/change-password";
      return null;
    }
    return fetchJson("/api/setup/status").then((setup) => {
      if (!setup.setup_complete) showWizard(true);
      return loadConfig().then(refreshLive);
    });
  })
  .catch(() => {
    window.location.href = "/login";
  });
startLiveStream();
setInterval(refreshLive, 1500);
setInterval(loadSnapshot, 4000);
