// Cross-origin isolation for static hosting. GPL-2.0-or-later.
//
// The emulator cores run on WebAssembly pthreads, which need
// SharedArrayBuffer, which browsers only enable on cross-origin isolated
// pages (Cross-Origin-Opener-Policy + Cross-Origin-Embedder-Policy
// headers). tools/serve.py sends those headers itself. Plain static hosts
// (python3 -m http.server, GitHub Pages, ...) do not, so this service
// worker adds them to every same-origin response it serves. Registered
// by index.html only when the page is not already isolated. Service
// workers require a secure context: http://localhost, http://127.0.0.1
// or https.
"use strict";

// The worker itself keeps nothing. The page keeps calculator files in the
// Cache Storage named below, checked against the SHA-256 each release lists;
// any other emu-web cache is from an older release and is deleted on update.
const ASSET_CACHE = "emu-web-assets-v1";

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(Promise.all([
  self.clients.claim(),
  caches.keys().then((names) => Promise.all(names
    .filter((name) => name.startsWith("emu-web-") && name !== ASSET_CACHE)
    .map((name) => caches.delete(name)))).catch(() => {}),
])));

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.cache === "only-if-cached" && request.mode !== "same-origin") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;     // never touch other origins
  // Development trace beacons have no endpoint on a static host.
  if (url.pathname.endsWith("/trace")) {
    event.respondWith(new Response(null, { status: 204 }));
    return;
  }
  const responsePromise = request.mode === "navigate"
    ? fetch(request, { cache: "no-cache" })
    : fetch(request);
  event.respondWith(responsePromise.then((response) => {
    if (response.status === 0) return response;          // opaque: pass through
    const headers = new Headers(response.headers);
    headers.set("Cross-Origin-Opener-Policy", "same-origin");
    headers.set("Cross-Origin-Embedder-Policy", "require-corp");
    headers.set("Cross-Origin-Resource-Policy", "same-origin");
    return new Response(response.body, {
      status: response.status, statusText: response.statusText, headers,
    });
  }));
});
