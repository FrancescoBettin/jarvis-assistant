// Quello che pannello e telefono hanno in comune: conversazione, riquadri e collegamento con Jarvis.

export const $ = (id) => document.getElementById(id);

const TOOLS = {
  get_weather: "ha controllato il meteo",
  get_location: "ha guardato dove siete",
  find_phone: "ha cercato il telefono",
  plan_route: "ha preparato un percorso",
  open_website: "ha aperto il browser",
  open_app: "ha avviato un programma",
  close_app: "vuole chiudere un programma",
  control_pc: "ha usato i comandi del PC",
  get_system_status: "ha controllato il computer",
  get_briefing: "ha fatto il punto della giornata",
  get_agenda: "ha guardato l'agenda",
  add_event: "vuole segnare un impegno",
  delete_event: "vuole togliere un impegno",
  find_contact: "ha cercato in rubrica",
  get_birthdays: "ha guardato i compleanni",
  get_mail: "ha guardato la posta",
  send_to_telegram: "ha scritto su Telegram",
  search_web: "ha cercato sul web",
  search_site: "ha cercato su un sito",
  get_news: "ha letto le notizie",
  reason: "ha cominciato a ragionarci",
  remember: "ha aggiornato la memoria",
  forget: "ha eliminato una voce",
  add_note: "ha preso un appunto",
  get_notes: "ha riletto gli appunti",
  set_reminder: "ha impostato un promemoria",
  get_reminders: "ha guardato i promemoria",
  cancel_reminder: "ha annullato un promemoria",
};

// Aspetto scelto dall'utente

let myName = "Jarvis";
let layout = null; // i riquadri da mostrare, in ordine; null finché non si sa

/** I testi della pagina con il nome scelto. */
export const named = (text) => text.replaceAll("Jarvis", myName);

function dress({ name, color, layout: chosen }) {
  myName = document.title = name;
  $("question").placeholder = $("question").ariaLabel = `Scrivi a ${name}`;
  document.documentElement.style.setProperty("--arc", color);
  $("name").textContent = [...name.toUpperCase(), ""].join("."); // J.A.R.V.I.S.
  $("name").ariaLabel = name; // letto per intero, non lettera per lettera
  layout = chosen;
}

// Comandi

let problem = () => {}; // come mostrare un problema: lo decide la pagina

let sending = Promise.resolve(); // in fila: premere e lasciare devono arrivare in quest'ordine

/** Manda un'azione subito, senza fila: per quelle lente. Restituisce il problema, vuoto se è riuscita. */
export async function post(action, values = {}) {
  try {
    const response = await fetch("/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, ...values }),
    });
    return response.ok ? "" : await response.text();
  } catch {
    return "Jarvis non risponde";
  }
}

/** Restituisce se Jarvis ha accettato. */
export function act(action, values = {}) {
  sending = sending.then(async () => {
    const wrong = await post(action, values);
    if (wrong) problem(wrong);
    return !wrong;
  });
  return sending;
}

// Conversazione

export function element(tag, className, text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

/** "gemini-3.8-flash" diventa "Gemini 3.8 Flash", "openai/gpt-oss-120b" diventa "GPT OSS 120B". */
export function modelName(id) {
  return id
    .split("/")
    .at(-1)
    .replace(/(\d)-(?=\d)/g, "$1.")
    .split("-")
    .map((word) => (/^(gpt|oss|\d+b)$/.test(word) ? word.toUpperCase() : word[0].toUpperCase() + word.slice(1)))
    .join(" ");
}

let current; // il turno a cui si aggiunge il testo in arrivo

function addTurn({ user, text = "", tools = [], sources = [], error = "", model = null }) {
  const turn = element("article", "turn");
  current = {
    reply: element("p", "reply", text),
    sources: element("p", "sources"),
    error: element("p", "error", error),
    meta: element("p", "meta"),
    tools,
    model,
  };
  turn.append(element("p", "user", user), current.reply, current.sources, current.error, current.meta);
  showSources(sources);
  $("turns").append(turn);
  describe();
}

function showSources(pages) {
  const hosts = pages.map(({ url }) => new URL(url).hostname.replace(/^www\./, ""));
  const distinct = new Set(hosts).size === hosts.length; // se no, il sito non basta a distinguerle
  current.sources.replaceChildren(
    ...pages.map(({ url, title }, i) => {
      const link = element("a", "", distinct ? hosts[i] : title);
      Object.assign(link, { href: url, target: "_blank", rel: "noopener noreferrer" });
      return link;
    }),
  );
}

function describe() {
  const done = [...new Set(current.tools)].map((name) => TOOLS[name] ?? `ha usato ${name}`);
  current.meta.textContent = [current.model && modelName(current.model), ...done].filter(Boolean).join(", ");
}

/** Aggiorna la conversazione restando in fondo, a meno che non si stia rileggendo più su. */
function updateTurns(change, follow = false) {
  const box = document.querySelector(".scroll");
  const following = follow || box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  change();
  if (following && $("turns").hasChildNodes()) box.scrollTop = box.scrollHeight;
}

// Riquadri

/** Il giorno come lo scrive Python: 2026-12-31, nel fuso di questo dispositivo. */
export const isoDay = (day) =>
  [day.getFullYear(), day.getMonth() + 1, day.getDate()].map((part) => String(part).padStart(2, "0")).join("-");

const number = (value, digits = 0) => value.toLocaleString("it-IT", { maximumFractionDigits: digits });

/** Un quadrante: value, da 0 a 100, è quanto ne è acceso. */
function dial(value, text) {
  const node = element("span", "dial", text);
  node.style.setProperty("--value", Math.max(0, Math.min(100, value)));
  return node;
}

/** La crocetta che toglie una voce: il primo tocco chiede conferma, il secondo la toglie. */
function discard(kind, entry) {
  const button = element("button", "discard", "✕");
  button.type = "button";
  button.title = button.ariaLabel = "Togli";
  let sure;
  button.addEventListener("click", () => {
    if (sure) {
      act("discard", { kind, entry });
      return;
    }
    button.textContent = "Togli?";
    sure = setTimeout(() => {
      button.textContent = "✕";
      sure = undefined;
    }, 3000);
  });
  return button;
}

/** Come si disegna ogni riquadro. Quelli con una mappa, solo sul PC, li aggiungono map.js e route.js. */
export const WIDGETS = {
  weather({ localita, adesso, previsioni }) {
    const now = element("p", "now");
    // Il quadrante dice a che punto è la temperatura tra la minima e la massima di oggi
    const [{ min_c, max_c }] = previsioni;
    const reached = ((adesso.temperatura_c - min_c) / (max_c - min_c || 1)) * 100;
    now.append(dial(reached, `${number(adesso.temperatura_c)}°`), adesso.cielo);
    const rows = element("div", "rows");
    previsioni.forEach((day, i) => {
      const name = new Date(`${day.data}T12:00`).toLocaleDateString("it-IT", { weekday: "long" });
      rows.append(
        element("span", "", ["oggi", "domani"][i] ?? name),
        element("span", "", day.cielo),
        element("b", "", `${number(day.min_c)}° / ${number(day.max_c)}°`),
      );
    });
    const credits = element("p", "credits", "Meteo Open-Meteo, luoghi © OpenStreetMap");
    return [element("h2", "", localita.split(",")[0]), now, rows, credits];
  },
  system({ cpu_pct, ram_usata_pct, disco_libero_gb, batteria, gpu }) {
    const dials = element("div", "dials");
    const add = (name, value) => {
      const figure = element("figure", "");
      figure.append(dial(value, `${number(value)}%`), element("figcaption", "", name));
      dials.append(figure);
    };
    add("CPU", cpu_pct);
    add("RAM", ram_usata_pct);
    if (gpu) {
      add("GPU", gpu.uso_pct);
      add("VRAM", gpu.memoria_usata_pct);
    }
    if (batteria) add(batteria.in_carica ? "Carica" : "Batteria", batteria.carica_pct);
    return [element("h2", "", "Computer"), dials, element("p", "", `${number(disco_libero_gb)} GB liberi sul disco`)];
  },
  services({ servizi }) {
    if (!servizi.length) return [];
    const rows = servizi.map(({ nome, problema, ricollega }) => {
      const row = element("span", problema ? "service broken" : "service", problema ? `${nome}: ${problema}` : nome);
      if (ricollega) {
        const button = element("button", "reconnect", "Ricollega");
        button.type = "button";
        button.onclick = () => act("google");
        row.append(" ", button);
      }
      return row;
    });
    const lights = element("p", "lights");
    lights.append(...rows);
    return [element("h2", "", "Servizi"), lights];
  },
  agenda({ oggi, impegni }) {
    const day = (name, events) => {
      const rows = element("div", "day");
      for (const { ora, titolo, luogo } of events)
        rows.append(element("span", "", /\d/.test(ora) ? ora : "giornata"), element("b", "", luogo ? `${titolo}, ${luogo}` : titolo));
      return events.length ? [element("p", "", name), rows] : [element("p", "", `${name}: niente in agenda`)];
    };
    const today = impegni.filter(({ data }) => data === oggi);
    return [element("h2", "", "Agenda"), ...day("Oggi", today), ...day("Domani", impegni.filter((event) => !today.includes(event)))];
  },
  birthdays({ compleanni }) {
    const today = isoDay(new Date());
    const next = compleanni.filter(({ data }) => data >= today).slice(0, 5);
    if (!next.length) return [];
    const rows = element("div", "day");
    for (const { data, nome, compie } of next) {
      const day = new Date(`${data}T12:00`).toLocaleDateString("it-IT", { day: "numeric", month: "short" });
      rows.append(element("span", "", data === today ? "oggi" : day), element("b", "", compie ? `${nome}, ${compie}` : nome));
    }
    return [element("h2", "", "Compleanni"), rows];
  },
  reminders({ promemoria }) {
    if (!promemoria.length) return [];
    const rows = element("div", "day");
    for (const { quando, testo, ripeti } of promemoria.slice(0, 5)) {
      const when = new Date(quando);
      const time = when.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
      const today = when.toDateString() === new Date().toDateString();
      const day = when.toLocaleDateString("it-IT", { day: "numeric", month: "short" });
      rows.append(
        element("span", "", today ? time : `${day} ${time}`),
        element("b", "", ripeti === "mai" ? testo : `${testo}, ${ripeti}`),
      );
      rows.lastChild.append(discard("reminder", `${quando} ${testo}`));
    }
    return [element("h2", "", "Promemoria"), rows];
  },
  notes({ appunti }) {
    if (!appunti.length) return [];
    // Ogni appunto comincia con data e ora
    return [element("h2", "", "Appunti"), ...appunti.map((note) => {
      const row = element("p", "note", note.replace(/^[\d/]+ [\d:]+ /, ""));
      row.append(discard("note", note));
      return row;
    })];
  },
  reasoning({ domanda, sintesi, analisi, problema }) {
    const parts = [element("h2", "", "Ragionamento"), element("p", "", domanda)];
    if (problema) return [...parts, element("p", "service broken", problema)];
    if (!sintesi) return [...parts, element("p", "note", "Ci sto pensando…")];
    const details = element("details", "analysis");
    details.append(element("summary", "", "Analisi completa"), element("p", "", analisi));
    return [...parts, element("p", "note", sintesi), details];
  },
  mail({ messaggi, ultime = [] }) {
    if (!messaggi.length)
      return [
        element("h2", "", "Posta"),
        element("p", "", ultime.length ? "Niente di importante. Le ultime arrivate:" : "Nessuna email importante"),
        ...ultime.map(({ da, oggetto }) => {
          const message = element("p", "message");
          message.append(element("b", "", oggetto), ` ${da.replace(/\s*<.*>$/, "").replaceAll('"', "")}`);
          return message;
        }),
      ];
    return [
      element("h2", "", "Email importanti"),
      ...messaggi.map(({ da, riassunto }) => {
        const message = element("p", "message");
        message.append(element("b", "", riassunto), ` ${da.replace(/\s*<.*>$/, "")}`);
        return message;
      }),
    ];
  },
};

export function showWidget(name, data) {
  $(name).replaceChildren(...WIDGETS[name](data));
  const place = layout ? layout.indexOf(name) : 0;
  // L'orologio, che non si sposta, resta a 0; subito dopo, i servizi che hanno un problema
  const urgent = name === "services" && data.servizi.some(({ problema }) => problema);
  $(name).style.order = urgent ? 0 : place + 1;
  $(name).hidden = place < 0 || !$(name).hasChildNodes();
}

// Collegamento

/** Cosa succede alla conversazione e ai riquadri, uguale per tutte le pagine. */
const SHARED = {
  snapshot({ turns, widgets, ...look }) {
    dress(look);
    // Prima i riquadri: sul telefono stanno sopra la conversazione e la sposterebbero
    for (const [name, data] of Object.entries(widgets)) if ($(name)) showWidget(name, data);
    updateTurns(() => {
      $("turns").replaceChildren();
      turns.forEach(addTurn);
    }, turns.length > 0);
  },
  widget: ({ name, data }) => $(name) && showWidget(name, data),
  user: ({ text }) => updateTurns(() => addTurn({ user: text }), true),
  text: ({ text }) => updateTurns(() => current.reply.append(text)),
  error: ({ text }) => updateTurns(() => current && (current.error.textContent = text)),
  sources: ({ pages }) => updateTurns(() => showSources(pages)),
  tool: ({ name }) => updateTurns(() => (current.tools.push(name), describe())),
  done: ({ model }) => updateTurns(() => ((current.model = model), describe())),
};

/** Riceve gli eventi: handlers aggiunge quello che è proprio della pagina. */
export function connect({ handlers, notify, opened, lost }) {
  problem = (text) => notify(named(text));
  const events = new EventSource("/events");
  events.onopen = opened;
  events.onmessage = ({ data }) => {
    const event = JSON.parse(data);
    if (event.type === "snapshot") SHARED.snapshot(event); // prima il nome, poi i testi
    handlers[event.type]?.(event);
    if (event.type !== "snapshot") SHARED[event.type]?.(event);
  };
  events.onerror = () => {
    lost();
    // Si ricollega da solo, tranne quando riceve una risposta d'errore
    if (events.readyState === EventSource.CLOSED)
      setTimeout(() => connect({ handlers, notify, opened, lost }), 3000);
  };
}
