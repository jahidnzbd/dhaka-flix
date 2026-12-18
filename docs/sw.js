/* Dhaka Flix - offline shell + always-fresh catalogue.
   Network first for the app and its data, so a new scan reaches the TV on reload. */
var SHELL = 'dhakaflix-shell-v12';
var DATA = 'dhakaflix-data-v12';
var ASSETS = ['./manifest.json', './icon-192.png', './icon-512.png'];

self.addEventListener('install', function (e) {
  e.waitUntil(caches.open(SHELL).then(function (c) { return c.addAll(ASSETS); })
    .then(function () { return self.skipWaiting(); }));
});

self.addEventListener('activate', function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== SHELL && k !== DATA; })
      .map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

function networkFirst(req, cacheName) {
  return fetch(req, { cache: 'no-store' }).then(function (r) {
    if (r && r.ok) {
      var copy = r.clone();
      caches.open(cacheName).then(function (c) { c.put(req, copy); });
    }
    return r;
  }).catch(function () {
    return caches.match(req).then(function (hit) {
      return hit || new Response('{"error":"offline"}', { headers: { 'Content-Type': 'application/json' } });
    });
  });
}

self.addEventListener('fetch', function (e) {
  if (e.request.method !== 'GET') return;
  var url = new URL(e.request.url);
  if (url.origin !== location.origin) return;

  // the page itself, the catalogue and the app shell must never be frozen by the cache
  if (e.request.mode === 'navigate' || url.pathname.endsWith('/index.html')
      || url.pathname.endsWith('/movies.json') || url.pathname.endsWith('/live.json') || url.pathname.endsWith('/circle.json') || url.pathname.endsWith('/circle-items.json') || url.pathname.endsWith('/circle-folders.json') || url.pathname.endsWith('/lists.json') || url.pathname.endsWith('/ctg.json') || url.pathname.indexOf('/srv/') >= 0) {
    e.respondWith(networkFirst(e.request, DATA));
    return;
  }

  // artwork and icons rarely change: cache first, fill on miss
  if (url.pathname.indexOf('/thumbs/') >= 0 || /\.(png|jpg|jpeg|webp|svg)$/.test(url.pathname)) {
    e.respondWith(caches.match(e.request).then(function (hit) {
      return hit || fetch(e.request).then(function (r) {
        var copy = r.clone();
        caches.open(SHELL).then(function (c) { c.put(e.request, copy); });
        return r;
      });
    }));
    return;
  }
});
