import { $, act, connect, element, modelName, named } from "./common.js";
import { refreshCalendar, setUpCalendar, showMonth } from "./calendar.js";
import "./map.js";
import { showRoute } from "./route.js";
import { createReactor } from "./reactor.js";
import { followTilt } from "./tilt.js";
import { showWindows } from "./windows.js";

const reactor = createReactor($("reactor"), $("core"));
followTilt(reactor);

const KEY = navigator.platform.startsWith("Mac") ? "Option destro" : "Ctrl destro";
const STATUS = {
  offline: "Jarvis è spento: riaccendilo dall'icona.",
  off: "Jarvis è spento",
  starting: "Accendo i modelli",
  idle: `Di' «Svegliati Jarvis» oppure tieni premuto ${KEY}`,
  listening: "Ti ascolto",
  thinking: "Ci penso",
  speaking: `Di' «Jarvis» o premi ${KEY} per interrompermi`,
};
// Stato e comandi

const STATUS_WITH_KEY = `Tieni premuto ${KEY} e parla`;
let handsFree = false;
let deaf = ""; // perché il microfono non funziona
let restarting = ""; // cosa mostrare finché Jarvis non torna

const status = () => named(currentStatus());

function currentStatus() {
  if (restarting) return restarting;
  const { state } = document.body.dataset;
  if (deaf && state === "idle") return deaf;
  return state === "idle" && !handsFree ? STATUS_WITH_KEY : STATUS[state];
}

let notice; // timer di un messaggio che copre per poco lo stato

function setState(state) {
  clearTimeout(notice);
  document.body.dataset.state = reactor.state = state;
  reactor.level = 0;
  $("status").textContent = status();
  $("status").classList.toggle("warn", deaf !== "" && state === "idle");
  const ready = !["offline", "off", "starting"].includes(state);
  for (const control of document.querySelectorAll("button, input, select")) control.disabled = !ready;
  $("power").disabled = $("shutdown").disabled = false; // a schermo intero non c'è la X per uscire
  $("restart").disabled = state === "offline";
  $("close").disabled = state === "offline" || state === "off";
  $("wake").hidden = state !== "off" || restarting !== "";
  $("wake").disabled = false;
}

function notify(text) {
  clearTimeout(notice);
  $("status").textContent = text;
  notice = setTimeout(() => ($("status").textContent = status()), 4000);
}

$("ask").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = $("question").value.trim();
  if (!text) return;
  $("question").value = "";
  act("ask", { text });
});

let held = false;

function hold(value) {
  if (held === value) return;
  held = value;
  $("hold").classList.toggle("held", held);
  act("talk", { held });
}

$("hold").addEventListener("pointerdown", (event) => {
  if (event.button !== 0) return;
  event.target.setPointerCapture(event.pointerId);
  hold(true);
});
for (const type of ["pointerup", "pointercancel", "lostpointercapture", "blur", "keyup"])
  $("hold").addEventListener(type, () => hold(false));
$("hold").addEventListener("keydown", (event) => {
  if (event.key === " " || event.key === "Enter") hold(true);
});
$("hold").addEventListener("contextmenu", (event) => event.preventDefault());

$("model").addEventListener("change", () => act("model", { model: $("model").value }));
$("voice").addEventListener("click", () => act("mute", { muted: $("voice").ariaPressed === "true" }));
$("listen").addEventListener("click", () => act("listen", { enabled: !handsFree }));
$("reset").addEventListener("click", () => act("reset"));

/** Un tasto con la sola icona, sbarrata da spento: a parole lo dice il titolo. */
function showSwitch(id, on, title) {
  $(id).ariaPressed = String(on);
  $(id).title = title;
}

$("power-menu").addEventListener("click", () => $("power-menu").hidePopover());
$("close").addEventListener("click", () => act("close"));
$("shutdown").addEventListener("click", async () => {
  if (document.body.dataset.state === "offline" || (await act("shutdown"))) window.close();
});

async function restart(message) {
  const before = document.body.dataset.state;
  restarting = message;
  setState("offline"); // finché non si ricollega
  if (await act("restart")) return;
  restarting = "";
  setState(before);
}

$("restart").addEventListener("click", () => restart("Mi riavvio"));
$("wake").addEventListener("click", () => restart("Mi accendo"));

function tick() {
  const now = new Date();
  showMonth(now);
  $("clock").replaceChildren(
    now.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" }),
    element("small", "", String(now.getSeconds()).padStart(2, "0")),
  );
  $("date").textContent = now.toLocaleDateString("it-IT", { weekday: "long", day: "numeric", month: "long" });
  setTimeout(tick, 1000 - now.getMilliseconds());
}

// Posizione: su Windows la legge Jarvis da sé, altrove la dà il browser, che chiede il permesso

let locating = false; // la si chiede al browser

/** Il browser può metterci qualche secondo a ricordarsi un permesso già dato: chiedendo subito, lo richiede. */
async function permissionLoaded() {
  const permission = await navigator.permissions.query({ name: "geolocation" });
  if (permission.state !== "prompt") return;
  await new Promise((resolve) => {
    permission.onchange = resolve;
    setTimeout(resolve, 15_000); // mai dato: è il momento di chiederlo
  });
}

async function locate() {
  await permissionLoaded();
  navigator.geolocation.getCurrentPosition(
    // Arrotondata a circa un chilometro: basta per il meteo
    ({ coords }) =>
      act("position", { latitude: +coords.latitude.toFixed(2), longitude: +coords.longitude.toFixed(2) }),
    ({ code }) => {
      if (!$("weather").hidden) return; // c'è già il meteo della città predefinita
      $("weather").hidden = false;
      $("weather").textContent =
        code === 1
          ? "Per vedere il meteo, consenti la posizione a questa pagina."
          : "Meteo non disponibile: non riesco a trovare la posizione.";
    },
    { maximumAge: 10 * 60_000, timeout: 20_000 },
  );
}

// I ricordi, che nel reattore sono punti luminosi: si accendono quelli che c'entrano con la risposta

let memories = []; // per ciascuno, le radici delle sue parole
let exchange = ""; // domanda e risposta in corso

const roots = (text) => new Set((text.toLowerCase().match(/\p{L}{5,}/gu) ?? []).map((word) => word.slice(0, 5)));

function showMemories({ voci }) {
  memories = voci.map(roots);
  reactor.memories = memories.length;
}

function recall() {
  const said = roots(exchange);
  memories.forEach((words, i) => {
    const shared = [...words].filter((word) => said.has(word)).length;
    if (shared >= Math.min(2, words.size) && shared) reactor.recall(i);
  });
}

// Eventi in arrivo da Jarvis

/** Dice quando al posto del modello preferito ha risposto una riserva. */
function showBackup(model) {
  $("backup").hidden = !model;
  $("backup").textContent = model ? `Non disponibile: ora risponde ${modelName(model)}` : "";
}

const handlers = {
  snapshot({ state, loaded, microphone, models, backup, muted, hands_free, widgets, ask_position }) {
    if (ask_position && !locating) locate();
    locating = ask_position;
    if (widgets.memories) showMemories(widgets.memories);
    showWindows(widgets.windows ?? { finestre: [] });
    refreshCalendar();
    deaf = microphone;
    restarting = "";
    reactor.loaded = loaded;
    handsFree = hands_free;
    setState(state);
    showBackup(backup);
    showSwitch("listen", handsFree, handsFree ? "Ascolto acceso" : "Ascolto spento");
    showSwitch("voice", !muted, muted ? "Voce spenta" : "Voce accesa");
    $("model").replaceChildren(
      ...[...models].sort().map((id) => new Option(modelName(id), id, false, id === models[0])),
    );
  },
  state: ({ state }) => setState(state),
  widget({ name, data }) {
    if (name === "memories") showMemories(data);
    if (name === "windows") showWindows(data);
    if (name === "route") queueMicrotask(showRoute); // appena pronto si apre da solo
    if (["agenda", "birthdays", "reminders"].includes(name)) refreshCalendar();
  },
  user: ({ text }) => (exchange = text),
  text: ({ text }) => (exchange += text),
  done: recall,
  backup: ({ model }) => showBackup(model),
  microphone({ problem }) {
    deaf = problem;
    setState(document.body.dataset.state);
  },
  level: ({ level }) => (reactor.level = level),
  stranger: () => notify("Ho sentito una voce che non è la tua"),
  silence: () => setTimeout(() => notify("Non ho sentito niente")), // dopo il ritorno a riposo
};

setUpCalendar((request) => {
  $("question").value = request;
  $("question").focus();
});
tick();
setState("offline");
$("status").textContent = "";
connect({
  handlers,
  notify,
  opened: () => (locating = false), // dopo un riavvio Jarvis non sa più dove si è
  lost() {
    if (document.body.dataset.state !== "offline" || !$("status").textContent) setState("offline");
  },
});
setInterval(() => locating && locate(), 30 * 60_000);
