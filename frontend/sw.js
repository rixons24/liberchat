// Lets LiberChat be installed and open when the connection is poor.
// The network always comes first, so a fix reaches people straight away.
// Messages, media and API answers are never cached.

const CACHE_NAME = "liberchat-shell-v2";
const SHELL_ASSETS = ["./", "./index.html", "./manifest.json", "./icon-192.png", "./icon-512.png"];
const SHELL_URLS = new Set(SHELL_ASSETS.map((a) => new URL(a, self.location).pathname));

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) =>
    Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))));
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin || !SHELL_URLS.has(url.pathname)) return;
  event.respondWith(
    fetch(event.request).then((resp) => {
      if (resp.ok && !url.search) {
        const copy = resp.clone();
        event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy)));
      }
      return resp;
    }).catch(() => caches.match(event.request, { ignoreSearch: true }))
  );
});
