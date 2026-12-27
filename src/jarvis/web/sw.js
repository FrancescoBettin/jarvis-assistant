// Tiene una copia della pagina, così l'app si apre (e dice cosa non va) anche a PC spento.
// La copia si usa solo se Jarvis non risponde: gli aggiornamenti arrivano da soli.

const CACHE = "jarvis";
const PAGE = [
  "/", "phone.css", "style.css", "phone.js", "common.js", "reactor.js", "tilt.js", "icon.svg",
  "manifest.json", "icon-192.png",
];
const PATIENCE = 4000;

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(PAGE)));
  self.skipWaiting();
});
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

async function load(request) {
  try {
    const response = await fetch(request, { signal: AbortSignal.timeout(PATIENCE) });
    if (response.ok) {
      const cache = await caches.open(CACHE);
      await cache.put(request, response.clone());
      return response;
    }
    return (await caches.match(request)) ?? response;
  } catch {
    return (await caches.match(request)) ?? Response.error();
  }
}

const files = new Set(PAGE.map((path) => new URL(path, self.location).pathname));

self.addEventListener("fetch", (event) => {
  const { pathname } = new URL(event.request.url);
  // Domande ed eventi vanno sempre e solo a Jarvis
  if (event.request.method === "GET" && files.has(pathname)) event.respondWith(load(event.request));
});
