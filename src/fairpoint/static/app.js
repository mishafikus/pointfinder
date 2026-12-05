const EKB_CENTER = [56.8380, 60.5975];

const map = L.map("map").setView(EKB_CENTER, 13);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: "&copy; OpenStreetMap contributors",
}).addTo(map);

const participantLayer = L.layerGroup().addTo(map);
const resultLayer = L.layerGroup().addTo(map);
const linesLayer = L.layerGroup().addTo(map);

const state = {
  participants: [],
  lastResult: null,
  lastPayload: null,
  selectedIndex: 0,
};

const listEl = document.getElementById("participants-list");
const countEl = document.getElementById("participant-count");
const statusEl = document.getElementById("status-banner");
const resultsEl = document.getElementById("results-section");
const telemetryEl = document.getElementById("telemetry-bar");
const rankingsBody = document.querySelector("#rankings-table tbody");
const summaryBody = document.querySelector("#summary-table tbody");
const searchBtn = document.getElementById("btn-search");
const csvBtn = document.getElementById("btn-csv");

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showBanner(kind, text) {
  statusEl.className = `banner ${kind}`;
  statusEl.textContent = text;
}

function hideBanner() {
  statusEl.className = "banner hidden";
  statusEl.textContent = "";
}

function renderParticipants() {
  countEl.textContent = String(state.participants.length);
  listEl.innerHTML = "";
  participantLayer.clearLayers();

  state.participants.forEach((p, idx) => {
    const li = document.createElement("li");
    li.className = "participant-item";

    const info = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = `${idx + 1}. ${p.name}`;
    const meta = document.createElement("div");
    meta.className = "participant-meta";
    meta.textContent =
      p.lat !== null && p.lon !== null
        ? `${p.lat.toFixed(4)}, ${p.lon.toFixed(4)}`
        : p.address;
    info.appendChild(title);
    info.appendChild(meta);

    const weightInput = document.createElement("input");
    weightInput.type = "number";
    weightInput.className = "participant-weight";
    weightInput.min = "0.5";
    weightInput.max = "5";
    weightInput.step = "0.5";
    weightInput.value = String(p.weight);
    weightInput.title = "Вес приоритета";
    weightInput.addEventListener("change", () => {
      const val = parseFloat(weightInput.value);
      p.weight = Number.isFinite(val) && val > 0 ? val : 1.0;
      weightInput.value = String(p.weight);
    });

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "btn-remove";
    removeBtn.textContent = "×";
    removeBtn.addEventListener("click", () => {
      state.participants.splice(idx, 1);
      renderParticipants();
    });

    li.appendChild(info);
    li.appendChild(weightInput);
    li.appendChild(removeBtn);
    listEl.appendChild(li);

    if (p.lat !== null && p.lon !== null) {
      L.circleMarker([p.lat, p.lon], {
        radius: 8,
        color: "#1d4ed8",
        fillColor: "#3b82f6",
        fillOpacity: 0.9,
        weight: 2,
      })
        .bindTooltip(`${idx + 1}. ${p.name} (вес ${p.weight})`)
        .addTo(participantLayer);
    }
  });
}

function drawSelectedVenueLines(result, index) {
  linesLayer.clearLayers();
  const item = result.rankings[index];
  if (!item) return;

  const vCoord = item.venue.coord;
  result.participants.forEach((p, i) => {
    const mins = item.participant_minutes[i];
    L.polyline([p.coord, vCoord], {
      color: "#2563eb",
      weight: 2.5,
      dashArray: "6 6",
      opacity: 0.85,
    })
      .bindTooltip(`${p.name}: ${mins.toFixed(1)} мин`)
      .addTo(linesLayer);
  });

  rankingsBody.querySelectorAll("tr").forEach((tr, idx) => {
    tr.classList.toggle("selected", idx === index);
  });
}

function renderResults(result) {
  state.lastResult = result;
  state.selectedIndex = 0;
  resultsEl.classList.remove("hidden");
  csvBtn.disabled = false;
  resultLayer.clearLayers();
  linesLayer.clearLayers();

  result.participants.forEach((p, idx) => {
    if (state.participants[idx]) {
      state.participants[idx].lat = p.coord[0];
      state.participants[idx].lon = p.coord[1];
    }
  });
  renderParticipants();

  const sourceLabel =
    result.routing_source === "osrm" ? "OSRM" : "Гаверсинус ×1.35 (fallback)";
  telemetryEl.innerHTML = "";
  const badges = [
    `Маршруты: ${sourceLabel}`,
    `Радиус: ${Math.round(result.used_radius_m)} м`,
    `API: ${result.telemetry.api_calls}`,
    `Кеш: ${result.telemetry.cache_hits}`,
    `${result.telemetry.elapsed_ms} мс`,
  ];
  badges.forEach((txt) => {
    const span = document.createElement("span");
    span.className = "badge";
    span.textContent = txt;
    telemetryEl.appendChild(span);
  });

  if (result.routing_source === "haversine_fallback") {
    showBanner(
      "warn",
      "Внешний OSRM был недоступен — время рассчитано по резервной формуле гаверсинуса (коэффициент 1.35)."
    );
  } else {
    hideBanner();
  }

  L.circle(result.centroid, {
    radius: result.used_radius_m,
    color: "#7c3aed",
    weight: 1.5,
    dashArray: "5 5",
    fillOpacity: 0.05,
  }).addTo(resultLayer);

  L.circleMarker(result.centroid, {
    radius: 6,
    color: "#7c3aed",
    fillColor: "#a855f7",
    fillOpacity: 0.9,
  })
    .bindTooltip("Взвешенный центроид")
    .addTo(resultLayer);

  rankingsBody.innerHTML = "";
  const bounds = L.latLngBounds(result.participants.map((p) => p.coord));

  result.rankings.forEach((item, idx) => {
    const v = item.venue;
    bounds.extend(v.coord);

    const isBest = idx === 0;
    const marker = L.circleMarker(v.coord, {
      radius: isBest ? 10 : 7,
      color: isBest ? "#15803d" : "#0f766e",
      fillColor: isBest ? "#22c55e" : "#14b8a6",
      fillOpacity: 0.92,
      weight: 2,
    }).addTo(resultLayer);

    const perUser = result.participants
      .map((p, i) => `${escapeHtml(p.name)}: ${item.participant_minutes[i].toFixed(1)} мин`)
      .join("<br>");
    const safeName = escapeHtml(v.name);
    const safeAddr = v.address ? " · " + escapeHtml(v.address) : "";
    marker.bindPopup(
      `<strong>#${idx + 1} ${safeName}</strong><br>${escapeHtml(v.category)}${safeAddr}<br>${perUser}`
    );
    marker.on("click", () => {
      state.selectedIndex = idx;
      drawSelectedVenueLines(result, idx);
    });

    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${idx + 1}</td>
      <td><strong>${safeName}</strong><span class="venue-sub">${escapeHtml(v.category)}${safeAddr}</span></td>
      <td>${item.max_min.toFixed(1)}</td>
      <td>${item.mean_min.toFixed(1)}</td>
      <td>${item.std_min.toFixed(1)}</td>
      <td><strong>${item.score.toFixed(1)}</strong></td>
    `;
    tr.addEventListener("click", () => {
      state.selectedIndex = idx;
      drawSelectedVenueLines(result, idx);
      marker.openPopup();
    });
    rankingsBody.appendChild(tr);
  });

  summaryBody.innerHTML = "";
  result.category_summary.forEach((row) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${row.category}</td>
      <td>${row.venues_count}</td>
      <td>${row.best_score.toFixed(1)}</td>
      <td>${row.avg_max_min.toFixed(1)}</td>
      <td>${row.avg_mean_min.toFixed(1)}</td>
    `;
    summaryBody.appendChild(tr);
  });

  drawSelectedVenueLines(result, 0);
  map.fitBounds(bounds.pad(0.18));
}

function buildPayload() {
  const categories = Array.from(
    document.querySelectorAll(".categories input[type=checkbox]:checked")
  ).map((el) => el.value);

  return {
    participants: state.participants.map((p) => ({
      name: p.name,
      weight: p.weight,
      lat: p.lat,
      lon: p.lon,
      address: p.address,
    })),
    categories,
    travel_mode: document.getElementById("select-travel").value,
    selection_mode: document.getElementById("select-mode").value,
    top_n: 8,
  };
}

map.on("click", (ev) => {
  if (state.participants.length >= 8) {
    showBanner("warn", "Максимум 8 участников.");
    return;
  }
  hideBanner();
  const idx = state.participants.length + 1;
  state.participants.push({
    name: `Участник ${idx}`,
    weight: 1.0,
    lat: ev.latlng.lat,
    lon: ev.latlng.lng,
    address: null,
  });
  renderParticipants();
});

document.getElementById("add-form").addEventListener("submit", (ev) => {
  ev.preventDefault();
  if (state.participants.length >= 8) {
    showBanner("warn", "Максимум 8 участников.");
    return;
  }
  const nameInput = document.getElementById("input-name");
  const addrInput = document.getElementById("input-address");
  const weightInput = document.getElementById("input-weight");
  const address = addrInput.value.trim();
  if (!address) {
    showBanner("error", "Введите адрес или кликните точку на карте.");
    return;
  }
  const idx = state.participants.length + 1;
  const weight = parseFloat(weightInput.value);
  state.participants.push({
    name: nameInput.value.trim() || `Участник ${idx}`,
    weight: Number.isFinite(weight) && weight > 0 ? weight : 1.0,
    lat: null,
    lon: null,
    address,
  });
  nameInput.value = "";
  addrInput.value = "";
  hideBanner();
  renderParticipants();
});

document.getElementById("btn-demo").addEventListener("click", () => {
  state.participants = [
    { name: "Аня (пл. 1905 года)", weight: 1.0, lat: 56.8380, lon: 60.5975, address: null },
    { name: "Борис (УрФУ, Мира 19)", weight: 1.0, lat: 56.8440, lon: 60.6538, address: null },
    { name: "Вика (Гринвич)", weight: 1.0, lat: 56.8295, lon: 60.6000, address: null },
  ];
  hideBanner();
  renderParticipants();
  map.setView(EKB_CENTER, 13);
});

document.getElementById("btn-clear").addEventListener("click", () => {
  state.participants = [];
  state.lastResult = null;
  state.lastPayload = null;
  resultLayer.clearLayers();
  linesLayer.clearLayers();
  resultsEl.classList.add("hidden");
  csvBtn.disabled = true;
  hideBanner();
  renderParticipants();
});

searchBtn.addEventListener("click", async () => {
  const payload = buildPayload();
  if (payload.participants.length < 2) {
    showBanner("error", "Добавьте минимум 2 участников (кликом по карте или адресом).");
    return;
  }
  if (payload.categories.length === 0) {
    showBanner("error", "Выберите хотя бы одну категорию заведений.");
    return;
  }

  searchBtn.disabled = true;
  showBanner("info", "Ищем заведения и считаем матрицу времени в пути...");
  try {
    const resp = await fetch("/api/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await resp.json();
    if (!resp.ok) {
      const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      showBanner("error", `Ошибка ${resp.status}: ${detail}`);
      return;
    }
    state.lastPayload = payload;
    renderResults(body);
  } catch (err) {
    showBanner("error", `Сетевая ошибка: ${err.message}`);
  } finally {
    searchBtn.disabled = false;
  }
});

csvBtn.addEventListener("click", async () => {
  if (!state.lastResult) return;
  const blob = new Blob([state.lastResult.summary_csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "fairpoint_summary.csv";
  a.click();
  URL.revokeObjectURL(url);
});

renderParticipants();
