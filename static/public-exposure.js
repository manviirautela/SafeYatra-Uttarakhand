(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const map = L.map('map', { preferCanvas: true, zoomControl: true }).setView([30.25, 79], 7);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; OpenStreetMap contributors' }).addTo(map);
  const stateLayer = L.geoJSON(null, { style: { color: '#124a43', weight: 2, fillOpacity: 0 } }).addTo(map);
  const districtName = (feature) => feature?.properties?.district_name || feature?.properties?.district || feature?.properties?.name || 'District';
  const districtLayer = L.geoJSON(null, { style: { color: '#506c66', weight: 0.7, fillOpacity: 0 }, onEachFeature: (f, layer) => layer.bindTooltip(districtName(f), { sticky: true }) }).addTo(map);
  const markers = L.layerGroup().addTo(map), routeLayer = L.layerGroup().addTo(map), roadLayer = L.geoJSON(null).addTo(map);
  const routeLines = new Map(); let routeChoices = [], selectedRouteId = null;
  const endpoints = { start: null, end: null }; let setting = 'start', requestId = 0, routeController = null, retryPayload = null;
  let stateGeometryData = null;
  let roadRequestId = 0, roadController = null, roadTimer = 0, calcTimer = 0, toastTimer = 0, installPrompt = null;
  const ahpLayer = L.tileLayer('/tiles/ahp/{z}/{x}/{y}.png', { minZoom: 5, maxZoom: 15, opacity: 0.6 });

  function notify(message) { $('toast').textContent = message; $('toast').classList.remove('hidden'); clearTimeout(toastTimer); toastTimer = setTimeout(() => $('toast').classList.add('hidden'), 6500); }
  $('directions-toggle').addEventListener('click', (event) => {
    const panel = $('directions-panel');
    panel.hidden = !panel.hidden;
    event.currentTarget.setAttribute('aria-expanded', String(!panel.hidden));
    map.invalidateSize();
  });

  function plannerPadding() {
    const panel = $('directions-panel');
    return [window.innerWidth > 800 && !panel.hidden ? panel.offsetWidth + 20 : 0, 70];
  }

  function updateMapsLink(route) {
    const geometry = route.geometry;
    const points = geometry.type === 'MultiLineString' ? geometry.coordinates.flat() : geometry.coordinates;
    if (points.length < 2) return;
    const latLng = ([lon, lat]) => lat + ',' + lon;
    const params = new URLSearchParams({api: '1', travelmode: 'driving', origin: latLng(points[0]), destination: latLng(points.at(-1))});
    const count = Math.min(3, points.length - 2);
    const via = Array.from({length: count}, (_, i) => latLng(points[Math.round((i + 1) * (points.length - 1) / (count + 1))]));
    if (via.length) params.set('waypoints', via.join('|'));
    $('maps-link').href = 'https://www.google.com/maps/dir/?' + params;
    $('maps-handoff').hidden = false;
  }

  function clearRoute(message) {
    $('maps-handoff').hidden = true;
    $('maps-link').removeAttribute('href');
    ++requestId; clearTimeout(calcTimer); routeController?.abort(); routeController = null;
    routeLayer.clearLayers(); routeLines.clear(); routeChoices = []; selectedRouteId = null;
    $('route-cards').replaceChildren(); $('route-distance').textContent = ''; $('route-exposure').textContent = ''; $('route-warnings').textContent = '';
    $('route-state').textContent = message; $('retry-route').classList.add('hidden');
    window.dispatchEvent(new CustomEvent('safeyatra:route-pending'));
  }
  function showMarkers() {
    markers.clearLayers();
    for (const key of ['start', 'end']) if (endpoints[key]) L.marker([endpoints[key].lat, endpoints[key].lon]).addTo(markers).bindPopup(`${key === 'start' ? 'Start A' : 'Destination B'}: ${endpoints[key].label || 'Selected point'}`);
  }
  function setEndpoint(key, point) {
    endpoints[key] = { lat: Number(point.lat), lon: Number(point.lon), label: point.label || `${Number(point.lat).toFixed(5)}, ${Number(point.lon).toFixed(5)}` };
    showMarkers();
    if (!endpoints.start || !endpoints.end) { clearRoute('Choose the other endpoint to calculate a route.'); return; }
    clearRoute('Endpoints changed; calculating a new comparison…');
    scheduleCalculate();
  }
  function scheduleCalculate() { clearTimeout(calcTimer); calcTimer = setTimeout(calculateRoute, 220); }
  function comparison(route) {
    if (route.id === 'shortest') return 'Shortest-distance baseline.';
    const extra = `+${(Number(route.additional_distance_m || 0) / 1000).toFixed(1)} km versus shortest`;
    if (!route.comparison_is_lower_exposure) return `${extra}; measured reduction was not established.`;
    return `${extra}; mapped mean-class reduction ${Number(route.mean_class_reduction_pct || 0).toFixed(1)}%; high-class overlap reduction ${Number(route.high_very_high_reduction_percentage_points || 0).toFixed(1)} percentage points.`;
  }
  function metrics(route) {
    const c = route.mapped_coverage_pct;
    if (c == null) return 'Mapped exposure is unknown for this route.';
    return `Mean mapped class ${route.mean_relative_class == null ? 'unknown' : `${Number(route.mean_relative_class).toFixed(2)} / 5`}; high/very-high overlap ${route.high_very_high_pct == null ? 'unknown' : `${Number(route.high_very_high_pct).toFixed(1)}%`}; mapped ${Number(c).toFixed(1)}%; unknown ${(100 - Number(c)).toFixed(1)}%.`;
  }
  function selectRoute(id) {
    const selected = routeChoices.find((r) => r.id === id); if (!selected) return;
    selectedRouteId = id;
    updateMapsLink(selected);
    routeLines.forEach((line, routeId) => {
      const route = routeChoices.find((r) => r.id === routeId);
      const eligibleGreen = routeId !== 'shortest' && route.comparison_is_lower_exposure;
      line.setStyle({ color: routeId === id ? (eligibleGreen ? '#18804d' : routeId === 'shortest' ? '#1269bd' : '#64748b') : '#87929a', weight: routeId === id ? 7 : 4, opacity: routeId === id ? 0.98 : 0.38 });
    });
    document.querySelectorAll('.route-card').forEach((card) => card.classList.toggle('selected', card.dataset.routeId === id));
    $('route-distance').textContent = `${(Number(selected.distance_m) / 1000).toFixed(1)} km`;
    $('route-exposure').textContent = `${metrics(selected)} ${comparison(selected)}`;
    const warnings = [];
    if (selected.mapped_coverage_pct == null || Number(selected.mapped_coverage_pct) < 90) warnings.push('Exposure coverage is incomplete; uncovered segments are unknown, not low exposure.');
    if (Number(selected.high_very_high_pct || 0) > 0) warnings.push(`${Number(selected.high_very_high_pct).toFixed(1)}% of mapped route length overlaps the model’s high/very-high classes. These are relative experimental classes, not event or road-failure warnings.`);
    if (selected.comparison_note) warnings.push(selected.comparison_note);
    warnings.push('No verified statewide road-linked accident blackspot data are included.');
    $('route-warnings').textContent = warnings.join(' ');
    $('route-state').textContent = `${selected.label} selected`;
    window.dispatchEvent(new CustomEvent('safeyatra:route-selected', { detail: { route: selected } }));
  }
  function drawRoutes(routes) {
    routeChoices = routes || []; routeLayer.clearLayers(); routeLines.clear(); $('route-cards').replaceChildren();
    for (const route of routeChoices) {
      const green = route.id !== 'shortest' && route.comparison_is_lower_exposure;
      const line = L.geoJSON(route.geometry, { bubblingMouseEvents: false, style: { color: route.id === 'shortest' ? '#1269bd' : green ? '#18804d' : '#87929a', weight: 5, opacity: green ? 0.82 : 0.65 } }).addTo(routeLayer);
      line.eachLayer((part) => { part.options.bubblingMouseEvents = false; part.on('click', (event) => { if (event.originalEvent) { event.originalEvent.__safeYatraRouteClick = true; L.DomEvent.stopPropagation(event.originalEvent); } selectRoute(route.id); }); }); routeLines.set(route.id, line);
      const card = document.createElement('button'); card.type = 'button'; card.className = 'route-card'; card.dataset.routeId = route.id;
      const title = document.createElement('strong'); title.textContent = route.label;
      const distance = document.createElement('span'); distance.textContent = `${(route.distance_m / 1000).toFixed(1)} km`;
      const detail = document.createElement('small'); detail.textContent = `${metrics(route)} ${comparison(route)}`;
      card.append(title, distance, detail); card.addEventListener('click', () => selectRoute(route.id)); $('route-cards').append(card);
    }
    if (routeChoices.length) {
      const bounds = L.latLngBounds(); routeLines.forEach((line) => { if (line.getBounds().isValid()) bounds.extend(line.getBounds()); });
      if (bounds.isValid()) map.fitBounds(bounds.pad(0.12), { maxZoom: 12, paddingTopLeft: plannerPadding() }); selectRoute(routeChoices[0].id);
    }
  }
  async function calculateRoute() {
    if (!endpoints.start || !endpoints.end) return;
    const id = ++requestId; routeController?.abort(); routeController = new AbortController(); retryPayload = { start: endpoints.start, end: endpoints.end, exposure_preference: Number($('exposure-preference').value) };
    routeLayer.clearLayers(); routeLines.clear(); routeChoices = []; $('route-cards').replaceChildren(); $('route-distance').textContent = ''; $('route-exposure').textContent = ''; $('route-warnings').textContent = '';
    $('route-state').textContent = 'Calculating shortest and exposure-aware candidates…'; $('retry-route').classList.add('hidden');
    const controller = routeController; const timeout = setTimeout(() => controller.abort('timeout'), 90_000);
    try {
      const response = await fetch('/api/route', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(retryPayload), signal: controller.signal });
      const result = await response.json().catch(() => ({})); if (id !== requestId) return;
      if (!response.ok) { const error = new Error(result.error || 'Route calculation failed.'); error.status = response.status; error.code = result.code; throw error; }
      if (!Array.isArray(result.routes) || !result.routes.length) throw new Error('No route geometry was returned.');
      drawRoutes(result.routes);
      if (result.alternatives_message && result.routes.length < 2) notify(result.alternatives_message);
      $('map-status').textContent = `OSM mapped-road routes; endpoint snaps ${(Number(result.start_snap_m) || 0).toFixed(0)} m / ${(Number(result.end_snap_m) || 0).toFixed(0)} m. Experimental AHP exposure is not a safety prediction.`;
    } catch (error) {
      if (id !== requestId || error.name === 'AbortError' && controller.signal.reason !== 'timeout') return;
      const message = error.name === 'AbortError' ? 'Route request timed out. The server may be waking or busy; retry when ready.' : error.code === 'outside_state' ? 'Choose endpoints inside the Uttarakhand boundary.' : error.code === 'disconnected_roads' ? 'No connected mapped-road route was found between these snapped points.' : error.code === 'invalid_location' ? 'One endpoint is too far from a routable road or is invalid.' : error.status === 429 ? 'The route service is busy. Wait briefly and retry.' : error.status >= 500 ? 'The route service is waking or temporarily unavailable. Retry shortly.' : error.message;
      $('route-state').textContent = message; notify(message); $('retry-route').classList.remove('hidden');
      window.dispatchEvent(new CustomEvent('safeyatra:route-failed', { detail: { message } }));
    } finally { clearTimeout(timeout); if (id === requestId) routeController = null; }
  }
  async function search(key) {
    const query = $(`${key}-search`).value.trim(); if (query.length < 2) return notify('Enter at least two characters.');
    $('search-results').textContent = 'Searching within Uttarakhand…';
    try {
      const response = await fetch(`/api/search?q=${encodeURIComponent(query)}`); const data = await response.json(); if (!response.ok) throw new Error(data.error || 'Search is unavailable.');
      const buttons = (data.results || []).map((place) => { const button = document.createElement('button'); button.type = 'button'; button.className = 'result-item'; button.textContent = place.label; button.addEventListener('click', () => { $('search-results').replaceChildren(); setEndpoint(key, place); map.setView([place.lat, place.lon], 11); }); return button; });
      $('search-results').replaceChildren(...buttons); if (!buttons.length) $('search-results').textContent = data.message || 'No in-boundary search result.';
    } catch (error) { $('search-results').textContent = error.message; }
  }
  function roadStyle(feature) { const p = feature.properties || {}; const unknown = Number(p.unknown_coverage_pct ?? 100); const overlap = Number(p.high_or_very_high_coverage_pct ?? 0); return { color: unknown > 80 ? '#718096' : overlap >= 50 ? '#b42318' : overlap >= 20 ? '#d97706' : overlap > 0 ? '#eab308' : '#64748b', weight: 2.5, opacity: Number($('road-opacity').value) / 100 }; }
  async function loadRoads() {
    if (!$('toggle-road-exposure').checked) return;
    const id = ++roadRequestId; roadController?.abort(); roadController = new AbortController(); const b = map.getBounds(); const box = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].join(',');
    try { const response = await fetch(`/api/road-exposure?bbox=${encodeURIComponent(box)}`, { signal: roadController.signal }); const data = await response.json(); if (id !== roadRequestId) return; if (!response.ok) throw new Error(data.error || 'Road exposure layer unavailable.'); roadLayer.clearLayers(); roadLayer.addData(data); if (data.truncated) notify('Road overlay limited to 2,000 ways in view. Zoom in to inspect smaller areas.'); }
    catch (error) { if (error.name !== 'AbortError' && id === roadRequestId) notify(error.message); }
  }
  function localItems(key) { try { return JSON.parse(localStorage.getItem(key) || '[]'); } catch { return []; } }
  function renderSaved() { const place = localItems('safeyatra-uk-public-places'); const routes = localItems('safeyatra-uk-public-routes'); const lines = [...place.map((p) => `Place · ${p.label}`), ...routes.map((r) => `${r.label} · ${r.start} → ${r.end} · ${(r.distance_m / 1000).toFixed(1)} km`)]; $('local-saved-items').textContent = lines.slice(-10).join(' | ') || 'No local saves yet.'; }

  map.on('click', (event) => { if (event.originalEvent?.__safeYatraRouteClick) return; setEndpoint(setting, { lat: event.latlng.lat, lon: event.latlng.lng }); });
  $('set-start').addEventListener('click', () => { setting = 'start'; $('set-start').classList.add('selected'); $('set-end').classList.remove('selected'); });
  $('set-end').addEventListener('click', () => { setting = 'end'; $('set-end').classList.add('selected'); $('set-start').classList.remove('selected'); });
  document.querySelectorAll('.search-button').forEach((b) => b.addEventListener('click', () => search(b.dataset.field)));
  for (const key of ['start', 'end']) $(`${key}-search`).addEventListener('keydown', (e) => { if (e.key === 'Enter') search(key); });
  $('swap-points').addEventListener('click', () => { [endpoints.start, endpoints.end] = [endpoints.end, endpoints.start]; showMarkers(); if (endpoints.start && endpoints.end) { clearRoute('Endpoints swapped; recalculating…'); scheduleCalculate(); } else clearRoute('Choose a start and destination.'); });
  $('exposure-preference').addEventListener('input', (e) => { $('preference-value').textContent = e.target.value; if (endpoints.start && endpoints.end) { clearRoute('Updating exposure preference…'); scheduleCalculate(); } });
  $('retry-route').addEventListener('click', calculateRoute);
  $('toggle-districts').addEventListener('change', (e) => e.target.checked ? districtLayer.addTo(map) : map.removeLayer(districtLayer));
  $('toggle-ahp').addEventListener('change', (e) => e.target.checked ? ahpLayer.addTo(map) : map.removeLayer(ahpLayer));
  $('ahp-opacity').addEventListener('input', (e) => ahpLayer.setOpacity(Number(e.target.value) / 100));
  $('toggle-road-exposure').addEventListener('change', (e) => { $('road-legend').classList.toggle('hidden', !e.target.checked); if (e.target.checked) loadRoads(); else { ++roadRequestId; roadController?.abort(); roadLayer.clearLayers(); } });
  $('road-opacity').addEventListener('input', () => roadLayer.setStyle(roadStyle));
  map.on('moveend', () => { if ($('toggle-road-exposure').checked) { clearTimeout(roadTimer); roadTimer = setTimeout(loadRoads, 250); } });
  $('district-select').addEventListener('change', () => { const name = $('district-select').value; const layer = districtLayer.getLayers().find((l) => districtName(l.feature) === name); if (layer) map.fitBounds(layer.getBounds().pad(0.08)); else if (stateLayer.getBounds().isValid()) map.fitBounds(stateLayer.getBounds()); });
  $('save-route-local').addEventListener('click', () => { const route = routeChoices.find((r) => r.id === selectedRouteId); if (!route) return notify('Calculate and select a route first.'); const rows = localItems('safeyatra-uk-public-routes'); rows.push({ label: route.label, start: endpoints.start.label, end: endpoints.end.label, distance_m: route.distance_m, geometry: route.geometry, exposure: { mean_relative_class: route.mean_relative_class, mapped_coverage_pct: route.mapped_coverage_pct, unknown_distance_m: route.unknown_distance_m, high_very_high_pct: route.high_very_high_pct }, saved_at: new Date().toISOString() }); localStorage.setItem('safeyatra-uk-public-routes', JSON.stringify(rows.slice(-50))); renderSaved(); notify('Selected route saved on this device.'); });
  $('save-place-local').addEventListener('click', () => { if (!endpoints.end) return notify('Choose a destination first.'); const rows = localItems('safeyatra-uk-public-places'); rows.push(endpoints.end); localStorage.setItem('safeyatra-uk-public-places', JSON.stringify(rows.slice(-50))); renderSaved(); notify('Destination saved only on this device.'); });
  $('locate-me').addEventListener('click', () => { if (!navigator.geolocation) return notify('This browser does not support location access.'); navigator.geolocation.getCurrentPosition(async (p) => { const lat = p.coords.latitude, lon = p.coords.longitude; try { const r = await fetch(`/api/validate-location?lat=${lat}&lon=${lon}`); const d = await r.json(); if (!d.valid) return notify('Current location is outside the Uttarakhand boundary.'); setEndpoint(setting, { lat, lon, label: 'Current location (device)' }); } catch { notify('Could not validate current location. Check your connection.'); } }, (e) => notify(e.code === 1 ? 'Location permission was denied.' : e.code === 3 ? 'Location request timed out.' : 'Current location is unavailable.'), { timeout: 12000, maximumAge: 30000, enableHighAccuracy: false }); });
  $('install-app').addEventListener('click', async () => { if (!installPrompt) return notify('Use the browser menu and choose Install app or Add to Home Screen.'); installPrompt.prompt(); await installPrompt.userChoice; installPrompt = null; $('install-app').classList.add('hidden'); });
  window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); installPrompt = e; $('install-app').classList.remove('hidden'); });
  window.addEventListener('online', () => $('offline-banner').classList.add('hidden')); window.addEventListener('offline', () => $('offline-banner').classList.remove('hidden')); if (!navigator.onLine) $('offline-banner').classList.remove('hidden');
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && routeController) { routeController.abort(); clearRoute('Route request cancelled.'); } });

  fetch('/api/boundaries').then((r) => r.json()).then((d) => { stateLayer.addData(d.state); stateGeometryData = d.state?.features?.[0]?.geometry || null; districtLayer.addData(d.districts); map.fitBounds(stateLayer.getBounds().pad(0.04), {paddingTopLeft: plannerPadding()}); for (const f of d.districts.features || []) { const name = districtName(f); if (name === 'District') continue; const opt = document.createElement('option'); opt.value = name; opt.textContent = name; $('district-select').append(opt); } $('map-status').textContent = 'OSM boundaries loaded. Select route endpoints to compare candidates.'; }).catch(() => { $('map-status').textContent = 'OSM boundary data are unavailable.'; });
  fetch('/api/ahp').then((r) => r.json()).then((d) => { if (!d.available) throw new Error(); $('map-status').textContent = 'Terrain-only AHP candidate available; provisional and not independently validated.'; }).catch(() => { $('toggle-ahp').disabled = true; notify('The candidate susceptibility raster is not available in this asset package.'); });
  fetch('/api/road-exposure-districts').then((r) => r.json()).then((d) => { if (!d.available) throw new Error(d.message); const table = document.createElement('table'); table.innerHTML = '<thead><tr><th>District</th><th>Road km</th><th>Mapped %</th><th>Unknown %</th><th>High / very high % of mapped</th></tr></thead>'; const body = document.createElement('tbody'); for (const row of d.districts || []) { const tr = document.createElement('tr'); for (const value of [row.district, Number(row.road_length_km).toFixed(0), Number(row.mapped_coverage_pct).toFixed(1), Number(row.unknown_coverage_pct).toFixed(1), row.high_very_high_pct_of_mapped_length == null ? 'Unknown' : Number(row.high_very_high_pct_of_mapped_length).toFixed(1)]) { const td = document.createElement('td'); td.textContent = value; tr.append(td); } body.append(tr); } table.append(body); $('district-summary').replaceChildren(table); }).catch((e) => { $('district-summary').textContent = e.message || 'Exposure summary unavailable.'; });
  renderSaved(); if ('serviceWorker' in navigator) navigator.serviceWorker.register('/service-worker.js').catch(() => {});
  window.SafeYatraNavigationAdapter = {
    map,
    getSelectedRoute: () => routeChoices.find((route) => route.id === selectedRouteId) || null,
    getRoutes: () => routeChoices,
    getDestination: () => endpoints.end,
    isInBoundary: (lat, lon) => {
      if (!stateGeometryData) return false;
      const inRing = (ring) => { let inside = false; for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) { const [xi, yi] = ring[i], [xj, yj] = ring[j]; if ((yi > lat) !== (yj > lat) && lon < ((xj - xi) * (lat - yi)) / ((yj - yi) || Number.EPSILON) + xi) inside = !inside; } return inside; };
      const geometry = stateGeometryData;
      const polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.type === 'MultiPolygon' ? geometry.coordinates : [];
      return polygons.some((poly) => poly.length && inRing(poly[0]) && !poly.slice(1).some(inRing));
    },
    setStartFromGps: (lat, lon) => setEndpoint('start', { lat, lon, label: 'Current GPS position' }),
    notify: (message) => notify(message)
  };
})();
