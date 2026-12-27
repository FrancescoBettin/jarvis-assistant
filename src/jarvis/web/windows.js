// Le finestre mobili: si trascinano dal titolo, si allargano dall'angolo e si sovrappongono.
//
// Quali sono aperte, e in che ordine, lo decide Jarvis (windows.py); qui si sa solo dove stanno.
// Le ricerche si creano al momento; le schede, come posta e calendario, sono già nella pagina.

import { act, element } from "./common.js";

const STEP = 34; // quanto ogni nuova finestra è spostata dalla precedente
const MIN_WIDTH = 340;
const MIN_HEIGHT = 240;

const shown = new Map(); // numero della finestra: il suo riquadro e come aggiornarla
const cards = {}; // per ogni scheda: il suo riquadro e cosa fare quando si apre
let placed = 0;

const between = (low, value, high) => Math.max(low, Math.min(value, high));

export function button(className, text, action) {
  const node = element("button", className, text);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

export const openCard = (card) => act("windows", { do: "open", card });

/** Chiama move con lo spostamento del mouse, finché si tiene premuto handle. */
function drag(handle, start, move) {
  handle.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || event.target.closest("button, input, select, a")) return;
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    const from = start();
    const follow = (now) => move(from, now.clientX - event.clientX, now.clientY - event.clientY, now);
    const stop = () => {
      handle.removeEventListener("pointermove", follow);
      document.body.classList.remove("dragging");
    };
    document.body.classList.add("dragging"); // i video non devono prendersi il mouse
    handle.addEventListener("pointermove", follow);
    handle.addEventListener("lostpointercapture", stop, { once: true });
  });
}

const send = (node, what, more = {}) => act("windows", { do: what, id: +node.dataset.window, ...more });

function toFront(node) {
  if (!node.classList.contains("front")) send(node, "front");
}

/** Quando è dietro, una finestra guarda verso il centro dello schermo. */
function turn(node) {
  node.style.setProperty("--side", ((node.offsetLeft + node.offsetWidth / 2) / innerWidth) * 2 - 1);
}

/** Al centro, ma non proprio sopra a quella aperta prima, e senza coprire la barra in basso. */
function place(node) {
  const shift = (placed++ % 5) * STEP;
  const left = (innerWidth - node.offsetWidth) / 2 + shift - STEP;
  node.style.left = `${between(0, left, Math.max(0, innerWidth - node.offsetWidth))}px`;
  node.style.top = `${between(0, 56 + shift, Math.max(0, innerHeight - node.offsetHeight - 80))}px`;
  turn(node);
}

/** Rende mobile un riquadro con la sua intestazione. */
function equip(node) {
  const lean = (x, y) => {
    node.style.setProperty("--lean-x", `${x}deg`);
    node.style.setProperty("--lean-y", `${y}deg`);
  };
  const measure = () => ({ x: node.offsetLeft, y: node.offsetTop, width: node.offsetWidth, height: node.offsetHeight });
  let still;
  drag(node.querySelector("header"), measure, ({ x, y, width }, right, down, { movementX, movementY }) => {
    // Il titolo resta sempre raggiungibile
    node.style.left = `${between(120 - width, x + right, innerWidth - 120)}px`;
    node.style.top = `${between(0, y + down, innerHeight - 50)}px`;
    turn(node);
    lean(between(-14, movementX, 14), between(-10, -movementY, 10)); // si piega con il movimento
    clearTimeout(still);
    still = setTimeout(lean, 90, 0, 0);
  });
  const corner = element("div", "corner");
  node.append(corner);
  drag(corner, measure, ({ x, y, width, height }, right, down) => {
    node.style.width = `${between(MIN_WIDTH, width + right, innerWidth - x)}px`;
    node.style.height = `${between(MIN_HEIGHT, height + down, innerHeight - y)}px`;
  });
  node.addEventListener("pointerdown", () => toFront(node));
  node.querySelector(".go").addEventListener("click", () => send(node, "go"));
  const close = node.querySelector(".close");
  close.title = close.ariaLabel = "Chiudi";
  close.addEventListener("click", () => send(node, "close"));
}

// Schede

/** Lega una scheda al suo riquadro nella pagina; opened è chiamata ogni volta che compare. */
export function onCard(card, id, opened) {
  const node = document.getElementById(id);
  equip(node);
  cards[card] = { node, opened };
}

function showCard({ id, tipo }) {
  const { node, opened } = cards[tipo];
  node.dataset.window = id;
  node.hidden = false;
  if (!node.style.left) place(node); // riaperta, torna dov'era
  opened();
  return {
    node,
    remove: () => (node.hidden = true),
    update: ({ url }) => (node.querySelector(".go").hidden = !url),
  };
}

// Ricerche

function player(video) {
  const frame = element("iframe", "player");
  frame.title = "Video";
  frame.allow = "autoplay; encrypted-media; fullscreen; picture-in-picture";
  frame.src = `https://www.youtube-nocookie.com/embed/${video}?autoplay=1`;
  return frame;
}

function result({ titolo, da, video }, action) {
  const node = button(video ? "result video" : "result", "", action);
  if (video) {
    const cover = element("img", "");
    cover.src = `https://i.ytimg.com/vi/${video}/mqdefault.jpg`;
    cover.alt = "";
    node.append(cover);
  }
  node.append(element("b", "", titolo), element("small", "", da));
  node.title = titolo;
  return node;
}

function showSearch({ id, sito, titolo }) {
  const node = element("section", "hud window");
  node.dataset.window = id;
  node.ariaLabel = `${sito}: ${titolo}`;
  const header = element("header", "");
  const title = element("h2", "", sito);
  title.append(element("span", "", titolo));
  const [go, close] = [element("button", "go", `Vai a ${sito}`), element("button", "close", "✕")];
  go.type = close.type = "button";
  header.append(title, go, close);
  const screen = element("div", "screen");
  const note = element("p", "");
  const list = element("div", "results");
  node.append(header, screen, note, list);
  equip(node);
  document.body.append(node);
  place(node);

  let results; // quelli disegnati
  let playing = "";
  return {
    node,
    remove: () => node.remove(),
    update({ risultati, aperto, nota }) {
      note.textContent = nota;
      const now = JSON.stringify(risultati);
      if (now !== results) {
        results = now;
        list.replaceChildren(...risultati.map((one, n) => result(one, () => send(node, "pick", { n }))));
      }
      if (aperto !== playing) {
        playing = aperto;
        screen.replaceChildren(...(playing ? [player(playing)] : []));
      }
      risultati.forEach(({ video }, n) => (list.children[n].ariaCurrent = String(!!video && video === playing)));
    },
  };
}

export function showWindows({ finestre }) {
  const open = new Set(finestre.map(({ id }) => id));
  for (const [id, { remove }] of shown) {
    if (open.has(id)) continue;
    remove();
    shown.delete(id);
  }
  finestre.forEach((entry, i) => {
    if (!shown.has(entry.id)) shown.set(entry.id, entry.tipo === "ricerca" ? showSearch(entry) : showCard(entry));
    const { node, update } = shown.get(entry.id);
    update(entry);
    node.style.zIndex = 10 + i;
    node.classList.toggle("front", i === finestre.length - 1);
  });
}

document.addEventListener("keydown", ({ key }) => {
  if (key !== "Escape" || document.querySelector(":popover-open")) return;
  const front = document.querySelector(".window.front:not([hidden])");
  if (front) send(front, "close");
});

// Un clic dentro un video non arriva alla pagina: ci si accorge solo che il video ha preso il fuoco
addEventListener("blur", () =>
  setTimeout(() => {
    for (const { node } of shown.values()) if (node.contains(document.activeElement)) toFront(node);
  }),
);
