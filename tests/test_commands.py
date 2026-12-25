"""Comandi istantanei e controllo del PC, con un computer finto."""

from datetime import datetime

import pytest

from jarvis import commands as commands_module
from jarvis import pc
from jarvis.brain import INSTANT, Brain, TextDelta, TurnDone
from jarvis.commands import Commands
from jarvis.guard import Guard
from jarvis.pc import App, Window, find_app
from jarvis.toolkit import ToolError

APPS = [
    App("Google Chrome", "Chrome"),
    App("GitHub Desktop", "GitHub"),
    App("Visual Studio Code", "Code"),
    App("Spotify", "Spotify"),
    App("Blocco note", "Notepad"),
]


class FakeComputer(pc.Computer):
    def __init__(self):
        super().__init__()
        self.done, self.open_windows = [], []

    def find(self, name, exact=False):
        return find_app(name, APPS, exact)

    def open(self, app):
        self.done.append(("open", app.name))

    def windows(self, name):
        return [w for w in self.open_windows if w.belongs_to(name)]

    def close(self, windows):
        self.done.append(("close", [w.title for w in windows]))

    def press(self, key, times=1):
        self.done.append((key, times))

    def lock(self):
        self.done.append("lock")

    def shut_down(self, restart=False):
        self.done.append("restart" if restart else "off")

    def cancel_shutdown(self):
        return False


@pytest.fixture
def computer():
    return FakeComputer()


@pytest.fixture
def commands(computer, tmp_path):
    return Commands(
        Guard(), computer, tmp_path / "comandi.txt", now=lambda: datetime(2026, 12, 25, 18, 5)
    )


@pytest.mark.parametrize(
    ("said", "answer"),
    [
        ("Che ore sono?", "Sono le 18:05."),
        ("Jarvis, che giorno è oggi?", "Oggi è venerdì 25 dicembre 2026."),
        ("Annulla lo spegnimento", "Non c'è nessuno spegnimento da annullare."),
    ],
)
async def test_questions_with_an_immediate_answer(commands, said, answer):
    assert await commands(said) == answer


@pytest.mark.parametrize(
    ("said", "done"),
    [
        ("Alza il volume.", (pc.VOLUME_UP, 5)),
        ("Abbassa un po' il volume, per favore", (pc.VOLUME_DOWN, 5)),
        ("Metti in pausa la musica", (pc.PLAY_PAUSE, 1)),
        ("Pausa", (pc.PLAY_PAUSE, 1)),
        ("Prossima canzone", (pc.NEXT, 1)),
        ("Canzone successiva", (pc.NEXT, 1)),
        ("Salta questa canzone", (pc.NEXT, 1)),
        ("Il brano precedente", (pc.PREVIOUS, 1)),
        ("Blocca il PC", "lock"),
        ("Apri Chrome", ("open", "Google Chrome")),
        ("Ok Jarvis, avvia Spotify grazie", ("open", "Spotify")),
    ],
)
async def test_actions(commands, computer, said, done):
    assert await commands(said)
    assert computer.done == [done]


async def test_volume_can_be_set(commands, computer):
    await commands("Metti il volume al 30%")
    assert computer.done == [(pc.VOLUME_DOWN, 50), (pc.VOLUME_UP, 15)]


@pytest.mark.parametrize(
    "said",
    [
        "Che ore sono a Tokyo?",
        "Alza il volume e dimmi che tempo fa",
        "Apri YouTube",  # è un sito
        "Apri Google",  # il sito, non Chrome
        "Apri il desktop",
        "Canzone",
        "Volume 300",
        "Chiudi la porta",
        "Sì",
        "No",
        "",
    ],
)
async def test_everything_else_goes_to_the_model(commands, computer, said):
    assert await commands(said) is None
    assert computer.done == []


async def test_closing_waits_for_a_yes(commands, computer):
    computer.open_windows = [
        Window(1, "Documento1 - Word", "WINWORD"),
        Window(2, "Posta - Outlook", "OUTLOOK"),
    ]
    assert await commands("Chiudi Word") == "Chiudo word, confermi?"
    assert computer.done == []
    assert await commands("Sì, grazie") == "Fatto."
    assert computer.done == [("close", ["Documento1 - Word"])]
    assert await commands("Sì") is None  # vale una volta sola


@pytest.mark.parametrize("reply", ["No", "No, lascia stare", "Che tempo fa?"])
async def test_only_a_yes_turns_the_pc_off(commands, computer, reply):
    assert "confermi" in await commands("Spegni il PC")
    await commands(reply)
    await commands("Sì")
    assert computer.done == []


async def test_a_late_yes_does_not_count(commands, computer, monkeypatch):
    await commands("Riavvia il computer")
    monkeypatch.setattr(commands_module, "CONFIRM_SECONDS", -1)
    assert await commands("Sì") is None
    assert computer.done == []


async def test_custom_commands(commands, computer, monkeypatch):
    opened = []
    monkeypatch.setattr(commands_module.webbrowser, "open", opened.append)
    commands._file.write_text(
        "# un commento = apri Spotify\n"
        "Modalità lavoro = apri https://example.com/?a=1;b=2; apri Spotify; volume 20; "
        "di: Buon lavoro\n"
        "sbagliato = fai il caffè\n",
        encoding="utf-8",
    )
    assert await commands("Modalità lavoro!") == "Apro Spotify. Buon lavoro"
    assert opened == ["https://example.com/?a=1;b=2"]
    assert computer.done[0] == ("open", "Spotify")
    assert "non capisco «fai il caffè»" in await commands("sbagliato")


async def test_the_model_can_only_propose(commands, computer):
    tools = {tool.name: tool for tool in commands.tools()}
    assert "confermi?" in await tools["control_pc"].call('{"action": "spegni"}')
    assert computer.done == []
    await commands("Sì, procedi")
    assert computer.done == ["off"]
    with pytest.raises(ToolError, match="finestre"):
        await tools["close_app"].call('{"name": "Paint"}')


async def test_an_email_cannot_use_the_pc(commands, computer):
    tools = {tool.name: tool for tool in commands.tools()}
    commands._guard.read_outside_text = True
    commands._guard.new_request("Leggimi la posta")
    for name, arguments in (
        ("open_app", '{"name": "Spotify"}'),
        ("close_app", '{"name": "Spotify"}'),
        ("control_pc", '{"action": "spegni"}'),
        ("control_pc", '{"action": "blocca"}'),
    ):
        with pytest.raises(ToolError, match="sicurezza"):
            await tools[name].call(arguments)
    commands._guard.new_request("Apri Spotify e poi dimmi le novità")
    assert "Avviato" in await tools["open_app"].call('{"name": "spotify"}')


@pytest.mark.parametrize(
    ("name", "found"),
    [
        ("visual studio", "Visual Studio Code"),
        ("spotifi", "Spotify"),
        ("blocco note", "Blocco note"),
        ("photoshop", None),
    ],
)
def test_the_model_may_be_less_precise(name, found):
    app = find_app(name, APPS)
    assert (app and app.name) == found


@pytest.mark.parametrize(
    ("title", "process", "name", "belongs"),
    [
        ("YouTube - Google Chrome", "chrome", "chrome", True),
        ("Ricette con Word - Google Chrome", "chrome", "word", False),
        ("Calcolatrice", "ApplicationFrameHost", "calcolatrice", True),
        ("Spotify Premium", "Spotify", "spotify", True),
    ],
)
def test_windows_are_recognised(title, process, name, belongs):
    assert Window(1, title, process).belongs_to(name) is belongs


async def test_the_brain_answers_without_a_model_and_remembers(commands):
    class Model:
        async def run(self, model, past, turn, context):
            self.past = past
            yield TurnDone(model, 1, 1)

    model = Model()
    brain = Brain({"m": model}, shortcut=commands)
    events = [e async for e in brain.ask("Che ore sono?")]
    assert events == [TextDelta("Sono le 18:05."), TurnDone(INSTANT, 0, 0)]
    assert [e async for e in brain.ask("E a Tokyo?")] == [TurnDone("m", 1, 1)]
    assert [m["content"] for m in model.past[0]] == ["Che ore sono?", "Sono le 18:05."]
