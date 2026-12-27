"""L'agenda: gli impegni dei calendari dell'utente.

I calendari si leggono dal loro indirizzo iCal. Quelli di Google, se l'account è collegato, si
chiedono a Google: è più fresco, e l'iCal resta di riserva.
"""

import asyncio
import json
import logging
import re
import time
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from html import unescape
from typing import Annotated, Any

import httpx2
import icalendar
import recurring_ical_events
from pydantic import Field

from jarvis.brain import WEEKDAYS
from jarvis.contacts import Contacts
from jarvis.google_calendar import GoogleCalendar, begins, calendar_id, ends
from jarvis.guard import Guard
from jarvis.toolkit import Tool, ToolError, tool

log = logging.getLogger(__name__)

HTTP_TIMEOUT = 15.0
CACHE_SECONDS = 5 * 60
MAX_NOTE = 3_000  # caratteri della descrizione di un impegno


class Agenda:
    def __init__(self, urls: Sequence[str], google: GoogleCalendar | None = None) -> None:
        # webcal è solo un modo di scrivere https che apre l'app del calendario
        self._urls = [url.replace("webcal://", "https://", 1) for url in urls]
        self._calendars: list[icalendar.Calendar] = []
        self._read_at = float("-inf")
        self._google = google
        if google and (ids := [i for url in self._urls if (i := calendar_id(url))]):
            google.target = ids[0]

    async def events(self, first: date, days: int, details: bool = False) -> list[dict[str, Any]]:
        """Gli impegni in ordine, ripetizioni comprese.

        details aggiunge fine, note e, se si può togliere, l'id di Google.
        """
        found: list[Event] = []
        if self._google and not self._urls:
            found = await self._from_google(self._google.target, first, days)
        missing = []
        for i, url in enumerate(self._urls):
            try:
                if not self._google or not (identifier := calendar_id(url)):
                    raise ToolError("Non è un calendario di Google")
                found += await self._from_google(identifier, first, days)
            except ToolError as e:
                log.info("Calendario %d letto dall'indirizzo iCal: %s", i + 1, e)
                missing.append(i)
        if missing:
            if time.monotonic() - self._read_at > CACHE_SECONDS:
                self._calendars = await self._download()
                self._read_at = time.monotonic()
            calendars = [self._calendars[i] for i in missing]
            found += await asyncio.to_thread(_between, calendars, first, days)
        return _described(found, first, details)

    async def _from_google(self, identifier: str, first: date, days: int) -> list["Event"]:
        events = await self._google.events(identifier, first, days)
        return [
            (
                begins(e),
                _last_day(begins(e), ends(e)),
                e.get("summary", ""),
                e.get("location", ""),
                _details(begins(e), ends(e), e.get("description", ""))
                | ({"id": e["id"]} if identifier == self._google.target and "id" in e else {})
                | ({"ripete": True} if "recurringEventId" in e else {}),
            )
            for e in events
        ]

    async def _download(self) -> list[icalendar.Calendar]:
        # Gli indirizzi sono segreti: non devono finire nei messaggi d'errore
        try:
            async with httpx2.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=True) as client:
                responses = await asyncio.gather(*(client.get(url) for url in self._urls))
        except (httpx2.HTTPError, httpx2.InvalidURL) as e:
            raise ToolError(f"Calendario non raggiungibile ({type(e).__name__})") from None
        for i, response in enumerate(responses, 1):
            if response.status_code != 200:
                raise ToolError(
                    f"Il calendario {i} risponde {response.status_code}: "
                    "controlla il suo indirizzo in JARVIS_CALENDARS"
                )
        try:
            return [
                await asyncio.to_thread(icalendar.Calendar.from_ical, response.content)
                for response in responses
            ]
        except ValueError:
            raise ToolError("Un indirizzo in JARVIS_CALENDARS non è un calendario iCal") from None


# Inizio (solo la data se dura tutto il giorno), ultimo giorno, titolo, luogo e dettagli
Event = tuple[datetime | date, date, str, str, dict[str, Any]]


def _details(when: datetime | date, until: datetime | date, note: str) -> dict[str, Any]:
    timed = isinstance(when, datetime) and isinstance(until, datetime) and until > when
    text = re.sub(r"(?i)<br\b[^>]*>|</(p|div|li)>", "\n", note)  # Google le scrive in HTML
    text = unescape(re.sub(r"<[^>]+>", "", text)).strip()[:MAX_NOTE]
    return {
        **({"fine": f"{until.astimezone():%H:%M}"} if timed else {}),
        **({"note": text} if text else {}),
    }


def _between(calendars: list[icalendar.Calendar], first: date, days: int) -> list[Event]:
    start = datetime.combine(first, datetime.min.time()).astimezone()
    end = datetime.combine(first + timedelta(days=days), datetime.min.time()).astimezone()
    found = []
    for calendar in calendars:
        for event in recurring_ical_events.of(calendar).between(start, end):
            if str(event.get("STATUS", "")).upper() == "CANCELLED":
                continue
            when = event["DTSTART"].dt
            until = event["DTEND"].dt if "DTEND" in event else when
            if isinstance(when, datetime):
                when = when.astimezone()  # nel fuso di questo PC
            title, place = str(event.get("SUMMARY", "")), str(event.get("LOCATION", ""))
            details = _details(when, until, str(event.get("DESCRIPTION", "")))
            found.append((when, _last_day(when, until), title, place, details))
    return found


def _last_day(when: datetime | date, until: datetime | date) -> date:
    """La fine è esclusa: ciò che finisce a mezzanotte non occupa il giorno dopo."""
    if isinstance(when, datetime) and isinstance(until, datetime):
        last = (until.astimezone() - timedelta(microseconds=1)).date()
        return max(last, when.date())
    return max(until - timedelta(days=1), when)


def _described(events: list[Event], first: date, full: bool) -> list[dict[str, Any]]:
    found = []
    for when, last, title, place, details in events:
        timed = isinstance(when, datetime)
        day = when.date() if timed else when
        hour = f"{when:%H:%M}" if timed and day >= first else ""
        found.append((max(day, first), hour, last, title, place, details if full else {}))
    found.sort(key=lambda event: event[:2])
    return [
        {
            "data": day.isoformat(),
            "giorno": WEEKDAYS[day.weekday()],
            "ora": hour or "tutto il giorno",
            "titolo": title or "Senza titolo",
            "luogo": place,
            **({"fino_al": last.isoformat()} if last > day else {}),
            **details,
        }
        for day, hour, last, title, place, details in found
    ]


def agenda_tool(agenda: Agenda, guard: Guard, contacts: Contacts | None = None) -> Tool:
    @tool
    async def get_agenda(
        first_day: Annotated[
            str, Field(description="Primo giorno, come 2026-12-31. Vuoto per oggi")
        ] = "",
        days: Annotated[int, Field(ge=1, le=60, description="Quanti giorni guardare")] = 7,
    ) -> str:
        """Impegni nel calendario dell'utente e compleanni della sua rubrica."""
        try:
            first = date.fromisoformat(first_day) if first_day else date.today()
        except ValueError as e:
            raise ToolError("Il primo giorno va scritto come 2026-12-31") from e
        found: list[dict[str, Any]] = await agenda.events(first, days)
        guard.read_outside_text = True  # un invito può scriverlo chiunque
        if contacts:
            try:
                found += [{"compleanno": b} for b in await contacts.birthdays(first, days)]
            except ToolError as e:  # gli impegni valgono lo stesso
                log.warning("Agenda senza compleanni: %s", e)
        return json.dumps(found, ensure_ascii=False) if found else "Nessun impegno."

    return get_agenda
