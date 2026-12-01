/*
 * Pecunia service worker.
 *
 * Hand-written instead of a Workbox bundle because the interesting behaviour is
 * policy, not plumbing:
 *
 *   shell    network-first, falls back to the precached app shell and finally
 *            to /offline.html — so a cold start without a connection still
 *            renders the UI instead of Chrome's dinosaur.
 *   assets   cache-first: filenames are content-hashed by Vite, so a cache hit
 *            is always the right bytes.
 *   API GET  network-first; the last good response is replayed only when the
 *            network actually fails, flagged with X-Pecunia-Offline. Money
 *            figures must never be served stale while the backend is reachable.
 *   writes   never cached, never queued. Offline is a read-only mode and the UI
 *            says so.
 *
 * Financial data does get written to disk by the API cache, which is why
 * logout sends CLEAR_CACHES (see src/lib/auth.tsx) and Settings exposes the
 * same switch by hand.
 */

// Replaced at build time by the precache plugin in vite.config.ts.
self.__PECUNIA_BUILD__ = self.__PECUNIA_BUILD__ || "dev";
self.__PECUNIA_PRECACHE__ = self.__PECUNIA_PRECACHE__ || [
  "/index.html",
  "/offline.html",
  "/manifest.webmanifest",
  "/favicon.svg",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
];

const BUILD = self.__PECUNIA_BUILD__;
const PRECACHE = self.__PECUNIA_PRECACHE__;

const SHELL_CACHE = `pecunia-shell-${BUILD}`;
const STATIC_CACHE = "pecunia-static-v1";
const API_CACHE = "pecunia-api-v1";
const OWN_CACHES = /^pecunia-(shell|static|api)-/;

const MAX_API_ENTRIES = 80;
const MAX_STATIC_ENTRIES = 200;
const NAV_TIMEOUT_MS = 4000;
const API_TIMEOUT_MS = 9000;

/**
 * Endpoints whose responses are deliberately never replayed offline: raw import
 * payloads and backups are large, and connector/LLM settings carry credentials.
 */
const API_CACHE_EXCLUDE = [
  /^\/api\/export\//,
  /^\/api\/imports\//,
  /^\/api\/connectors/,
  /^\/api\/llm/,
  /^\/api\/auth\/(login|register|logout)/,
];

/* ------------------------------------------------------------------ install */

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(SHELL_CACHE);
      // One missing file must not abort the whole install.
      await Promise.allSettled(PRECACHE.map((url) => cache.add(new Request(url, { cache: "reload" }))));
      // Older clients keep working until the user accepts the update prompt.
      await self.skipWaiting();
    })(),
  );
});

/* ----------------------------------------------------------------- activate */

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keep = new Set([SHELL_CACHE, STATIC_CACHE, API_CACHE]);
      const names = await caches.keys();
      await Promise.all(
        names.filter((name) => OWN_CACHES.test(name) && !keep.has(name)).map((name) => caches.delete(name)),
      );
      await self.clients.claim();
    })(),
  );
});

/* -------------------------------------------------------------------- fetch */

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.headers.has("range")) return;

  if (request.mode === "navigate") {
    event.respondWith(handleNavigation(request));
    return;
  }
  if (url.pathname.startsWith("/api/")) {
    if (API_CACHE_EXCLUDE.some((pattern) => pattern.test(url.pathname))) return;
    event.respondWith(handleApi(request));
    return;
  }
  event.respondWith(handleAsset(request));
});

async function handleNavigation(request) {
  try {
    const response = await fetchWithTimeout(request, NAV_TIMEOUT_MS);
    if (response && response.ok) {
      const cache = await caches.open(SHELL_CACHE);
      void cache.put("/index.html", response.clone());
      return response;
    }
    throw new Error(`navigation ${response && response.status}`);
  } catch {
    const cached = await matchShell(request);
    if (cached) return cached;
    const offline = await caches.match("/offline.html", { cacheName: SHELL_CACHE });
    return offline || Response.error();
  }
}

/** Navigations to /spending or /transactions all resolve to the same shell. */
async function matchShell(request) {
  const cache = await caches.open(SHELL_CACHE);
  return (
    (await cache.match(request, { ignoreVary: true })) ||
    (await cache.match("/index.html", { ignoreVary: true })) ||
    (await cache.match("/", { ignoreVary: true })) ||
    null
  );
}

async function handleApi(request) {
  try {
    const response = await fetchWithTimeout(request, API_TIMEOUT_MS);
    if (!response) throw new Error("no response");
    if (response.ok) {
      const cacheControl = response.headers.get("cache-control") || "";
      if (!cacheControl.includes("no-store")) {
        const copy = response.clone();
        void cacheApiResponse(request, copy);
      }
    }
    return response;
  } catch {
    const cached = await readApiCache(request);
    if (cached) return cached;
    throw new Error("offline: no cached response");
  }
}

async function handleAsset(request) {
  const cache = await caches.open(STATIC_CACHE);
  const cached = await cache.match(request, { ignoreVary: true });
  if (cached) {
    // Content-hashed files never change; plain static files get revalidated.
    if (/\/assets\/.+[-.][A-Za-z0-9_-]{6,}\./.test(new URL(request.url).pathname)) return cached;
    void revalidate(request, cache);
    return cached;
  }
  const response = await fetch(request);
  if (response.ok && response.type === "basic") {
    void cache.put(request, response.clone()).then(() => trim(STATIC_CACHE, MAX_STATIC_ENTRIES));
  }
  return response;
}

async function revalidate(request, cache) {
  try {
    const response = await fetch(request);
    if (response.ok) await cache.put(request, response);
  } catch {
    /* stale copy stays in place */
  }
}

/* ------------------------------------------------------------------ caching */

async function cacheApiResponse(request, response) {
  const cache = await caches.open(API_CACHE);
  await cache.put(request, response);
  await trim(API_CACHE, MAX_API_ENTRIES);
}

async function readApiCache(request) {
  const cache = await caches.open(API_CACHE);
  const cached = await cache.match(request, { ignoreVary: true });
  if (!cached) return null;
  const headers = new Headers(cached.headers);
  headers.set("X-Pecunia-Offline", "1");
  return new Response(await cached.blob(), {
    status: cached.status,
    statusText: cached.statusText,
    headers,
  });
}

/** Cache keys iterate in insertion order, so the oldest entries go first. */
async function trim(cacheName, maxEntries) {
  const cache = await caches.open(cacheName);
  const keys = await cache.keys();
  const excess = keys.length - maxEntries;
  if (excess <= 0) return;
  await Promise.all(keys.slice(0, excess).map((key) => cache.delete(key)));
}

function fetchWithTimeout(request, timeoutMs) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`timeout ${timeoutMs}ms`)), timeoutMs);
    fetch(request).then(
      (response) => {
        clearTimeout(timer);
        resolve(response);
      },
      (error) => {
        clearTimeout(timer);
        reject(error);
      },
    );
  });
}

/* ----------------------------------------------------------------- messages */

// Only one message is needed: the reload button hands control to a freshly
// installed worker. Cache inspection and clearing happen from the window, where
// the same CacheStorage API is available without a round trip.
self.addEventListener("message", (event) => {
  if ((event.data || {}).type === "SKIP_WAITING") void self.skipWaiting();
});
