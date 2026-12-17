const CORE_CACHE = 'geovisor-altoparagua-core-v5';
const RUNTIME_CACHE = 'geovisor-altoparagua-runtime-v5';
const MAX_RUNTIME_ENTRIES = 120;

const CORE_ASSETS = [
  './',
  './index.html',
  './manifest.webmanifest',
  './img/icon-192.png',
  './img/icon-512.png',
  './data/config.json',
  './data/comunidades_siv.json',
  './data/territorios_protegidos_siv.json',
  './data/limite_distrito_ocho.json',
  './data/municipios_chiquitania.json',
  './data/desmontes_2026.json'
];

async function trimCache(cacheName, maxItems) {
  try {
    const cache = await caches.open(cacheName);
    const keys = await cache.keys();
    if (keys.length > maxItems) {
      const excess = keys.length - maxItems;
      await Promise.all(keys.slice(0, excess).map((k) => cache.delete(k)));
    }
  } catch (_) {}
}

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CORE_CACHE)
      .then((cache) => cache.addAll(CORE_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((k) => k !== CORE_CACHE && k !== RUNTIME_CACHE)
          .map((k) => caches.delete(k))
      )
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);

  // No cachear consultas volátiles con parámetros dinámicos de NASA/Esri ni Open-Meteo
  if (url.hostname.includes('open-meteo.com') || url.hostname.includes('services9.arcgis.com')) {
    event.respondWith(fetch(req));
    return;
  }

  // Network-first para HTML principal y datos locales (/data/) para ver siempre cambios recientes al primer intento
  const isNavOrHtml = req.mode === 'navigate' || url.pathname.endsWith('/') || url.pathname.endsWith('/index.html');
  if (url.origin === self.location.origin && (isNavOrHtml || url.pathname.includes('/data/'))) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(CORE_CACHE).then((c) => c.put(req, copy));
          }
          return res;
        })
        .catch(() => caches.match(req))
    );
    return;
  }

  // Tiles de mapas base externos: Cache-first con límite LRU en RUNTIME_CACHE
  if (url.origin !== self.location.origin) {
    event.respondWith(
      caches.open(RUNTIME_CACHE).then((cache) =>
        cache.match(req).then((cached) => {
          if (cached) return cached;
          return fetch(req).then((res) => {
            if (res && (res.ok || res.type === 'opaque')) {
              cache.put(req, res.clone());
              trimCache(RUNTIME_CACHE, MAX_RUNTIME_ENTRIES);
            }
            return res;
          }).catch(() => cached || Response.error());
        })
      )
    );
    return;
  }

  // Interfaz local (HTML, manifest, iconos, imágenes): Stale-While-Revalidate seguro
  event.respondWith(
    caches.match(req).then((cached) => {
      const netFetch = fetch(req).then((res) => {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CORE_CACHE).then((c) => c.put(req, copy));
        }
        return res;
      }).catch(() => cached);
      return cached || netFetch;
    })
  );
});
