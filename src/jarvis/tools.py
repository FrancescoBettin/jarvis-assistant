"""I tool a disposizione del cervello.

Per aggiungerne uno: una funzione async con docstring, decorata con @tool, e il suo nome in
basic_tools. Schema e validazione degli argomenti si ricavano dalla firma (vedi toolkit.py).
"""

import asyncio
import json
import webbrowser
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

import httpx2
import psutil
import pynvml
from pydantic import Field

from jarvis.guard import Guard
from jarvis.places import HTTP_TIMEOUT, Place, find_place, get_json, user_location
from jarvis.toolkit import Tool, ToolError, tool

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# Codici WMO usati da Open-Meteo
WEATHER_CODES = {
    0: "sereno", 1: "quasi sereno", 2: "parzialmente nuvoloso", 3: "coperto",
    45: "nebbia", 48: "nebbia con brina",
    51: "pioviggine debole", 53: "pioviggine", 55: "pioviggine intensa",
    56: "pioviggine gelata", 57: "pioviggine gelata intensa",
    61: "pioggia debole", 63: "pioggia", 65: "pioggia forte",
    66: "pioggia gelata", 67: "pioggia gelata forte",
    71: "neve debole", 73: "neve", 75: "neve forte", 77: "granuli di neve",
    80: "rovesci deboli", 81: "rovesci", 82: "rovesci violenti",
    85: "rovesci di neve", 86: "forti rovesci di neve",
    95: "temporale", 96: "temporale con grandine", 99: "temporale con forte grandine",
}  # fmt: skip


async def fetch_weather(place: Place) -> dict:
    try:
        async with httpx2.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            data = await get_json(
                client,
                FORECAST_URL,
                {
                    "latitude": place.latitude,
                    "longitude": place.longitude,
                    "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                    "precipitation_probability_max",
                    "forecast_days": 3,
                    "timezone": "auto",
                },
            )
    except httpx2.HTTPError as e:
        raise ToolError(f"Servizio meteo non raggiungibile ({type(e).__name__})") from e

    current, daily = data["current"], data["daily"]
    return {
        "localita": place.name,
        "adesso": {
            "cielo": WEATHER_CODES.get(current["weather_code"], "sconosciuto"),
            "temperatura_c": current["temperature_2m"],
            "percepita_c": current["apparent_temperature"],
            "vento_kmh": current["wind_speed_10m"],
        },
        "previsioni": [
            {
                "data": day,
                "cielo": WEATHER_CODES.get(daily["weather_code"][i], "sconosciuto"),
                "min_c": daily["temperature_2m_min"][i],
                "max_c": daily["temperature_2m_max"][i],
                "prob_pioggia_pct": daily["precipitation_probability_max"][i],
            }
            for i, day in enumerate(daily["time"])
        ],
    }


@tool
async def get_weather(
    city: Annotated[
        str,
        Field(
            description='Solo il nome della località, per esempio "Padova". '
            "Vuoto per il luogo in cui si trova l'utente"
        ),
    ] = "",
) -> str:
    """Meteo attuale e previsioni di oggi e dei due giorni successivi per una località."""
    place = await (find_place(city) if city.strip() else user_location.current())
    if place is None:
        raise ToolError("Non so dove si trova l'utente: chiedigli la città")
    return json.dumps(await fetch_weather(place), ensure_ascii=False)


@tool
async def get_location() -> str:
    """Il luogo in cui si trova l'utente, quando chiede dove siete o cerca qualcosa lì vicino."""
    place = await user_location.current()
    if place is None:
        raise ToolError(
            "Posizione sconosciuta: il browser o Windows non la danno, e JARVIS_CITY è vuota"
        )
    return place.name


def website_tool(guard: Guard) -> Tool:
    @tool
    async def open_website(
        url: Annotated[str, Field(description="URL completo, che inizia con https:// o http://")],
    ) -> str:
        """Apre una pagina web nel browser predefinito dell'utente.

        Usalo solo quando l'utente chiede esplicitamente di aprire un sito o una pagina.
        """
        # Solo web: webbrowser.open su Windows aprirebbe anche file locali e altri protocolli
        try:
            parts = urlsplit(url)
        except ValueError as e:
            raise ToolError(f"URL non valido: {url}") from e
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ToolError("Posso aprire solo URL http o https completi")
        if not guard.allows_url(url, parts.hostname):
            raise ToolError(
                "Bloccato per sicurezza: dopo aver letto posta o agenda si aprono solo siti che "
                "l'utente ha appena nominato, senza sottodomini. Se serve, chiediglielo"
            )
        if not await asyncio.to_thread(webbrowser.open, url):
            raise ToolError("Il browser non si è aperto")
        return f"Aperto {url}"

    return open_website


@lru_cache
def _gpu() -> Any:
    """La scheda NVIDIA, o None se non c'è."""
    try:
        pynvml.nvmlInit()
        return pynvml.nvmlDeviceGetHandleByIndex(0)
    except pynvml.NVMLError:
        return None


def _read_gpu() -> dict | None:
    if not (gpu := _gpu()):
        return None
    try:
        memory = pynvml.nvmlDeviceGetMemoryInfo(gpu)
        try:
            usage = pynvml.nvmlDeviceGetUtilizationRates(gpu).gpu
        except pynvml.NVMLError:  # nei portatili la scheda dorme quando nessuno la usa
            usage = 0
        return {
            "uso_pct": usage,
            "memoria_usata_pct": round(memory.used / memory.total * 100),
        }
    except pynvml.NVMLError:  # per esempio mentre si aggiornano i driver
        return None


def read_system_status() -> dict:
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(Path.home().anchor)
    battery = psutil.sensors_battery()
    return {
        "cpu_pct": psutil.cpu_percent(interval=0.3),
        "ram_usata_pct": memory.percent,
        "ram_libera_gb": round(memory.available / 1024**3, 1),
        "disco_libero_gb": round(disk.free / 1024**3),
        "batteria": (
            {"carica_pct": round(battery.percent), "in_carica": battery.power_plugged}
            if battery
            else None
        ),
        "gpu": _read_gpu(),
    }


@tool
async def get_system_status() -> str:
    """Stato del PC dell'utente in questo momento: CPU, RAM, disco, batteria e scheda grafica."""
    return json.dumps(await asyncio.to_thread(read_system_status))


def basic_tools(guard: Guard) -> list[Tool]:
    """I tool che non richiedono configurazione."""
    return [get_weather, get_location, website_tool(guard), get_system_status]
