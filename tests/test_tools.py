import json

import httpx2
import pytest

from jarvis import tools
from jarvis.config import ConfigError, Settings
from jarvis.guard import Guard
from jarvis.places import Place, UserLocation
from jarvis.toolkit import ToolError

PLACE = {
    "name": "Padova",
    "admin1": "Veneto",
    "country": "Italia",
    "latitude": 45.4,
    "longitude": 11.9,
}
FORECAST = {
    "current": {
        "temperature_2m": 2.7,
        "apparent_temperature": 0.6,
        "weather_code": 45,
        "wind_speed_10m": 2.8,
    },
    "daily": {
        "time": ["2026-12-24"],
        "weather_code": [51],
        "temperature_2m_max": [6.3],
        "temperature_2m_min": [0.1],
        "precipitation_probability_max": [0],
    },
}


@pytest.fixture
def fake_http(monkeypatch):
    real_client = httpx2.AsyncClient

    def install(handler):
        transport = httpx2.MockTransport(handler)
        monkeypatch.setattr(
            httpx2, "AsyncClient", lambda **kwargs: real_client(transport=transport, **kwargs)
        )

    return install


async def test_weather(fake_http):
    def handler(request):
        is_geocoding = request.url.host.startswith("geocoding")
        return httpx2.Response(200, json={"results": [PLACE]} if is_geocoding else FORECAST)

    fake_http(handler)
    result = json.loads(await tools.get_weather.call('{"city": "Padova"}'))

    assert result["localita"] == "Padova, Veneto, Italia"
    assert result["adesso"]["cielo"] == "nebbia"
    assert result["previsioni"][0]["max_c"] == 6.3


async def test_weather_where_the_user_is(fake_http, monkeypatch):
    def handler(request):
        if request.url.host.startswith("nominatim"):
            assert request.url.params["lat"] == "41.9"  # arrotondata
            return httpx2.Response(200, json={"name": "Roma", "address": {"country": "Italia"}})
        assert request.url.params["latitude"] == "41.9"
        return httpx2.Response(200, json=FORECAST)

    fake_http(handler)
    location = UserLocation()
    monkeypatch.setattr(tools, "user_location", location)
    with pytest.raises(ToolError, match="chiedigli la città"):
        await tools.get_weather.call("{}")

    assert await location.move(41.90278, 12.49636)
    assert not await location.move(41.9031, 12.4961)
    assert json.loads(await tools.get_weather.call("{}"))["localita"] == "Roma, Italia"


@pytest.mark.parametrize(("status", "message"), [(200, "non trovata"), (503, "non riuscita")])
async def test_weather_errors(fake_http, status, message):
    fake_http(lambda request: httpx2.Response(status, json={}))
    with pytest.raises(ToolError, match=message):
        await tools.get_weather.call('{"city": "Atlantide"}')


@pytest.mark.parametrize(
    "url",
    ["file:///C:/Windows/notepad.exe", "calc.exe", "javascript:alert(1)", "https://", "http://["],
)
async def test_open_website_rejects_non_web_urls(monkeypatch, url):
    monkeypatch.setattr(tools.webbrowser, "open", lambda _: pytest.fail("non doveva aprire"))
    with pytest.raises(ToolError):
        await tools.website_tool(Guard()).call(json.dumps({"url": url}))


async def test_open_website(monkeypatch):
    opened = []
    monkeypatch.setattr(tools.webbrowser, "open", lambda url: opened.append(url) or True)
    await tools.website_tool(Guard()).call('{"url": "https://example.com"}')
    assert opened == ["https://example.com"]


async def test_system_status_reads_this_machine():
    status = json.loads(await tools.get_system_status.call())
    assert 0 < status["ram_usata_pct"] <= 100


def test_missing_key_is_reported(monkeypatch):
    monkeypatch.delenv("JARVIS_GROQ_KEY", raising=False)
    monkeypatch.setenv("JARVIS_MODELS", "openai/gpt-oss-120b")
    with pytest.raises(ConfigError, match="JARVIS_GROQ_KEY"):
        Settings.from_env()


def test_invalid_effort_is_reported(monkeypatch):
    monkeypatch.setenv("JARVIS_GROQ_KEY", "x")
    monkeypatch.setenv("JARVIS_EFFORT", "turbo")
    with pytest.raises(ConfigError, match="turbo"):
        Settings.from_env()


def test_models_are_read_in_order(monkeypatch):
    monkeypatch.setenv("JARVIS_GROQ_KEY", "x")
    monkeypatch.setenv("JARVIS_MODELS", "a, b,")
    assert Settings.from_env().models == ("a", "b")


async def test_location(monkeypatch):
    location = UserLocation()
    monkeypatch.setattr(tools, "user_location", location)
    with pytest.raises(ToolError, match="JARVIS_CITY"):
        await tools.get_location.call()
    location._place = Place("Mirano, Veneto, Italia", 45.5, 12.1)
    assert await tools.get_location.call() == "Mirano, Veneto, Italia"
