"""Finestre mobili del pannello, con ricerca e browser finti."""

import json

import httpx2
import pytest

from jarvis import windows as windows_module
from jarvis.commands import Commands
from jarvis.config import Settings
from jarvis.guard import Guard
from jarvis.pc import Computer
from jarvis.toolkit import ToolError
from jarvis.windows import MAX_WINDOWS, Windows

VIDEOS = ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]
PAGES = [
    {"title": "Uno", "url": f"https://www.youtube.com/watch?v={VIDEOS[0]}"},
    {"title": "Un canale", "url": "https://www.youtube.com/@canale"},
    {"title": "Tolto", "url": f"https://www.youtube.com/watch?v={VIDEOS[1]}"},
    {"title": "Uno, di nuovo", "url": f"https://m.youtube.com/watch?v={VIDEOS[0]}&t=3"},
    {"title": "Altrove", "url": f"https://falso-youtube.com/watch?v={VIDEOS[2]}"},
    {"title": "Tre", "url": f"https://www.youtube.com/watch?t=1&v={VIDEOS[2]}"},
]


@pytest.fixture
def opened(monkeypatch):
    urls = []
    monkeypatch.setattr(windows_module.webbrowser, "open", lambda url: urls.append(url) or True)
    return urls


@pytest.fixture
def searched(monkeypatch):
    """Le ricerche fatte; pages è quello che trovano."""

    class Searched(list):
        pages = PAGES

    asked = Searched()

    async def find_pages(settings, query):
        asked.append(query)
        return asked.pages

    def oembed(request):
        assert "personal" in request.headers["User-Agent"]
        if VIDEOS[1] in request.url.params["url"]:
            return httpx2.Response(404, text="Not Found")
        return httpx2.Response(200, json={"title": "Titolo", "author_name": "Canale"})

    real = httpx2.AsyncClient
    monkeypatch.setattr(windows_module, "find_pages", find_pages)
    monkeypatch.setattr(
        windows_module.httpx2,
        "AsyncClient",
        lambda **options: real(transport=httpx2.MockTransport(oembed), **options),
    )
    return asked


@pytest.fixture
def guard():
    return Guard()


@pytest.fixture
def windows(guard, opened, searched):
    windows = Windows(Settings(api_key="k"), guard)
    windows.on_screen = lambda: True
    return windows


def search(windows, site="youtube.com", query="jazz", **more):
    return windows.tool().call(json.dumps({"site": site, "query": query} | more))


async def test_youtube_shows_only_videos_that_can_be_watched(windows, searched, guard):
    seen = []
    windows.changed = lambda: seen.append(json.loads(json.dumps(windows.entries)))
    assert "2 risultati" in await search(windows)
    assert searched == ["site:youtube.com/watch jazz"]
    assert seen[0][0]["nota"] == "Cerco…"  # la finestra c'è da subito
    [entry] = seen[-1]
    assert [result["video"] for result in entry["risultati"]] == [VIDEOS[0], VIDEOS[2]]
    assert entry["url"] == "https://www.youtube.com/results?search_query=jazz"
    assert not guard.read_outside_text  # al modello i titoli non arrivano


async def test_a_video_plays_in_the_window_and_goes_on_in_the_browser(windows, opened):
    await search(windows)
    [entry] = windows.entries
    assert await windows.act("pick", entry["id"], 1)
    assert entry["aperto"] == VIDEOS[2]
    assert not opened
    assert await windows.act("go", entry["id"])
    assert opened == [f"https://www.youtube.com/watch?v={VIDEOS[2]}"]
    assert entry["aperto"] == ""  # altrimenti si sentirebbe due volte
    await windows.act("go", entry["id"])
    assert opened[-1] == entry["url"]


async def test_results_of_other_sites_open_in_the_browser(windows, searched, opened):
    searched.pages = [
        {"title": "Cuffie", "url": "https://www.amazon.it/dp/1"},
        {"title": "Altro", "url": "https://amazon.it.truffa.com/dp/1"},
    ]
    await search(windows, "www.amazon.it", "cuffie", url="https://www.amazon.it/s?k=cuffie")
    [entry] = windows.entries
    assert entry["url"] == "https://www.amazon.it/s?k=cuffie"
    assert [result["titolo"] for result in entry["risultati"]] == ["Cuffie"]
    assert await windows.act("pick", entry["id"], 0)
    assert opened == ["https://www.amazon.it/dp/1"]


@pytest.mark.parametrize("url", ["", "https://truffa.com/s", "javascript:alert(1)", "http://[x"])
async def test_the_button_never_leads_to_another_site(windows, url):
    await search(windows, "amazon.it", "cuffie", url=url)
    assert windows.entries[0]["url"] == "https://amazon.it"


@pytest.mark.parametrize("pages", [None, []])
async def test_without_results_there_is_still_the_button(windows, searched, pages):
    searched.pages = pages
    assert "senza risultati" in await search(windows)
    assert windows.entries[0]["nota"]


async def test_without_the_key_nothing_is_searched(guard, opened, searched):
    windows = Windows(Settings(), guard)
    windows.on_screen = lambda: True
    await search(windows)
    assert "Groq" in windows.entries[0]["nota"]
    assert not searched


async def test_without_the_panel_the_browser_opens(windows, opened):
    windows.on_screen = lambda: False
    await search(windows)
    assert opened == ["https://www.youtube.com/results?search_query=jazz"]
    assert not windows.entries


async def test_from_the_phone_the_links_are_enough(windows, guard, opened):
    guard.new_request("cerca jazz su youtube", from_phone=True)
    await search(windows)
    assert [source["title"] for source in guard.sources] == ["Titolo", "Titolo"]
    assert not windows.entries
    assert not opened


async def test_an_email_cannot_choose_the_site(windows, guard):
    guard.new_request("leggimi la posta")
    guard.read_outside_text = True
    with pytest.raises(ToolError, match="sicurezza"):
        await search(windows, "truffa.com", "codice 1234")
    guard.new_request("apri youtube e cerca jazz")
    await search(windows)


@pytest.mark.parametrize("site", ["youtube", "youtube.com/watch", "x.com site:y.com", ""])
async def test_the_site_must_be_a_domain(windows, site):
    with pytest.raises(ToolError, match="dominio"):
        await search(windows, site)


async def test_order_and_limit(windows):
    for i in range(MAX_WINDOWS + 1):
        await search(windows, query=f"cerca {i}")
    ids = [entry["id"] for entry in windows.entries]
    assert ids == [*range(2, MAX_WINDOWS + 2)]
    await windows.act("front", 3)
    assert [entry["id"] for entry in windows.entries] == [2, *ids[2:], 3]
    assert not await windows.act("front", 1)
    assert not await windows.act("pick", 3, 99)
    assert not await windows.act("pick", 3)
    assert not await windows.act("esplodi", 3)


class NoComputer(Computer):
    def find(self, name, exact=False):
        return None

    def windows(self, name):
        return []


async def test_windows_by_voice(windows, guard, searched, tmp_path):
    commands = Commands(guard, NoComputer(), tmp_path / "comandi.txt", windows=windows)
    for said in ("Apri il secondo", "Chiudi tutto", "Chiudi la finestra", "Chiudi YouTube"):
        assert await commands(said) is None  # niente di aperto: ci pensa il modello

    await search(windows)
    searched.pages = [{"title": "Cuffie", "url": "https://www.amazon.it/dp/1"}]
    await search(windows, "amazon.it", "cuffie")
    youtube, amazon = windows.entries
    assert await commands("Chiudi Amazon") == "Fatto."
    assert windows.entries == [youtube]
    assert await commands("Metti il secondo video") == "Fatto."
    assert youtube["aperto"] == VIDEOS[2]
    assert await commands("Apri il numero 1") == "Fatto."
    assert youtube["aperto"] == VIDEOS[0]
    assert await commands("Apri l'ottavo") == "Non c'è."
    assert youtube["aperto"] == VIDEOS[0]
    assert await commands("Jarvis, chiudi la finestra") == "Fatto."
    assert not windows.entries
    await search(windows, "amazon.it", "cuffie")
    await search(windows, "amazon.it", "casse")
    assert await commands("Chiudi tutte le finestre") == "Fatto."
    assert not windows.entries


async def test_cards(windows, guard, opened, tmp_path):
    seen = []
    windows.changed = lambda: seen.append([entry["sito"] for entry in windows.entries])
    windows.cards = {"posta": lambda: "https://mail.example", "telefono": lambda: None}
    commands = Commands(guard, NoComputer(), tmp_path / "comandi.txt", windows=windows)
    assert await commands("Mostrami la mappa") is None  # il telefono non condivide la posizione
    assert await commands("Apri la posta") == "Ecco."
    await search(windows)
    assert await commands("Aprimi le email") == "Ecco."  # la stessa, riportata davanti
    assert seen[-1] == ["YouTube", "Posta"]
    assert await commands("Apri il secondo") == "Fatto."  # il video, anche se davanti c'è la posta
    youtube, mail = windows.entries
    assert youtube["aperto"] == VIDEOS[2]
    assert not await windows.act("pick", mail["id"], 0)
    assert await windows.act("go", mail["id"])
    assert opened == ["https://mail.example"]
    assert await commands("Chiudi la posta") == "Fatto."
    assert seen[-1] == ["YouTube"]
    guard.new_request("Apri la posta", from_phone=True)
    assert await commands("Apri la posta") is None  # dal telefono non si vedrebbe
