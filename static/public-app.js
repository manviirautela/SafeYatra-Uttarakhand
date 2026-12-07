(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const map = L.map('map', { zoomControl: true, preferCanvas: true }).setView([30.25, 79.0], 7);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; OpenStreetMap contributors' }).addTo(map);
  const stateLayer = L.geoJSON(null, { style: { color: '#124a43', weight: 2, fillOpacity: 0 } }).addTo(map);
  const districts = L.geoJSON(null, { style: { color: '#506c66', weight: 0.7, fillOpacity: 0 }, onEachFeature: (f, layer) => layer.bindTooltip(f.properties?.district_name || f.properties?.name || 'District', { sticky: true }) }).addTo(map);
  const routeLayer = L.layerGroup().addTo(map), markerLayer = L.layerGroup().addTo(map);
  const points = { start: null, end: null }; let setting = 'start', requestId = 0, controller = null, busy = false;
  let retryPayload = null; let deferredInstall = null; let toastTimer = null;
  function notify(message) { const el = $('toast'); el.textContent = message; el.classList.remove('hidden'); clearTimeout(toastTimer); toastTimer = setTimeout(() => el.classList.add('hidden'), 6500); }
  function label(id, text) { const line = document.createElement('button'); line.type = 'button'; line.className = 'route-card selected'; line.textContent = text; line.addEventListener('click', () => map.fitBounds(routeLayer.getBounds(), { padding: [30, 30] })); $(id).replaceChildren(line); }
  function showPoints() {
    markerLayer.clearLayers();
    for (const [key, point] of Object.entries(points)) if (point) L.marker([point.lat, point.lon]).addTo(markerLayer).bindPopup(`${key === 'start' ? 'Start' : 'Destination'}: ${point.label}`);
  }
  function clearRoute(message) { ++requestId; controller?.abort(); controller = null; busy = false; routeLayer.clearLayers(); $('route-distance').textContent = ''; $('route-exposure').textContent = ''; $('route-cards').replaceChildren(); $('retry-route').classList.add('hidden'); $('route-state').textContent = message; }
  function renderRoute(data, id) {
    if (id !== requestId) return;
    const route = (data.routes || [])[0]; if (!route?.geometry) throw new Error('The routing service returned no route geometry.');
    routeLayer.clearLayers(); const line = L.geoJSON(route.geometry, { style: { color: '#1769aa', weight: 6, opacity: 0.92 } }).addTo(routeLayer);
    $('route-distance').textContent = `${(route.distance_m / 1000).toFixed(1)} km`;
    $('route-exposure').textContent = 'Shortest mapped-road distance only. No hazard or exposure assessment is available in this public preview.';
    $('route-state').textContent = 'Route calculated'; label('route-cards', `Shortest mapped-road route · ${(route.distance_m / 1000).toFixed(1)} km`);
    line.on('click', () => map.fitBounds(line.getBounds(), { padding: [30, 30] }));
    const bounds = line.getBounds(); if (bounds.isValid()) map.fitBounds(bounds, { padding: [40, 40], maxZoom: 12 });
    $('retry-route').classList.add('hidden');
  }
  async function calculate(payload) {
    if (busy) return; retryPayload = payload; busy = true; const id = ++requestId; controller = new AbortController();
    $('route-state').textContent = 'Calculating shortest route…'; $('retry-route').classList.add('hidden');
    const timeout = setTimeout(() => controller?.abort('timeout'), 60000);
    try {
      const response = await fetch('/api/route', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload), signal: controller.signal });
      const data = await response.json().catch(() => ({})); if (id !== requestId) return;
      if (!response.ok) { const error = new Error(data.error || 'Route request failed.'); error.status = response.status; error.code = data.code; throw error; }
      renderRoute(data, id);
    } catch (error) {
      if (id !== requestId) return;
      if (error.name === 'AbortError') { $('route-state').textContent = 'Route request timed out. Check the connection and retry.'; }
      else if (error.status === 422 || error.code === 'outside_state') { $('route-state').textContent = 'Choose points inside the mapped state boundary.'; }
      else if (error.status === 429 || error.status >= 500) { $('route-state').textContent = 'Routing service is waking up or busy. Retry shortly.'; }
      else { $('route-state').textContent = error.message || 'Could not calculate this route.'; }
      notify($('route-state').textContent); $('retry-route').classList.remove('hidden');
    } finally { clearTimeout(timeout); if (id === requestId) { busy = false; controller = null; } }
  }
  function setPoint(key, p) { points[key] = p; showPoints(); if (!points.start || !points.end) { clearRoute('Choose the other endpoint to calculate a route.'); return; } const payload = { start: { lon: points.start.lon, lat: points.start.lat }, end: { lon: points.end.lon, lat: points.end.lat } }; clearRoute('Calculating new endpoints…'); calculate(payload); }
  document.querySelectorAll('.search-button').forEach((button) => button.addEventListener('click', async () => {
    const key = button.dataset.field, query = $(`${key}-search`).value.trim(); if (query.length < 2) { notify('Enter at least two characters to search.'); return; }
    $('search-results').textContent = 'Searching…';
    try {
      const response = await fetch(`/api/search?q=${encodeURIComponent(query)}`); const data = await response.json();
      if (!response.ok) throw new Error(data.error || 'Location search is unavailable.');
      const buttons = (data.results || []).map((place) => { const item = document.createElement('button'); item.type = 'button'; item.className = 'result-item'; item.textContent = place.label; item.addEventListener('click', () => { setPoint(key, place); $('search-results').replaceChildren(); map.setView([place.lat, place.lon], 11); }); return item; });
      $('search-results').replaceChildren(...buttons); if (!buttons.length) notify('No in-boundary result found for that search.');
    } catch (error) { $('search-results').replaceChildren(); notify(error.message || 'Location search is temporarily unavailable.'); }
  }));
  $('set-start').addEventListener('click', () => { setting = 'start'; $('set-start').classList.add('selected'); $('set-end').classList.remove('selected'); });
  $('set-end').addEventListener('click', () => { setting = 'end'; $('set-end').classList.add('selected'); $('set-start').classList.remove('selected'); });
  $('swap-points').addEventListener('click', () => { const old = points.start; points.start = points.end; points.end = old; showPoints(); if (points.start && points.end) calculate({ start: { lon: points.start.lon, lat: points.start.lat }, end: { lon: points.end.lon, lat: points.end.lat } }); else clearRoute('Choose a start and destination.'); });
  map.on('click', (event) => setPoint(setting, { lat: event.latlng.lat, lon: event.latlng.lng, label: `${event.latlng.lat.toFixed(5)}, ${event.latlng.lng.toFixed(5)}` }));
  $('toggle-districts').addEventListener('change', (event) => event.target.checked ? districts.addTo(map) : map.removeLayer(districts));
  $('save-route-local').addEventListener('click', () => { if (!points.start || !points.end || !$('route-distance').textContent) return notify('Calculate a route before saving it.'); const saved = JSON.parse(localStorage.getItem('safeyatra_public_routes') || '[]'); saved.unshift({ start: points.start.label, end: points.end.label, distance: $('route-distance').textContent, savedAt: new Date().toISOString() }); localStorage.setItem('safeyatra_public_routes', JSON.stringify(saved.slice(0, 10))); renderSaved(); notify('Route saved on this device.'); });
  function renderSaved() { const items = JSON.parse(localStorage.getItem('safeyatra_public_routes') || '[]'); $('local-saved-items').textContent = items.length ? `Saved on this device: ${items.map((r) => `${r.start} → ${r.end} (${r.distance})`).join(' · ')}` : ''; } renderSaved();
  $('retry-route').addEventListener('click', () => { if (retryPayload) calculate(retryPayload); });
  $('district-select').addEventListener('change', () => { const name = $('district-select').value; if (!name) { const bounds = stateLayer.getBounds(); if (bounds.isValid()) map.fitBounds(bounds); return; } const layer = districts.getLayers().find((l) => (l.feature.properties?.district_name || l.feature.properties?.name) === name); if (layer) map.fitBounds(layer.getBounds(), { padding: [30, 30] }); });
  $('locate-me').addEventListener('click', () => { if (!navigator.geolocation) return notify('This browser does not provide location access.'); $('route-state').textContent = 'Waiting for location permission…'; navigator.geolocation.getCurrentPosition(async (position) => { const { latitude: lat, longitude: lon } = position.coords; try { const check = await fetch(`/api/validate-location?lat=${lat}&lon=${lon}`); const result = await check.json(); if (!result.valid) return notify('Your current position is outside this state boundary.'); setPoint(setting, { lat, lon, label: 'My current location' }); } catch { notify('Could not verify location. Check the connection and try again.'); } }, (error) => notify(error.code === 1 ? 'Location permission was denied.' : error.code === 3 ? 'Location request timed out.' : 'Current location is unavailable.'), { enableHighAccuracy: false, timeout: 12000, maximumAge: 30000 }); });
  window.addEventListener('beforeinstallprompt', (event) => { event.preventDefault(); deferredInstall = event; $('install-app').classList.remove('hidden'); });
  $('install-app').addEventListener('click', async () => { if (!deferredInstall) return; deferredInstall.prompt(); await deferredInstall.userChoice; deferredInstall = null; $('install-app').classList.add('hidden'); });
  window.addEventListener('online', () => $('offline-banner').classList.add('hidden')); window.addEventListener('offline', () => $('offline-banner').classList.remove('hidden')); if (!navigator.onLine) $('offline-banner').classList.remove('hidden');
  fetch('/api/boundaries').then((r) => r.json()).then((data) => { stateLayer.addData(data.state); districts.addData(data.districts); const bounds = stateLayer.getBounds(); if (bounds.isValid()) map.fitBounds(bounds, { padding: [20, 20] }); const names = (data.districts.features || []).map((f) => f.properties?.district_name || f.properties?.name).filter(Boolean).sort(); for (const name of names) { const option = document.createElement('option'); option.value = name; option.textContent = name; $('district-select').append(option); } $('map-status').textContent = 'OSM community boundaries loaded. Select A or B, then tap the map.'; }).catch(() => { $('map-status').textContent = 'Boundary data unavailable. The base map may still be used.'; });
  fetch('/api/osm-assets').then((r) => r.ok ? r.json() : Promise.reject()).then((data) => { const links = (data.files || []).map((file) => { const link = document.createElement('a'); link.href = file.url; link.textContent = `${file.name} (${(file.bytes / 1048576).toFixed(1)} MiB)`; link.download = ''; return link; }); $('osm-downloads').replaceChildren(...links.map((link) => { const row = document.createElement('p'); row.append(link); return row; })); }).catch(() => { $('osm-downloads').textContent = 'The OSM data package is not available in this deployment.'; });
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/service-worker.js').catch(() => {});
})();
