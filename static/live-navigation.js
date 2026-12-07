(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const adapter = window.SafeYatraNavigationAdapter;
  if (!adapter || !$('nav-start')) return;

  const state = { active: false, watchId: null, route: null, lastFix: null, marker: null,
    offRouteCount: 0, lastRerouteAt: 0, waitingForRoute: false, spokenCue: '', wakeLock: null, wakeRequested: false };
  let weatherController = null, weatherRequestId = 0;

  const rad = (n) => n * Math.PI / 180;
  function haversine(a, b) {
    const dLat = rad(b[1] - a[1]), dLon = rad(b[0] - a[0]);
    const q = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a[1])) * Math.cos(rad(b[1])) * Math.sin(dLon / 2) ** 2;
    return 6371008.8 * 2 * Math.asin(Math.min(1, Math.sqrt(q)));
  }
  function bearing(a, b) {
    const p1 = rad(a[1]), p2 = rad(b[1]), dl = rad(b[0] - a[0]);
    return (Math.atan2(Math.sin(dl) * Math.cos(p2), Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dl)) * 180 / Math.PI + 360) % 360;
  }
  function routeCoordinates(geometry) {
    if (!geometry) return [];
    const parts = geometry.type === 'LineString' ? [geometry.coordinates] : geometry.type === 'MultiLineString' ? geometry.coordinates : [];
    return parts.flatMap((part) => part || []).filter((p) => Array.isArray(p) && Number.isFinite(Number(p[0])) && Number.isFinite(Number(p[1]))).map((p) => [Number(p[0]), Number(p[1])]);
  }
  function nearestProgress(coords, here) {
    if (coords.length < 2) return null;
    const latScale = 111320, lonScale = 111320 * Math.cos(rad(here[1]));
    const hx = here[0] * lonScale, hy = here[1] * latScale;
    let cumulative = 0, best = null;
    for (let i = 0; i < coords.length - 1; i += 1) {
      const a = coords[i], b = coords[i + 1];
      const ax = a[0] * lonScale, ay = a[1] * latScale, bx = b[0] * lonScale, by = b[1] * latScale;
      const dx = bx - ax, dy = by - ay, denom = dx * dx + dy * dy;
      const t = denom ? Math.max(0, Math.min(1, ((hx - ax) * dx + (hy - ay) * dy) / denom)) : 0;
      const px = ax + t * dx, py = ay + t * dy, off = Math.hypot(hx - px, hy - py);
      const segment = haversine(a, b);
      if (!best || off < best.off) best = { off, progress: cumulative + segment * t, withinSegment: segment * t, index: i, heading: bearing(a, b) };
      cumulative += segment;
    }
    if (best) best.total = cumulative;
    return best;
  }
  function nextCue(coords, nearest) {
    if (!nearest) return 'Route direction is unavailable.';
    let distanceAhead = Math.max(0, haversine(coords[nearest.index], coords[nearest.index + 1]) - nearest.withinSegment);
    const from = coords[nearest.index + 1];
    for (let i = nearest.index + 1; i < coords.length - 2; i += 1) {
      const inBearing = bearing(coords[i], coords[i + 1]), outBearing = bearing(coords[i + 1], coords[i + 2]);
      let delta = ((outBearing - inBearing + 540) % 360) - 180;
      const leg = haversine(coords[i + 1], coords[i + 2]);
      if (Math.abs(delta) >= 50 && leg >= 45) return { text: `In about ${Math.round(distanceAhead / 100) * 100} m, follow the ${delta > 0 ? 'right' : 'left'} bend.`, key: `turn-${i}`, distance: distanceAhead };
      distanceAhead += leg;
    }
    return { text: 'Continue along the mapped route. Street-name instructions are unavailable.', key: `continue-${nearest.index}`, distance: Infinity };
  }
  function setText(id, value) { if ($(id)) $(id).textContent = value; }
  function pointInRing(point, ring) {
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [xi, yi] = ring[i], [xj, yj] = ring[j];
      const crosses = (yi > point[1]) !== (yj > point[1]) && point[0] < ((xj - xi) * (point[1] - yi)) / ((yj - yi) || Number.EPSILON) + xi;
      if (crosses) inside = !inside;
    }
    return inside;
  }
  function pointInGeometry(geometry, lon, lat) {
    if (!geometry || !Number.isFinite(lon) || !Number.isFinite(lat)) return false;
    const polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.type === 'MultiPolygon' ? geometry.coordinates : [];
    return polygons.some((rings) => Array.isArray(rings) && rings.length > 0 && pointInRing([lon, lat], rings[0]) && !rings.slice(1).some((ring) => pointInRing([lon, lat], ring)));
  }
  function showAccuracy(position) {
    const accuracy = Number(position.coords.accuracy);
    setText('nav-accuracy', Number.isFinite(accuracy) ? `GPS accuracy ±${Math.round(accuracy)} m${accuracy > 50 ? ' · location may be imprecise' : ''}` : 'GPS accuracy unavailable.');
  }
  function announce(text, key) {
    if (key === state.spokenCue) return;
    state.spokenCue = key;
    if (!$('nav-voice').checked || !('speechSynthesis' in window)) return;
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(new SpeechSynthesisUtterance(text));
  }
  function updateMarker(position, heading) {
    const latlng = [position.coords.latitude, position.coords.longitude];
    if (!state.marker) {
      state.marker = L.marker(latlng, { icon: L.divIcon({ className: 'nav-location-icon', html: '<span aria-hidden="true">▲</span>', iconSize: [32, 32], iconAnchor: [16, 16] }), zIndexOffset: 1200 }).addTo(adapter.map);
    } else state.marker.setLatLng(latlng);
    const element = state.marker.getElement()?.querySelector('span');
    if (element) element.style.transform = `rotate(${Number.isFinite(heading) ? heading : 0}deg)`;
    adapter.map.setView(latlng, Math.max(adapter.map.getZoom(), 14), { animate: true, duration: 0.35 });
  }
  function progress(position) {
    const route = state.route;
    const coords = routeCoordinates(route?.geometry);
    const here = [position.coords.longitude, position.coords.latitude];
    const nearest = nearestProgress(coords, here);
    if (!nearest) { setText('nav-status', 'The selected route geometry is unavailable.'); return; }
    const remaining = Math.max(0, Number(route.distance_m || nearest.total) - nearest.progress);
    const cue = nextCue(coords, nearest);
    const speed = Number(position.coords.speed);
    const eta = Number.isFinite(speed) && speed > 1 ? ` · GPS-speed ETA about ${Math.round(remaining / speed / 60)} min` : ' · ETA unavailable (GPS speed not reported)';
    setText('nav-progress', `${(remaining / 1000).toFixed(1)} km remaining${eta}`);
    if (cue.distance < 1500) setText('nav-status', `${cue.text} · route offset ${Math.round(nearest.off)} m`);
    else setText('nav-status', `Following selected route · route offset ${Math.round(nearest.off)} m`);
    updateMarker(position, Number.isFinite(position.coords.heading) ? position.coords.heading : nearest.heading);
    announce(cue.text, cue.key);
    if (remaining < 35) { setText('nav-status', 'You appear to have reached the destination. GPS navigation remains active until you end it.'); }

    const accuracy = Number(position.coords.accuracy);
    const threshold = Math.max(80, Number.isFinite(accuracy) ? accuracy * 2.5 : 80);
    if (accuracy <= 100 && nearest.off > threshold) state.offRouteCount += 1;
    else state.offRouteCount = 0;
    const now = Date.now();
    if (state.offRouteCount >= 3 && now - state.lastRerouteAt > 30000 && !state.waitingForRoute) {
      state.lastRerouteAt = now; state.offRouteCount = 0; state.waitingForRoute = true;
      setText('nav-status', `Off-route position detected (±${Math.round(accuracy)} m GPS). Recalculating from your current location…`);
      adapter.notify('Rerouting because GPS shows you are away from the selected route. Your current coordinate is sent to SafeYatra for this route calculation.');
      adapter.setStartFromGps(position.coords.latitude, position.coords.longitude);
    }
  }
  function onPosition(position) {
    if (!state.active) return;
    state.lastFix = position; showAccuracy(position);
    if (!adapter.isInBoundary(position.coords.latitude, position.coords.longitude)) {
      setText('nav-status', 'GPS fix is outside the Uttarakhand boundary; navigation paused for this fix.');
      return;
    }
    if (Number(position.coords.accuracy) > 100) {
      updateMarker(position, position.coords.heading);
      setText('nav-status', 'GPS accuracy is too low for route progress or automatic rerouting. Waiting for a better fix.');
      return;
    }
    if (!state.waitingForRoute && state.route) progress(position);
    else updateMarker(position, position.coords.heading);
  }
  function stopNavigation(message = 'Navigation ended.') {
    if (state.watchId !== null && navigator.geolocation) navigator.geolocation.clearWatch(state.watchId);
    state.watchId = null; state.active = false; state.waitingForRoute = false; state.offRouteCount = 0; state.spokenCue = '';
    if (state.marker) adapter.map.removeLayer(state.marker);
    state.marker = null;
    if (state.wakeLock) state.wakeLock.release().catch(() => {});
    state.wakeLock = null; state.wakeRequested = false;
    if ('speechSynthesis' in window) window.speechSynthesis.cancel();
    $('nav-start').disabled = false; $('nav-stop').disabled = true; $('nav-wake').setAttribute('aria-pressed', 'false');
    setText('nav-status', message); setText('nav-progress', ''); setText('nav-accuracy', '');
  }
  async function startNavigation() {
    if (!navigator.geolocation) return adapter.notify('This browser does not support GPS location.');
    const selected = adapter.getSelectedRoute();
    if (!selected || !adapter.getDestination()) return adapter.notify('Calculate and select a route before starting navigation.');
    if (!navigator.onLine) return adapter.notify('Connect to the internet to start route navigation and calculate reroutes.');
    $('nav-start').disabled = true; setText('nav-status', 'Requesting browser location permission…');
    navigator.geolocation.getCurrentPosition(async (position) => {
      showAccuracy(position);
      try {
        const check = await fetch(`/api/validate-location?lat=${encodeURIComponent(position.coords.latitude)}&lon=${encodeURIComponent(position.coords.longitude)}`, { cache: 'no-store' });
        const validation = await check.json();
        if (!check.ok || !validation.valid) throw new Error(validation.error || 'Current location is outside Uttarakhand.');
        state.active = true; state.route = selected; state.waitingForRoute = true; state.lastFix = position;
        state.watchId = navigator.geolocation.watchPosition(onPosition, (error) => {
          const message = error.code === 1 ? 'GPS permission was denied; navigation stopped.' : error.code === 3 ? 'GPS timed out. Check location settings and retry.' : 'GPS signal is unavailable.';
          if (error.code === 1) stopNavigation(message); else setText('nav-status', message);
        }, { enableHighAccuracy: true, maximumAge: 2000, timeout: 15000 });
        updateMarker(position, position.coords.heading); $('nav-stop').disabled = false;
        setText('nav-status', 'Starting from current GPS position. Recalculating the selected destination route…');
        adapter.setStartFromGps(position.coords.latitude, position.coords.longitude);
      } catch (error) { $('nav-start').disabled = false; setText('nav-status', error.message); }
    }, (error) => {
      $('nav-start').disabled = false;
      setText('nav-status', error.code === 1 ? 'Location permission was denied.' : error.code === 3 ? 'GPS request timed out. Try again.' : 'Current GPS location is unavailable.');
    }, { enableHighAccuracy: true, maximumAge: 2000, timeout: 15000 });
  }
  async function setWakeLock(enabled) {
    state.wakeRequested = enabled;
    if (!enabled) { if (state.wakeLock) await state.wakeLock.release().catch(() => {}); state.wakeLock = null; $('nav-wake').setAttribute('aria-pressed', 'false'); $('nav-wake').textContent = 'Keep screen awake'; return; }
    if (!('wakeLock' in navigator)) { state.wakeRequested = false; return adapter.notify('Screen Wake Lock is not supported by this browser.'); }
    try { state.wakeLock = await navigator.wakeLock.request('screen'); $('nav-wake').setAttribute('aria-pressed', 'true'); $('nav-wake').textContent = 'Screen awake enabled'; state.wakeLock.addEventListener('release', () => { state.wakeLock = null; }); }
    catch { state.wakeRequested = false; adapter.notify('The browser could not keep the screen awake.'); }
  }
  async function loadWeather() {
    const route = adapter.getSelectedRoute();
    if (!route) return setText('weather-status', 'Select a route before requesting weather.');
    const routes = adapter.getRoutes();
    if (!navigator.onLine) return setText('weather-status', 'Offline: no new weather is available. No previous weather is stored on this device.');
    const id = ++weatherRequestId;
    weatherController?.abort(); weatherController = new AbortController();
    setText('weather-status', 'Requesting weather at up to 12 evenly spaced points along the selected route…');
    try {
      const response = await fetch('/api/weather-route', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ routes: routes.map((item) => ({ id: item.id, label: item.label, geometry: item.geometry })) }), signal: weatherController.signal });
      const data = await response.json();
      if (id !== weatherRequestId) return;
      if (!response.ok) throw new Error(data.error || 'Weather estimate unavailable.');
      const value = (weather, key, digits = 1) => weather[key] != null && Number.isFinite(Number(weather[key])) ? `${Number(weather[key]).toFixed(digits)}` : 'Unavailable';
      const lines = (data.routes || []).map(({ route_id, route_label, weather }) => {
        return [
          `${route_label} (${route_id}): ${weather.sample_count} corridor points.`,
          `Current rain, preceding 15 min max ${value(weather, 'current_rain_last_15min_mm_max')} mm; current modelled corridor minimum visibility ${value(weather, 'current_modelled_visibility_m_min', 0)} m.`,
          `Prior 24 h precipitation ${value(weather, 'previous_24h_precipitation_mm_mean')} mm mean (max ${value(weather, 'previous_24h_precipitation_mm_max')}); minimum modelled visibility ${value(weather, 'minimum_visibility_previous_24h_m', 0)} m.`,
          `Prior 72 h precipitation ${value(weather, 'previous_72h_precipitation_mm_mean')} mm mean.`,
          `Next 24 h forecast precipitation ${value(weather, 'next_24h_forecast_precipitation_mm_mean')} mm mean (max ${value(weather, 'next_24h_forecast_precipitation_mm_max')}); minimum modelled visibility ${value(weather, 'minimum_visibility_next_24h_m', 0)} m.`,
          `Temperature ${value(weather, 'current_temperature_c_mean')} °C mean; weather ${weather.weather_conditions?.join(', ') || 'unavailable'}.`,
          `Provider ${weather.provider_time_utc || 'time unavailable'}, fetched ${weather.fetched_at_utc}, cache ${weather.cache_hit ? 'hit' : 'fresh'}.`
        ].join(' ');
      });
      if (data.comparison?.available) lines.push(`Among these calculated options, lower next-24-hour forecast precipitation estimate: ${data.comparison.lowest_forecast_precipitation_route_id} (${value({ next: data.comparison.lowest_forecast_precipitation_mm_mean }, 'next')} mm mean). This is not a weather-weighted graph search or safety recommendation.`);
      else lines.push(data.comparison?.message || 'No route weather comparison is available.');
      lines.push(`${data.attribution}. Free API access is for non-commercial use. Values are model estimates, not rainfall-gauge observations, official warnings, active-landslide detections, or road-closure reports.`);
      setText('weather-status', lines.join(' '));
    } catch (error) {
      if (error.name !== 'AbortError' && id === weatherRequestId) setText('weather-status', `Weather unavailable: ${error.message} No weather-based route claim is made.`);
    }
  }

  $('nav-start').addEventListener('click', startNavigation);
  $('nav-stop').addEventListener('click', () => stopNavigation());
  $('nav-wake').addEventListener('click', () => setWakeLock(!state.wakeRequested));
  $('weather-route').addEventListener('click', loadWeather);
  window.addEventListener('safeyatra:route-selected', (event) => {
    state.route = event.detail?.route || null;
    if (state.active) {
      state.waitingForRoute = false; state.offRouteCount = 0; state.spokenCue = '';
      setText('nav-status', 'Route updated. GPS progress now follows the selected route geometry.');
      if (state.lastFix) progress(state.lastFix);
    }
  });
  window.addEventListener('safeyatra:route-pending', () => { if (state.active) { state.waitingForRoute = true; setText('nav-status', 'Route changed; waiting for the updated calculation.'); } });
  window.addEventListener('safeyatra:route-failed', (event) => {
    if (!state.active) return;
    state.waitingForRoute = true;
    setText('nav-status', `Updated route unavailable: ${event.detail?.message || 'retry the route calculation when connected.'}`);
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && state.wakeRequested && !state.wakeLock) setWakeLock(true);
  });
  window.addEventListener('offline', () => { if (state.active) setText('nav-status', 'Offline: GPS can display progress on the route already loaded, but new route calculations and weather are unavailable.'); });
  $('nav-start').disabled = !adapter.getSelectedRoute();
  window.addEventListener('safeyatra:route-selected', () => { $('nav-start').disabled = !adapter.getSelectedRoute(); });
})();
