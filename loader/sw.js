// sw.js: serves the build you dropped on the loader page. The page stores each file of your ZIP in Cache Storage
// under ./play/<path>; this worker answers every request under ./play/ from there (the query string is ignored,
// so ./play/?fps=1 works). Nothing is fetched from the network for ./play/: a file not in your ZIP is a 404.
const CACHE = 'ck-build';
const PLAY = new URL('./play/', self.registration.scope).href;

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));

self.addEventListener('fetch', (e) => {
  const url = e.request.url.split('#')[0];
  if (!url.startsWith(PLAY) || e.request.method !== 'GET') return;
  e.respondWith((async () => {
    const path = new URL(url).pathname;
    const key = path.endsWith('/') ? path + 'index.html' : path;
    const cache = await caches.open(CACHE);
    const hit = await cache.match(new URL(key, self.location.origin).href, { ignoreSearch: true });
    return hit || new Response(`Not in your build: ${path}\n`, { status: 404, headers: { 'Content-Type': 'text/plain' } });
  })());
});
