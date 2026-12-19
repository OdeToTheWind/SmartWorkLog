/* Smart WorkLog AI - Service Worker (installable PWA, offline app shell)
   v4 - 2026-12: API responses are NEVER cached any more. Earlier versions cached every
   authenticated /api/* response in a shared cache, so the next person on the same device
   could read the previous user's tasks/people offline. Bumping the cache name deletes
   those old caches on activate.
   v3 - network-first for HTML navigations; hashed /static/* bundles bypass the SW. */
const CACHE = "worklog-cache-v4";
const CORE = ["/manifest.json"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(CORE).catch(() => {})));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);

  // Only handle same-origin requests; the API may live on another origin.
  if (url.origin !== self.location.origin) return;

  // Never cache hashed static bundles — webpack already cache-busts them by URL.
  if (url.pathname.startsWith("/static/")) return;

  // Never cache API data (private, per-user, may carry ?auth= tokens).
  if (url.pathname.startsWith("/api/")) return;

  // Network-first for HTML / navigation requests — guarantees the latest
  // index.html (with the latest bundle hashes) on every visit when online.
  const isHTML =
    req.mode === "navigate" ||
    (req.headers.get("accept") || "").includes("text/html");
  if (isHTML) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE).then((c) => c.put("/", copy)).catch(() => {});
          }
          return res;
        })
        .catch(async () => (await caches.match("/")) || (await caches.match("/index.html")) || Response.error())
    );
    return;
  }

  // Everything else (icons, manifest, fonts) — cache-first
  event.respondWith(
    caches.match(req).then(
      (cached) =>
        cached ||
        fetch(req).then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {});
          }
          return res;
        })
    )
  );
});
