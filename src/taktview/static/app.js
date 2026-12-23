const state = {
  config: null,
  cameraId: null,
  selectedId: null,
  drawing: false,
  draft: [],
  drag: null,
  image: null,
};

const canvas = document.getElementById("zone-canvas");
const ctx = canvas.getContext("2d");

function $(id) {
  return document.getElementById(id);
}

function setStatus(text) {
  $("editor-status").textContent = text;
}

async function fetchJson(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(detail || response.statusText);
  }
  return response.json();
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
  $("zone-present").value = station ? station.present_after_s : "";
  $("zone-absent").value = station ? station.absent_after_s : "";
  $("zone-phone").value = station ? station.phone_after_s : "";
  $("zone-idle").value = station ? station.idle_after_s : "";
  $("zone-motion").value = station ? station.motion_threshold : "";
  $("zone-cooldown").value = station ? station.alert_cooldown_s : "";
}

function canvasPoint(event) {
  const rect = canvas.getBoundingClientRect();
  const x = (event.clientX - rect.left) / rect.width;
  const y = (event.clientY - rect.top) / rect.height;
  return [Math.min(1, Math.max(0, x)), Math.min(1, Math.max(0, y))];
}

function hitVertex(point) {
  const stations = stationsForCamera();
  for (const station of stations) {
    for (let i = 0; i < station.polygon.length; i += 1) {
      const [x, y] = station.polygon[i];
      const dx = x - point[0];
      const dy = y - point[1];
      if (Math.hypot(dx, dy) < 0.02) {
        return { station, index: i };
      }
    }
  }
  return null;
}

function draw() {
  ctx.fillStyle = "#0f1214";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  if (state.image) {
    ctx.drawImage(state.image, 0, 0, canvas.width, canvas.height);
  }
  for (const station of stationsForCamera()) {
    drawPolygon(station.polygon, station.id === state.selectedId, station.name);
  }
  if (state.draft.length) {
    drawPolygon(state.draft, true, "new zone", true);
  }
}

function drawPolygon(polygon, selected, label, draft) {
  if (!polygon.length) return;
  ctx.beginPath();
  polygon.forEach(([x, y], idx) => {
    const px = x * canvas.width;
    const py = y * canvas.height;
    if (idx === 0) ctx.moveTo(px, py);
    else ctx.lineTo(px, py);
  });
  if (!draft || polygon.length > 2) ctx.closePath();
  ctx.strokeStyle = selected ? "#d7dee3" : "#6d8ea3";
  ctx.lineWidth = selected ? 2.5 : 1.5;
  ctx.stroke();
  ctx.fillStyle = selected ? "rgba(109, 142, 163, 0.18)" : "rgba(109, 142, 163, 0.08)";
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
  const response = await fetch(`/api/cameras/${state.cameraId}/snapshot?t=${Date.now()}`);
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
  grid.innerHTML = "";
  for (const station of payload.stations) {
    const card = document.createElement("article");
    card.className = "station-card";
    card.dataset.state = station.state;
    card.innerHTML = `
      <h3></h3>
      <span class="state-pill"></span>
      <p class="meta-line"></p>
    `;
    card.querySelector("h3").textContent = station.name;
    card.querySelector(".state-pill").textContent = station.state;
    card.querySelector(".meta-line").textContent =
      `${station.station_id} · ${formatSeconds(station.duration_s)} in state`;
    grid.appendChild(card);
  }
  const totals = payload.summary.totals || {};
  $("kpi-util").textContent = `${totals.utilization_pct ?? 0}%`;
  $("kpi-active").textContent = formatSeconds(totals.active_s || 0);
  $("kpi-absent").textContent = formatSeconds(totals.absent_s || 0);
  $("kpi-idle").textContent = formatSeconds(totals.idle_s || 0);
  $("kpi-phone").textContent = String(totals.phone_events ?? 0);
}

function renderEvents(events) {
  const log = $("event-log");
  const timeline = $("timeline");
  log.innerHTML = "";
  timeline.innerHTML = "";
  for (const event of events) {
    const item = document.createElement("li");
    item.innerHTML = `<div class="when"></div><div class="what"></div>`;
    item.querySelector(".when").textContent = event.timestamp;
    item.querySelector(".what").textContent =
      `${event.station_id} ${event.state} ${event.duration_s.toFixed(1)}s`;
    log.appendChild(item);
    timeline.appendChild(item.cloneNode(true));
  }
}

async function refreshLive() {
  try {
    const [health, stations, events] = await Promise.all([
      fetchJson("/api/health"),
      fetchJson("/api/stations"),
      fetchJson("/api/events?limit=40"),
    ]);
    $("health-label").textContent = health.ok ? "ok" : "degraded";
    $("privacy-label").textContent = health.privacy_mode ? "on" : "off";
    $("detector-label").textContent = health.detector;
    renderStations(stations);
    renderEvents(events.events);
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
  station.name = $("zone-name").value.trim() || station.name;
  station.present_after_s = Number($("zone-present").value);
  station.absent_after_s = Number($("zone-absent").value);
  station.phone_after_s = Number($("zone-phone").value);
  station.idle_after_s = Number($("zone-idle").value);
  station.motion_threshold = Number($("zone-motion").value);
  station.alert_cooldown_s = Number($("zone-cooldown").value);
  draw();
  setStatus("Zone fields updated locally. Save to write config.");
}

async function saveZones() {
  applyForm();
  const stations = stationsForCamera();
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
    polygon: state.draft.map(([x, y]) => [x, y]),
    present_after_s: Number($("zone-present").value) || 2,
    absent_after_s: Number($("zone-absent").value) || 60,
    phone_after_s: Number($("zone-phone").value) || 12,
    idle_after_s: Number($("zone-idle").value) || 90,
    motion_threshold: Number($("zone-motion").value) || 0.02,
    alert_cooldown_s: Number($("zone-cooldown").value) || 120,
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
  const hit = hitVertex(point);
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
  state.config.stations = state.config.stations.filter((s) => s.id !== state.selectedId);
  const next = stationsForCamera()[0] || null;
  state.selectedId = next ? next.id : null;
  fillForm(next);
  draw();
  setStatus("Zone removed locally. Save to write config.");
});
$("camera-select").addEventListener("change", async (event) => {
  state.cameraId = event.target.value;
  const first = stationsForCamera()[0];
  state.selectedId = first ? first.id : null;
  fillForm(first || null);
  await loadSnapshot();
  draw();
});

loadConfig()
  .then(refreshLive)
  .catch((err) => setStatus(String(err)));
setInterval(refreshLive, 1500);
setInterval(loadSnapshot, 4000);
