const CACHE = "rdk-bets-shell-v6";
const SHELL = [
  "/offline.html",
  "/static/css/app.css?v=6",
  "/static/js/app.js?v=6",
  "/static/js/pro.js?v=6",
  "/static/fonts/inter-latin-400-normal.woff2",
  "/static/fonts/inter-latin-600-normal.woff2",
  "/static/fonts/inter-latin-700-normal.woff2",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/apple-touch-icon.png",
  "/static/icons/icon-32.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  // Never store a URL that carries the access key, and never cache API bodies.
  if (url.searchParams.has("key") || url.searchParams.has("install") || url.pathname.startsWith("/api/") || url.pathname === "/health" || url.pathname === "/docs" || url.pathname === "/openapi.json") {
    event.respondWith(fetch(event.request).catch(() => new Response(
      JSON.stringify({ detail: "Private" }),
      { status: 401, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } }
    )));
    return;
  }
  if (event.request.mode === "navigate") {
    event.respondWith((async () => {
      try {
        const response = await fetch(event.request);
        if (response.status === 401 || response.status === 429 || response.redirected) {
          return response;
        }
        if (response.ok && response.type === "basic") {
          const copy = response.clone();
          const cache = await caches.open(CACHE);
          await cache.put("/shell", copy);
        }
        return response;
      } catch (error) {
        return (await caches.match("/shell")) || (await caches.match("/offline.html")) || Response.error();
      }
    })());
    return;
  }
  event.respondWith(
    caches.match(event.request).then((cached) => cached || fetch(event.request).then((response) => {
      if (response.ok && url.pathname.startsWith("/static/")) {
        const copy = response.clone();
        caches.open(CACHE).then((cache) => cache.put(event.request, copy));
      }
      return response;
    }))
  );
});

// Web Push (iOS 16.4+ Home Screen apps, Android, desktop).
self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (error) { data = { body: event.data ? event.data.text() : "" }; }
  const title = data.title || "RDK BETS";
  event.waitUntil(self.registration.showNotification(title, {
    body: (data.body || "New high-confidence picks.") + " Not a guarantee.",
    icon: "/static/icons/icon-192.png",
    badge: "/static/icons/icon-192.png",
    tag: data.fixture_id || "rdk-bets",
    data: { url: "/?tab=god" },
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) => {
    for (const client of list) {
      if ("focus" in client) { client.navigate(target).catch(() => {}); return client.focus(); }
    }
    return self.clients.openWindow(target);
  }));
});
