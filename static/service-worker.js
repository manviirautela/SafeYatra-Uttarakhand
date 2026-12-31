const CACHE_NAME = 'safeyatra-uk-shell-v3';
const SHELL = ['/', '/static/app.css', '/static/app.js', '/static/public.css', '/static/public-app.js', '/static/live-navigation.js', '/static/vendor/leaflet/leaflet.css', '/static/vendor/leaflet/leaflet.js', '/static/icons/icon-192.png', '/static/icons/icon-512.png', '/static/icons/maskable-512.png', '/manifest.webmanifest'];
self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then(async (cache) => {
    await cache.addAll(SHELL);
    await Promise.allSettled(['/api/boundaries', '/api/analytics'].map(async (path) => {
      const response = await fetch(path); if (response.ok) await cache.put(path, response);
    }));
  }).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((key) => key.startsWith('safeyatra-uk-') && key !== CACHE_NAME).map((key) => caches.delete(key)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', (event) => {
  const request = event.request; const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/tiles/') || url.pathname.includes('openstreetmap.org')) return;
  if (url.pathname.startsWith('/api/')) {
    if (!['/api/boundaries', '/api/analytics'].includes(url.pathname)) return;
    event.respondWith(fetch(request).then((response) => {
      if (response.ok) { const copy = response.clone(); caches.open(CACHE_NAME).then((cache) => cache.put(request, copy)); }
      return response;
    }).catch(async () => (await caches.match(request)) || new Response(JSON.stringify({ error: 'Offline. Connect to refresh this information.' }), { status: 503, headers: { 'Content-Type': 'application/json' } })));
    return;
  }
  event.respondWith(fetch(request).then((response) => {
    if (response.ok && (request.mode === 'navigate' || SHELL.includes(url.pathname))) { const copy = response.clone(); caches.open(CACHE_NAME).then((cache) => cache.put(request, copy)); }
    return response;
  }).catch(async () => (await caches.match(request)) || (request.mode === 'navigate' ? await caches.match('/') : Response.error())));
});
