"""La configurazione guidata, con risposte scritte in anticipo e servizi finti."""

import plistlib
import sys
from pathlib import Path

import httpx2
import pytest
from dotenv import dotenv_values

from jarvis import telegram, wizard
from jarvis.config import ConfigError
from jarvis.telegram import Telegram
from jarvis.wizard import EnvFile

EXAMPLE = Path(__file__).parents[1] / ".env.example"


@pytest.fixture(autouse=True)
def no_phone(monkeypatch):
    """Il Tailscale di chi prova resta fuori."""
    monkeypatch.setattr(wizard, "phone_address", lambda: "")


@pytest.fixture
def env(tmp_path):
    (tmp_path / ".env.example").write_bytes(EXAMPLE.read_bytes())
    return EnvFile(tmp_path)


@pytest.fixture
def answers(monkeypatch):
    """Le risposte dell'utente, in ordine; le pagine aperte finiscono in answers.opened."""

    class Answers(list):
        opened = []

    written = Answers()
    written.opened = []
    monkeypatch.setattr("builtins.input", lambda _="": written.pop(0))
    monkeypatch.setattr(wizard, "getpass", lambda _="": written.pop(0))
    monkeypatch.setattr(wizard.webbrowser, "open", written.opened.append)
    return written


def saved(tmp_path):
    return dotenv_values(tmp_path / ".env")


def test_new_file_keeps_the_instructions(env, tmp_path):
    env.save(JARVIS_GROQ_KEY="gsk_a'b\\c")
    assert saved(tmp_path)["JARVIS_GROQ_KEY"] == "gsk_a'b\\c"
    assert "# Telegram, per parlare" in (tmp_path / ".env").read_text(encoding="utf-8")


def test_existing_file_keeps_the_rest(env, tmp_path):
    (tmp_path / ".env").write_text("JARVIS_CITY=Roma\nALTRO=1\n", encoding="utf-8")
    env.save(JARVIS_CITY="Padova")
    assert saved(tmp_path) == {"JARVIS_CITY": "Padova", "ALTRO": "1"}


def test_new_file_needs_a_key(env):
    assert not env.has_brain
    env.save(JARVIS_CITY="Roma")
    assert not env.has_brain
    env.save(JARVIS_GEMINI_KEY="x")
    assert env.has_brain


def test_identity_repeats_until_the_name_is_valid(env, answers, tmp_path):
    answers += ["Anna", "due parole", "Friday"]
    wizard.set_identity(env)
    assert not answers
    assert saved(tmp_path)["JARVIS_NAME"] == "Friday"
    assert saved(tmp_path)["JARVIS_USER_NAME"] == "Anna"


def test_models_reject_a_wrong_key_then_insist_on_one(env, answers, monkeypatch, tmp_path):
    def get(url, headers, timeout):
        valid = headers.get("Authorization") == "Bearer giusta"
        return httpx2.Response(200 if valid else 401)

    monkeypatch.setattr(wizard.httpx2, "get", get)
    answers += ["n", "n"]  # nessuna delle due: ricomincia
    answers += ["", "", "", "sbagliata", "s", "giusta", "n"]
    wizard.set_models(env)
    assert not answers
    assert saved(tmp_path)["JARVIS_GROQ_KEY"] == "giusta"
    assert answers.opened == ["https://console.groq.com/keys"]


@pytest.mark.parametrize("problem", [httpx2.ConnectError("x"), httpx2.Response(503)])
def test_key_not_checked_is_not_saved(problem, monkeypatch):
    def get(*_, **__):
        if isinstance(problem, Exception):
            raise problem
        return problem

    monkeypatch.setattr(wizard.httpx2, "get", get)
    with pytest.raises(ConfigError):
        wizard.check_key("Groq", "https://example.com", {})


def test_google_walks_through_the_console(env, answers, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(wizard.google, "connect_google", lambda s, d: asked.append(s))
    answers += [
        "s",
        *[""] * 12,
        "senza-dominio",
        "x",
        "s",
        "1-a.apps.googleusercontent.com",
        "GOCSPX-x",
    ]
    wizard.set_google(env, tmp_path)
    assert not answers
    assert len(answers.opened) == 6 and answers.opened[0].endswith("/projectcreate")
    assert asked[0].google_secret == "GOCSPX-x"
    assert saved(tmp_path)["JARVIS_GOOGLE_ID"] == "1-a.apps.googleusercontent.com"


def test_google_without_consent_saves_nothing(env, answers, monkeypatch, tmp_path):
    def refuse(*_):
        raise ConfigError("Nessun consenso ricevuto.")

    monkeypatch.setattr(wizard.google, "connect_google", refuse)
    answers += ["s", *[""] * 12, "1-a.apps.googleusercontent.com", "GOCSPX-x", "n"]
    wizard.set_google(env, tmp_path)
    assert not (tmp_path / ".env").exists()


def test_secret_ignores_a_paste_that_did_not_arrive(answers):
    answers += ["\x16", " chiave\r"]
    assert wizard.ask_secret("Chiave") == "chiave"


async def test_telegram_pairs_only_with_who_has_the_code(monkeypatch):
    bot = Telegram("1:x", None)
    updates, sent = [], []

    def service(request):
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "getMe":
            return httpx2.Response(200, json={"ok": True, "result": {"username": "mio_bot"}})
        if method == "getUpdates":
            found, updates[:] = list(updates), []
            return httpx2.Response(200, json={"ok": True, "result": found})
        sent.append(request.content.decode())
        return httpx2.Response(200, json={"ok": True, "result": {}})

    bot._client = httpx2.AsyncClient(base_url=telegram.API, transport=httpx2.MockTransport(service))
    link, code = await bot.invite()
    assert link == f"https://t.me/mio_bot?start={code}"

    def message(number, text, chat, kind="private"):
        written = {"text": text, "chat": {"id": chat, "type": kind}}
        return {"update_id": number, "message": written}

    updates += [
        message(1, "/start", 13),
        message(2, f"/start {code}", -5, "group"),
        message(3, f"/start {code}", 42),
    ]
    assert await bot.wait_for(code) == 42
    assert len(sent) == 1 and "chat_id=42" in sent[0]


def test_mac_shortcuts(tmp_path):
    root, home = tmp_path / "il mio jarvis", tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    root.mkdir()
    wizard.create_mac_shortcuts(root, home, desktop=True, startup=True)
    starter = (home / "Desktop" / "Jarvis.command").read_bytes()
    assert starter.startswith(b"#!/bin/bash\ncd '") and b"\r" not in starter
    agent = plistlib.loads((home / "Library" / "LaunchAgents" / "jarvis.avvio.plist").read_bytes())
    assert agent["ProgramArguments"][-1] == str(root / "data" / "Jarvis.command")


@pytest.mark.skipif(sys.platform != "win32", reason="collegamenti di Windows")
def test_windows_shortcut(tmp_path, monkeypatch):
    """Quello vero, ma in una cartella di prova invece che sulla scrivania."""
    root = tmp_path / "l'altro jarvis & co"
    root.mkdir()
    script = wizard.WINDOWS_SHORTCUTS.replace(
        "[Environment]::GetFolderPath($place)", "$env:JARVIS_ROOT"
    )
    check = "\n$again = $shell.CreateShortcut((Join-Path $env:JARVIS_ROOT 'Jarvis.lnk'))\n"
    check += "if ($again.WorkingDirectory -ne $env:JARVIS_ROOT) { exit 1 }\n"
    check += "if (-not $again.Arguments.EndsWith('-m jarvis || pause')) { exit 2 }\n"
    monkeypatch.setattr(wizard, "WINDOWS_SHORTCUTS", script + check)
    wizard.create_shortcuts(root, desktop=True, startup=False)
    assert (root / "Jarvis.lnk").exists()


def test_steps_report_problems_and_never_the_keys(env, monkeypatch):
    monkeypatch.setattr(wizard, "check_key", lambda *_: None)
    wrong = wizard.run_step("identita", {"user_name": "", "name": "due parole"}, env)
    assert not wrong["ok"] and "parola sola" in wrong["message"]
    assert not wizard.run_step("groq", {"key": ""}, env)["ok"]
    answer = wizard.run_step("groq", {"key": "gsk_segreta"}, env)
    assert answer["ok"] and answer["state"]["brain"] and answer["state"]["done"]["groq"]
    assert "gsk_segreta" not in str(answer)


def test_google_consent_can_be_renewed_without_the_secret(env, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(wizard.google, "connect_google", lambda s, d: asked.append(s))
    client = "1-a.apps.googleusercontent.com"
    with pytest.raises(ConfigError, match="secret"):
        wizard.save_google(env, tmp_path, client, "")
    wizard.save_google(env, tmp_path, client, "GOCSPX-x")
    wizard.save_google(env, tmp_path, client, "")
    assert [s.google_secret for s in asked] == ["GOCSPX-x", "GOCSPX-x"]


def test_phone_links_go_to_telegram(env, monkeypatch):
    address, sent = "https://jarvis.tail1234.ts.net", []

    async def send(self, text):
        sent.append(text)

    monkeypatch.setattr(Telegram, "send", send)
    monkeypatch.setattr(wizard, "connect_phone", lambda: address)
    assert not wizard.read_state(env)["done"]["telefono"]
    monkeypatch.setattr(wizard, "phone_address", lambda: address)
    answer = wizard.run_step("telefono", {}, env)  # senza Telegram bastano i codici
    assert answer["ok"] and not sent
    assert answer["state"]["done"]["telefono"]
    env.save(JARVIS_TELEGRAM_TOKEN="1:x", JARVIS_TELEGRAM_CHAT="42")
    assert "su Telegram" in wizard.run_step("telefono", {}, env)["message"]
    assert address in sent[0] and "com.tailscale.ipn" in sent[0] and "id1470499037" in sent[0]

    async def broken(self, text):
        raise wizard.TelegramError("giù")

    monkeypatch.setattr(Telegram, "send", broken)
    answer = wizard.run_step("telefono", {}, env)
    assert answer["ok"] and "non sono arrivati" in answer["message"]


def test_codes_are_squares_of_dots(env, monkeypatch):
    monkeypatch.setattr(wizard, "phone_address", lambda: "https://jarvis.tail1234.ts.net")
    for code in wizard.read_state(env)["phone"]["codes"]:
        assert {len(row) for row in code} == {len(code)} and set("".join(code)) == {"0", "1"}
        assert code[0].startswith("1111111")  # l'angolo che la fotocamera cerca
