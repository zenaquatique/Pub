// v3 — Réseau d'abord (toujours la dernière version) ; jamais d'API en cache (données financières).
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin || u.pathname.startsWith("/api/")) return;
  e.respondWith(fetch(e.request).then(r => {
    const copy = r.clone();
    caches.open("shell").then(c => c.put(e.request, copy));
    return r;
  }).catch(() => caches.match(e.request)));
});
