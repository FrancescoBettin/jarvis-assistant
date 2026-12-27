"""Località: dalla città alle coordinate, dalle coordinate alla città, e dove si trova l'utente."""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx2

from jarvis.toolkit import ToolError

log = logging.getLogger(__name__)

SEARCH_URL = "https://geocoding-api.open-meteo.com/v1/search"
# Servizio gratuito di OpenStreetMap: al massimo una richiesta al secondo, un User-Agent proprio e
# il credito a schermo. Regole: https://operations.osmfoundation.org/policies/nominatim/
NOMINATIM_URL = "https://nominatim.openstreetmap.org"
USER_AGENT = "personal-voice-assistant/1.0"
HTTP_TIMEOUT = 8.0
POSITION_TIMEOUT = 30.0
NEARBY = 0.5  # gradi, qualche decina di chilometri
PHONE_PRIORITY = 60 * 60  # secondi in cui vale la posizione del telefono, non quella del PC


@dataclass(frozen=True)
class Place:
    name: str
    latitude: float
    longitude: float


async def get_json(client: httpx2.AsyncClient, url: str, params: dict) -> dict:
    response = await client.get(url, params=params)
    response.raise_for_status()
    return response.json()


async def find_place(city: str) -> Place:
    try:
        async with httpx2.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            found = await get_json(client, SEARCH_URL, {"name": city, "count": 1, "language": "it"})
    except httpx2.HTTPError as e:
        raise ToolError(f"Ricerca della località non riuscita ({type(e).__name__})") from e
    if not found.get("results"):
        raise ToolError(f"Località non trovata: {city}")
    place = found["results"][0]
    # Regione e paese permettono al modello di accorgersi di un'omonimia
    name = ", ".join(place[k] for k in ("name", "admin1", "country") if place.get(k))
    return Place(name, place["latitude"], place["longitude"])


_nominatim_free = 0.0  # quando si potrà fare la prossima richiesta


async def _nominatim(path: str, params: dict[str, Any]) -> Any:
    global _nominatim_free
    now = time.monotonic()
    wait, _nominatim_free = _nominatim_free - now, max(now, _nominatim_free) + 1
    if wait > 0:
        await asyncio.sleep(wait)
    async with httpx2.AsyncClient(
        timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT}
    ) as client:
        params = {**params, "format": "jsonv2", "accept-language": "it"}
        return await get_json(client, f"{NOMINATIM_URL}/{path}", params)


async def find_address(text: str, near: Place | None = None) -> Place:
    """Un indirizzo o un luogo preciso; tra gli omonimi, quello più vicino a near."""
    params = {"q": text, "limit": 1}
    if near:  # preferisce questa zona, senza escludere il resto
        west, east = near.longitude - NEARBY, near.longitude + NEARBY
        params["viewbox"] = f"{west},{near.latitude + NEARBY},{east},{near.latitude - NEARBY}"
    try:
        found = await _nominatim("search", params)
    except httpx2.HTTPError as e:
        raise ToolError(f"Ricerca dell'indirizzo non riuscita ({type(e).__name__})") from e
    if not found:
        raise ToolError(f"Indirizzo non trovato: {text}. Prova con via e comune")
    return Place(found[0]["display_name"], float(found[0]["lat"]), float(found[0]["lon"]))


async def _reverse(latitude: float, longitude: float, zoom: int) -> dict[str, Any]:
    """Cosa c'è in un punto; vuoto se il servizio non risponde."""
    try:
        return await _nominatim("reverse", {"lat": latitude, "lon": longitude, "zoom": zoom})
    except httpx2.HTTPError as e:
        log.warning("Nome della località non trovato: %s", type(e).__name__)
        return {}


async def street_address(latitude: float, longitude: float) -> str:
    """L'indirizzo di un punto preciso, vuoto se non si trova."""
    return (await _reverse(latitude, longitude, zoom=18)).get("display_name", "")


async def _place_name(latitude: float, longitude: float) -> str:
    found = await _reverse(latitude, longitude, zoom=10)  # il comune
    address = found.get("address", {})
    parts = (found.get("name"), address.get("state"), address.get("country"))
    return ", ".join(part for part in parts if part) or "Posizione attuale"  # per il meteo basta


async def windows_position() -> tuple[float, float]:
    """Latitudine e longitudine secondo Windows, che a differenza del browser non chiede niente.

    Basta che in Privacy e sicurezza la posizione sia permessa alle app desktop.
    """
    from winrt.windows.devices.geolocation import Geolocator  # c'è solo su Windows

    async with asyncio.timeout(POSITION_TIMEOUT):
        found = await Geolocator().get_geoposition_async()
    position = found.coordinate.point.position
    return position.latitude, position.longitude


class UserLocation:
    """Dove si trova l'utente, secondo il telefono o il PC; altrimenti la città predefinita."""

    def __init__(self) -> None:
        self.default_city = ""
        self.changed: Callable[[], None] = lambda: None
        self._place: Place | None = None
        self._phone_until = float("-inf")

    async def move(self, latitude: float, longitude: float, from_phone: bool = False) -> bool:
        """Aggiorna la posizione; restituisce se è cambiata."""
        if from_phone:  # l'utente è dov'è il telefono
            self._phone_until = time.monotonic() + PHONE_PRIORITY
        elif time.monotonic() < self._phone_until:
            return False
        # Due decimali, circa un chilometro: ai servizi esterni non serve sapere l'indirizzo
        latitude, longitude = round(latitude, 2), round(longitude, 2)
        old = self._place
        if old and (old.latitude, old.longitude) == (latitude, longitude):
            return False
        self._place = Place(await _place_name(latitude, longitude), latitude, longitude)
        self.changed()
        return True

    async def current(self) -> Place | None:
        if self._place is None and self.default_city:
            return await find_place(self.default_city)
        return self._place


user_location = UserLocation()
