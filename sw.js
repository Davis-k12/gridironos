/* GridironOS offline support.
   Always asks the internet first, so nothing goes stale while there is a connection.
   The saved copy is used only when the connection fails or takes too long. */
var CACHE = "gridironos-v1";
var CORE = ["/", "/manifest.webmanifest", "/icons/icon-192.png", "/icons/apple-touch-icon.png",
  "/data/weekly_radar.json", "/data/accuracy.json", "/data/sleeper_players_min.json", "/data/player_ids.json",
  "/js/dynasty-store.js", "/js/dynasty-sync.js", "/js/dynasty-import.js", "/js/dynasty-value.js", "/js/draft-coach.js", "/js/dynasty-draft.js", "/js/chop.js", "/data/dynasty_values.json", "/data/player_trends.json", "/data/breakout_year.json"];
var WAIT_MS = 6000;

self.addEventListener("install", function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) {
    return Promise.all(CORE.map(function (u) {
      return fetch(u, { cache: "no-store" }).then(function (r) { if (r.ok) return c.put(u, r); }).catch(function () {});
    }));
  }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener("activate", function (e) {
  e.waitUntil(caches.keys().then(function (ks) {
    return Promise.all(ks.filter(function (k) { return k !== CACHE; }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

// Saved answers are marked, so the app can say it is showing older numbers
function marked(res) {
  var h = new Headers(res.headers);
  h.set("x-gridironos-saved", "1");
  return res.blob().then(function (b) { return new Response(b, { status: res.status, headers: h }); });
}

self.addEventListener("fetch", function (e) {
  var req = e.request, url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== self.location.origin || url.pathname.indexOf("/api/") === 0) return;
  var page = req.mode === "navigate";
  var key = page ? "/" : url.pathname;
  e.respondWith(caches.open(CACHE).then(function (c) {
    var live = fetch(req).then(function (r) {
      // Never save a redirect or an error over a good copy
      if (r.ok && !r.redirected && (!page || url.pathname === "/")) {
        var copy = r.clone();
        e.waitUntil(c.put(key, copy).catch(function () {}));
      }
      return r;
    });
    return c.match(key).then(function (saved) {
      if (!saved) return live;
      var slow = new Promise(function (ok) { setTimeout(ok, WAIT_MS, null); });
      return Promise.race([live.catch(function () { return null; }), slow]).then(function (r) {
        return r && r.status < 500 ? r : marked(saved);
      });
    });
  }));
});
