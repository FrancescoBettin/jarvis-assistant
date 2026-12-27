// Dov'è il telefono: una mappa piccola nel riquadro, che lo segue, e una grande che si può esplorare.

import { $, WIDGETS, element } from "./common.js";
import { onCard, openCard } from "./windows.js";

const { L } = window; // Leaflet, in vendor/

// Regole: https://operations.osmfoundation.org/policies/tiles/ (il credito dev'essere sempre visibile)
const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const CREDITS = '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>';
const FORGET = 24 * 3600; // secondi: finita la condivisione, dopo un giorno il riquadro sparisce

let last = null;

/** Una mappa vuota. */
export function baseMap(node, options = {}) {
  const map = L.map(node, { zoomControl: false, ...options });
  map.attributionControl.setPrefix(false);
  L.tileLayer(TILES, { maxZoom: 19, attribution: CREDITS }).addTo(map);
  new ResizeObserver(() => map.invalidateSize({ animate: false })).observe(node); // tiene il centro
  return map;
}

export const zoomButtons = (map) =>
  L.control.zoom({ position: "topleft", zoomInTitle: "Ingrandisci", zoomOutTitle: "Riduci" }).addTo(map);

/** Una mappa con il punto del telefono; restituisce anche come spostarlo. */
function createMap(node, zoom, options) {
  const map = baseMap(node, options);
  // I colori sono in style.css
  const around = L.circle([0, 0], { radius: 0, className: "phone-around", interactive: false }).addTo(map);
  const dot = L.circleMarker([0, 0], { radius: 7, className: "phone-dot", interactive: false }).addTo(map);
  let shown = false;
  return {
    map,
    move({ latitudine, longitudine, precisione_m }, follow) {
      const here = [latitudine, longitudine];
      map.invalidateSize({ pan: false }); // il riquadro può essere appena comparso
      if (follow) map.setView(here, shown ? map.getZoom() : zoom, { animate: false });
      shown = true;
      dot.setLatLng(here);
      around.setLatLng(here).setRadius(precisione_m ?? 0);
    },
  };
}

function describe({ visto, fino_a }) {
  const now = Date.now() / 1000;
  const minutes = Math.max(0, Math.round((now - visto) / 60));
  const when = new Date(visto * 1000);
  const time = when.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
  const day = when.toLocaleDateString("it-IT", { weekday: "long" });
  const seen =
    minutes < 1 ? "Adesso"
    : minutes < 60 ? `${minutes} ${minutes === 1 ? "minuto" : "minuti"} fa`
    : when.toDateString() === new Date().toDateString() ? `Alle ${time}`
    : `Da ${day} alle ${time}`;
  return now < fino_a ? seen : `${seen}, condivisione finita`;
}

// Riquadro

const small = element("div", "map");
const caption = element("span", "");
const enlarge = element("button", "enlarge");
enlarge.type = "button";
enlarge.title = enlarge.ariaLabel = "Apri la mappa grande";
const frame = element("div", "map-frame");
frame.append(small, enlarge);
let preview; // le mappe si creano solo quando servono

WIDGETS.phone = (position) => {
  last = position;
  if (Date.now() / 1000 > Math.max(position.fino_a, position.visto + FORGET)) return [];
  preview ??= createMap(small, 15, {
    dragging: false, scrollWheelZoom: false, doubleClickZoom: false, boxZoom: false, keyboard: false, touchZoom: false,
  });
  queueMicrotask(() => preview.move(position, true)); // quando il riquadro è nella pagina
  if (large && !$("phone-map").hidden) large.move(position, following);
  caption.textContent = $("phone-map-seen").textContent = describe(position);
  const title = element("h2", "", "Telefono");
  title.append(caption);
  return [title, frame];
};

setInterval(() => {
  if (last) caption.textContent = $("phone-map-seen").textContent = describe(last);
}, 30_000);

// Mappa grande: segue il telefono finché non la si trascina

let large;
let following = true;

function follow(value) {
  following = value;
  $("phone-map-follow").hidden = following;
  if (following) large.move(last, true);
}

enlarge.addEventListener("click", () => openCard("telefono"));
onCard("telefono", "phone-map", () => {
  if (!last) return;
  if (!large) {
    large = createMap($("phone-map-large"), 16);
    zoomButtons(large.map);
    large.map.on("dragstart", () => follow(false));
  }
  follow(true);
});
$("phone-map-follow").addEventListener("click", () => follow(true));
