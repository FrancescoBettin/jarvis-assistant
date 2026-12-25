"""Promemoria a un'ora precisa, che restano anche se Jarvis si riavvia."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from jarvis.brain import WEEKDAYS
from jarvis.config import DATA_DIR
from jarvis.notebook import matching
from jarvis.toolkit import Tool, ToolError, tool

log = logging.getLogger(__name__)

LATE = timedelta(minutes=2)  # oltre, si dice per quando era
LONGEST_SLEEP = 60  # secondi: l'orologio può cambiare, e il PC può andare in sospensione

Repeat = Literal[
    "mai",
    "ogni giorno",
    "ogni lunedì",
    "ogni martedì",
    "ogni mercoledì",
    "ogni giovedì",
    "ogni venerdì",
    "ogni sabato",
    "ogni domenica",
]


class Reminders:
    """Voci {"quando", "testo", "ripeti"} in ordine di tempo, con gli orari di questo PC."""

    def __init__(
        self,
        file: Path = DATA_DIR / "promemoria.json",
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._file = file
        self._clock = clock
        self._woken = asyncio.Event()
        self.changed: Callable[[], None] = lambda: None
        self.entries: list[dict[str, str]] = []
        try:
            entries = json.loads(file.read_text(encoding="utf-8"))
            for entry in entries:
                datetime.fromisoformat(entry["quando"]), entry["testo"], entry["ripeti"]
            self.entries = entries
        except FileNotFoundError:
            pass
        except (ValueError, KeyError, TypeError):
            log.error("Promemoria illeggibili: li metto da parte in %s", file.with_suffix(".bak"))
            file.replace(file.with_suffix(".bak"))

    def add(self, when: datetime, text: str, repeat: Repeat = "mai") -> None:
        entry = {"quando": when.isoformat(timespec="minutes"), "testo": text, "ripeti": repeat}
        self._replace([*self.entries, entry])

    def remove(self, entry: dict[str, str]) -> None:
        self._replace([other for other in self.entries if other is not entry])

    def _replace(self, entries: list[dict[str, str]]) -> None:
        self.entries = sorted(entries, key=lambda entry: entry["quando"])
        self._file.parent.mkdir(exist_ok=True)
        copy = self._file.with_suffix(".tmp")
        copy.write_text(json.dumps(self.entries, ensure_ascii=False, indent=1), encoding="utf-8")
        copy.replace(self._file)
        self._woken.set()
        self.changed()

    def _due(self) -> list[str]:
        """Toglie quelli scaduti, o li sposta alla prossima volta, e dice cosa annunciare."""
        now = self._clock()
        due = [e for e in self.entries if datetime.fromisoformat(e["quando"]) <= now]
        if not due:
            return []
        messages, next_time = [], []
        for entry in due:
            when = datetime.fromisoformat(entry["quando"])
            late = f" (era per {spoken_time(when, now)})" if now - when > LATE else ""
            messages.append(entry["testo"] + late)
            if entry["ripeti"] != "mai":
                step = timedelta(days=1 if entry["ripeti"] == "ogni giorno" else 7)
                while when <= now:
                    when += step
                next_time.append(entry | {"quando": when.isoformat(timespec="minutes")})
        self._replace([e for e in self.entries if e not in due] + next_time)
        return messages

    async def run(self, announce: Callable[[str], Awaitable[None]]) -> None:
        """Annuncia i promemoria quando scadono, subito quelli scaduti a PC spento."""
        while True:
            self._woken.clear()
            for message in self._due():
                await announce(message)
            wait = LONGEST_SLEEP
            if self.entries:
                first = datetime.fromisoformat(self.entries[0]["quando"])
                wait = min(wait, max(0.0, (first - self._clock()).total_seconds()))
            try:
                await asyncio.wait_for(self._woken.wait(), wait)
            except TimeoutError:
                pass


def spoken_time(when: datetime, now: datetime) -> str:
    days = (when.date() - now.date()).days
    day = {-1: "ieri", 0: "oggi", 1: "domani"}.get(
        days, f"{WEEKDAYS[when.weekday()]} {when:%d/%m/%Y}"
    )
    return f"{day} alle {when:%H:%M}"


def reminder_tools(reminders: Reminders) -> list[Tool]:
    @tool
    async def set_reminder(
        text: Annotated[
            str, Field(min_length=2, max_length=500, description="Cosa ricordare, senza l'orario")
        ],
        when: Annotated[str, Field(description="Data e ora locali, come 2026-12-31T18:00")],
        repeat: Repeat = "mai",
    ) -> str:
        """Imposta un promemoria: a quell'ora avvisi l'utente a voce e sul telefono.

        Serve anche per timer e sveglie ("tra dieci minuti"). Se manca l'ora, chiedila.
        """
        now = datetime.now()
        weekday = repeat.removeprefix("ogni ")
        try:
            at = datetime.fromisoformat(when)
        except ValueError as e:
            raise ToolError("La data va scritta come 2026-12-31T18:00") from e
        if at.tzinfo:
            at = at.astimezone().replace(tzinfo=None)
        if weekday in WEEKDAYS:  # il giorno giusto non si lascia calcolare al modello
            at += timedelta(days=(WEEKDAYS.index(weekday) - at.weekday()) % 7)
        if at < now.replace(second=0, microsecond=0):
            raise ToolError(f"{when} è già passato: adesso sono le {now:%H:%M del %d/%m/%Y}")
        reminders.add(at, text, repeat)
        often = "" if repeat == "mai" else f", {repeat}"
        return f"Impostato per {spoken_time(at, now)}{often}."

    @tool
    async def get_reminders() -> str:
        """I promemoria in programma."""
        if not reminders.entries:
            return "Nessun promemoria."
        return json.dumps(reminders.entries, ensure_ascii=False)

    @tool
    async def cancel_reminder(
        words: Annotated[
            str, Field(min_length=2, description="Parole esatte contenute nel promemoria")
        ],
    ) -> str:
        """Annulla un promemoria, quando l'utente lo chiede."""
        found = [e for e in reminders.entries if matching(words, [f"{e['quando']} {e['testo']}"])]
        if len(found) != 1:
            listed = json.dumps(found, ensure_ascii=False)
            raise ToolError(
                f"Più promemoria corrispondono, chiedi quale o aggiungi data e ora: {listed}"
                if found
                else "Nessun promemoria così"
            )
        reminders.remove(found[0])
        return f"Annullato: {found[0]['testo']}"

    return [set_reminder, get_reminders, cancel_reminder]
