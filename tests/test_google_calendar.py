"""Google Calendar, avvisi e nuovo collegamento, con Google finto."""

import asyncio
import json
from contextlib import suppress
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import httpx2
import pytest

from jarvis import services as services_module
from jarvis.agenda import Agenda
from jarvis.commands import Commands
from jarvis.config import ConfigError, Settings
from jarvis.google import CONTACTS_SCOPE, SCOPES, GoogleAccount
from jarvis.google_calendar import GoogleCalendar, _duration, calendar_id, calendar_tools
from jarvis.guard import Guard
from jarvis.notices import Notices
from jarvis.services import Services
from jarvis.toolkit import ToolError

ICAL = "https://calendar.google.com/calendar/ical/io%40example.com/private-x/basic.ics"
DAY = date.today() + timedelta(days=10)
AT_NINE = datetime.combine(DAY, datetime.min.time()).replace(hour=9).astimezone()
ITEMS = [
    {"id": "a", "summary": "Dentista", "start": {"dateTime": AT_NINE.isoformat()}},
    {"id": "b", "summary": "Fiera", "location": "Padova", "start": {"date": DAY.isoformat()}},
    {
        "id": "c",
        "summary": "Compleanno di Anna",
        "start": {"date": DAY.isoformat()},
        "eventType": "birthday",
        "birthdayProperties": {"contact": "people/c1", "type": "birthday"},
    },
]
ALL = " ".join(SCOPES)
OLD_FEED = f"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//
BEGIN:VEVENT
UID:1
DTSTART;VALUE=DATE:{DAY:%Y%m%d}
SUMMARY:Dal vecchio indirizzo
END:VEVENT
END:VCALENDAR
"""


@pytest.fixture
def google(monkeypatch, tmp_path):
    """Restituisce il calendario e le richieste ricevute, senza quelle per il permesso."""
    real_client = httpx2.AsyncClient

    def install(status=200, scope=ALL):
        requests = []

        def answer(request):
            if request.url.host == "oauth2.googleapis.com":
                return httpx2.Response(200, json={"access_token": "t", "expires_in": 3600})
            if request.url.host == "calendar.google.com":
                return httpx2.Response(200, text=OLD_FEED)
            requests.append(request)
            if request.method == "DELETE":
                return httpx2.Response(204)
            return httpx2.Response(status, json={"items": ITEMS})

        transport = httpx2.MockTransport(answer)
        monkeypatch.setattr(httpx2, "AsyncClient", lambda **_: real_client(transport=transport))
        kept = {"refresh_token": "r", "scope": scope}
        (tmp_path / "google.json").write_text(json.dumps(kept))
        return GoogleCalendar(GoogleAccount("id", "segreto", tmp_path)), requests

    return install


def arguments(**values):
    return json.dumps(values)


def test_calendar_id():
    assert calendar_id(ICAL) == "io@example.com"
    assert calendar_id("https://example.com/a.ics") is None


async def test_agenda_prefers_google(google):
    calendar, requests = google()
    agenda = Agenda([ICAL], calendar)
    events = await agenda.events(DAY, 1)
    assert [(e["ora"], e["titolo"], e["luogo"]) for e in events] == [
        ("tutto il giorno", "Fiera", "Padova"),
        ("09:00", "Dentista", ""),
    ]
    assert calendar.target == "io@example.com"
    assert "io%40example.com" in str(requests[0].url)
    await agenda.events(DAY, 1)
    assert len(requests) == 1  # tenuti da parte per qualche minuto


@pytest.mark.parametrize("problem", [{"status": 403}, {"status": 500}, {"scope": CONTACTS_SCOPE}])
async def test_agenda_falls_back_on_the_ical_address(google, problem):
    calendar, _ = google(**problem)
    [event] = await Agenda([ICAL], calendar).events(DAY, 1)
    assert event["titolo"] == "Dal vecchio indirizzo"
    with pytest.raises(ToolError):  # senza indirizzo non c'è una riserva
        await Agenda([], calendar).events(DAY, 1)


@pytest.fixture
def writing(google, tmp_path):
    """I tool che scrivono e i comandi che raccolgono il sì."""
    calendar, requests = google()
    guard, changed = Guard(), []
    commands = Commands(guard, computer=SimpleNamespace(), file=tmp_path / "comandi.txt")
    tools = calendar_tools(calendar, guard, commands.propose, lambda: changed.append(1))
    return SimpleNamespace(
        add=tools[0], delete=tools[1], commands=commands, requests=requests, guard=guard,
        changed=changed,
    )  # fmt: skip


async def test_an_event_is_written_only_after_a_yes(writing):
    asked = await writing.add.call(
        arguments(title="Dentista", start=f"{DAY}T15:00", minutes=90, place="Padova")
    )
    assert "Segno «Dentista», Padova" in asked and "alle 15:00, per un'ora e 30 minuti" in asked
    assert writing.requests == []

    assert (await writing.commands("sì, segnalo")).startswith("Segnato: Dentista")
    [request] = writing.requests
    written = json.loads(request.content)
    begins, ends = (datetime.fromisoformat(written[k]["dateTime"]) for k in ("start", "end"))
    assert request.method == "POST" and written["location"] == "Padova"
    assert begins.tzinfo and begins.hour == 15 and ends - begins == timedelta(minutes=90)
    assert writing.changed
    assert await writing.commands("sì") is None  # una volta sola


async def test_a_no_leaves_the_calendar_alone(writing):
    await writing.add.call(arguments(title="Fiera", start=str(DAY)))
    assert await writing.commands("no") == "Va bene, lascio stare."
    assert await writing.commands("sì") is None and writing.requests == []


async def test_all_day_events_end_the_day_after(writing):
    await writing.add.call(arguments(title="Fiera", start=str(DAY)))
    await writing.commands("sì")
    written = json.loads(writing.requests[0].content)
    assert written["start"] == {"date": str(DAY)}
    assert written["end"] == {"date": str(DAY + timedelta(days=1))}


@pytest.mark.parametrize("start", ["2020-01-01T10:00", "2020-01-01", "domani"])
async def test_wrong_dates_are_refused(writing, start):
    with pytest.raises(ToolError):
        await writing.add.call(arguments(title="Dentista", start=start))


async def test_delete(writing):
    asked = await writing.delete.call(arguments(words="dentista", day=str(DAY)))
    assert "Tolgo «Dentista»" in asked
    assert await writing.commands("ok") == "Tolto: Dentista."
    assert writing.requests[-1].method == "DELETE" and writing.requests[-1].url.path.endswith("/a")
    with pytest.raises(ToolError, match="Nessun impegno"):
        writing.guard.new_request("togli la palestra")
        await writing.delete.call(arguments(words="palestra", day=str(DAY)))


async def test_a_mail_cannot_touch_the_calendar(writing):
    event = arguments(title="Paga subito", start=str(DAY))
    writing.guard.read_outside_text = True
    writing.guard.new_request("Leggimi la posta")
    with pytest.raises(ToolError, match="sicurezza"):
        await writing.add.call(event)
    writing.guard.new_request("Segna il dentista")
    writing.guard.new_request("Alle tre")  # risponde alla domanda di Jarvis
    await writing.add.call(event)


@pytest.mark.parametrize(
    ("minutes", "spoken"),
    [(30, "30 minuti"), (60, "un'ora"), (90, "un'ora e 30 minuti"), (120, "2 ore")],
)
def test_durations(minutes, spoken):
    assert _duration(minutes) == spoken


# Avvisi


class FakeAgenda:
    def __init__(self, *events):
        self._events = events

    async def events(self, first, days):
        return [{"data": d, "ora": h, "titolo": t, "luogo": p} for d, h, t, p in self._events]


class FakeContacts:
    async def birthdays(self, first, days):
        return [
            {"data": "2026-12-29", "nome": "Anna", "compie": 30},
            {"data": "2026-12-30", "nome": "Luca"},
        ]


async def test_events_are_announced_once(tmp_path):
    agenda = FakeAgenda(
        ("2026-12-30", "00:10", "Treno", "Mestre"),
        ("2026-12-29", "tutto il giorno", "Fiera", ""),
        ("2026-12-30", "09:00", "Riunione", ""),
    )
    now = datetime(2026, 12, 29, 23, 40, 30)

    def notices():
        return Notices(tmp_path / "avvisi.json", 30, agenda, None, None, lambda: now)

    assert await notices().due() == ["Tra 30 minuti: Treno, Mestre."]
    assert await notices().due() == []  # nemmeno dopo un riavvio


@pytest.mark.parametrize(
    ("hour", "expected"),
    [
        (7, []),
        (9, ["Oggi è il compleanno di Anna, compie 30 anni."]),
        (
            18,
            [
                "Oggi è il compleanno di Anna, compie 30 anni.",
                "Domani è il compleanno di Luca.",
            ],
        ),
        (23, []),
    ],
)
async def test_birthdays_are_announced(tmp_path, hour, expected):
    now = datetime(2026, 12, 29, hour)
    notices = Notices(tmp_path / "avvisi.json", 30, None, FakeContacts(), None, lambda: now)
    assert await notices.due() == expected


@pytest.mark.parametrize(("days", "count"), [(3, 0), (0.5, 1), (-1, 1)])
async def test_google_expiry_is_announced(tmp_path, days, count):
    now = datetime(2026, 12, 29, 12)
    account = SimpleNamespace(expires=now + timedelta(days=days))
    notices = Notices(tmp_path / "avvisi.json", 30, None, None, account, lambda: now)
    assert len(await notices.due()) == count


@pytest.mark.parametrize(("written", "minutes"), [("", 30), ("no", 0), ("15", 15)])
def test_notice_settings(monkeypatch, written, minutes):
    monkeypatch.setenv("JARVIS_NOTICES", written)
    assert Settings.from_env().notices == minutes
    monkeypatch.setenv("JARVIS_NOTICES", "presto")
    with pytest.raises(ConfigError):
        Settings.from_env()


# Ricollegare


async def test_reconnecting_turns_the_light_green(google, monkeypatch, tmp_path):
    google(scope=CONTACTS_SCOPE)
    settings = Settings(google_id="id", google_secret="s", notices=0)
    services = Services(settings, Guard(), tmp_path)
    lights = {}

    def show(name, data):
        if name == "services":
            lights.update({light["nome"]: light for light in data["servizi"]})

    async def until(condition):
        async with asyncio.timeout(3):
            while not condition():
                await asyncio.sleep(0.01)

    running = asyncio.create_task(services.run(None, None, None, None, None, None, show))
    await until(lambda: "Google" in lights)
    assert lights["Google"]["ricollega"] and "calendario" in lights["Google"]["problema"]

    def refuse(*_):
        raise ConfigError("Consenso non dato.")

    monkeypatch.setattr(services_module, "connect_google", refuse)
    services.reconnect_google()
    await until(lambda: lights["Google"]["problema"] == "Consenso non dato")

    def connect(settings, folder, stopped):
        kept = {"refresh_token": "nuovo", "scope": " ".join(SCOPES)}
        (folder / "google.json").write_text(json.dumps(kept))

    monkeypatch.setattr(services_module, "connect_google", connect)
    services.reconnect_google()
    await until(lambda: not lights["Google"]["problema"] and not lights["Agenda"]["problema"])
    assert not lights["Google"]["ricollega"]
    running.cancel()
    with suppress(asyncio.CancelledError):
        await running


async def test_details_for_the_window(google, monkeypatch):
    item = {
        "id": "uno",
        "recurringEventId": "serie",
        "summary": "Corso",
        "description": "Portare <b>il quaderno</b><br>Aula&nbsp;3",
        "start": {"dateTime": "2026-12-28T09:00:00+01:00"},
        "end": {"dateTime": "2026-12-28T10:30:00+01:00"},
    }
    calendar, _ = google()

    async def events(identifier, first, days):
        return [item]

    monkeypatch.setattr(calendar, "events", events)
    mine = Agenda([ICAL], calendar)
    [event] = await mine.events(DAY, 1, details=True)
    end = datetime.fromisoformat(item["end"]["dateTime"]).astimezone()
    assert (event["id"], event["ripete"], event["fine"]) == ("uno", True, f"{end:%H:%M}")
    assert event["note"].splitlines()[0] == "Portare il quaderno"
    assert "id" not in (await mine.events(DAY, 1))[0]  # al modello non serve
    calendar.target = "altro@example.com"  # su questo non si scrive
    assert "id" not in (await mine.events(DAY, 1, details=True))[0]
