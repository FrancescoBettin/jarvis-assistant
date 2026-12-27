import json
from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from jarvis import phone_position
from jarvis.phone_position import PhonePosition, read_fix
from jarvis.toolkit import ToolError

NOW = datetime(2026, 12, 27, 12, 0)
FOREVER = 0x7FFFFFFF


def shared(minutes_ago=0, share=1, period: int | None = FOREVER, latitude=45.4):
    when = NOW.timestamp() - minutes_ago * 60
    location = {"latitude": latitude, "longitude": 11.9, "horizontal_accuracy": 12.0}
    if period:
        location["live_period"] = period
    return read_fix(
        {"message_id": share, "date": when - 60, "edit_date": when, "location": location}
    )


@pytest.fixture
def move():
    return AsyncMock()


@pytest.fixture
def position(tmp_path, move):
    return PhonePosition(tmp_path / "telefono.json", move, lambda: NOW)


@pytest.fixture
def address(monkeypatch):
    address = AsyncMock(return_value="Via Roma 1, Padova")
    monkeypatch.setattr(phone_position, "street_address", address)
    return address


async def find(position, arguments="{}"):
    return json.loads(await position.tool().call(arguments))


async def test_says_where_the_phone_is(position, move, address):
    await position.update(shared(minutes_ago=3))
    found = await find(position)
    assert found["indirizzo"] == "Via Roma 1, Padova"
    assert (found["minuti_fa"], found["condivisione"]) == (3, "attiva")
    assert "query=45.4%2C11.9" in found["mappa"]
    move.assert_awaited_once_with(45.4, 11.9, True)


async def test_the_map_follows_every_move(position):
    shown = []
    position.changed = lambda: shown.append(position.show())
    assert position.show() is None
    await position.update(shared(minutes_ago=2))
    await position.update(shared(latitude=45.5))
    assert [place["latitudine"] for place in shown] == [45.4, 45.5]
    assert shown[-1]["visto"] == NOW.timestamp() < shown[-1]["fino_a"]


async def test_the_address_is_looked_up_only_when_asked(position, address):
    await position.update(shared())
    address.assert_not_awaited()


async def test_explains_how_to_share(position):
    with pytest.raises(ToolError, match="tempo reale"):
        await position.tool().call("{}")


@pytest.mark.parametrize("period", [None, 60])  # fermata a mano, o scaduta
async def test_a_finished_share_keeps_the_last_position(position, address, period):
    await position.update(shared(minutes_ago=30, period=period))
    found = await find(position)
    assert (found["minuti_fa"], found["condivisione"]) == (30, "finita")
    assert "per_riattivarla" in found


async def test_old_news_do_not_replace_the_last_position(position, move):
    await position.update(shared(minutes_ago=1, share=2))
    await position.update(shared(minutes_ago=5, share=2, latitude=40.0))
    await position.update(shared(share=1, period=None, latitude=41.0))  # quella di prima
    assert position.last.latitude == 45.4


async def test_a_position_from_hours_ago_does_not_move_the_user(position, move):
    await position.update(shared(minutes_ago=180))
    move.assert_not_awaited()


async def test_it_survives_a_restart(tmp_path, position, move):
    await position.update(shared())
    assert PhonePosition(tmp_path / "telefono.json", move).last == position.last
    (tmp_path / "telefono.json").write_text("rotto")
    assert PhonePosition(tmp_path / "telefono.json", move).last is None


async def test_opens_the_map_only_on_request(position, address, monkeypatch):
    opened = []
    monkeypatch.setattr(phone_position.webbrowser, "open", opened.append)
    await position.update(shared())
    await find(position)
    assert opened == []
    found = await find(position, '{"open_map": true}')
    assert opened == [found["mappa"]]
