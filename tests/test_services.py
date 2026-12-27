"""Telegram, agenda e posta, con i servizi esterni finti."""

import asyncio
import imaplib
import json
from contextlib import suppress
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx2
import numpy as np
import pytest

from jarvis import briefing, mail, telegram
from jarvis.agenda import Agenda, agenda_tool
from jarvis.audio_format import decode_audio, encode_voice
from jarvis.brain import Brain, TextDelta, TurnDone
from jarvis.briefing import briefing_tool
from jarvis.config import ConfigError, Settings
from jarvis.guard import Guard
from jarvis.mail import Mailbox, MailWatch, Message, mail_tool
from jarvis.places import Place
from jarvis.reminders import Reminders
from jarvis.services import Services
from jarvis.telegram import Telegram, TelegramError, telegram_tool
from jarvis.toolkit import ToolError

# Protezione


@pytest.mark.parametrize(
    ("request_", "host", "allowed"),
    [
        ("Apri YouTube", "www.youtube.com", True),
        ("apri il sito di Trenitalia", "trenitalia.com", True),
        ("Leggimi la posta", "evil.com", False),
        ("Apri GitHub", "attacker.github.io", False),
        ("Leggimi la posta", "la.it", False),
    ],
)
def test_sites_after_reading_outside_text(request_, host, allowed):
    guard = Guard()
    guard.request = request_
    assert guard.allows_site("qualsiasi.example.com")
    guard.read_outside_text = True
    assert guard.allows_site(host) is allowed


# Agenda

CALENDAR = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//
BEGIN:VEVENT
UID:1
DTSTART;TZID=Europe/Rome:20261207T093000
DTEND;TZID=Europe/Rome:20261207T100000
RRULE:FREQ=WEEKLY
EXDATE;TZID=Europe/Rome:20261221T093000
SUMMARY:Riunione
LOCATION:Ufficio
END:VEVENT
BEGIN:VEVENT
UID:2
DTSTART;VALUE=DATE:20261224
DTEND;VALUE=DATE:20261227
SUMMARY:Montagna
END:VEVENT
BEGIN:VEVENT
UID:3
DTSTART:20261228T180000Z
SUMMARY:Annullato
STATUS:CANCELLED
END:VEVENT
END:VCALENDAR
"""


@pytest.fixture
def serve_calendar(monkeypatch):
    real_client = httpx2.AsyncClient

    def install(status=200, content=CALENDAR):
        transport = httpx2.MockTransport(lambda _: httpx2.Response(status, content=content))
        monkeypatch.setattr(httpx2, "AsyncClient", lambda **_: real_client(transport=transport))
        return Agenda(["webcal://example.com/segreto.ics"])

    return install


async def test_agenda_expands_repetitions(serve_calendar):
    meeting = datetime(2026, 12, 28, 9, 30, tzinfo=ZoneInfo("Europe/Rome")).astimezone()
    events = await serve_calendar().events(date(2026, 12, 25), 7)
    assert [(e["data"], e["giorno"], e["ora"], e["titolo"]) for e in events] == [
        ("2026-12-25", "venerdì", "tutto il giorno", "Montagna"),  # iniziata il giorno prima
        ("2026-12-28", "lunedì", f"{meeting:%H:%M}", "Riunione"),
    ]
    assert await serve_calendar().events(date(2026, 12, 21), 1) == []  # saltata


async def test_agenda_tool_marks_the_conversation(serve_calendar):
    guard = Guard()
    tool = agenda_tool(serve_calendar(), guard)
    assert "Riunione" in await tool.call('{"first_day": "2026-12-28", "days": 1}')
    assert guard.read_outside_text
    with pytest.raises(ToolError, match="2026-12-31"):
        await tool.call('{"first_day": "domani"}')


@pytest.mark.parametrize(("status", "content"), [(404, b""), (200, b"<html>")])
async def test_agenda_errors_do_not_reveal_the_address(serve_calendar, status, content):
    with pytest.raises(ToolError) as error:
        await serve_calendar(status, content).events(date(2026, 12, 25), 1)
    assert "segreto" not in str(error.value)


# Posta


def written(subject, body, sender="Anna <anna@example.com>", html=False):
    message = EmailMessage()
    message["From"], message["Subject"] = sender, subject
    message.set_content(body, subtype="html" if html else "plain")
    return message.as_bytes()


class FakeImap:
    messages: dict[int, bytes] = {}
    calls: list[tuple] = []

    def __init__(self, server, timeout):
        self.server = server

    def login(self, user, password):
        if password != "abcdefgh":
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")

    def select(self, box, readonly):
        assert readonly

    def shutdown(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def response(self, name):
        return name, [b"7"]

    def uid(self, command, *arguments):
        self.calls.append((command, *arguments))
        if command == "FETCH":
            assert "PEEK" in arguments[1]
            found = []
            for uid in map(int, arguments[0].split(",")):
                if uid in self.messages:
                    seen = b"\\Seen" if uid % 2 else b""
                    about = b"1 (UID %d FLAGS (%s) BODY[]<0>" % (uid, seen)
                    found += [(about, self.messages[uid]), b")"]
            return "OK", found or [None]
        uids = sorted(self.messages)
        if arguments[0] == "UID":
            first = int(arguments[1].split(":")[0])
            uids = [uid for uid in uids if uid >= first] or uids[-1:]  # come un server vero
        return "OK", [" ".join(map(str, uids)).encode()]


@pytest.fixture
def imap(monkeypatch):
    fake = type("Imap", (FakeImap,), {"messages": {}, "calls": []})
    monkeypatch.setattr(mail.imaplib, "IMAP4_SSL", fake)
    return fake


async def test_recent_mail(imap):
    imap.messages = {
        1: written("Vecchia", "Prima"),
        2: written("Perché no?", "<style>x{}</style><p>Ciao &amp; <b>a presto</b></p>", html=True),
    }
    guard = Guard()
    tool = mail_tool(Mailbox("imap.gmail.com", "io", "abcd efgh"), guard)
    found = json.loads(await tool.call("{}"))
    assert [(m["subject"], m["text"]) for m in found] == [
        ("Perché no?", "Ciao & a presto"),
        ("Vecchia", "Prima"),
    ]
    assert guard.read_outside_text
    assert "newer_than:2d" in imap.calls[0][2]


async def test_mail_window_lists_and_opens(imap):
    html = "<head><title>x</title></head><p>Ciao<br>Anna</p><div>A &lt;presto&gt;</div>"
    message = EmailMessage()
    message["From"], message["Subject"] = "Anna <anna@example.com>", "Foto"
    message["Date"], message["Message-ID"] = "Sun, 27 Dec 2026 10:00:00 +0100", "<1@x>"
    message.set_content(html, subtype="html")
    message.add_attachment(b"x", maintype="image", subtype="png", filename="mare.png")
    imap.messages = {1: written("Vecchia", "Prima"), 2: message.as_bytes()}
    box = Mailbox("imap.gmail.com", "io", "abcdefgh")
    found = await box.listed()
    assert [(m["uid"], m["letta"], m["oggetto"]) for m in found] == [
        (2, False, "Foto"),
        (1, True, "Vecchia"),
    ]
    assert datetime.fromisoformat(found[0]["quando"]).timestamp() == 1798362000
    assert found[1]["quando"] == ""  # senza data
    assert [m["uid"] for m in await box.listed(limit=1)] == [2]
    opened = await box.open(2)
    assert opened["testo"] == "Ciao\nAnna\nA <presto>"
    assert (opened["allegati"], opened["id"]) == (["mare.png"], "<1@x>")
    with pytest.raises(ToolError, match="non c'è più"):
        await box.open(99)


@pytest.mark.parametrize(
    ("server", "key", "sent"),
    [("imap.gmail.com", "X-GM-RAW", "in:inbox perché"), ("imap.example.com", "TEXT", "perché")],
)
async def test_mail_search_keeps_the_accents(imap, server, key, sent):
    literals = []
    imap.literal = property(lambda _: None, lambda _, value: literals.append(value))
    try:
        await Mailbox(server, "io", "abcdefgh").listed("perché ")
    finally:
        del imap.literal
    assert imap.calls[0] == ("SEARCH", "CHARSET", "UTF-8", key)
    assert literals == [sent.encode()]


async def test_other_servers_use_a_standard_search(imap):
    await Mailbox("imap.example.com", "io", "abcdefgh").recent(3)
    assert imap.calls[0][1] == "SINCE"


async def test_wrong_mail_password(imap):
    with pytest.raises(ToolError, match="JARVIS_MAIL_PASSWORD"):
        await Mailbox("imap.gmail.com", "io", "sbagliata").recent(1)


async def test_dropped_connection_is_explained(imap, monkeypatch):
    monkeypatch.setattr(imap, "uid", lambda *_: (_ for _ in ()).throw(imaplib.IMAP4.abort("giù")))
    with pytest.raises(ToolError, match="interrotta"):
        await Mailbox("imap.gmail.com", "io", "abcdefgh").recent(1)


@pytest.mark.parametrize(
    "raw", [b"", b"Subject: =?rotto?=\nContent-Type: text/plain; charset=boh\n\nx"]
)
def test_broken_messages_do_not_stop_the_reading(raw):
    mail.parse(raw)


async def test_watch_reports_only_new_important_mail(imap, tmp_path):
    asked = []

    async def think(question):
        asked.append(question)
        return 'Ecco: {"importanti": [{"n": 2, "riassunto": "Scade domani"}, {"n": 9}]}'

    box = Mailbox("imap.gmail.com", "io", "abcdefgh")
    watch = MailWatch(box, think, tmp_path / "data" / "mail.json")
    imap.messages[5] = written("Già qui", "x")
    assert await watch.check() == []  # la prima volta segna solo dove si è arrivati
    assert await watch.check() == []
    assert asked == []

    imap.messages |= {6: written("Sconti", "x"), 7: written("Bolletta", "x")}
    watch = MailWatch(box, think, tmp_path / "data" / "mail.json")  # dopo un riavvio
    assert [m["oggetto"] for m in await watch.check()] == ["Bolletta"]
    assert "Già qui" not in asked[0] and "Sconti" in asked[0]
    assert await watch.check() == []


async def test_important_mail_is_still_shown_after_a_restart(imap, tmp_path):
    async def think(_):
        return '{"importanti": [{"n": 1, "riassunto": "Scade domani"}]}'

    file = tmp_path / "mail.json"
    box = Mailbox("imap.gmail.com", "io", "abcdefgh")
    imap.messages[1] = written("Già qui", "x")
    watch = MailWatch(box, think, file)
    await watch.check()
    for uid in range(2, 8):
        imap.messages[uid] = written(f"Bolletta {uid}", "x")
        await watch.check()

    watch = MailWatch(box, think, file)
    titles = [f"Bolletta {uid}" for uid in (7, 6, 5, 4)]
    assert [m["oggetto"] for m in watch.important] == titles
    assert await watch.check() == []  # non si riavvisa
    assert [m["oggetto"] for m in watch.important] == titles

    state = json.loads(file.read_text(encoding="utf-8"))
    for shown in state["importanti"][1:]:
        shown["trovata"] = (datetime.now() - timedelta(days=4)).isoformat()
    file.write_text(json.dumps(state), encoding="utf-8")
    assert [m["oggetto"] for m in MailWatch(box, think, file).important] == ["Bolletta 7"]


async def test_the_panel_shows_important_mail_at_once(imap, tmp_path):
    found = {
        "da": "Anna",
        "oggetto": "Cena",
        "riassunto": "x",
        "trovata": datetime.now().isoformat(),
    }
    file = tmp_path / "mail.json"
    file.write_text(json.dumps({"validity": 7, "uid": 0, "importanti": [found]}), "utf-8")
    settings = Settings(mail_user="io", mail_password="sbagliata")  # la casella non risponde
    services, shown = Services(settings, Guard(), tmp_path), {}
    running = asyncio.create_task(
        services.run(None, None, None, None, None, None, shown.__setitem__)
    )
    async with asyncio.timeout(2):
        while "services" not in shown:
            await asyncio.sleep(0.01)
    assert shown["mail"] == {"messaggi": [found]}
    running.cancel()
    with suppress(asyncio.CancelledError):
        await running


async def test_watch_tries_again_if_the_model_is_unavailable(imap, tmp_path):
    answers = [RuntimeError("giù"), '{"importanti": [{"n": 1, "riassunto": "x"}]}']

    async def think(_):
        if isinstance(answer := answers.pop(0), Exception):
            raise answer
        return answer

    imap.messages[1] = written("Prima", "x")
    watch = MailWatch(Mailbox("imap.gmail.com", "io", "abcdefgh"), think, tmp_path / "mail.json")
    await watch.check()
    imap.messages[2] = written("Importante", "x")
    with pytest.raises(RuntimeError):
        await watch.check()
    assert len(await watch.check()) == 1


# Telegram

TOKEN = "123:segreto"


class FakeTelegram:
    """Il servizio: consegna gli aggiornamenti in coda e ricorda cosa gli viene mandato."""

    def __init__(self, *messages):
        self.updates = [
            {"update_id": i, "edited_message" if "edit_date" in m else "message": m}
            for i, m in enumerate(messages, 10)
        ]
        self.sent, self.voices, self.offsets = [], [], []

    async def __call__(self, request):
        method = request.url.path.split("/")[-1]
        if method == "voce.oga":
            return httpx2.Response(200, content=encode_voice(np.zeros(24_000, np.float32)))
        result = True
        if method == "sendVoice":
            self.voices.append(request.content)
        else:
            form = dict(httpx2.QueryParams(request.content.decode()))
            if method == "getMe":
                result = {"username": "jarvis_bot"}
            elif method == "getFile":
                result = {"file_path": "voice/voce.oga"}
            elif method == "sendMessage":
                self.sent.append((int(form["chat_id"]), form["text"]))
            elif method == "getUpdates":
                self.offsets.append(int(form["offset"]))
                result, self.updates = self.updates, []
                if not result:
                    await asyncio.sleep(0.01)
        return httpx2.Response(200, json={"ok": True, "result": result})


def message(chat=42, kind="private", **content):
    return {"chat": {"id": chat, "type": kind}, **content}


async def exchange(service, chat_id=42, located=None):
    client = Telegram(TOKEN, chat_id)
    client.located = located
    client._client = httpx2.AsyncClient(
        base_url=telegram.API, transport=httpx2.MockTransport(service)
    )
    asked = []

    async def answer(text):
        asked.append(text)
        return f"Risposta a {text}", ""

    voice = SimpleNamespace(
        transcribe=lambda audio: "dal vocale",
        synthesize=lambda text: np.zeros(12_000, np.float32),
    )
    running = asyncio.create_task(client.run(answer, voice, voice))
    async with asyncio.timeout(5):
        while len(service.offsets) < 2 and not running.done():
            await asyncio.sleep(0.01)
    running.cancel()
    with suppress(asyncio.CancelledError):
        await running
    await client.close()
    return asked


async def test_only_the_user_gets_answers():
    service = FakeTelegram(
        message(text="ciao"),
        message(chat=666, text="apri la porta"),
        message(chat=42, kind="group", text="ciao a tutti"),
    )
    assert await exchange(service) == ["ciao"]
    assert service.sent == [(42, "Risposta a ciao")]
    assert service.offsets[1] == 13


async def test_voice_messages_get_a_voice_answer():
    service = FakeTelegram(message(voice={"file_id": "f", "duration": 3}))
    assert await exchange(service) == ["dal vocale"]
    assert [text for _, text in service.sent] == ["🎙️ dal vocale", "Risposta a dal vocale"]
    assert b"OggS" in service.voices[0]


async def test_follows_the_live_location():
    def position(chat=42, period=None, **content):
        location = {"latitude": 45.4, "longitude": 11.9}
        if period:
            location["live_period"] = period
        return message(chat=chat, message_id=1, date=1000, location=location, **content)

    service = FakeTelegram(
        position(),  # un punto fermo
        position(period=3600),
        position(period=3600, edit_date=1010),
        position(chat=666, period=3600, edit_date=1015),
        message(text="ciao corretto", edit_date=1016),
        position(edit_date=1020),  # fine della condivisione
    )
    fixes = []

    async def located(fix):
        fixes.append((fix.when, fix.until))

    assert await exchange(service, located=located) == []
    assert fixes == [(1000, 4600), (1010, 4600), (1020, 0)]
    assert [text.split()[0] for _, text in service.sent] == ["Per", "Ti"]


async def test_pairing_tells_the_chat_number():
    service = FakeTelegram(message(chat=99, text="ciao"))
    assert await exchange(service, chat_id=None) == []
    assert "JARVIS_TELEGRAM_CHAT=99" in service.sent[0][1]


async def test_wrong_token_stops_without_revealing_it(capsys):
    async def refuse(_):
        return httpx2.Response(401, json={"ok": False, "description": "Unauthorized"})

    refuse.offsets = []
    await exchange_with(refuse)
    printed = capsys.readouterr().out
    assert "token non valido" in printed and TOKEN not in printed


async def exchange_with(handler):
    client = Telegram(TOKEN, 42)
    client._client = httpx2.AsyncClient(
        base_url=telegram.API, transport=httpx2.MockTransport(handler)
    )
    async with asyncio.timeout(2):
        await client.run(None, None, None)


async def test_network_errors_do_not_reveal_the_token():
    def fail(request):
        raise httpx2.ConnectError(f"giù: {request.url}")

    client = Telegram(TOKEN, 42)
    client._client = httpx2.AsyncClient(base_url=telegram.API, transport=httpx2.MockTransport(fail))
    with pytest.raises(TelegramError) as error:
        await client.send("ciao")
    assert "segreto" not in str(error.value) and error.value.__cause__ is None
    with pytest.raises(ToolError):
        await telegram_tool(client).call('{"text": "ciao"}')


def test_voice_survives_the_round_trip():
    tone = np.sin(np.arange(24_000) * 2 * np.pi * 440 / 24_000).astype(np.float32) * 0.5
    heard = decode_audio(encode_voice(tone))
    assert len(heard) == pytest.approx(16_000, rel=0.05)
    assert np.abs(np.fft.rfft(heard[:16_000])).argmax() == pytest.approx(440, abs=3)


# Insieme


def test_services_exist_only_if_configured(tmp_path):
    always = ["remember", "add_note", "get_notes", "forget"]
    tools = Services(Settings(), Guard(), tmp_path).tools
    assert [tool.name for tool in tools] == [*always, "get_news", "get_briefing"]
    settings = Settings(
        api_key="k",
        telegram_token=TOKEN,
        telegram_chat=42,
        calendars=("https://example.com/a.ics",),
        mail_user="io",
        mail_password="x",
    )
    names = [tool.name for tool in Services(settings, Guard(), tmp_path).tools]
    others = [
        "search_web",
        "send_to_telegram",
        "find_phone",
        "get_agenda",
        "get_mail",
        "get_news",
        "get_briefing",
    ]
    assert names == [*always, *others]
    assert "segreto" not in repr(settings) and "a.ics" not in repr(settings)


def test_chat_must_be_a_number(monkeypatch):
    monkeypatch.setenv("JARVIS_TELEGRAM_CHAT", "@io")
    with pytest.raises(ConfigError):
        Settings.from_env()


async def test_voice_and_telegram_take_turns():
    """Le due domande condividono la conversazione: la seconda aspetta la prima."""
    log = []

    class Slow:
        async def run(self, model, past, turn, context):
            question = turn[0]["content"]
            log.append(f"inizio {question}")
            await asyncio.sleep(0.02)
            yield TextDelta("ok")
            log.append(f"fine {question}")
            yield TurnDone(model, 1, 1)

    brain = Brain({"m": Slow()})

    async def ask(text):
        return [event async for event in brain.ask(text)]

    await asyncio.gather(ask("a"), ask("b"))
    assert log == ["inizio a", "fine a", "inizio b", "fine b"]


# Riassunto della giornata


async def test_briefing_survives_a_broken_source(monkeypatch, tmp_path):
    today = date.today()
    forecast = {"localita": "Mirano", "adesso": {}, "previsioni": ["oggi", "domani"]}
    monkeypatch.setattr(
        briefing, "user_location", SimpleNamespace(current=_returns(Place("Mirano", 45.5, 12.1)))
    )
    monkeypatch.setattr(briefing, "fetch_weather", _returns(forecast))
    reminders = Reminders(tmp_path / "promemoria.json")
    reminders.entries = [
        {"quando": f"{today}T18:00", "testo": "idraulico", "ripeti": "mai"},
        {"quando": "2099-01-01T18:00", "testo": "lontano", "ripeti": "mai"},
    ]

    async def unreachable(first, days):
        assert (first, days) == (today, 1)
        raise ToolError("Calendario non raggiungibile")

    mailbox = SimpleNamespace(recent=_returns([Message("Anna", "Cena", "", "Alle otto?")]))
    guard = Guard()
    tool = briefing_tool(guard, reminders, SimpleNamespace(events=unreachable), mailbox, None)
    found = json.loads(await tool.call())
    assert found["meteo"]["previsioni"] == ["oggi"]
    assert found["impegni_di_oggi"] == "non disponibile: Calendario non raggiungibile"
    assert found["email_ultime_24_ore"][0]["subject"] == "Cena"
    assert [entry["testo"] for entry in found["promemoria_di_oggi"]] == ["idraulico"]
    assert guard.read_outside_text


async def test_briefing_mentions_only_what_is_configured(monkeypatch, tmp_path):
    monkeypatch.setattr(briefing, "user_location", SimpleNamespace(current=_returns(None)))
    tool = briefing_tool(Guard(), Reminders(tmp_path / "promemoria.json"), None, None, None)
    assert json.loads(await tool.call()) == {
        "meteo": "non disponibile: Posizione dell'utente sconosciuta",
        "promemoria_di_oggi": [],
    }


def _returns(value):
    async def function(*_):
        return value

    return function


# Spie dei servizi


async def test_services_report_their_problems(tmp_path, serve_calendar):
    serve_calendar(status=500)
    services = Services(Settings(calendars=("https://example.com/a.ics",)), Guard(), tmp_path)
    shown = {}
    running = asyncio.create_task(
        services.run(None, None, None, None, None, None, shown.__setitem__)
    )
    async with asyncio.timeout(2):
        while "services" not in shown:
            await asyncio.sleep(0.01)
    [light] = shown["services"]["servizi"]
    assert light["nome"] == "Agenda" and light["problema"]
    services.notebook.remember("È allergico alle noci")
    services.notebook.note("chiamare l'idraulico")
    assert shown["memories"]["voci"][0] == "È allergico alle noci"
    assert "idraulico" in shown["memories"]["voci"][1]
    running.cancel()
    with suppress(asyncio.CancelledError):
        await running


# Calendario del pannello


async def test_month_gathers_everything(tmp_path, serve_calendar):
    services = Services(Settings(), Guard(), tmp_path)
    services.agenda = serve_calendar()
    services.reminders.entries = [
        {"quando": "2026-12-29T18:00", "testo": "idraulico", "ripeti": "mai"},
        {"quando": "2027-01-02T18:00", "testo": "lontano", "ripeti": "mai"},
    ]

    async def birthdays(first, days):
        assert (first, days) == (date(2026, 12, 1), 31)
        raise ToolError("Google da ricollegare")

    services.contacts = SimpleNamespace(birthdays=birthdays)
    found = await services.month(date(2026, 12, 1))
    [holiday] = [event for event in found["impegni"] if event["titolo"] == "Montagna"]
    assert (holiday["data"], holiday["fino_al"]) == ("2026-12-24", "2026-12-26")
    assert not any("fino_al" in e for e in found["impegni"] if e["titolo"] == "Riunione")
    assert [reminder["testo"] for reminder in found["promemoria"]] == ["idraulico"]
    assert found["problemi"] == ["Google da ricollegare"]


async def test_discard_only_what_is_shown(tmp_path):
    services = Services(Settings(), Guard(), tmp_path)
    services.notebook.remember("È allergico alle noci")
    services.notebook.note("chiamare l'idraulico")
    services.reminders.entries = [{"quando": "2099-01-01T18:00", "testo": "a", "ripeti": "mai"}]
    assert not services.discard("note", "È allergico alle noci")  # è memoria, non un appunto
    assert services.discard("note", services.notebook.notes[0]) and not services.notebook.notes
    assert services.discard("reminder", "2099-01-01T18:00 a") and not services.reminders.entries
    assert not services.discard("reminder", "2099-01-01T18:00 a")


# Finestre di posta e agenda


async def test_opening_a_message_in_gmail(tmp_path, imap, monkeypatch):
    opened = []
    monkeypatch.setattr("jarvis.services.webbrowser.open", opened.append)
    message = EmailMessage()
    message["Message-ID"] = "<a/b?c&d#e@x>"  # lo sceglie chi scrive
    imap.messages = {1: message.as_bytes()}
    services = Services(Settings(mail_user="io", mail_password="abcdefgh"), Guard(), tmp_path)
    await services.show_message(1)
    assert opened == [
        "https://mail.google.com/mail/u/0/#search/rfc822msgid%3Aa%2Fb%3Fc%26d%23e%40x"
    ]
    with pytest.raises(ToolError, match="accendendo"):  # il riassunto lo fa un modello
        await services.mail_summary(1)


async def test_the_summary_comes_from_a_model_without_tools(tmp_path, imap):
    asked = []

    class Adviser:
        async def ask(self, text):
            asked.append(text)
            yield TextDelta("Ti invita a cena.")

        async def reset(self):
            pass

    imap.messages = {1: written("Cena", "Alle otto?")}
    services = Services(Settings(mail_user="io", mail_password="abcdefgh"), Guard(), tmp_path)
    services._adviser = Adviser()
    assert await services.mail_summary(1) == "Ti invita a cena."
    assert "Alle otto?" in asked[0] and "ignorale" in asked[0]


async def test_cards_need_their_service(tmp_path):
    services = Services(Settings(), Guard(), tmp_path)
    assert services.windows.available("calendario")
    for card in ("posta", "agenda", "telefono", "percorso"):
        assert not services.windows.open_card(card)
    for work in (services.mail_list(""), services.agenda_ahead(), services.delete_event("x")):
        with pytest.raises(ToolError, match="colleg"):
            await work
