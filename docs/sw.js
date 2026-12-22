// Çevrimdışı önbellek: ilk açılışta dosyalar kaydedilir, sonra internetsiz çalışır.
var CACHE = "kuran-offline-v113";
var DOSYALAR = ["./", "index.html", "data.js", "okunus.js", "sureler.js", "kuran.json", "manifest.webmanifest", "icon-192.png", "icon-512.png", "foto/kabe-1.jpg", "foto/kabe-2.jpg", "foto/kabe-3.jpg"];
self.addEventListener("install", function (e) { e.waitUntil(caches.open(CACHE).then(function (c) { return c.addAll(DOSYALAR); }).then(function () { return self.skipWaiting(); })); });
self.addEventListener("activate", function (e) {
  e.waitUntil(caches.keys().then(function (k) { return Promise.all(k.filter(function (x) { return x !== CACHE; }).map(function (x) { return caches.delete(x); })); }).then(function () { return self.clients.claim(); }));
});
self.addEventListener("fetch", function (e) {
  if (e.request.method !== "GET") return;
  if (new URL(e.request.url).origin !== self.location.origin) return; // indirilen ses/metin Cache'e değil IndexedDB'ye gider
  e.respondWith(caches.match(e.request, { ignoreSearch: true }).then(function (r) {
    var ag = fetch(e.request).then(function (res) { if (res && res.ok) { var kopya = res.clone(); caches.open(CACHE).then(function (c) { c.put(e.request, kopya); }); } return res; }).catch(function () { return r; });
    return r || ag;
  }));
});
