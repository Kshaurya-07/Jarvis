// Jarvis Mobile Companion Service Worker
const CACHE_NAME = "jarvis-mobile-v30";
const APP_SHELL = [
  "./",
  "./index.html",
  "./style.css",
  "./app.js",
  "./manifest.webmanifest",
  "./icons/icon-192.png",
  "./icons/icon-512.png"
];
// Shell assets are served network-first so a new deploy is never stale.
const SHELL_FILES = ["index.html", "style.css", "app.js", "manifest.webmanifest"];

function isShellAsset(url) {
  // A directory URL ("/mobile/" or "/mobile/?login=success") is index.html.
  if (url.pathname.endsWith("/")) return true;
  const file = url.pathname.split("/").pop();
  return SHELL_FILES.includes(file);
}

// Query strings (e.g. ?login=success) must not create cache variants of
// shell assets: the cache key for a shell asset is its bare path.
function cacheKeyFor(request) {
  const url = new URL(request.url);
  if (isShellAsset(url)) return url.origin + url.pathname;
  return request.url;
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) =>
      // One bad asset must not fail the whole install: cache each asset
      // individually and keep whatever succeeds.
      Promise.allSettled(APP_SHELL.map((asset) => cache.add(asset)))
    )
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => {
      return Promise.all(
        keys.map((key) => {
          if (key !== CACHE_NAME) {
            return caches.delete(key);
          }
        })
      );
    })
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  // Only GET requests are cacheable; let everything else pass through.
  if (event.request.method !== "GET") return;

  const url = new URL(event.request.url);

  // Network-only for API calls and health checks to ensure live agent operations
  if (url.pathname.startsWith("/api") || url.pathname.startsWith("/health")) {
    event.respondWith(fetch(event.request));
    return;
  }

  const cacheKey = cacheKeyFor(event.request);

  if (isShellAsset(url)) {
    // Network-first for the shell: a new deploy must reach the user at
    // once, not after the old cache expires. Falls back to cache offline.
    event.respondWith(
      fetch(event.request).then((networkResponse) => {
        if (networkResponse && networkResponse.ok) {
          const responseToCache = networkResponse.clone();
          caches.open(CACHE_NAME).then((cache) => {
            cache.put(cacheKey, responseToCache);
          });
        }
        return networkResponse;
      }).catch(async () => {
        const cached = await caches.match(cacheKey, { ignoreSearch: true });
        if (cached) return cached;
        // Offline with nothing cached for this asset: fall back to the
        // cached app shell so the PWA still opens instead of erroring.
        if (event.request.mode === "navigate") {
          const shell = await caches.match("./index.html", { ignoreSearch: true })
            || await caches.match("./", { ignoreSearch: true });
          if (shell) return shell;
        }
        return new Response("Offline", { status: 504 });
      })
    );
    return;
  }

  // Stale-while-revalidate for static UI assets (icons, manifest).
  event.respondWith(
    caches.match(cacheKey, { ignoreSearch: true }).then((cachedResponse) => {
      const fetchPromise = fetch(event.request).then((networkResponse) => {
        if (networkResponse && networkResponse.status === 200) {
          const responseToCache = networkResponse.clone();
          caches.open(CACHE_NAME).then((cache) => {
            cache.put(cacheKey, responseToCache);
          });
        }
        return networkResponse;
      }).catch(() => cachedResponse || new Response("Offline", { status: 504 }));

      return cachedResponse || fetchPromise;
    })
  );
});

// Piece 8: proactive push notifications (Phase 1 — reminders only).
// Piece 15: briefing pushes use the same generic handler (type
// "briefing", no reminder_id); tapping one opens the Companion.
// The server sends JSON {title, body, tag, url, type, reminder_id};
// anything else falls back to plain text, then to a default body.
// Piece 9: after showing the notification, the payload is also
// postMessage'd to any open Companion tab so the avatar lights its
// attention cue while the app is open — the in-app echo of this push.
// A closed tab still gets the notification above; an open one gets both.
self.addEventListener("push", (event) => {
  let data = {};
  if (event.data) {
    try {
      data = event.data.json();
    } catch (_) {
      data = { body: event.data.text() };
    }
  }
  const body = data.body || "Jarvis has an update for you.";
  event.waitUntil(
    (async () => {
      await self.registration.showNotification("Jarvis", {
        body: body,
        tag: data.tag || "jarvis",
        data: { url: (data.url || "/mobile/"), type: data.type || "update", reminder_id: data.reminder_id || null },
        requireInteraction: false,
      });
      const clientList = await clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const client of clientList) {
        client.postMessage({
          type: "jarvis-push",
          title: data.title || "Jarvis",
          body: body,
          url: (data.url || "/mobile/"),
          type: data.type || "update",
          reminder_id: data.reminder_id || null,
        });
      }
    })()
  );
});

// Tapping a notification opens the Companion, or focuses it if it is
// already open in a tab.
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/mobile/";
  event.waitUntil(
    clients.matchAll({ type: "window", includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        if (client.url.includes("/mobile/")) {
          // Piece 9: the user acted on the notification — clear the
          // avatar's attention cue in the open Companion.
          client.postMessage({ type: "jarvis-push-acted" });
          return client.focus();
        }
      }
      return clients.openWindow(url);
    })
  );
});

// Piece 9: dismissing a notification also clears the avatar's
// attention cue in any open Companion tab.
self.addEventListener("notificationclose", (event) => {
  event.waitUntil(
    clients.matchAll({ type: "window", includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        client.postMessage({ type: "jarvis-push-acted" });
      }
    })
  );
});
