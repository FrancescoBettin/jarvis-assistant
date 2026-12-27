// La posta: dal riquadro si apre la finestra, con le ultime email, la ricerca e la lettura.
//
// Le email arrivano come solo testo: niente immagini, che avviserebbero chi le ha mandate.

import { $, WIDGETS, element, post } from "./common.js";
import { button, onCard, openCard } from "./windows.js";

const sender = (from) => from.replace(/\s*<.*>$/, "").replaceAll('"', "") || from;

function when(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  const time = date.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
  if (date.toDateString() === new Date().toDateString()) return time;
  return `${date.toLocaleDateString("it-IT", { day: "numeric", month: "short" })} ${time}`;
}

let important = []; // quelle scelte da Jarvis, con il riassunto
let messages = [];
let chosen = 0; // uid di quella aperta
let onlyImportant = false;
let asked = 0; // le risposte arrivate tardi non contano

const why = ({ da, oggetto }) => important.find((one) => one.da === da && one.oggetto === oggetto)?.riassunto;

// Riquadro

const draw = WIDGETS.mail;
WIDGETS.mail = (data) => {
  important = data.messaggi;
  if (!$("mail-card").hidden && !$("mail-search").value.trim()) load();
  return [...draw(data), button("open", "Apri la posta", () => openCard("posta"))];
};

// Elenco

async function get(query) {
  const response = await fetch(`/mail?${new URLSearchParams(query)}`);
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

async function load() {
  const mine = ++asked;
  $("mail-note").textContent = "Leggo la posta…";
  try {
    const found = await get({ cerca: $("mail-search").value.trim() });
    if (mine !== asked) return;
    messages = found;
    drawList();
  } catch (error) {
    if (mine === asked) $("mail-note").textContent = error.message || "Jarvis non risponde";
  }
}

function drawList() {
  const shown = messages.filter((message) => !onlyImportant || why(message));
  $("mail-note").textContent = shown.length ? "" : onlyImportant ? "Nessuna email importante tra queste" : "Nessuna email";
  $("mail-list").replaceChildren(
    ...shown.map((message) => {
      const row = button(`row${message.letta ? "" : " unread"}${why(message) ? " important" : ""}`, "", () => open(message));
      row.ariaCurrent = String(message.uid === chosen);
      row.append(
        element("small", "", when(message.quando)),
        element("b", "", sender(message.da)),
        element("span", "", message.oggetto),
        element("small", "preview", why(message) ?? message.testo),
      );
      return row;
    }),
  );
}

// Lettura

async function open({ uid, da, oggetto, quando }) {
  chosen = uid;
  drawList();
  const body = element("p", "body", "Apro l'email…");
  const summary = element("p", "summary");
  const actions = element("div", "actions");
  $("mail-reader").replaceChildren(
    element("h3", "", oggetto),
    element("p", "", [da, when(quando)].filter(Boolean).join(", ")),
    actions,
    summary,
    body,
  );
  $("mail-reader").scrollTop = 0;
  try {
    const { testo, allegati } = await get({ uid });
    if (chosen !== uid) return;
    body.textContent = testo || "Questa email non ha testo: forse ha solo immagini.";
    if (allegati.length) body.before(element("p", "attached", `Allegati: ${allegati.join(", ")}`));
  } catch (error) {
    body.textContent = error.message || "Jarvis non risponde";
    return;
  }
  const summarize = button("", "Riassumi", async () => {
    summarize.disabled = true;
    summary.textContent = "Leggo e riassumo…";
    try {
      summary.textContent = await get({ uid, riassunto: 1 });
    } catch (error) {
      summary.textContent = error.message || "Jarvis non risponde";
      summarize.disabled = false;
    }
  });
  actions.append(summarize);
  if (!$("mail-card").querySelector(".go").hidden)
    actions.append(button("", "Rispondi in Gmail", async () => (summary.textContent = await post("message", { uid }))));
}

$("mail-find").addEventListener("submit", (event) => {
  event.preventDefault();
  load();
});
$("mail-search").addEventListener("input", ({ target }) => target.value || load()); // svuotata, tornano tutte
$("mail-important").addEventListener("click", () => {
  onlyImportant = !onlyImportant;
  $("mail-important").ariaPressed = String(onlyImportant);
  drawList();
});
onCard("posta", "mail-card", load);
