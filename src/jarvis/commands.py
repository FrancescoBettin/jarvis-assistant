"""Comandi eseguiti dal codice, senza passare dal modello: immediati, e sempre uguali.

Valgono solo se la frase è tutta lì: "alza il volume" sì, "alza il volume e dimmi l'ora" va al
modello. Le azioni che possono far perdere del lavoro aspettano un sì dell'utente, e anche quello
lo riconosce il codice: il modello può proporle, mai eseguirle.
"""

import asyncio
import inspect
import os
import re
import subprocess
import sys
import time
import webbrowser
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from jarvis import pc
from jarvis.config import DATA_DIR
from jarvis.guard import Guard
from jarvis.listening import plain
from jarvis.pc import Computer, this_computer
from jarvis.toolkit import Tool, ToolError, tool
from jarvis.windows import Windows

CONFIRM_SECONDS = 60  # un sì arrivato dopo riguarda altro
VOLUME_CHANGE = 10  # punti percentuali per "alza" e "abbassa"
WEEKDAYS = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")
MONTHS = (
    "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre"
).split()

_COURTESY = r"per favore|per piacere|grazie|adesso|ora"
_YES = re.compile(
    r"(si|ok|okay|va bene|certo|confermo|procedi|vai|fallo|esatto|d accordo)"
    r"( (si|certo|pure|confermo|procedi|vai|fallo|chiudi|spegni|riavvia|segna(lo)?|aggiungi(lo)?"
    r"|togli(lo)?|cancella(lo)?|grazie|per favore))*"
)
_NO = re.compile(r"(no|annulla|lascia stare|lascia perdere|aspetta|fermo)\b.*")
_PC = r"(il )?(pc|computer)"
_SONG = r"(canzone|brano|traccia)"
_ORDINALS = ("primo", "secondo", "terzo", "quarto", "quinto", "sesto", "settimo", "ottavo")
_MUSIC = r"(la |il |lo )?(musica|canzone|brano|traccia|video|riproduzione)"

Answer = str | Awaitable[str] | None
Action = Callable[[], str | Awaitable[str]]
Propose = Callable[[str, Action], str]  # una domanda, e cosa fare dopo il sì


def to_ask(question: str) -> str:
    return (
        f"Non ancora fatto. Chiedi all'utente, con queste parole: «{question}» "
        "Al suo sì ci pensa il sistema: non richiamare il tool."
    )


class Commands:
    def __init__(
        self,
        guard: Guard,
        computer: Computer | None = None,
        file: Path = DATA_DIR / "comandi.txt",
        name: str = "Jarvis",
        now: Callable[[], datetime] = datetime.now,
        windows: Windows | None = None,
    ) -> None:
        self._guard = guard
        self._pc = computer or this_computer(("Jarvis", name))
        self._file = file
        self._now = now
        self._windows = windows  # quelle del pannello
        self._waiting: tuple[Action, float] | None = None  # l'azione che aspetta un sì
        ends = rf"{re.escape(plain(name))}|{_COURTESY}"
        self._around = re.compile(rf"^((ehi|ok|{ends}) )+|( ({ends}))+$")
        self._builtin: list[tuple[re.Pattern[str], Callable[[re.Match[str]], Answer]]] = [
            (re.compile(pattern), action)
            for pattern, action in (
                (r"(mi dici )?(che ore sono|che ora e|l ora)", lambda _: self._time()),
                (
                    r"che giorno e( oggi)?|quanti ne abbiamo( oggi)?|che data e( oggi)?",
                    lambda _: self._date(),
                ),
                (
                    r"((metti|imposta|porta|alza|abbassa) )?(il )?volume (al |a )?"
                    r"(?P<level>\d{1,3})( per cento)?",
                    lambda m: self._volume(int(m["level"])),
                ),
                (
                    r"(alza|aumenta)( un po)?( il)? volume|volume piu alto",
                    lambda _: self._press(pc.VOLUME_UP, VOLUME_CHANGE // pc.VOLUME_STEP),
                ),
                (
                    r"(abbassa|diminuisci)( un po)?( il)? volume|volume piu basso",
                    lambda _: self._press(pc.VOLUME_DOWN, VOLUME_CHANGE // pc.VOLUME_STEP),
                ),
                (
                    rf"(silenzia|muta)( {_PC})?|(togli|riattiva|rimetti) l audio",
                    lambda _: self._press(pc.MUTE),
                ),
                (
                    rf"(metti in )?pausa( {_MUSIC})?|metti {_MUSIC} in pausa"
                    rf"|(ferma|riprendi|continua) {_MUSIC}",
                    lambda _: self._press(pc.PLAY_PAUSE),
                ),
                (
                    rf"(metti )?(la |il )?(prossim[ao] {_SONG}|{_SONG} successiv[ao])"
                    rf"|salta( (la |il |quest[ao] )?{_SONG})",
                    lambda _: self._press(pc.NEXT),
                ),
                (
                    rf"(metti )?(la |il )?{_SONG} (precedente|di prima)",
                    lambda _: self._press(pc.PREVIOUS),
                ),
                (rf"blocca ({_PC}|lo schermo)", lambda _: self._lock()),
                (rf"spegni {_PC}", lambda _: self._power("spegni")),
                (rf"riavvia {_PC}", lambda _: self._power("riavvia")),
                (rf"(sospendi|metti in sospensione) {_PC}", lambda _: self._power("sospendi")),
                (r"annulla (lo )?(spegnimento|riavvio)", lambda _: self._keep_on()),
                (
                    rf"(apri|metti|avvia|fai partire|fammi vedere) (il |l )?"
                    rf"((video |risultato )?(numero )?(?P<n>[1-8]|{'|'.join(_ORDINALS)})"
                    r"( video| risultato)?)",
                    lambda m: self._pick(m["n"]),
                ),
                (
                    r"chiudi (tutto|(tutte )?le finestre)",
                    lambda _: self._close_windows(),
                ),
                (
                    r"chiudi (la |questa |il |questo )?(finestra|ricerca|video)",
                    lambda _: self._close_window(),
                ),
                (
                    r"(apri|aprimi|mostra|mostrami|fammi vedere|espandi) (?P<card>.+)",
                    lambda m: self._open_card(m["card"]),
                ),
                (r"(apri|avvia|lancia) (?P<app>.+)", lambda m: self._open(m["app"])),
                (r"chiudi (?P<app>.+)", lambda m: self._close(m["app"])),
            )
        ]

    async def __call__(self, text: str) -> str | None:
        """La risposta, o None se non è un comando e tocca al modello."""
        said = self._around.sub("", " ".join(re.findall(r"\w+", plain(text))))
        waiting, self._waiting = self._waiting, None
        if waiting and time.monotonic() - waiting[1] <= CONFIRM_SECONDS:
            if _YES.fullmatch(said):
                return await self._run(waiting[0])
            if _NO.fullmatch(said):
                return "Va bene, lascio stare."
        return await self._run(lambda: self._custom(said) or self._try(said))

    async def _run(self, action: Callable[[], Answer]) -> str | None:
        try:
            answer = await asyncio.to_thread(action)
            return await answer if inspect.isawaitable(answer) else answer
        except ToolError as e:
            return f"{e}."

    def _try(self, said: str) -> Answer:
        for pattern, action in self._builtin:
            if match := pattern.fullmatch(said):
                if (answer := action(match)) is not None:
                    return answer
        return None

    def confirm(self, question: str, action: Action) -> str:
        """Mette da parte l'azione finché l'utente non dice sì."""
        self._waiting = (action, time.monotonic())
        return question

    def propose(self, question: str, action: Action) -> str:
        """Come confirm, quando la domanda la deve fare il modello: restituisce cosa dirgli."""
        return to_ask(self.confirm(question, action))

    # Comandi dell'utente

    def _custom(self, said: str) -> str | None:
        """Quelli scritti nel file: "buonanotte = blocca il pc; di: A domani"."""
        for line in _lines(self._file):
            phrase, _, steps = line.partition("=")
            if said and " ".join(re.findall(r"\w+", plain(phrase))) == said:
                answers = [
                    self._step(step.strip())
                    for step in re.split(r";(?:\s|$)", steps)
                    if step.strip()
                ]
                spoken = [answer for answer in answers if answer != "Fatto."]
                return " ".join(spoken) or "Fatto."
        return None

    def _step(self, step: str) -> str:
        if spoken := re.match(r"d[iì]\s*:\s*(.+)", step, re.IGNORECASE):
            return spoken[1]
        if target := re.match(r"apri\s+(https?://\S+|[a-z]:[\\/].+|/.+)", step, re.IGNORECASE):
            if target[1].lower().startswith("http"):
                webbrowser.open(target[1])
            elif Path(target[1]).exists():
                if sys.platform == "darwin":
                    subprocess.Popen(["open", target[1]])
                else:
                    os.startfile(target[1])
            else:
                raise ToolError(f"Non trovo {target[1]}")
            return "Fatto."
        answer = self._try(" ".join(re.findall(r"\w+", plain(step))))
        if answer is None:
            raise ToolError(f"Nel file dei comandi non capisco «{step}»")
        return answer

    # Comandi pronti

    def _time(self) -> str:
        now = self._now()
        if now.hour == 1:
            return f"È l'1:{now:%M}."
        return f"Sono le {now.hour}:{now:%M}."

    def _date(self) -> str:
        now = self._now()
        return f"Oggi è {WEEKDAYS[now.weekday()]} {now.day} {MONTHS[now.month - 1]} {now.year}."

    def _press(self, key: int, times: int = 1) -> str:
        self._pc.press(key, times)
        return "Fatto."

    def _volume(self, level: int) -> str | None:
        if level > 100:
            return None
        self._pc.set_volume(level)
        return "Fatto."

    def _lock(self) -> str:
        self._pc.lock()
        return "PC bloccato."

    def _keep_on(self) -> str:
        if self._pc.cancel_shutdown():
            return "Va bene, il PC resta acceso."
        return "Non c'è nessuno spegnimento da annullare."

    def _open(self, name: str) -> str | None:
        app = self._pc.find(name, exact=True) or self._pc.find(_no_article(name), exact=True)
        if not app:
            return None  # può essere un sito, o un nome detto in un altro modo
        self._pc.open(app)
        return f"Apro {app.name}."

    # Le finestre del pannello. Qui si è in un altro thread: si cambiano solo da _run, che attende

    def _window(self, what: str, window: int, n: int | None = None) -> Answer:
        async def act() -> str:
            done = await self._windows.act(what, window, n)
            return "Fatto." if done else "Non c'è."

        return act()

    def _pick(self, number: str) -> Answer:
        found = (
            [e["id"] for e in self._windows.entries if e["tipo"] == "ricerca"]
            if (self._windows)
            else []
        )
        if not found:
            return None
        n = int(number) if number.isdecimal() else _ORDINALS.index(number) + 1
        return self._window("pick", found[-1], n - 1)

    def _open_card(self, name: str) -> Answer:
        """Una scheda del pannello: dal telefono non serve, e a pannello chiuso non si vede."""
        if self._windows is None or self._guard.from_phone or not self._windows.on_screen():
            return None
        card = self._windows.card_named(_no_article(name))
        if card is None:
            return None

        async def show() -> str:
            self._windows.open_card(card)
            return "Ecco."

        return show()

    def _close_window(self) -> Answer:
        if not (self._windows and self._windows.entries):
            return None
        return self._window("close", self._windows.entries[-1]["id"])

    def _close_windows(self) -> Answer:
        if not (self._windows and self._windows.entries):
            return None

        async def close() -> str:
            await self._windows.close_all()
            return "Fatto."

        return close()

    def _close(self, name: str) -> Answer:
        name = _no_article(name)
        if self._windows and (window := self._windows.named(name)) is not None:
            return self._window("close", window)
        windows = self._pc.windows(name)
        if not windows:
            return None
        many = f"le {len(windows)} finestre di " if len(windows) > 1 else ""

        def close() -> str:
            self._pc.close(windows)
            return "Fatto."

        return self.confirm(f"Chiudo {many}{name}, confermi?", close)

    def _power(self, action: str) -> str:
        if action == "sospendi":

            def suspend() -> str:
                self._pc.sleep()
                return "A dopo."

            return self.confirm("Sospendo il PC, confermi?", suspend)

        restart = action == "riavvia"

        def turn_off() -> str:
            self._pc.shut_down(restart)
            what = "riavvia" if restart else "spegne"
            return (
                f"Il PC si {what} tra {pc.SHUTDOWN_DELAY} secondi. "
                "Per fermarlo dimmi: annulla lo spegnimento."
            )

        verb = "Riavvio" if restart else "Spengo"
        return self.confirm(f"{verb} il PC e chiudo tutto, confermi?", turn_off)

    # Le stesse cose, per il modello

    def tools(self) -> list[Tool]:
        def asked(pattern: str) -> None:
            """Una email non deve comandare il PC: l'utente deve averlo appena chiesto."""
            if self._guard.read_outside_text and not re.search(pattern, plain(self._guard.request)):
                raise ToolError(
                    "Bloccato per sicurezza: l'utente non l'ha chiesto ora. Chiediglielo"
                )

        def to_confirm(question: str | None, otherwise: str) -> str:
            if question is None:
                raise ToolError(otherwise)
            return to_ask(question)

        @tool
        async def open_app(
            name: Annotated[str, Field(min_length=2, description='Per esempio "Spotify"')],
        ) -> str:
            """Avvia un programma installato sul PC. Per i siti c'è open_website."""
            asked(r"\b(apri|avvia|lanci|accendi|metti|fai partire)")
            app = await asyncio.to_thread(self._pc.find, name)
            if not app:
                raise ToolError(f"Nessun programma installato si chiama {name}")
            await asyncio.to_thread(self._pc.open, app)
            return f"Avviato {app.name}."

        @tool
        async def close_app(
            name: Annotated[str, Field(min_length=2, description='Per esempio "Spotify"')],
        ) -> str:
            """Chiude le finestre di un programma, dopo la conferma dell'utente."""
            asked(r"\b(chiud|esci|termina)")
            question = await asyncio.to_thread(self._close, name)
            return to_confirm(question, f"{name} non ha finestre aperte")

        @tool
        async def control_pc(
            action: Literal[
                "volume", "muto", "pausa_o_riprendi", "brano_successivo", "brano_precedente",
                "blocca", "sospendi", "riavvia", "spegni",
            ],
            level: Annotated[
                int | None, Field(ge=0, le=100, description="Solo per volume: percentuale")
            ] = None,
        ) -> str:  # fmt: skip
            """Volume, musica o video in riproduzione, blocco, sospensione e spegnimento del PC.

            Usalo solo quando l'utente lo chiede.
            """
            if action in ("sospendi", "riavvia", "spegni"):
                asked(r"\b(sospe|riavvi|spegn|speng)")
                return to_confirm(self._power(action), "")
            asked(r"\b(volume|audio|music|canzon|bran|tracci|video|paus|blocc|alza|abbass|mut)")
            match action:
                case "volume":
                    if level is None:
                        raise ToolError("Serve il livello, da 0 a 100")
                    await asyncio.to_thread(self._volume, level)
                case "blocca":
                    self._lock()
                case _:
                    keys = {
                        "muto": pc.MUTE,
                        "pausa_o_riprendi": pc.PLAY_PAUSE,
                        "brano_successivo": pc.NEXT,
                        "brano_precedente": pc.PREVIOUS,
                    }
                    self._press(keys[action])
            return "Fatto."

        return [open_app, close_app, control_pc]


def _no_article(name: str) -> str:
    return re.sub(r"^(il|lo|la|l|i|gli|le) ", "", name)


def _lines(file: Path) -> list[str]:
    try:
        lines = file.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return []
    return [line for line in lines if "=" in line and not line.lstrip().startswith("#")]


# Il tipo che si aspetta il cervello
Shortcut = Callable[[str], Awaitable[str | None]]
