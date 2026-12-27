// Il reattore è quello vero del pannello (reactor.js e tilt.js sono copie di src/jarvis/web): qui recita
// ascolto, pensiero e risposta.

import { createReactor } from "./reactor.js";
import { followTilt } from "./tilt.js";

const $ = (id) => document.getElementById(id);
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const phrases = [...document.querySelectorAll(".phrases button")];

const reactor = createReactor($("reactor"), $("core"));
followTilt(reactor);
if (!document.createElement("canvas").getContext("webgl2")) $("core").querySelector("img").hidden = false;

function setState(state) {
  document.body.dataset.state = reactor.state = state;
}

// Il pulsante giusto per il computer di chi guarda; l'altro resta lì accanto

const agent = navigator.userAgent;
if (/Android|iPhone|iPad/.test(agent) || (/Macintosh/.test(agent) && navigator.maxTouchPoints > 1)) $("phone").hidden = false;
else if (/Windows/.test(agent)) $("windows").classList.add("mine");
else if (/Macintosh/.test(agent)) $("mac").classList.add("mine");

// Una voce finta: il volume sale e scende come nelle sillabe

let voice = 0;
setInterval(() => {
  const now = performance.now() / 1000;
  const syllables = Math.abs(Math.sin(now * 9) * Math.sin(now * 2.3 + 1));
  reactor.level = voice * syllables * (0.5 + 0.5 * Math.random());
}, 33);

let turn = 0; // una frase nuova interrompe quella in corso

async function ask(button) {
  const mine = ++turn;
  const stopped = () => mine !== turn;
  for (const other of phrases) other.setAttribute("aria-pressed", other === button);

  setState("listening");
  voice = 0.12;
  $("said").textContent = `«${button.textContent}»`;
  await wait(1700);
  if (stopped()) return;

  setState("thinking");
  voice = 0;
  await wait(1500); // il tempo di vederla diventare viola e attorcigliarsi
  if (stopped()) return;

  setState("speaking");
  voice = 0.2;
  $("said").textContent = button.dataset.answer;
  await wait(900 + button.dataset.answer.length * 55);
  if (stopped()) return;

  setState("idle");
  voice = 0;
  button.setAttribute("aria-pressed", "false");
}

for (const button of phrases) button.addEventListener("click", () => ask(button));

// L'accensione, come all'avvio di Jarvis: i puntini si radunano

setState("starting");
for (let i = 1; i <= 10; i++) {
  await wait(130);
  reactor.loaded = i / 10;
}
if (!turn) setState("idle");
