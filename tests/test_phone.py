"""Il telefono: chi può entrare, e il percorso della voce."""

import asyncio
import json
import subprocess
import sys
from types import SimpleNamespace

import httpx2
import numpy as np
import pytest

from jarvis import phone as phone_module
from jarvis.audio_format import decode_audio, encode_voice
from jarvis.brain import TextDelta, TurnDone
from jarvis.config import ConfigError
from jarvis.panel import WEB_DIR, Panel
from jarvis.phone import Phone, PhoneSpeaker, connect_phone, phone_address, read_account
from jarvis.places import UserLocation
from jarvis.speech import VOICE_RATE
from jarvis.voice import VoiceSession

HOST = "jarvis.tail1234.ts.net"
ME = {"Host": HOST, "Origin": f"https://{HOST}", "Tailscale-User-Login": "io@example.com"}


class FakeBrain:
    models = ("a",)

    def __init__(self):
        self.asked = []

    async def ask(self, text, from_phone=False):
        self.asked.append(text)
        yield TextDelta("Prima frase. Seconda frase.")
        yield TurnDone("a", 1, 1)

    async def reset(self):
        pass


class FakePc:
    """Microfono e casse del PC."""

    level, speaking = 0.0, False

    def __init__(self):
        self.played = []

    def play(self, samples):
        self.played.append(samples)

    def stop(self):
        pass

    async def wait_done(self):
        pass


@pytest.fixture
def jarvis(monkeypatch):
    monkeypatch.setattr(phone_module, "read_account", lambda: ("io@example.com", HOST))
    brain, pc = FakeBrain(), FakePc()
    speech = SimpleNamespace(
        seconds=0.1,
        transcribe=lambda audio, expected=None: "dal telefono" if len(audio) else "",
    )
    speech.synthesize = lambda text: np.full(int(VOICE_RATE * speech.seconds), 0.1, np.float32)
    panel = Panel(brain)
    session = VoiceSession(brain, speech, speech, pc, pc, lambda: False, panel.emit)
    panel.attach(session, pc, pc)
    return SimpleNamespace(panel=panel, session=session, brain=brain, pc=pc, speech=speech)


@pytest.fixture
async def client(jarvis):
    transport = httpx2.ASGITransport(Phone(jarvis.panel).app)
    async with httpx2.AsyncClient(
        transport=transport, base_url=f"https://{HOST}", headers=ME
    ) as client:
        yield client


def split(body):
    pieces = []
    while body:
        size = int.from_bytes(body[:4])
        pieces.append(body[4 : 4 + size])
        body = body[4 + size :]
    return pieces


@pytest.mark.parametrize(
    "headers",
    [
        {"Tailscale-User-Login": "altri@example.com"},
        {"Tailscale-User-Login": ""},
        {"Host": "example.com"},
        {"Host": "127.0.0.1:8771"},
    ],
)
async def test_only_the_users_account_gets_in(client, jarvis, headers):
    for path in ("/", "/events", "/phone.js"):
        assert (await client.get(path, headers=headers)).status_code == 403
    assert (await client.post("/ask", content="ciao", headers=headers)).status_code == 403
    assert jarvis.brain.asked == []


async def test_other_sites_cannot_ask(client, jarvis):
    for origin in ("https://example.com", "null", f"http://{HOST}"):
        answer = await client.post("/ask", content="ciao", headers={"Origin": origin})
        assert answer.status_code == 403
    assert jarvis.brain.asked == []


async def test_page_is_served_with_its_files(client):
    page = await client.get("/")
    assert "phone.js" in page.text and "default-src 'self'" in str(page.headers)
    manifest = (await client.get("/manifest.json")).json()
    worker = (await client.get("/sw.js")).text
    needed = [icon["src"] for icon in manifest["icons"]]
    needed += [path.name for path in WEB_DIR.glob("*") if f'"{path.name}"' in worker]
    assert "phone.css" in needed
    for name in needed:
        assert (await client.get(f"/{name}")).status_code == 200, name


async def test_a_recording_is_answered_on_the_phone_only(client, jarvis):
    recording = encode_voice(np.full(VOICE_RATE, 0.1, np.float32))
    answer = await client.post("/ask", content=recording, headers={"Content-Type": "audio/ogg"})
    pieces = split(answer.content)
    assert len(pieces) == 2
    assert len(decode_audio(pieces[0])) == pytest.approx(1600, abs=400)
    assert jarvis.brain.asked == ["dal telefono"]
    assert jarvis.pc.played == []
    turn = jarvis.panel._snapshot()["turns"][0]  # la conversazione è la stessa del PC
    assert (turn["user"], turn["text"]) == ("dal telefono", "Prima frase. Seconda frase.")


async def test_the_brain_knows_who_is_asking_from_the_phone(client, jarvis, monkeypatch):
    origins = []

    async def ask(text, from_phone=False):
        origins.append(from_phone)
        yield TextDelta("ok")

    monkeypatch.setattr(jarvis.brain, "ask", ask)
    await client.post("/ask", content="ciao")
    await (await jarvis.session.ask("ciao"))
    assert origins == [True, False]


async def test_a_muted_phone_gets_no_voice(client, jarvis):
    assert (await client.post("/ask?voice=0", content="ciao")).content == b""
    assert jarvis.brain.asked == ["ciao"]
    jarvis.session.mute(True)  # la voce del PC è spenta, quella del telefono no
    assert len(split((await client.post("/ask", content="ciao")).content)) == 2


async def test_interrupting_silences_the_phone(client, jarvis):
    jarvis.speech.seconds = 30
    asking = asyncio.create_task(client.post("/ask", content="ciao"))
    async with asyncio.timeout(5):
        while not (jarvis.session._output is not jarvis.pc and jarvis.session._output.speaking):
            await asyncio.sleep(0.01)
        assert (await client.post("/action", json={"action": "stop"})).status_code == 204
        pieces = split((await asking).content)
    assert pieces[-1] == b""
    assert jarvis.panel._state == "idle"


async def test_a_finished_answer_is_not_cut():
    speaker = PhoneSpeaker(muted=False)
    speaker.play(np.zeros(VOICE_RATE // 20, np.float32))
    await speaker.wait_done()
    speaker.close()
    assert len([piece async for piece in speaker.stream()]) == 1


@pytest.mark.parametrize(
    ("content", "kind", "status"),
    [
        (b"  ", "text/plain", 400),
        (b"x" * 5000, "text/plain", 400),
        (b"non e' audio", "audio/webm", 400),
        (b"", "audio/webm", 400),
        (b"x" * 3_000_001, "audio/webm", 413),
    ],
)
async def test_bad_questions_are_refused(client, jarvis, content, kind, status):
    answer = await client.post("/ask", content=content, headers={"Content-Type": kind})
    assert answer.status_code == status
    assert jarvis.brain.asked == []


async def test_the_phone_cannot_use_the_pc_microphone(client, jarvis):
    for action in ({"action": "talk", "held": True}, {"action": "listen", "enabled": True}, []):
        assert (await client.post("/action", json=action)).status_code == 400
    assert not jarvis.panel.talk_held


async def test_not_ready_yet(client, jarvis):
    jarvis.panel.session = None
    assert (await client.post("/ask", content="ciao")).status_code == 409


async def test_the_phone_position_wins_over_the_pc(monkeypatch):
    async def name(*_):
        return "Qui"

    monkeypatch.setattr("jarvis.places._place_name", name)
    location = UserLocation()
    assert await location.move(45.4, 11.9)
    assert await location.move(41.9, 12.5, from_phone=True)
    assert not await location.move(45.4, 11.9)
    assert (await location.current()).latitude == 41.9


def test_account_comes_from_tailscale(monkeypatch):
    status = {
        "Self": {"UserID": 7, "DNSName": "Jarvis.tail1234.ts.net."},
        "User": {"7": {"LoginName": "io@example.com"}},
    }

    def answer(output):
        run = lambda *_, **__: SimpleNamespace(stdout=output, returncode=0)  # noqa: E731
        monkeypatch.setattr(subprocess, "run", run)

    answer(json.dumps(status))
    assert read_account() == ("io@example.com", HOST)
    for broken in ("", "{}", json.dumps(status | {"User": None})):
        answer(broken)
        with pytest.raises(ConfigError):
            read_account()


def test_phone_address_comes_from_what_is_published(monkeypatch):
    def answer(web):
        done = SimpleNamespace(stdout=json.dumps({"Web": web}))
        monkeypatch.setattr(subprocess, "run", lambda *_, **__: done)

    monkeypatch.setattr(phone_module, "tailscale_installed", lambda: True)
    answer({f"{HOST}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8771"}}}})
    assert phone_address() == f"https://{HOST}"
    for other in (
        None,
        {f"{HOST}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}},
        {f"{HOST}:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8771"}}}},
        {f"{HOST}:443": {}},
    ):
        answer(other)
        assert phone_address() == ""
    monkeypatch.setattr(phone_module, "tailscale_installed", lambda: False)
    assert phone_address() == ""


def test_connecting_opens_the_consent_page(monkeypatch):
    opened = []
    script = "print('Serve is not enabled.\\n  https://login.tailscale.com/f/serve?node=x\\n')"
    popen = subprocess.Popen
    fake = lambda _, **options: popen([sys.executable, "-c", script], **options)  # noqa: E731
    monkeypatch.setattr(subprocess, "Popen", fake)
    monkeypatch.setattr(phone_module, "tailscale_installed", lambda: True)
    monkeypatch.setattr(phone_module, "read_account", lambda: ("io@example.com", HOST))
    monkeypatch.setattr(phone_module.webbrowser, "open", opened.append)
    monkeypatch.setattr(phone_module, "phone_address", lambda: f"https://{HOST}")
    assert connect_phone() == f"https://{HOST}"
    assert opened == ["https://login.tailscale.com/f/serve?node=x"]
    monkeypatch.setattr(phone_module, "phone_address", lambda: "")  # consenso non dato
    with pytest.raises(ConfigError, match="HTTPS"):
        connect_phone()
    monkeypatch.setattr(phone_module, "tailscale_installed", lambda: False)
    with pytest.raises(ConfigError, match="installa"):
        connect_phone()
