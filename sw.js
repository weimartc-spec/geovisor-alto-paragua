const CACHE_NAME = 'geovisor-altoparagua-v3';
const CORE_ASSETS = [
  './',
  './index.html',
  './manifest.webmanifest',
  './data/config.json',
  './data/comunidades_siv.json',
  './data/territorios_protegidos_siv.json',
  './data/limite_distrito_ocho.json',
  './data/municipios_chiquitania.json',
  './data/desmontes_2026.json',
  './data/cicatrices_quema_2026.json',
  './data/forest_foresight_siv.json',
  './data/fuentes_agua_siv.json'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(CORE_ASSETS)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);

  // Network-first para datos dinamicos y APIs satelitales, con respaldo en cache offline para zonas rurales
  if (url.pathname.includes('/data/') || url.hostname.includes('arcgis.com') || url.hostname.includes('open-meteo.com')) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((c) => c.put(req, copy));
          return res;
        })
        .catch(() => caches.match(req))
    );
    return;
  }

  // Cache-first con actualizacion en segundo plano para interfaz y estilos
  event.respondWith(
    caches.match(req).then((cached) => {
      const netFetch = fetch(req).then((res) => {
        const copy = res.clone();
        caches.open(CACHE_NAME).then((c) => c.put(req, copy));
        return res;
      }).catch(() => cached);
      return cached || netFetch;
    })
  );
});
