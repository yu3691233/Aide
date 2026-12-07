'use strict';

// Cache only the public shell. Requests for bridge data and all writes go straight
// to the network, so stale data cannot appear to be live or dispatch twice.
const CACHE_PREFIX = 'aidelink-mobile-shell-';
const CACHE_NAME = `${CACHE_PREFIX}v8`;
const SHELL = [
  '/mobile/',
  '/static/mobile/mobile.css',
  '/static/mobile/mobile.js',
  '/static/mobile/mobile-pairing.js',
  '/static/mobile/mobile-composer.js',
  '/static/mobile/mobile-tools.js',
  '/static/mobile/mobile-batch.js',
  '/static/mobile/icon-180.png',
  '/static/mobile/icon-192.png',
  '/static/mobile/icon-512.png',
  '/static/mobile/icon-maskable-512.png',
];
const SHELL_PATHS = new Set(SHELL);

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL)));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(
    keys.filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
      .map((key) => caches.delete(key)),
  )).then(() => self.clients.claim()));
});

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') self.skipWaiting();
});

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== self.location.origin ||
      !SHELL_PATHS.has(url.pathname)) return;

  // Prefer fresh assets; use the installed shell only when the network fails.
  event.respondWith(fetch(event.request).then(async (response) => {
    if (response.ok && !response.redirected && response.type !== 'opaque') {
      // Storage eviction/quota failure must not discard a successful response.
      try {
        const cache = await caches.open(CACHE_NAME);
        await cache.put(url.pathname, response.clone());
      } catch (_) {
        // Online use is still possible when the browser refuses local storage.
      }
    }
    return response;
  }).catch(async () => {
    const cached = await caches.match(url.pathname, { cacheName: CACHE_NAME });
    return cached || Response.error();
  }));
});
