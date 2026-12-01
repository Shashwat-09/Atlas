/*
 * Atlas's service worker (the phone app). It keeps the app's own files so Atlas opens instantly
 * from the home screen, and it shows notifications. It never stores anything from /api/ (your
 * chats, notes, clipboard): those always come live from the laptop.
 */
// Raise the number when the worker itself changes: activate then drops every older cache in full.
const SHELL = "atlas-shell-v2";
const SHELL_FILES = ["/", "/manifest.webmanifest", "/icon-180.png", "/icon-192.png"];

/**
 * Built files are named by their content's hash, so each new build adds new ones. Once a newer page is saved, the
 * saved /assets/ files that page no longer uses are deleted, so old builds don't pile up on the phone. "Uses" is
 * followed through the saved scripts and styles too, so a lazily loaded part (the 3D office) stays.
 */
const NAME = /[A-Za-z0-9_-][A-Za-z0-9._-]*\.(?:js|css|woff2|png|svg|webp)/g;

async function prune(cache, html) {
  const saved = new Map();
  for (const req of await cache.keys()) {
    const path = new URL(req.url).pathname;
    if (path.startsWith("/assets/")) saved.set(path.slice("/assets/".length), req);
  }
  const keep = new Set();
  const texts = [html];
  while (texts.length) {
    for (const m of texts.pop().matchAll(NAME)) {
      const name = m[0];
      if (keep.has(name) || !saved.has(name)) continue;
      keep.add(name);
      if (/\.(js|css)$/.test(name)) {
        const res = await cache.match(saved.get(name));
        if (res) texts.push(await res.text());
      }
    }
  }
  await Promise.all([...saved].filter(([name]) => !keep.has(name)).map(([, req]) => cache.delete(req)));
}

function savePage(res) {
  return Promise.all([caches.open(SHELL), res.clone().text()])
    .then(([c, html]) => c.put("/", res).then(() => prune(c, html)))
    .catch(() => {});
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(SHELL).then((c) => c.addAll(SHELL_FILES)).catch(() => {}).then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== SHELL).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;

  if (req.mode === "navigate") {
    // The page first from the laptop (it may be newer), the saved one when there's no network or
    // Atlas isn't answering (Tailscale says 502-504 when the laptop is up but Atlas isn't). The
    // saved app then shows "Can't reach your laptop" with Try Again, not a blank error page.
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok && url.pathname === "/") savePage(res.clone());
          if (res.status >= 500) return caches.match("/").then((r) => r || res);
          return res;
        })
        .catch(() => caches.match("/").then((r) => r || Response.error())),
    );
    return;
  }

  if (url.pathname.startsWith("/assets/")) {
    // Built files have the content's hash in their name, so a saved copy never goes stale.
    event.respondWith(
      caches.match(req).then((hit) => hit || fetch(req).then((res) => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(SHELL).then((c) => c.put(req, copy));
        }
        return res;
      })),
    );
    return;
  }

  if (SHELL_FILES.includes(url.pathname)) {
    event.respondWith(fetch(req).catch(() => caches.match(req).then((r) => r || Response.error())));
  }
});

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = {};
  }
  const title = data.title || "Atlas";
  event.waitUntil(
    self.registration.showNotification(title, {
      body: data.body || "",
      tag: data.tag || undefined,
      icon: "/icon-192.png",
      badge: "/icon-192.png",
      data: { tab: data.tab || "buddy" },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const tab = ["buddy", "agents", "notes", "clipboard", "laptop"].includes(event.notification.data?.tab)
    ? event.notification.data.tab
    : "buddy";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((wins) => {
      for (const w of wins) {
        if (new URL(w.url).origin === self.location.origin) {
          w.postMessage({ type: "open-tab", tab });
          return w.focus();
        }
      }
      return self.clients.openWindow(`/?tab=${tab}`);
    }),
  );
});
