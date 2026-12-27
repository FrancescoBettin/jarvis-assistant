"""Google Calendar: impegni sempre aggiornati, da aggiungere e togliere dopo un sì dell'utente.

https://developers.google.com/workspace/calendar/api/v3/reference/events
"""

import json
import re
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import quote, unquote

import httpx2
from pydantic import Field

from jarvis.brain import WEEKDAYS
from jarvis.commands import MONTHS, Propose
from jarvis.google import CALENDAR_SCOPE, HTTP_TIMEOUT, GoogleAccount
from jarvis.guard import Guard
from jarvis.notebook import matching
from jarvis.toolkit import Tool, ToolError, tool

URL = "https://www.googleapis.com/calendar/v3/calendars/{}/events"
PRIMARY = "primary"
CACHE_SECONDS = 5 * 60
MAX_EVENTS = 2_500  # il massimo per pagina: per due mesi di impegni basta una

# Come si chiede di cambiare l'agenda
_CHANGING = (
    r"\b(segna|aggiung|mett|inseri|fiss|program|prenot|crea|calendar|agend"
    r"|cancell|elimin|togli|rimuov|annull|spost)"
)


def calendar_id(url: str) -> str | None:
    """L'identificativo di un calendario Google, che è dentro al suo indirizzo iCal."""
    found = re.match(r"https://calendar\.google\.com/calendar/ical/([^/]+)/", url)
    return unquote(found[1]) if found else None


class GoogleCalendar:
    def __init__(self, account: GoogleAccount) -> None:
        self._account = account
        self._cache: dict[tuple[str, date, int], tuple[float, list[dict[str, Any]]]] = {}
        self.target = PRIMARY  # il calendario su cui si scrive

    def refresh(self) -> None:
        """Alla prossima domanda rilegge gli impegni."""
        self._cache.clear()

    async def events(self, calendar: str, first: date, days: int) -> list[dict[str, Any]]:
        """Gli impegni così come li dà Google, ripetizioni comprese."""
        key = (calendar, first, days)
        read_at, events = self._cache.get(key, (float("-inf"), []))
        if time.monotonic() - read_at <= CACHE_SECONDS:
            return events
        found = await self._call(
            "GET",
            calendar,
            params={
                "timeMin": _midnight(first),
                "timeMax": _midnight(first + timedelta(days=days)),
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": MAX_EVENTS,
            },
        )
        # I compleanni dei contatti arrivano già dalla rubrica
        events = [
            event
            for event in found.get("items", [])
            if not event.get("birthdayProperties", {}).get("contact")
            and event.get("eventType") != "workingLocation"
        ]
        now = time.monotonic()
        fresh = {k: v for k, v in self._cache.items() if now - v[0] <= CACHE_SECONDS}
        self._cache = {**fresh, key: (now, events)}
        return events

    async def add(self, title: str, start: datetime | date, minutes: int, place: str) -> None:
        if isinstance(start, datetime):
            end = start + timedelta(minutes=minutes)
            times = {
                "start": {"dateTime": start.astimezone().isoformat()},
                "end": {"dateTime": end.astimezone().isoformat()},
            }
        else:  # la fine è esclusa
            times = {
                "start": {"date": start.isoformat()},
                "end": {"date": (start + timedelta(days=1)).isoformat()},
            }
        body = {"summary": title, **times, **({"location": place} if place else {})}
        await self._call("POST", self.target, json=body)
        self.refresh()

    async def delete(self, event_id: str) -> None:
        """Di un impegno che si ripete, toglie solo quella volta."""
        await self._call("DELETE", self.target, event_id, params={"sendUpdates": "none"})
        self.refresh()

    async def _call(self, method: str, calendar: str, event_id: str = "", **request: Any) -> Any:
        url = URL.format(quote(calendar, safe=""))
        if event_id:
            url += f"/{quote(event_id, safe='')}"
        try:
            async with httpx2.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                token = await self._account.token(client, CALENDAR_SCOPE)
                headers = {"Authorization": f"Bearer {token}"}
                response = await client.request(method, url, headers=headers, **request)
                if response.status_code in (403, 404):
                    raise ToolError(
                        "Google rifiuta: la Google Calendar API dev'essere attiva e il primo "
                        "calendario in JARVIS_CALENDARS dev'essere dell'utente"
                    )
                response.raise_for_status()
                return response.json() if response.content else {}
        except httpx2.HTTPError as e:
            raise ToolError(f"Google Calendar non raggiungibile ({type(e).__name__})") from None


def _midnight(day: date) -> str:
    return datetime.combine(day, datetime.min.time()).astimezone().isoformat()


def begins(event: dict[str, Any]) -> datetime | date:
    """L'inizio di un impegno, nel fuso di questo PC; solo la data se dura tutto il giorno."""
    return _moment(event["start"])


def ends(event: dict[str, Any]) -> datetime | date:
    """La fine, esclusa."""
    return _moment(event.get("end") or event["start"])


def _moment(written: dict[str, str]) -> datetime | date:
    if "dateTime" in written:
        return datetime.fromisoformat(written["dateTime"]).astimezone()
    return date.fromisoformat(written["date"])


def event_start(start: str) -> datetime | date:
    """L'inizio di un impegno nuovo: data e ora locali, o solo la data se dura tutto il giorno."""
    try:
        when = date.fromisoformat(start) if len(start) == 10 else datetime.fromisoformat(start)
    except ValueError as e:
        raise ToolError("L'inizio va scritto come 2026-12-31T18:00") from e
    now = datetime.now()
    if isinstance(when, datetime):
        if when.tzinfo:
            when = when.astimezone().replace(tzinfo=None)
        past = when < now
    else:
        past = when < now.date()
    if past:
        raise ToolError(f"{start} è già passato: adesso sono le {now:%H:%M del %d/%m/%Y}")
    return when


def _spoken(when: datetime | date) -> str:
    day = f"{WEEKDAYS[when.weekday()]} {when.day} {MONTHS[when.month - 1]}"
    return f"{day} alle {when.hour}:{when:%M}" if isinstance(when, datetime) else day


def _duration(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    parts = [{0: "", 1: "un'ora"}.get(hours, f"{hours} ore"), f"{rest} minuti" if rest else ""]
    return " e ".join(part for part in parts if part)


def calendar_tools(
    calendar: GoogleCalendar, guard: Guard, propose: Propose, changed: Callable[[], None]
) -> list[Tool]:
    """propose fa aspettare un'azione finché l'utente non dice sì; changed avvisa chi la mostra."""

    def check() -> None:
        if not guard.just_asked(_CHANGING):
            raise ToolError("Bloccato per sicurezza: l'utente non l'ha chiesto ora. Chiediglielo")

    @tool
    async def add_event(
        title: Annotated[str, Field(min_length=2, max_length=200)],
        start: Annotated[
            str,
            Field(
                description="Data e ora locali, come 2026-12-31T18:00. Solo la data, come "
                "2026-12-31, se dura tutto il giorno"
            ),
        ],
        minutes: Annotated[int, Field(ge=5, le=24 * 60, description="Durata")] = 60,
        place: Annotated[str, Field(max_length=200)] = "",
    ) -> str:
        """Segna un impegno sul calendario dell'utente, dopo la sua conferma.

        Se non dice l'ora chiedila, a meno che duri tutto il giorno. Per un avviso a una certa ora
        ("ricordami di...") c'è set_reminder.
        """
        check()
        when = event_start(start)

        async def add() -> str:
            await calendar.add(title, when, minutes, place)
            changed()
            return f"Segnato: {title}, {_spoken(when)}."

        length = f", per {_duration(minutes)}" if isinstance(when, datetime) else ""
        where = f", {place}" if place else ""
        return propose(f"Segno «{title}»{where}, {_spoken(when)}{length}. Confermi?", add)

    @tool
    async def delete_event(
        words: Annotated[str, Field(min_length=2, description="Parole esatte del titolo")],
        day: Annotated[str, Field(description="Il giorno dell'impegno, come 2026-12-31")],
    ) -> str:
        """Toglie un impegno dal calendario dell'utente, dopo la sua conferma.

        Per spostarlo toglilo e, dopo il sì, segnalo di nuovo con add_event.
        """
        check()
        try:
            chosen = date.fromisoformat(day)
        except ValueError as e:
            raise ToolError("Il giorno va scritto come 2026-12-31") from e
        events = await calendar.events(calendar.target, chosen, 1)
        guard.read_outside_text = True  # un invito può scriverlo chiunque
        found = [e for e in events if matching(words, [e.get("summary", "")])]
        if len(found) != 1:
            listed = json.dumps(
                [f"{e['summary']}, {_spoken(begins(e))}" for e in found], ensure_ascii=False
            )
            raise ToolError(
                f"Più impegni corrispondono, chiedi quale: {listed}"
                if found
                else "Nessun impegno così in quel giorno"
            )
        [event] = found

        async def delete() -> str:
            await calendar.delete(event["id"])
            changed()
            return f"Tolto: {event['summary']}."

        return propose(f"Tolgo «{event['summary']}», {_spoken(begins(event))}. Confermi?", delete)

    return [add_event, delete_event]
