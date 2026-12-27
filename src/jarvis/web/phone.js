import { $, act, connect, named } from "./common.js";
import { createReactor } from "./reactor.js";
import { followTilt } from "./tilt.js";

const reactor = createReactor($("reactor"), $("core"));
followTilt(reactor);

const HOLD = 400; // millisecondi: sotto è un tocco, sopra si sta tenendo premuto
const MAX_RECORDING = 60_000;
const STATUS = {
  offline: "Jarvis non risponde. Il PC è acceso e Tailscale è attivo?",
  off: "Jarvis è spento: si riaccende dal PC",
  starting: "Jarvis si sta accendendo",
  idle: "Tocca il reattore e parla",
  listening: "Jarvis ti ascolta dal PC",
  thinking: "Ci penso",
  speaking: "Tocca per zittirmi",
};

let jarvis = "offline"; // lo stato di Jarvis, che può anche essere occupato con il PC
let recording = null; // la registrazione in corso, o in attesa del permesso per il microfono
let muted = localStorage.getItem("muted") === "1";
let notice;

// Stato

function render() {
  const state = recording?.started ? "recording" : playing.size ? "speaking" : jarvis;
  const busy = ["offline", "off", "starting"].includes(state);
  document.body.dataset.state = state === "recording" ? "listening" : state;
  reactor.state = document.body.dataset.state;
  $("core").disabled = $("question").disabled = $("reset").disabled = busy;
  document.querySelector("#ask button").disabled = busy;
  if (!notice)
    $("status").textContent =
      state === "recording"
        ? recording.latched
          ? "Ti ascolto. Tocca quando hai finito"
          : "Ti ascolto. Lascia per inviare"
        : named(STATUS[state]);
}

function notify(text) {
  clearTimeout(notice);
  $("status").textContent = text;
  notice = setTimeout(() => {
    notice = null;
    render();
  }, 4000);
}

function showMuted() {
  $("mute").textContent = muted ? "Voce spenta" : "Voce accesa";
  $("mute").ariaPressed = String(muted);
}

$("mute").addEventListener("click", () => {
  muted = !muted;
  localStorage.setItem("muted", muted ? "1" : "0");
  if (muted) hush();
  showMuted();
});
$("reset").addEventListener("click", () => {
  hush();
  act("reset");
});

// Voce di Jarvis: arriva a pezzi, che si accodano uno dopo l'altro

const audio = new AudioContext();
const meter = audio.createAnalyser();
meter.fftSize = 1024;
const speaker = audio.createGain();
speaker.connect(meter);
speaker.connect(audio.destination);

const playing = new Set();
let playUntil = 0;
let answer = 0; // un numero per risposta: quelle vecchie non devono più suonare

function play(buffer) {
  const source = audio.createBufferSource();
  source.buffer = buffer;
  source.connect(speaker);
  source.onended = () => {
    playing.delete(source);
    render();
  };
  playUntil = Math.max(playUntil, audio.currentTime + 0.05);
  source.start(playUntil);
  playUntil += buffer.duration;
  playing.add(source);
  render();
}

function hush() {
  answer++;
  for (const source of playing) source.stop();
  playing.clear();
  playUntil = 0;
  render();
}

async function ask(body) {
  hush();
  const mine = answer;
  try {
    const response = await fetch(`/ask?voice=${muted ? 0 : 1}`, { method: "POST", body });
    if (!response.ok) return notify(await response.text());
    for await (const piece of pieces(response.body.getReader())) {
      if (mine !== answer) return;
      if (!piece.length) return hush(); // interrotto dal PC
      const buffer = await audio.decodeAudioData(piece.buffer);
      if (mine === answer) play(buffer);
    }
  } catch {
    if (mine === answer) notify("Collegamento interrotto");
  }
}

/** Ogni pezzo è preceduto dalla sua lunghezza in quattro byte. */
async function* pieces(reader) {
  let received = new Uint8Array(0);
  async function take(length) {
    while (received.length < length) {
      const { done, value } = await reader.read();
      if (done) return null;
      const joined = new Uint8Array(received.length + value.length);
      joined.set(received);
      joined.set(value, received.length);
      received = joined;
    }
    const taken = received.slice(0, length);
    received = received.slice(length);
    return taken;
  }
  for (let size; (size = await take(4)); ) {
    const piece = await take(new DataView(size.buffer).getUint32(0));
    if (!piece) return;
    yield piece;
  }
}

$("ask").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = $("question").value.trim();
  if (!text) return;
  audio.resume(); // il browser permette i suoni solo dopo un gesto
  $("question").value = "";
  $("question").blur(); // chiude la tastiera
  ask(text);
});

// Microfono: si tiene premuto il reattore, oppure un tocco per iniziare e uno per finire

async function startRecording() {
  const mine = (recording = { latched: false, started: false, since: performance.now() });
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch {
    if (recording === mine) recording = null;
    notify("Per parlarmi, consenti il microfono a questa pagina");
    return;
  }
  const input = audio.createMediaStreamSource(stream);
  const release = () => {
    input.disconnect();
    for (const track of stream.getTracks()) track.stop();
  };
  if (recording !== mine) return release(); // annullata mentre si apriva
  input.connect(meter);
  const recorder = new MediaRecorder(stream, { audioBitsPerSecond: 32_000 });
  const chunks = [];
  recorder.ondataavailable = ({ data }) => chunks.push(data);
  recorder.onstop = () => {
    release();
    if (!mine.cancelled) ask(new Blob(chunks, { type: recorder.mimeType }));
  };
  recorder.start();
  Object.assign(mine, { started: true, recorder, limit: setTimeout(stopRecording, MAX_RECORDING) });
  navigator.vibrate?.(20); // si può parlare
  render();
}

function stopRecording(cancelled = false) {
  const { recorder, limit } = recording ?? {};
  clearTimeout(limit);
  if (recorder) {
    recording.cancelled = cancelled === true;
    recorder.stop();
  }
  recording = null;
  render();
}

$("core").addEventListener("pointerdown", (event) => {
  if (event.button !== 0) return;
  press();
});

function press() {
  if (recording) return stopRecording();
  if (playing.size || jarvis === "speaking" || jarvis === "thinking") {
    hush();
    act("stop");
    return;
  }
  startRecording();
}

function letGo() {
  audio.resume();
  if (!recording || recording.latched) return;
  // Un tocco, o la finestra del permesso che ha interrotto la pressione: si continua ad ascoltare
  if (!recording.started || performance.now() - recording.since < HOLD) {
    recording.latched = true;
    render();
  } else stopRecording();
}

for (const type of ["pointerup", "pointercancel"]) $("core").addEventListener(type, letGo);
$("core").addEventListener("contextmenu", (event) => event.preventDefault());
$("core").addEventListener("click", (event) => {
  if (event.detail) return; // già gestito con pointerdown: qui arrivano tastiera e lettori di schermo
  audio.resume();
  press();
  if (recording) recording.latched = true;
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden && recording) stopRecording(true); // niente microfono acceso di nascosto
});

// Il volume di chi sta parlando muove il reattore

const wave = new Float32Array(meter.fftSize);
setInterval(() => {
  if (document.hidden) return;
  meter.getFloatTimeDomainData(wave);
  const active = recording?.started || playing.size;
  reactor.level = active ? Math.sqrt(wave.reduce((sum, x) => sum + x * x, 0) / wave.length) : 0;
}, 1000 / 30);

// Posizione, per il meteo del posto in cui si è

function locate() {
  navigator.geolocation.getCurrentPosition(
    // Arrotondata a circa un chilometro: basta per il meteo
    ({ coords }) =>
      act("position", { latitude: +coords.latitude.toFixed(2), longitude: +coords.longitude.toFixed(2) }),
    () => {}, // resta il meteo del PC
    { maximumAge: 10 * 60_000, timeout: 20_000 },
  );
}

showMuted();
render();
$("status").textContent = "";
connect({
  notify,
  opened: locate,
  handlers: {
    snapshot({ state, loaded }) {
      reactor.loaded = loaded;
      jarvis = state;
      render();
    },
    state({ state }) {
      jarvis = state;
      render();
    },
    silence: () => notify("Non ho sentito niente"),
  },
  lost() {
    jarvis = "offline";
    if (recording) stopRecording(true);
    render();
  },
});

navigator.serviceWorker?.register("sw.js");
