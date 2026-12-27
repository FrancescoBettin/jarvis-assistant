// Le finestre mobili: si trascinano dal titolo, si allargano dall'angolo e si sovrappongono.
//
// Quali sono aperte, e in che ordine, lo decide Jarvis (windows.py); qui si sa solo dove stanno.

import { act, element } from "./common.js";

const STEP = 34; // quanto ogni nuova finestra è spostata dalla precedente
const MIN_WIDTH = 340;
const MIN_HEIGHT = 240;

const shown = new Map(); // numero della finestra: come aggiornarla
let created = 0;

const between = (low, value, high) => Math.max(low, Math.min(value, high));

function button(className, text, action) {
  const node = element("button", className, text);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

/** Chiama move con lo spostamento del mouse, finché si tiene premuto handle. */
function drag(handle, start, move) {
  handle.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || event.target.closest("button")) return;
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

function player(video) {
  const frame = element("iframe", "player");
  frame.title = "Video";
  frame.allow = "autoplay; encrypted-media; fullscreen; picture-in-picture";
  frame.src = `https://www.youtube-nocookie.com/embed/${video}?autoplay=1`;
  return frame;
}

function create({ id, sito, titolo }) {
  const send = (what, more = {}) => act("windows", { do: what, id, ...more });
  const node = element("section", "hud window");
  node.ariaLabel = `${sito}: ${titolo}`;
  node.tabIndex = -1;

  const header = element("header", "");
  const title = element("h2", "", sito);
  title.append(element("span", "", titolo));
  const close = button("close", "✕", () => send("close"));
  close.title = close.ariaLabel = "Chiudi";
  header.append(title, button("go", `Vai a ${sito}`, () => send("go")), close);

  const screen = element("div", "screen");
  const note = element("p", "");
  const list = element("div", "results");
  const corner = element("div", "corner");
  node.append(header, screen, note, list, corner);

  const place = 60 + (created++ % 6) * STEP;
  node.style.left = `${between(0, innerWidth / 2 - 400 + place, innerWidth - MIN_WIDTH)}px`;
  node.style.top = `${place}px`;
  document.body.append(node);

  const lean = (x, y) => {
    node.style.setProperty("--lean-x", `${x}deg`);
    node.style.setProperty("--lean-y", `${y}deg`);
  };
  /** Quando è dietro, guarda verso il centro dello schermo. */
  const turn = () =>
    node.style.setProperty("--side", ((node.offsetLeft + node.offsetWidth / 2) / innerWidth) * 2 - 1);
  turn();

  const measure = () => ({ x: node.offsetLeft, y: node.offsetTop, width: node.offsetWidth, height: node.offsetHeight });
  let still;
  drag(header, measure, ({ x, y, width }, right, down, { movementX, movementY }) => {
    // Il titolo resta sempre raggiungibile
    node.style.left = `${between(120 - width, x + right, innerWidth - 120)}px`;
    node.style.top = `${between(0, y + down, innerHeight - 50)}px`;
    turn();
    lean(between(-14, movementX, 14), between(-10, -movementY, 10)); // si piega con il movimento
    clearTimeout(still);
    still = setTimeout(lean, 90, 0, 0);
  });
  drag(corner, measure, ({ x, y, width, height }, right, down) => {
    node.style.width = `${between(MIN_WIDTH, width + right, innerWidth - x)}px`;
    node.style.height = `${between(MIN_HEIGHT, height + down, innerHeight - y)}px`;
  });
  const front = () => node.classList.contains("front") || send("front");
  node.addEventListener("pointerdown", front);
  node.addEventListener("keydown", (event) => event.key === "Escape" && send("close"));

  let results; // quelli disegnati
  let playing = "";
  return {
    node,
    front,
    update({ risultati, aperto, nota }) {
      note.textContent = nota;
      const now = JSON.stringify(risultati);
      if (now !== results) {
        results = now;
        list.replaceChildren(...risultati.map((result, n) => card(result, () => send("pick", { n }))));
      }
      if (aperto !== playing) {
        playing = aperto;
        screen.replaceChildren(...(playing ? [player(playing)] : []));
      }
      risultati.forEach(({ video }, n) => (list.children[n].ariaCurrent = String(!!video && video === playing)));
    },
  };
}

function card({ titolo, da, video }, action) {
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

export function showWindows({ finestre }) {
  const open = new Set(finestre.map(({ id }) => id));
  for (const [id, { node }] of shown) {
    if (open.has(id)) continue;
    node.remove();
    shown.delete(id);
  }
  finestre.forEach((entry, i) => {
    if (!shown.has(entry.id)) shown.set(entry.id, create(entry));
    const { node, update } = shown.get(entry.id);
    update(entry);
    node.style.zIndex = 10 + i;
    node.classList.toggle("front", i === finestre.length - 1);
  });
}

// Un clic dentro un video non arriva alla pagina: ci si accorge solo che il video ha preso il fuoco
addEventListener("blur", () =>
  setTimeout(() => {
    for (const { node, front } of shown.values()) if (node.contains(document.activeElement)) front();
  }),
);
