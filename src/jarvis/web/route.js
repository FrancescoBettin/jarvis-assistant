// Il percorso preparato da Jarvis: un riquadro con il riassunto, e la scheda con mappa e indicazioni.

import { $, WIDGETS, act, element } from "./common.js";
import { baseMap, zoomButtons } from "./map.js";

const { L } = window;

let map;
let drawn; // linea, partenza e arrivo del percorso in vista
let route = null;

/** Le coordinate di una polyline con sei decimali: https://valhalla.github.io/valhalla/decoding/ */
function decode(line) {
  const points = [];
  let at = 0;
  const next = () => {
    let value = 0;
    let shift = 0;
    let byte;
    do {
      byte = line.charCodeAt(at++) - 63;
      value |= (byte & 31) << shift;
      shift += 5;
    } while (byte >= 32);
    return value & 1 ? ~(value >> 1) : value >> 1;
  };
  let latitude = 0;
  let longitude = 0;
  while (at < line.length) {
    latitude += next();
    longitude += next();
    points.push([latitude / 1e6, longitude / 1e6]);
  }
  return points;
}

const short = (place) => place.split(", ").slice(0, 2).join(", ");

function duration(minutes) {
  const hours = Math.floor(minutes / 60);
  return hours ? `${hours} h ${minutes % 60} min` : `${minutes} min`;
}

function distance(km) {
  if (!km) return "";
  if (km < 1) return `${Math.max(10, Math.round(km * 100) * 10)} m`;
  return `${km.toLocaleString("it-IT", { maximumFractionDigits: km < 10 ? 1 : 0 })} km`;
}

const summary = ({ minuti, km, mezzo }) => `${duration(minuti)}, ${distance(km)}, ${mezzo}`;

WIDGETS.route = (found) => {
  route = found.tracciato ? found : null;
  if (!route) {
    if ($("route-map").matches(":popover-open")) $("route-map").hidePopover();
    return [];
  }
  const open = element("button", "open", "Vedi il percorso");
  open.type = "button";
  open.addEventListener("click", showRoute);
  const remove = element("button", "discard", "✕");
  remove.type = "button";
  remove.title = remove.ariaLabel = "Togli";
  remove.addEventListener("click", () => act("discard", { kind: "route", entry: "" }));
  const place = element("p", "note", short(route.a));
  place.append(remove);
  return [element("h2", "", "Percorso"), place, element("p", "", summary(route)), open];
};

/** Apre la scheda con il percorso. */
export function showRoute() {
  if (!route) return;
  $("route-title").textContent = short(route.a);
  const traffic = route.mezzo === "auto" ? ", senza contare il traffico" : "";
  $("route-summary").textContent = `Da ${short(route.da)}: ${summary(route)}${traffic}`;
  if (!$("route-map").matches(":popover-open")) $("route-map").showPopover();
  if (!map) {
    map = baseMap($("route-large"));
    map.attributionControl.addAttribution("percorso Valhalla, FOSSGIS");
    zoomButtons(map);
  }
  drawn?.remove();
  const points = decode(route.tracciato);
  const line = L.polyline(points, { className: "route-line", interactive: false });
  const ends = [points[0], points.at(-1)].map((point, i) =>
    L.circleMarker(point, { radius: 8, className: i ? "route-end" : "phone-dot", interactive: false }),
  );
  drawn = L.featureGroup([line, ...ends]).addTo(map);
  map.invalidateSize({ pan: false });
  const whole = () => map.fitBounds(line.getBounds(), { padding: [30, 30], animate: false });
  whole();
  $("route-whole").onclick = whole;
  $("route-steps").replaceChildren(
    ...route.passi.map(({ testo, km, punto }) => {
      const step = element("button", "step", testo);
      step.type = "button";
      step.append(element("small", "", distance(km)));
      step.addEventListener("click", () => map.setView(points[punto], 17));
      const item = element("li", "");
      item.append(step);
      return item;
    }),
  );
  $("route-steps").scrollTop = 0;
}

$("route-close").addEventListener("click", () => $("route-map").hidePopover());
