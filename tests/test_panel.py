import asyncio
import json
import socket
from contextlib import aclosing
from unittest.mock import AsyncMock

import httpx2
import pytest

from jarvis import panel as panel_module
from jarvis.config import ConfigError
from jarvis.panel import Panel, reopen_window
from jarvis.places import UserLocation
from jarvis.toolkit import ToolError


class FakeBrain:
    models = ("a", "b")

    def prefer(self, model):
        self.models = (model, *(m for m in self.models if m != model))


class FakeSession:
    muted, hands_free = False, True

    def __init__(self):
        self.asked, self.resets = [], 0

    async def ask(self, text):
        self.asked.append(text)

    async def reset(self):
        self.resets += 1

    def mute(self, muted):
        self.muted = muted

    def listen(self, enabled):
        self.hands_free = enabled


class FakeDevice:
    level = 0.25


@pytest.fixture
async def panel(monkeypatch):
    monkeypatch.setattr(panel_module, "ASK_BROWSER", True)  # nei test niente posizione vera
    monkeypatch.setattr(panel_module, "read_system_status", lambda: {"cpu_pct": 1})
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = probe.getsockname()[1]
    async with Panel(FakeBrain(), port).open(window=False) as panel:
        yield panel


@pytest.fixture
async def client(panel):
    url = f"http://127.0.0.1:{panel._port}"
    async with httpx2.AsyncClient(base_url=url, headers={"Origin": url}) as client:
        yield client


@pytest.fixture
def session(panel):
    session = FakeSession()
    panel.attach(session, FakeDevice(), FakeDevice())
    return session


async def events(client, *wanted):
    """Gli eventi in arrivo, solo dei tipi richiesti."""
    async with client.stream("GET", "/events") as response:
        async for line in response.aiter_lines():
            if line.startswith("data: ") and (event := json.loads(line[6:]))["type"] in wanted:
                yield event


async def test_page_is_served_with_its_files(client):
    for path in (
        "/",
        "/app.js",
        "/map.js",
        "/route.js",
        "/tilt.js",
        "/mail.js",
        "/agenda.js",
        "/windows.js",
        "/vendor/leaflet/leaflet.js",
        "/style.css",
        "/icon.svg",
    ):
        response = await client.get(path)
        assert response.status_code == 200, path
        assert "default-src 'self'" in response.headers["Content-Security-Policy"]


async def test_actions_reach_the_session(client, panel, session):
    for action in (
        {"action": "ask", "text": " ciao "},
        {"action": "talk", "held": True},
        {"action": "mute", "muted": True},
        {"action": "listen", "enabled": False},
        {"action": "model", "model": "b"},
    ):
        assert (await client.post("/action", json=action)).status_code == 204
    assert session.asked == ["ciao"]
    assert panel.talk_held and session.muted and not session.hands_free
    assert panel._brain.models == ("b", "a")


@pytest.mark.parametrize(
    "action",
    [
        {"action": "ask", "text": "  "},
        {"action": "ask", "text": "x" * 5000},
        {"action": "model", "model": "sconosciuto"},
        {"action": "talk", "held": "sì"},
        {"action": "altro"},
        {"action": "position", "latitude": 91, "longitude": 0},
        ["ask"],
    ],
)
async def test_invalid_actions_are_refused(client, session, action):
    assert (await client.post("/action", json=action)).status_code == 400
    assert session.asked == []


async def test_actions_wait_until_jarvis_is_ready(client):
    assert (await client.post("/action", json={"action": "reset"})).status_code == 409


@pytest.mark.parametrize(
    "headers",
    [{"Origin": "https://example.com"}, {"Host": "example.com"}, {"Origin": "null"}],
)
async def test_other_sites_cannot_command_jarvis(client, session, headers):
    response = await client.post("/action", json={"action": "ask", "text": "x"}, headers=headers)
    assert response.status_code == 403
    assert session.asked == []


async def test_a_page_opened_later_finds_the_conversation(client, panel, session):
    for event in (
        {"type": "user", "text": "Che ore sono?"},
        {"type": "tool", "name": "orologio"},
        {"type": "text", "text": "Le "},
        {"type": "text", "text": "tre."},
        {"type": "done", "model": "a", "heard": None, "voice": None},
    ):
        panel.emit(event)
    async with aclosing(events(client, "snapshot")) as stream:
        snapshot = await anext(stream)
    assert snapshot["state"] == "idle"
    assert snapshot["turns"] == [
        {
            "user": "Che ore sono?",
            "text": "Le tre.",
            "tools": ["orologio"],
            "sources": [],
            "error": "",
            "model": "a",
        }
    ]


async def test_position_updates_the_weather(client, panel, monkeypatch):
    location = UserLocation()
    location.changed = panel._moved.set
    monkeypatch.setattr(panel_module, "user_location", location)
    monkeypatch.setattr("jarvis.places._place_name", AsyncMock(return_value="Roma"))
    monkeypatch.setattr(panel_module, "fetch_weather", AsyncMock(return_value={"localita": "Roma"}))
    async with aclosing(events(client, "snapshot", "widget")) as stream:
        await anext(stream)
        position = {"action": "position", "latitude": 41.9, "longitude": 12.5}
        assert (await client.post("/action", json=position)).status_code == 204
        async for event in stream:
            if event.get("name") == "weather":
                break
    assert event["data"] == {"localita": "Roma"}


async def test_on_windows_the_position_is_read_without_asking(monkeypatch):
    location = UserLocation()
    position = AsyncMock(side_effect=[OSError("rete assente"), (41.9, 12.5)])
    monkeypatch.setattr(panel_module, "ASK_BROWSER", False)
    monkeypatch.setattr(panel_module, "POSITION_RETRY", 0)
    monkeypatch.setattr(panel_module, "read_system_status", lambda: {"cpu_pct": 1})
    monkeypatch.setattr(panel_module, "user_location", location)
    monkeypatch.setattr(panel_module, "windows_position", position)
    monkeypatch.setattr(panel_module, "fetch_weather", AsyncMock(return_value={"localita": "Roma"}))
    monkeypatch.setattr("jarvis.places._place_name", AsyncMock(return_value="Roma"))
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = probe.getsockname()[1]
    async with Panel(FakeBrain(), port).open(window=False) as panel, asyncio.timeout(5):
        assert panel._snapshot()["ask_position"] is False
        while "weather" not in panel._widgets:
            await asyncio.sleep(0.01)
    assert (await location.current()).latitude == 41.9


async def test_reset_clears_the_conversation(client, panel, session):
    panel.emit({"type": "user", "text": "ciao"})
    await client.post("/action", json={"action": "reset"})
    assert session.resets == 1
    assert panel._snapshot()["turns"] == []


async def test_level_is_sent_while_someone_speaks(client, panel, session):
    async with aclosing(events(client, "snapshot", "level")) as stream:
        await anext(stream)
        panel.emit({"type": "state", "state": "speaking"})
        assert await anext(stream) == {"type": "level", "level": 0.25}


async def test_closing_the_page_releases_the_talk_button(client, panel, session):
    async with aclosing(events(client, "snapshot")) as stream:
        await anext(stream)
        await client.post("/action", json={"action": "talk", "held": True})
        assert panel.talk_held
    async with asyncio.timeout(2):
        while panel.talk_held:
            await asyncio.sleep(0.01)


async def test_second_jarvis_is_refused(panel):
    with pytest.raises(ConfigError, match="già acceso"):
        async with Panel(FakeBrain(), panel._port).open(window=False):
            pass


async def test_a_widget_that_fails_keeps_the_previous_data(panel):
    async def broken():
        raise KeyError("campo mancante")

    panel._widgets["weather"] = {"localita": "Roma"}
    assert not await panel._update_widget("weather", broken)
    assert panel._widgets["weather"] == {"localita": "Roma"}


@pytest.mark.parametrize(("action", "restart"), [("shutdown", False), ("restart", True)])
async def test_power_works_even_while_starting(client, panel, action, restart):
    running = asyncio.create_task(panel.run_until_exit(asyncio.sleep(60)))
    assert (await client.post("/action", json={"action": action})).status_code == 204
    async with asyncio.timeout(2):
        assert await running is restart


async def test_an_error_while_talking_is_not_hidden(panel):
    async def broken():
        raise RuntimeError("microfono assente")

    with pytest.raises(RuntimeError, match="microfono"):
        await panel.run_until_exit(broken())


async def test_the_phone_cannot_turn_jarvis_off(panel, session):
    response = await panel.perform({"action": "shutdown"}, from_phone=True)
    assert response.status_code == 400
    assert panel._orders.empty()


async def test_closing_leaves_the_screen_ready_to_turn_jarvis_on_again(client, panel):
    stopped = asyncio.Event()

    async def talk():
        panel.attach(FakeSession(), FakeDevice(), FakeDevice())
        try:
            await asyncio.sleep(60)
        finally:
            stopped.set()

    running = asyncio.create_task(panel.run_until_exit(talk()))
    async with asyncio.timeout(5), aclosing(events(client, "snapshot")) as stream:
        while (await anext(stream))["state"] != "idle":
            pass
        assert (await client.post("/action", json={"action": "close"})).status_code == 204
        assert (await anext(stream))["state"] == "off"
        assert stopped.is_set() and not running.done()
        refused = await client.post("/action", json={"action": "ask", "text": "ciao"})
        assert (refused.status_code, refused.text) == (409, "Jarvis è spento")
        await client.post("/action", json={"action": "restart"})
        assert await running is True


async def test_launching_again_reopens_the_window_only_if_closed(client, panel, monkeypatch):
    opened = []
    monkeypatch.setattr(panel_module, "_open_window", opened.append)
    async with aclosing(events(client, "snapshot")) as stream:
        await anext(stream)
        assert await reopen_window(panel._port)
        assert opened == []
    async with asyncio.timeout(2):
        while panel._windows:
            await asyncio.sleep(0.01)
    assert await reopen_window(panel._port)
    assert opened == [panel._url]


async def test_reopening_fails_if_nobody_answers():
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = probe.getsockname()[1]
    assert not await reopen_window(port)


# Riquadri che si toccano


class FakeServices:
    def __init__(self):
        self.discarded, self.reconnected = [], 0

    async def month(self, first):
        return {"primo": first.isoformat()}

    def discard(self, kind, entry):
        self.discarded.append((kind, entry))
        return entry != "sparito"

    def reconnect_google(self):
        self.reconnected += 1


async def test_month(panel, client):
    assert (await client.get("/month", params={"month": "2026-12"})).status_code == 409
    panel.services = FakeServices()
    assert (await client.get("/month", params={"month": "2026-12"})).json() == {
        "primo": "2026-12-01"
    }
    assert (await client.get("/month", params={"month": "dicembre"})).status_code == 400
    assert (await client.get("/month")).status_code == 400


async def test_discarding_and_reconnecting(panel, client):
    panel.services = FakeServices()
    panel.attach(FakeSession(), FakeDevice(), FakeDevice())

    async def act(**action):
        return (await client.post("/action", json=action)).status_code

    assert await act(action="discard", kind="note", entry="x") == 204
    assert await act(action="discard", kind="reminder", entry="sparito") == 409
    assert await act(action="discard", kind="memoria", entry="x") == 400
    assert await act(action="discard", kind="route", entry="") == 204
    assert panel.services.discarded == [("note", "x"), ("reminder", "sparito"), ("route", "")]
    assert await act(action="google") == 204
    assert panel.services.reconnected == 1


async def test_says_when_a_backup_model_answers(panel, client):
    def answered(model):
        panel.emit({"type": "done", "model": model})
        return panel._snapshot()["backup"]

    panel.attach(FakeSession(), FakeDevice(), FakeDevice())
    assert answered("a") == ""
    assert answered("b") == "b"
    assert answered("istantaneo") == "b"  # non dice niente sui modelli
    assert answered("a") == ""
    answered("b")
    await client.post("/action", json={"action": "model", "model": "b"})
    assert panel._snapshot()["backup"] == ""  # ora è il preferito


async def test_windows_are_commanded_from_the_page(client, panel):
    done = []

    class Windows:
        async def act(self, what, window, n):
            done.append((what, window, n))
            return window == 1

    panel.services = type("Services", (), {"windows": Windows()})
    order = {"action": "windows", "do": "pick", "id": 1}
    assert (await client.post("/action", json=order | {"n": 2})).status_code == 204
    assert (await client.post("/action", json=order | {"n": "2"})).status_code == 204
    assert (await client.post("/action", json=order | {"id": 7})).status_code == 409
    assert done == [("pick", 1, 2), ("pick", 1, None), ("pick", 7, None)]


async def test_mail_and_agenda_windows(client, panel):
    assert (await client.get("/mail")).status_code == 409  # non ancora pronto
    done = []

    class Services:
        async def mail_list(self, text):
            return [text]

        async def mail_message(self, uid):
            raise ToolError("Questa email non c'è più")

        async def mail_summary(self, uid):
            return f"Riassunto {uid}"

        async def agenda_ahead(self):
            return {"impegni": []}

        async def add_event(self, *event):
            done.append(event)

        async def delete_event(self, identifier):
            raise ToolError("Google non risponde")

    panel.services = Services()
    assert (await client.get("/mail", params={"cerca": "bolletta"})).json() == ["bolletta"]
    assert (await client.get("/mail?uid=3&riassunto=1")).json() == "Riassunto 3"
    assert (await client.get("/mail?uid=3")).text == "Questa email non c'è più"
    assert (await client.get("/mail?uid=tre")).status_code == 400
    assert (await client.get("/agenda")).json() == {"impegni": []}
    event = {"action": "add_event", "title": "Cena", "start": "2026-12-31", "place": ""}
    assert (await client.post("/action", json=event | {"minutes": 60})).status_code == 204
    assert done == [("Cena", "2026-12-31", 60, "")]
    assert (await client.post("/action", json=event | {"minutes": 0})).status_code != 204
    refused = await client.post("/action", json={"action": "delete_event", "id": "x"})
    assert (refused.status_code, refused.text) == (409, "Google non risponde")
