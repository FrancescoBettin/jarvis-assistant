"""Ragionamenti lunghi in sottofondo e notizie."""

import asyncio
import json
from contextlib import suppress

import httpx2
import pytest

from jarvis.brain import Brain, BrainError, TextDelta, TurnDone
from jarvis.config import ConfigError, Settings
from jarvis.guard import Guard
from jarvis.news import News, news_tool
from jarvis.reasoning import MAX_WAITING, Outcome, split_answer, thinker_settings
from jarvis.services import Services
from jarvis.toolkit import ToolError

QUESTION = json.dumps({"question": "Conviene comprare o affittare casa?"})


class Thinking:
    """Un modello che risponde con testi già pronti, o con un errore."""

    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    async def run(self, model, past, turn, context):
        self.seen.append((past, turn[0]["content"]))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        yield TextDelta(answer)
        turn.append({"role": "assistant", "content": answer})
        yield TurnDone(model, 1, 1)

    async def reset(self):
        pass


def test_the_thinker_tries_harder():
    settings = thinker_settings(Settings())
    assert settings.effort == "high" and settings.models == Settings().models


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("Affitta.\n\n---\n\nPrimo: i costi.\n\nPoi.", ("Affitta.", "Primo: i costi.\n\nPoi.")),
        ("Affitta.\n\nI costi.\n\nPoi.", ("Affitta.", "I costi.\n\nPoi.")),
        ("Affitta.", ("Affitta.", "Affitta.")),
        ("---\nPrimo.\n\nPoi.", ("Primo.", "Primo.\n\nPoi.")),
    ],
)
def test_summary_and_analysis(written, expected):
    assert split_answer(written) == Outcome(*expected)


async def test_reasoning_is_told_saved_and_remembered(tmp_path):
    guard, spoken, shown = Guard(), [], []
    services = Services(Settings(news=()), guard, tmp_path)
    [*_, reason] = services.background_tools
    assert reason.name == "reason"
    talking, thinking = Thinking("Certo."), Thinking(BrainError("Limite."), "Affitta.\n---\nCosti.")
    brain, thinker = Brain({"m": talking}, guard=guard), Brain({"m": thinking})

    async def say(text):
        spoken.append(text)

    def show(name, data):
        if name == "reasoning":
            shown.append(data)

    running = asyncio.create_task(services.run(brain, None, thinker, None, None, say, show))
    await reason.call(QUESTION)
    await reason.call(QUESTION)
    async with asyncio.timeout(3):
        while len(spoken) < 2:
            await asyncio.sleep(0.01)

    # Un errore non ferma la domanda dopo
    assert "Limite." in spoken[0] and spoken[1] == "Ci ho ragionato. Affitta."
    assert shown[1]["problema"] == "Limite." and shown[-1]["analisi"] == "Costi."
    [file] = (tmp_path / "ragionamenti").iterdir()
    assert "Costi." in file.read_text(encoding="utf-8")

    # Poi se ne può parlare, con le cautele dovute a ciò che può aver letto
    assert guard.read_outside_text
    _ = [event async for event in brain.ask("Perché?")]
    [(past, _)] = talking.seen
    assert "Costi." in past[0][1]["content"]
    running.cancel()
    with suppress(asyncio.CancelledError):
        await running


async def test_too_many_questions_are_refused(tmp_path):
    [*_, reason] = Services(Settings(), Guard(), tmp_path).background_tools
    for _ in range(MAX_WAITING):
        await reason.call(QUESTION)
    with pytest.raises(ToolError, match="altre domande"):
        await reason.call(QUESTION)


# Notizie

FEED = """  <rss version="2.0"><channel><title>Giornale</title>
<item><title>Vecchia</title><link>https://a.it/1</link>
<pubDate>Wed, 23 Dec 2026 16:09:08 +0100</pubDate></item>
<item><title><![CDATA[Nuova &amp; bella]]></title><link>https://a.it/2</link>
<description>&lt;p&gt;Il   riassunto&lt;/p&gt;</description>
<pubDate>Fri, 25 Dec 2026 14:55:00 GMT</pubDate></item>
<item><title>Senza data</title></item>
</channel></rss>"""


@pytest.fixture
def serve(monkeypatch):
    real_client = httpx2.AsyncClient

    def answer(request):
        if request.url.host == "giu.it":
            return httpx2.Response(500)
        return httpx2.Response(200, text="<html>" if request.url.host == "rotto.it" else FEED)

    transport = httpx2.MockTransport(answer)
    monkeypatch.setattr(httpx2, "AsyncClient", lambda **_: real_client(transport=transport))


async def test_news_from_newest_even_if_a_feed_is_broken(serve):
    guard = Guard()
    news = News(["https://giu.it", "https://rotto.it", "https://a.it/rss"])
    found = json.loads(await news_tool(news, guard).call())
    assert [item["titolo"] for item in found] == ["Nuova & bella", "Vecchia", "Senza data"]
    assert found[0]["riassunto"] == "Il riassunto"
    assert guard.read_outside_text
    assert [source["url"] for source in guard.sources] == ["https://a.it/2", "https://a.it/1"]


async def test_no_news(serve):
    with pytest.raises(ToolError):
        await News(["https://giu.it"]).latest()


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("", Settings.news),
        ("no", ()),
        ("https://a.it, https://b.it", ("https://a.it", "https://b.it")),
    ],
)
def test_news_settings(monkeypatch, written, expected):
    monkeypatch.setenv("JARVIS_NEWS", written)
    assert Settings.from_env().news == expected
    monkeypatch.setenv("JARVIS_NEWS", "ansa")
    with pytest.raises(ConfigError):
        Settings.from_env()
