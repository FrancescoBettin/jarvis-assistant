// Il calendario: i giorni in alto, che al passaggio del mouse dicono gli impegni, e il mese intero.

import { $, element, isoDay } from "./common.js";

const WEEKDAYS = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"];
const SHOWN = 3; // impegni per casella: gli altri si vedono scegliendo il giorno

const months = new Map(); // "2026-12": promessa con le voci di ogni giorno
let shown = new Date(); // un giorno del mese aperto nel calendario
let chosen = isoDay(new Date());
let propose = () => {};

const monthOf = (day) => isoDay(day).slice(0, 7);
const at = (iso) => new Date(`${iso}T12:00`); // mezzogiorno: al riparo dai cambi d'ora

async function download(month) {
  const response = await fetch(`/month?month=${month}`);
  if (!response.ok) throw new Error(await response.text());
  const { impegni, compleanni, promemoria, problemi } = await response.json();
  const days = {};
  const add = (iso, entry) => (days[iso] ??= []).push(entry);
  for (const { data, nome, compie } of compleanni)
    add(data, { kind: "birthday", when: "", title: `Compleanno di ${nome}${compie ? `, ${compie}` : ""}`, brief: nome });
  for (const { data, fino_al, ora, titolo, luogo } of impegni) {
    const when = /\d/.test(ora) ? ora : "";
    for (const day = at(data); isoDay(day) <= (fino_al ?? data); day.setDate(day.getDate() + 1))
      add(isoDay(day), { kind: "event", when: isoDay(day) === data ? when : "", title: titolo, place: luogo });
  }
  for (const { quando, testo } of promemoria)
    add(quando.slice(0, 10), { kind: "reminder", when: quando.slice(11, 16), title: testo });
  for (const entries of Object.values(days)) entries.sort((a, b) => a.when.localeCompare(b.when));
  return { days, problems: problemi };
}

function load(month) {
  if (!months.has(month)) {
    const loading = download(month);
    loading.catch(() => months.delete(month)); // la prossima volta riprova
    months.set(month, loading);
  }
  return months.get(month);
}

/** Le voci di un giorno, per esteso. */
function describe(iso, { days, problems }) {
  const date = at(iso).toLocaleDateString("it-IT", { weekday: "long", day: "numeric", month: "long" });
  const rows = element("div", "day");
  for (const { kind, when, title, place } of days[iso] ?? [])
    rows.append(element("span", kind, when || (kind === "birthday" ? "auguri" : "giornata")), element("b", "", place ? `${title}, ${place}` : title));
  return [
    element("h2", "", date),
    rows.hasChildNodes() ? rows : element("p", "", "Niente in programma"),
    ...problems.map((problem) => element("p", "service broken", problem)),
  ];
}

// I giorni in alto: una striscia che scorre, con oggi al centro

const REACH = 365; // giorni prima e dopo oggi: più in là si va dal calendario
const DRAG = 5; // pixel: sotto è un clic, sopra si sta trascinando
const KINDS = ["event", "reminder", "birthday"];

let strip = []; // [giorno, casella], in ordine
let pointed = ""; // il giorno sotto il mouse

async function peek(day) {
  const { iso } = day.dataset;
  pointed = iso;
  let content;
  try {
    content = describe(iso, await load(iso.slice(0, 7)));
  } catch {
    return; // Jarvis non è ancora pronto
  }
  if (pointed !== iso) return; // nel frattempo il mouse si è spostato
  $("peek").replaceChildren(...content);
  $("peek").hidden = false;
  const { left, width, bottom } = day.getBoundingClientRect();
  const room = document.documentElement.clientWidth - $("peek").offsetWidth - 12;
  $("peek").style.left = `${Math.max(12, Math.min(left + width / 2 - $("peek").offsetWidth / 2, room))}px`;
  $("peek").style.top = `${bottom + 12}px`;
}

function unpeek() {
  pointed = "";
  $("peek").hidden = true;
}

function drawStrip(now) {
  const written = new Intl.DateTimeFormat("it-IT", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  strip = Array.from({ length: 2 * REACH + 1 }, (_, i) => {
    const date = new Date(now.getFullYear(), now.getMonth(), now.getDate() + i - REACH, 12);
    const item = element("li", [0, 6].includes(date.getDay()) ? "holiday" : "");
    const day = element("button", "", String(date.getDate()).padStart(2, "0"));
    day.type = "button";
    day.dataset.iso = isoDay(date);
    day.ariaLabel = written.format(date);
    day.tabIndex = i === REACH ? 0 : -1; // con Tab si arriva a oggi, poi ci si sposta con le frecce
    if (i === REACH) item.ariaCurrent = "date";
    if (date.getDate() === 1) day.dataset.month = date.toLocaleDateString("it-IT", { month: "short" });
    item.append(day);
    return [day.dataset.iso, item];
  });
  unpeek();
  $("month").replaceChildren(...strip.map(([, item]) => item));
  center();
}

/** Riporta oggi al centro. */
function center(behavior = "instant") {
  const today = strip[REACH][1];
  $("month").scrollTo({ left: today.offsetLeft + (today.offsetWidth - $("month").clientWidth) / 2, behavior });
}

/** Un segno dice quali dei giorni in vista hanno qualcosa in programma. */
function markStrip() {
  const { scrollLeft, clientWidth } = $("month");
  const width = strip[REACH][1].offsetWidth;
  if (!width) return; // finestra stretta: la striscia non c'è
  const seen = strip.slice(Math.floor(scrollLeft / width), Math.ceil((scrollLeft + clientWidth) / width));
  for (const month of new Set(seen.map(([iso]) => iso.slice(0, 7)))) markMonth(month);
}

async function markMonth(month) {
  let days;
  try {
    ({ days } = await load(month));
  } catch {
    return; // Jarvis non è ancora pronto: i segni arrivano con il primo aggiornamento
  }
  for (const [iso, item] of strip) {
    if (!iso.startsWith(month)) continue;
    const found = new Set(days[iso]?.map(({ kind }) => kind));
    for (const kind of KINDS) item.classList.toggle(kind, found.has(kind));
  }
}

let settled; // timer: i mesi si caricano quando la striscia si ferma, non tutti quelli attraversati

function scrolled() {
  unpeek();
  const { scrollLeft, clientWidth } = $("month");
  const { offsetLeft, offsetWidth } = strip[REACH][1];
  const before = offsetLeft + offsetWidth <= scrollLeft;
  $("to-today").hidden = !before && offsetLeft < scrollLeft + clientWidth;
  $("to-today").className = before ? "before" : "after";
  clearTimeout(settled);
  settled = setTimeout(() => {
    markStrip();
    const focused = $("month").querySelector("button:focus-visible");
    if (focused) peek(focused);
  }, 150);
}

function setUpStrip() {
  const month = $("month");
  const onDay = (type, react) => month.addEventListener(type, ({ target }) => target.dataset.iso && react(target));
  onDay("pointerover", peek);
  onDay("focusin", peek);
  onDay("pointerout", unpeek);
  onDay("focusout", unpeek);
  onDay("click", (day) => openCalendar(day.dataset.iso));
  month.addEventListener("scroll", scrolled);
  month.addEventListener("keydown", (event) => {
    const next = { ArrowLeft: "previousElementSibling", ArrowRight: "nextElementSibling" }[event.key];
    if (!next) return;
    event.preventDefault();
    event.target.closest("li")?.[next]?.firstElementChild.focus();
  });

  // La rotella, che di suo scorre in verticale: gli scatti ravvicinati si sommano
  let goal = null;
  month.addEventListener("scrollend", () => (goal = null));
  month.addEventListener(
    "wheel",
    (event) => {
      if (event.ctrlKey || Math.abs(event.deltaX) > Math.abs(event.deltaY)) return; // zoom, o touchpad di lato
      event.preventDefault();
      const end = month.scrollWidth - month.clientWidth;
      goal = Math.max(0, Math.min((goal ?? month.scrollLeft) + event.deltaY, end));
      month.scrollTo({ left: goal, behavior: "smooth" });
    },
    { passive: false },
  );

  // Il trascinamento. Il puntatore si cattura solo dopo un po' di strada: così un clic resta un clic
  let grabbed = null;
  month.addEventListener("pointerdown", ({ button, pointerType, clientX }) => {
    if (button === 0 && pointerType === "mouse") grabbed = { x: clientX, left: month.scrollLeft };
  });
  month.addEventListener("pointermove", ({ buttons, clientX, pointerId }) => {
    if (!(buttons & 1)) grabbed = null; // lasciato fuori dalla striscia
    if (!grabbed) return;
    if (!month.hasPointerCapture(pointerId)) {
      if (Math.abs(clientX - grabbed.x) < DRAG) return;
      month.setPointerCapture(pointerId);
      goal = null;
    }
    month.scrollTo({ left: grabbed.left + grabbed.x - clientX, behavior: "instant" });
  });
  for (const type of ["pointerup", "pointercancel"]) month.addEventListener(type, () => (grabbed = null));

  $("to-today").addEventListener("click", () => center("smooth"));
  new ResizeObserver(() => center()).observe(month); // per esempio passando a schermo intero
}

export function showMonth(now) {
  if ($("month").dataset.today === now.toDateString()) return;
  $("month").dataset.today = now.toDateString();
  drawStrip(now);
  markStrip();
}

// Il mese intero

async function drawCalendar() {
  const month = monthOf(shown);
  $("calendar-title").textContent = shown.toLocaleDateString("it-IT", { month: "long", year: "numeric" });
  let loaded;
  try {
    loaded = await load(month);
  } catch (error) {
    loaded = { days: {}, problems: [error.message] };
  }
  if (month !== monthOf(shown)) return; // si è già passati a un altro mese
  const [year, index] = [shown.getFullYear(), shown.getMonth()];
  const today = isoDay(new Date());
  const cells = WEEKDAYS.map((name) => element("span", "weekday", name));
  for (let day = 1; day <= new Date(year, index + 1, 0).getDate(); day++) {
    const date = new Date(year, index, day);
    const iso = isoDay(date);
    const entries = loaded.days[iso] ?? [];
    const cell = element("button", [0, 6].includes(date.getDay()) ? "cell holiday" : "cell");
    cell.type = "button";
    if (day === 1) cell.style.gridColumnStart = ((date.getDay() + 6) % 7) + 1; // da lunedì
    if (iso === today) cell.ariaCurrent = "date";
    cell.ariaPressed = String(iso === chosen);
    cell.append(element("span", "number", String(day)));
    for (const { kind, when, title, brief = title } of entries.slice(0, SHOWN))
      cell.append(element("span", `entry ${kind}`, `${when} ${brief}`.trim()));
    if (entries.length > SHOWN) cell.append(element("span", "entry", `e altri ${entries.length - SHOWN}`));
    cell.addEventListener("click", () => {
      chosen = iso;
      drawCalendar();
    });
    cells.push(cell);
  }
  $("calendar-days").replaceChildren(...cells);
  const add = element("button", "", "Segna un impegno");
  add.type = "button";
  add.addEventListener("click", () => {
    $("calendar").hidePopover();
    propose(`Segna il ${at(chosen).toLocaleDateString("it-IT", { day: "numeric", month: "long", year: "numeric" })}: `);
  });
  $("calendar-day").replaceChildren(...describe(chosen, loaded), ...(chosen >= today ? [add] : []));
}

/** Apre il mese di un giorno, che resta scelto. */
export function openCalendar(iso = isoDay(new Date())) {
  unpeek();
  chosen = iso;
  shown = at(iso);
  drawCalendar();
  $("calendar").showPopover();
}

function turn(count) {
  shown = new Date(shown.getFullYear(), shown.getMonth() + count, 1, 12);
  chosen = monthOf(shown) === monthOf(new Date()) ? isoDay(new Date()) : isoDay(shown);
  drawCalendar();
}

/** Qualcosa è cambiato: ciò che si vede va riletto. */
export function refreshCalendar() {
  months.clear();
  markStrip();
  if ($("calendar").matches(":popover-open")) drawCalendar();
}

/** write mette una richiesta da completare nella casella in cui si scrive a Jarvis. */
export function setUpCalendar(write) {
  propose = write;
  setUpStrip();
  $("calendar-before").addEventListener("click", () => turn(-1));
  $("calendar-after").addEventListener("click", () => turn(1));
  $("calendar-close").addEventListener("click", () => $("calendar").hidePopover());
  $("today").addEventListener("click", () => openCalendar());
}
