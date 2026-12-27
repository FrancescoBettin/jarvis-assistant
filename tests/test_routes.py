import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

from jarvis import places, routes
from jarvis.guard import Guard
from jarvis.places import Place
from jarvis.routes import Routes
from jarvis.telegram import TelegramError
from jarvis.toolkit import ToolError

ARENA = Place("Arena di Verona, Verona", 45.439, 10.9949)
TRIP = {
    "trip": {
        "summary": {"length": 81.24, "time": 3300},
        "legs": [
            {
                "shape": "abc",
                "maneuvers": [
                    {
                        "instruction": "Svolta su the crosswalk.",
                        "length": 0.166,
                        "begin_shape_index": 0,
                    },
                    {"instruction": "Sei arrivato.", "length": 0, "begin_shape_index": 9},
                ],
            }
        ],
    }
}


@pytest.fixture
def world(monkeypatch):
    """Un PC a Padova e un telefono a Vicenza."""
    asked = []

    def serve(request):
        asked.append(json.loads(request.content))
        return httpx2.Response(world.status, json=TRIP)

    real_client = httpx2.AsyncClient
    monkeypatch.setattr(
        httpx2,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx2.MockTransport(serve), **kwargs),
    )
    monkeypatch.setattr(routes.sys, "platform", "win32")
    monkeypatch.setattr(routes, "windows_position", AsyncMock(return_value=(45.4, 11.9)))
    monkeypatch.setattr(routes, "find_address", AsyncMock(return_value=ARENA))
    guard, telegram = Guard(), SimpleNamespace(paired=True, send=AsyncMock())
    phone = SimpleNamespace(
        last=SimpleNamespace(latitude=45.5, longitude=11.5, when=time.time() - 60)
    )
    shown = []
    planner = Routes(guard, phone, telegram)
    planner.changed = shown.append
    world = SimpleNamespace(
        guard=guard, phone=phone, telegram=telegram, shown=shown, asked=asked, status=200
    )

    async def plan(**arguments):
        arguments = {"destination": "Arena di Verona"} | arguments
        return json.loads(await planner.tool().call(json.dumps(arguments)))

    world.plan = plan
    return world


def sent_link(world):
    text = world.telegram.send.await_args.args[0]
    return text, parse_qs(urlsplit(text.splitlines()[-1]).query)


async def test_from_the_pc_the_route_is_shown(world):
    answer = await world.plan()
    assert (answer["km"], answer["minuti"]) == (81.2, 55)
    assert "tracciato" not in answer and "link" not in answer
    [route] = world.shown
    assert route["tracciato"] == "abc" and route["passi"][1]["punto"] == 9
    assert route["passi"][0]["testo"] == "Svolta sulle strisce pedonali."
    assert world.asked[0]["locations"][0] == {"lat": 45.4, "lon": 11.9}  # il PC
    assert world.asked[0]["language"] == "it-IT"
    world.telegram.send.assert_not_awaited()


async def test_from_the_phone_the_link_arrives_on_telegram(world):
    world.guard.new_request("guidami", from_phone=True)
    answer = await world.plan(mode="in bici")
    assert "scheda" not in answer and world.shown == []
    assert world.asked[0]["locations"][0] == {"lat": 45.5, "lon": 11.5}  # il telefono
    text, query = sent_link(world)
    assert "55 min, 81.2 km" in text
    assert query["destination"] == ["45.439,10.9949"]
    assert (query["travelmode"], query["dir_action"]) == (["bicycling"], ["navigate"])
    assert "origin" not in query  # parte da dove si trova quando lo apre


async def test_the_link_does_not_need_the_position(world):
    world.guard.new_request("guidami", from_phone=True)
    world.phone.last.when -= 3600
    answer = await world.plan()
    assert "km" not in answer and world.asked == []
    assert sent_link(world)[1]["destination"]


async def test_the_link_is_sent_even_if_the_route_is_not_found(world):
    world.guard.new_request("guidami", from_phone=True)
    world.status = 503
    assert "non riuscito" in (await world.plan())["durata"]
    world.telegram.send.assert_awaited_once()


async def test_from_the_pc_it_can_be_sent_too(world):
    answer = await world.plan(start="Padova", send_to_phone=True)
    assert answer["link"] and answer["scheda"] and len(world.shown) == 1
    assert sent_link(world)[1]["origin"]


@pytest.mark.parametrize(("status", "message"), [(400, "Nessun percorso"), (429, "non riuscito")])
async def test_problems_are_explained(world, status, message):
    world.status = status
    with pytest.raises(ToolError, match=message):
        await world.plan()
    assert world.shown == []


async def test_telegram_problems_are_explained(world):
    world.guard.new_request("guidami", from_phone=True)
    world.telegram.send.side_effect = TelegramError("giù")
    with pytest.raises(ToolError, match="non inviato"):
        await world.plan()


async def test_addresses_nearby_come_first(monkeypatch):
    asked = []

    async def answer(path, params):
        asked.append(params)
        return [{"display_name": "Via Roma, Mirano", "lat": "45.49", "lon": "12.11"}]

    monkeypatch.setattr(places, "_nominatim", answer)
    found = await places.find_address("Via Roma", near=ARENA)
    assert found == Place("Via Roma, Mirano", 45.49, 12.11)
    west, north, east, south = map(float, asked[0]["viewbox"].split(","))
    assert west < ARENA.longitude < east and south < ARENA.latitude < north

    monkeypatch.setattr(places, "_nominatim", AsyncMock(return_value=[]))
    with pytest.raises(ToolError, match="non trovato"):
        await places.find_address("Atlantide")


async def test_route_to_the_place_of_an_event(world, monkeypatch):
    asked = []

    async def find_address(text, near=None):
        asked.append(text)
        if text.startswith("Studio"):
            raise ToolError("Indirizzo non trovato")
        return ARENA

    monkeypatch.setattr(routes, "find_address", find_address)
    guard = Guard()
    guard.new_request("ciao", from_phone=True)  # l'ultima domanda non c'entra: si è al PC
    planner, shown = Routes(guard), []
    planner.changed = shown.append
    await planner.show_to("Studio Bianchi, Piazza Bra 1, Verona")
    assert asked == ["Studio Bianchi, Piazza Bra 1, Verona", "Piazza Bra 1, Verona"]
    assert shown[0]["a"] == ARENA.name
    assert "origin=45.4%2C11.9" in planner.link
    planner.clear()
    assert planner.link is None
    monkeypatch.setattr(routes, "find_address", AsyncMock(side_effect=ToolError("Non trovato")))
    with pytest.raises(ToolError, match="Non trovato"):
        await planner.show_to("Boh")
