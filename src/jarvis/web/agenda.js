// L'agenda: dal riquadro si apre la finestra, con i prossimi impegni, i dettagli e come cambiarli.

import { $, WIDGETS, element, isoDay, post } from "./common.js";
import { button, onCard, openCard } from "./windows.js";

const timed = ({ ora }) => /\d/.test(ora);
const dayName = (iso, options) => new Date(`${iso}T12:00`).toLocaleDateString("it-IT", options);
const keyOf = ({ data, ora, titolo }) => `${data} ${ora} ${titolo}`;

let events = [];
let writable = false;
let chosen = "";
let draft = null; // il giorno di un impegno da segnare, finché non lo si segna

const draw = WIDGETS.agenda;
WIDGETS.agenda = (data) => [...draw(data), button("open", "Apri l'agenda", () => openCard("agenda"))];

/** Rilegge gli impegni, se la finestra è aperta. */
export async function refreshAgenda() {
  if ($("agenda-card").hidden) return;
  try {
    const response = await fetch("/agenda");
    if (!response.ok) throw new Error(await response.text());
    ({ impegni: events, scrivibile: writable } = await response.json());
    $("agenda-note").textContent = "";
  } catch (error) {
    $("agenda-note").textContent = error.message || "Jarvis non risponde";
  }
  $("agenda-new").hidden = !writable;
  drawList();
  if (draft) drawForm(draft);
}

function drawList() {
  const words = $("agenda-search").value.trim().toLowerCase();
  const shown = events.filter((event) =>
    `${event.titolo} ${event.luogo} ${event.note ?? ""}`.toLowerCase().includes(words),
  );
  const rows = [];
  let day = "";
  for (const event of shown) {
    if (event.data !== day) {
      day = event.data;
      const today = day === isoDay(new Date()) ? "Oggi, " : "";
      rows.push(element("h3", "", today + dayName(day, { weekday: "long", day: "numeric", month: "long" })));
    }
    const row = button("row", "", () => show(event));
    row.ariaCurrent = String(keyOf(event) === chosen);
    row.append(element("small", "", timed(event) ? event.ora : "giornata"), element("b", "", event.titolo));
    if (event.luogo) row.append(element("small", "preview", event.luogo));
    rows.push(row);
  }
  if (!shown.length && !$("agenda-note").textContent)
    rows.push(element("p", "", words ? "Nessun impegno con queste parole" : "Niente nei prossimi 30 giorni"));
  $("agenda-list").replaceChildren(...rows);
}

// Dettagli

function show(event) {
  draft = null;
  chosen = keyOf(event);
  drawList();
  const { data, ora, fine, fino_al, titolo, luogo, note, id, ripete } = event;
  const day = { weekday: "long", day: "numeric", month: "long" };
  const until = fino_al ? ` fino a ${dayName(fino_al, day)}` : "";
  const hours = timed(event) ? `, ${ora}${fine ? ` - ${fine}` : ""}` : ", tutto il giorno";
  const outcome = element("p", "service broken");
  outcome.hidden = true;
  const fail = (problem) => {
    outcome.textContent = problem;
    outcome.hidden = !problem;
  };
  const actions = element("div", "actions");
  if (luogo && !/^https?:/.test(luogo)) {
    const way = button("", "Mostra il percorso", async () => {
      way.disabled = true;
      fail(await post("route", { to: luogo }));
      way.disabled = false;
    });
    actions.append(way);
  }
  if (id) {
    let sure;
    const remove = button("", "Togli", async () => {
      if (!sure) {
        remove.textContent = ripete ? "Tolgo solo questa volta?" : "Lo tolgo davvero?";
        sure = setTimeout(() => ((remove.textContent = "Togli"), (sure = 0)), 4000);
        return;
      }
      clearTimeout(sure);
      remove.disabled = true;
      const problem = await post("delete_event", { id });
      if (problem) {
        remove.disabled = sure = false;
        remove.textContent = "Togli";
        return fail(problem);
      }
      $("agenda-reader").replaceChildren(element("p", "", `Tolto: ${titolo}`));
      refreshAgenda();
    });
    actions.append(remove);
  }
  $("agenda-reader").replaceChildren(
    element("h3", "", titolo),
    element("p", "", dayName(data, day) + until + hours),
    ...(luogo ? [element("p", "", luogo)] : []),
    actions,
    outcome,
    ...(note ? [element("p", "body", note)] : []),
  );
}

// Un impegno nuovo

function field(label, type, values = {}) {
  const input = Object.assign(element(type === "select" ? "select" : "input", ""), type === "select" ? {} : { type }, values);
  const box = element("label", "", label);
  box.append(input);
  return [box, input];
}

function drawForm(day) {
  if (!writable) {
    $("agenda-reader").replaceChildren(element("p", "", "Per segnare impegni da qui bisogna collegare Google."));
    return;
  }
  chosen = "";
  drawList();
  const form = element("form", "new-event");
  const [titleBox, title] = field("Cosa", "text", { required: true, maxLength: 200, autocomplete: "off" });
  const [dayBox, date] = field("Giorno", "date", { required: true, value: day, min: isoDay(new Date()) });
  const [timeBox, time] = field("Ora, vuota per tutto il giorno", "time");
  const [longBox, long] = field("Durata", "select");
  long.append(...[[30, "mezz'ora"], [60, "un'ora"], [90, "un'ora e mezza"], [120, "2 ore"], [180, "3 ore"], [480, "8 ore"]].map(
    ([minutes, name]) => new Option(name, minutes, false, minutes === 60),
  ));
  const [placeBox, place] = field("Dove", "text", { maxLength: 200, autocomplete: "off" });
  const save = element("button", "", "Segna");
  const outcome = element("p", "service broken");
  outcome.hidden = true;
  form.append(titleBox, dayBox, timeBox, longBox, placeBox, save, outcome);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    save.disabled = true;
    const start = time.value ? `${date.value}T${time.value}` : date.value;
    const problem = await post("add_event", { title: title.value, start, minutes: +long.value, place: place.value });
    save.disabled = false;
    outcome.textContent = problem;
    outcome.hidden = !problem;
    if (problem) return;
    draft = null;
    $("agenda-reader").replaceChildren(element("p", "", `Segnato: ${title.value}`));
    refreshAgenda();
  });
  $("agenda-reader").replaceChildren(element("h3", "", "Nuovo impegno"), form);
  draft = null; // da qui in poi un aggiornamento non cancella quello che si sta scrivendo
  title.focus();
}

/** Apre l'agenda su un impegno nuovo in quel giorno. */
export function newEvent(day) {
  if (!$("agenda-card").hidden) drawForm(day);
  else draft = day;
  openCard("agenda");
}

$("agenda-new").addEventListener("click", () => drawForm(isoDay(new Date())));
$("agenda-search").addEventListener("input", drawList);
onCard("agenda", "agenda-card", refreshAgenda);
