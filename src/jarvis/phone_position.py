"""Dov'è il telefono: la posizione che l'utente condivide in tempo reale con il bot di Telegram."""

import json
import logging
import webbrowser
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field

from jarvis.places import PHONE_PRIORITY, street_address
from jarvis.toolkit import Tool, ToolError, tool

log = logging.getLogger(__name__)

HOW_TO_SHARE = (
    "In Telegram, nella chat con il bot: graffetta, Posizione, Condividi posizione in tempo reale"
)

Move = Callable[[float, float, bool], Awaitable[Any]]


@dataclass(frozen=True)
class Fix:
    """Una posizione ricevuta. Le date sono secondi Unix, come in Telegram."""

    latitude: float
    longitude: float
    accuracy: float | None  # metri
    when: float
    share: int  # il messaggio con cui è condivisa, che Telegram modifica a ogni spostamento
    until: float  # quando finisce la condivisione; 0 se è già finita


def read_fix(message: dict[str, Any]) -> Fix:
    """La posizione in un messaggio di Telegram, che ha live_period solo finché è condivisa."""
    location = message["location"]
    period = location.get("live_period")
    return Fix(
        location["latitude"],
        location["longitude"],
        location.get("horizontal_accuracy"),
        message.get("edit_date") or message["date"],
        message["message_id"],
        message["date"] + period if period else 0,
    )


class PhonePosition:
    """L'ultima posizione del telefono, che resta anche se Jarvis si riavvia."""

    def __init__(
        self, file: Path, move: Move, clock: Callable[[], datetime] = datetime.now
    ) -> None:
        self._file = file
        self._move = move  # sposta anche l'utente, per il meteo
        self._clock = clock
        self.changed: Callable[[], None] = lambda: None
        self.last: Fix | None = None
        try:
            self.last = Fix(**json.loads(file.read_text(encoding="utf-8")))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError) as e:  # arriverà la prossima
            log.warning("Ultima posizione del telefono illeggibile: %s", e)

    async def update(self, fix: Fix) -> None:
        last = self.last
        if last and fix.when < last.when:
            return
        if last and not fix.until and last.until and fix.share != last.share:
            return  # è finita una condivisione vecchia, non quella in corso
        self.last = fix
        self.changed()
        self._file.parent.mkdir(parents=True, exist_ok=True)
        self._file.write_text(json.dumps(asdict(fix)), encoding="utf-8")
        # A PC spento le posizioni si accumulano: una vecchia non dice dov'è l'utente adesso
        if self._clock().timestamp() - fix.when < PHONE_PRIORITY:
            await self._move(fix.latitude, fix.longitude, True)

    def show(self) -> dict[str, Any] | None:
        """Quello che serve alla mappa del pannello."""
        if (fix := self.last) is None:
            return None
        return {
            "latitudine": fix.latitude,
            "longitudine": fix.longitude,
            "precisione_m": fix.accuracy,
            "visto": fix.when,
            "fino_a": fix.until,
        }

    @property
    def link(self) -> str | None:
        """Il punto su Google Maps, senza chiavi: developers.google.com/maps/documentation/urls."""
        if (fix := self.last) is None:
            return None
        point = f"{fix.latitude}%2C{fix.longitude}"
        return f"https://www.google.com/maps/search/?api=1&query={point}"

    def tool(self) -> Tool:
        @tool
        async def find_phone(
            open_map: Annotated[
                bool, Field(description="Apre la mappa sul PC: solo se l'utente chiede di vederla")
            ] = False,
        ) -> str:
            """Dov'è il telefono dell'utente: indirizzo e quando è stato visto lì.

            Usalo quando chiede dov'è il telefono, o in che via o punto preciso si trova lui.
            Se la posizione non è recente, o la condivisione è finita, dillo.
            """
            fix = self.last
            if fix is None:
                raise ToolError(f"Il telefono non condivide la posizione. {HOW_TO_SHARE}")
            if open_map:
                webbrowser.open(self.link)
            now, seen = self._clock(), datetime.fromtimestamp(fix.when)
            found = {
                "indirizzo": await street_address(fix.latitude, fix.longitude)
                or "non trovato, ma la mappa funziona",
                "precisione_m": fix.accuracy,
                "visto_il": f"{seen:%Y-%m-%d %H:%M}",
                "minuti_fa": max(0, round((now - seen).total_seconds() / 60)),
                "condivisione": "attiva" if now.timestamp() < fix.until else "finita",
                "mappa": self.link,
            }
            if found["condivisione"] == "finita":
                found["per_riattivarla"] = HOW_TO_SHARE
            return json.dumps(found, ensure_ascii=False)

        return find_phone
