"""Percorsi: dal PC si vedono in una scheda del pannello, dal telefono si apre Google Maps.

Li calcola Valhalla, sulle mappe di OpenStreetMap, dal server gratuito di FOSSGIS: non conosce il
traffico. Chiede un uso moderato: https://github.com/valhalla/valhalla#demo-server
"""

import json
import logging
import re
import sys
import time
from collections.abc import Callable
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

import httpx2
from pydantic import Field

from jarvis.guard import Guard
from jarvis.phone_position import PhonePosition
from jarvis.places import USER_AGENT, Place, find_address, user_location, windows_position
from jarvis.telegram import Telegram, TelegramError
from jarvis.toolkit import Tool, ToolError, tool

log = logging.getLogger(__name__)

ROUTE_URL = "https://valhalla1.openstreetmap.de/route"
ROUTE_TIMEOUT = 20.0
FRESH = 15 * 60  # secondi in cui la posizione del telefono vale ancora come partenza
HERE = "La tua posizione"

Mode = Literal["auto", "a piedi", "in bici"]
COSTING = {"auto": "auto", "a piedi": "pedestrian", "in bici": "bicycle"}  # per Valhalla
TRAVEL_MODE = {"auto": "driving", "a piedi": "walking", "in bici": "bicycling"}  # per Google Maps


async def find_route(start: Place, end: Place, mode: Mode) -> dict[str, Any]:
    """Il percorso, come lo mostra il pannello."""
    request = {
        "locations": [{"lat": place.latitude, "lon": place.longitude} for place in (start, end)],
        "costing": COSTING[mode],
        "language": "it-IT",
        "units": "kilometers",
    }
    try:
        async with httpx2.AsyncClient(
            timeout=ROUTE_TIMEOUT, headers={"User-Agent": USER_AGENT, "X-Client-Id": USER_AGENT}
        ) as client:
            response = await client.post(ROUTE_URL, json=request)
        if response.status_code == 400:  # punti irraggiungibili o troppo lontani
            raise ToolError(f"Nessun percorso {mode} tra {start.name} e {end.name}")
        response.raise_for_status()
        trip = response.json()["trip"]
    except (httpx2.HTTPError, ValueError, KeyError) as e:
        raise ToolError(f"Calcolo del percorso non riuscito ({type(e).__name__})") from e
    [leg] = trip["legs"]
    return {
        "da": start.name,
        "a": end.name,
        "mezzo": mode,
        "km": round(trip["summary"]["length"], 1),
        "minuti": max(1, round(trip["summary"]["time"] / 60)),
        "tracciato": leg["shape"],  # polyline di Google, con sei decimali
        "passi": [
            {
                # L'unica cosa che Valhalla non traduce
                "testo": step["instruction"].replace("su the crosswalk", "sulle strisce pedonali"),
                "km": round(step["length"], 2),
                "punto": step["begin_shape_index"],
            }
            for step in leg["maneuvers"]
        ],
    }


def maps_link(start: Place | None, end: Place, mode: Mode) -> str:
    """Apre il navigatore di Google Maps: senza partenza, da dove si trova il telefono.

    Non richiede chiavi: https://developers.google.com/maps/documentation/urls/get-started
    """
    parameters = {
        "api": 1,
        "destination": f"{end.latitude},{end.longitude}",
        "travelmode": TRAVEL_MODE[mode],
        "dir_action": "navigate",
    }
    if start:
        parameters["origin"] = f"{start.latitude},{start.longitude}"
    return f"https://www.google.com/maps/dir/?{urlencode(parameters)}"


def _duration(minutes: int) -> str:
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


class Routes:
    def __init__(
        self, guard: Guard, phone: PhonePosition | None = None, telegram: Telegram | None = None
    ) -> None:
        self._guard = guard
        self._phone = phone
        self._telegram = telegram if telegram and telegram.paired else None
        self.changed: Callable[[dict[str, Any]], None] = lambda route: None
        self.link: str | None = None  # quello mostrato nel pannello, su Google Maps

    def clear(self) -> None:
        """Toglie il percorso dal pannello."""
        self.link = None
        self.changed({})

    def _show(self, route: dict[str, Any], start: Place, end: Place, mode: Mode) -> None:
        self.link = maps_link(start, end, mode)
        self.changed(route)

    async def show_to(self, destination: str) -> None:
        """Mostra nel pannello la strada da qui a un luogo, per esempio quello di un impegno."""
        start = await self._here(on_phone=False)
        if start is None:
            raise ToolError("Non so da dove parti")
        # Prima dell'indirizzo ci può essere il nome del posto, che Nominatim può non conoscere
        parts = [part.strip() for part in re.split(r"[,\n]", destination) if part.strip()]
        for skipped in range(max(1, min(3, len(parts)))):
            try:
                end = await find_address(", ".join(parts[skipped:]), near=start)
                break
            except ToolError as e:
                problem = e
        else:
            raise problem
        self._show(await find_route(start, end, "auto"), start, end, "auto")

    def _phone_place(self) -> Place | None:
        fix = self._phone.last if self._phone else None
        if fix is None or time.time() - fix.when > FRESH:
            return None
        return Place(HERE, fix.latitude, fix.longitude)

    async def _here(self, on_phone: bool) -> Place | None:
        """Dove si trova chi chiede; None se è fuori e non si sa dove."""
        if on_phone:
            return self._phone_place()
        if sys.platform == "win32":  # quella di user_location è arrotondata a un chilometro
            try:
                return Place(HERE, *await windows_position())
            except Exception as e:
                log.warning("Windows non dà la posizione: %r", e)
        return self._phone_place() or await user_location.current()

    async def _send(self, route: dict[str, Any], link: str) -> None:
        if self._telegram is None:
            raise ToolError("Per mandare il link al telefono bisogna collegare Telegram")
        summary = f"\n{_duration(route['minuti'])}, {route['km']} km" if "km" in route else ""
        try:
            await self._telegram.send(f"🧭 {route['a']}{summary}\n{link}")
        except TelegramError as e:
            raise ToolError(f"Link non inviato: {e}") from e

    def tool(self) -> Tool:
        @tool
        async def plan_route(
            destination: Annotated[
                str,
                Field(min_length=2, description="Indirizzo con il comune, oppure luogo e comune"),
            ],
            start: Annotated[
                str, Field(description="Come destination. Vuoto per partire da dove si trova ora")
            ] = "",
            mode: Mode = "auto",
            send_to_phone: Annotated[
                bool, Field(description="Dal PC, solo se chiede di averlo anche sul telefono")
            ] = False,
        ) -> str:
            """Prepara un percorso, quando l'utente chiede la strada o di essere guidato.

            Se scrive o parla dal PC glielo mostra in una scheda; se è al telefono gli manda su
            Telegram il link che avvia il navigatore. Per "casa" o "lavoro" usa l'indirizzo che
            ricordi: se non lo sai chiedilo, e proponi di ricordarlo. Di' durata e distanza, che
            non tengono conto del traffico, e se il luogo trovato non sembra quello chiesto dillo.
            """
            on_phone = self._guard.from_phone
            origin = await find_address(start) if start.strip() else await self._here(on_phone)
            end = await find_address(destination, near=origin)
            if origin is None and not on_phone:
                raise ToolError("Non so da dove parte: chiedigli l'indirizzo")
            route = {"a": end.name}
            problem = ""
            if origin:
                try:
                    route = await find_route(origin, end, mode)
                except ToolError as e:
                    if not on_phone:
                        raise
                    problem = str(e)  # il navigatore può farcela lo stesso
            answer = {k: v for k, v in route.items() if k not in ("tracciato", "passi")}
            if problem:
                answer["durata"] = problem
            if on_phone or send_to_phone:
                await self._send(route, maps_link(origin if start.strip() else None, end, mode))
                answer["link"] = "inviato su Telegram"
            if not on_phone:
                self._show(route, origin, end, mode)
                answer["scheda"] = "aperta sul PC, con la mappa e le indicazioni"
            return json.dumps(answer, ensure_ascii=False)

        return plan_route
