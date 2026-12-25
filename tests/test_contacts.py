"""Rubrica Google e compleanni, con Google finto."""

import json
import threading
from datetime import date, datetime
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

from jarvis import google
from jarvis.agenda import agenda_tool
from jarvis.config import ConfigError, Settings
from jarvis.contacts import Contacts, _grouped, contact_tools
from jarvis.google import CONTACTS_SCOPE, SCOPES, GoogleAccount, connect_google
from jarvis.guard import Guard
from jarvis.toolkit import ToolError

ANNA = {
    "names": [{"displayName": "Anna Rossi"}],
    "nicknames": [{"value": "Nina"}],
    "phoneNumbers": [{"value": "+39 3471234567"}, {"value": "347 123 4567"}],
    "emailAddresses": [{"value": "anna@example.com"}],
    "birthdays": [{"text": "boh"}, {"date": {"year": 1990, "month": 1, "day": 3}}],
}
NICOLO = {
    "names": [{"displayName": "Nicolò Bianchi"}],
    "birthdays": [{"date": {"month": 2, "day": 29}}],
}
NAMELESS = {"phoneNumbers": [{"value": "1"}]}
SETTINGS = Settings(google_id="id", google_secret="segreto")


@pytest.fixture
def serve(monkeypatch, tmp_path):
    """La rubrica, divisa in due pagine."""
    real_client = httpx2.AsyncClient

    def install(token_status=200, status=200, connected=True):
        requests = []

        def answer(request):
            requests.append(request)
            if request.url.host == "oauth2.googleapis.com":
                return httpx2.Response(token_status, json={"access_token": "t", "expires_in": 3600})
            assert request.headers["Authorization"] == "Bearer t"
            if "pageToken" in request.url.params:
                return httpx2.Response(status, json={"connections": [NICOLO, NAMELESS]})
            return httpx2.Response(status, json={"connections": [ANNA], "nextPageToken": "2"})

        transport = httpx2.MockTransport(answer)
        monkeypatch.setattr(httpx2, "AsyncClient", lambda **_: real_client(transport=transport))
        if connected:
            (tmp_path / "google.json").write_text('{"refresh_token": "r"}')
        return Contacts(GoogleAccount("id", "segreto", tmp_path)), requests

    return install


async def test_find_contact(serve):
    contacts, requests = serve()
    [find, _] = contact_tools(contacts)
    assert json.loads(await find.call('{"name": "nina rossi"}')) == [
        {
            "nome": "Anna Rossi",
            "soprannome": "Nina",
            "telefoni": ["347 123 4567"],
            "email": ["anna@example.com"],
            "compleanno": "03/01/1990",
        }
    ]
    assert json.loads(await find.call('{"name": "nicolo"}'))[0]["compleanno"] == "29/02"
    assert "Nessun contatto" in await find.call('{"name": "Zeno"}')
    assert len(requests) == 3  # un permesso e due pagine, una volta sola


async def test_birthdays_across_new_year(serve):
    contacts, _ = serve()
    found = await contacts.birthdays(date(2026, 12, 25), 80)
    assert found == [
        {"data": "2027-01-03", "giorno": "domenica", "nome": "Anna Rossi", "compie": 37},
        {"data": "2027-02-28", "giorno": "domenica", "nome": "Nicolò Bianchi"},  # non bisestile
    ]
    assert [b["data"] for b in await contacts.birthdays(date(2028, 2, 1), 40)] == ["2028-02-29"]
    assert len(await contacts.birthdays(date(2027, 1, 3), 1)) == 1
    assert await contacts.birthdays(date(2027, 1, 2), 1) == []


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ({"connected": False}, "--google"),
        ({"token_status": 400}, "scaduto"),
        ({"status": 403}, "People API"),
        ({"status": 500}, "non raggiungibili"),
    ],
)
async def test_problems_are_explained(serve, answers, message):
    contacts, _ = serve(**answers)
    with pytest.raises(ToolError, match=message):
        await contacts.all()


async def test_agenda_includes_birthdays_but_survives_without(serve):
    async def events(first, days):
        return [{"titolo": "Riunione"}]

    asked = '{"first_day": "2027-01-01", "days": 7}'
    contacts, _ = serve()
    agenda = SimpleNamespace(events=events)
    assert "Anna Rossi" in await agenda_tool(agenda, Guard(), contacts).call(asked)
    contacts, _ = serve(token_status=400)
    assert json.loads(await agenda_tool(agenda, Guard(), contacts).call(asked)) == [
        {"titolo": "Riunione"}
    ]


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("+393471234567", "347 123 4567"),
        ("049/8123456", "049 812 3456"),
        ("+44 20 7946 0958", "+442 079 460 958"),
        ("112", "112"),
    ],
)
def test_phone_numbers_are_read_in_groups(written, spoken):
    assert _grouped(written) == spoken


# Collegamento


@pytest.fixture
def consent(monkeypatch):
    """Un browser che dà il consenso, o che risponde con altri valori."""

    def install(token, **answer):
        exchanged = []

        def visit(url):
            asked = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
            assert asked["scope"].split() == [*SCOPES] and asked["code_challenge_method"] == "S256"
            back = {"state": asked["state"], "code": "c", **answer}

            def browser():
                httpx2.get(f"{asked['redirect_uri']}/favicon.ico")
                httpx2.get(asked["redirect_uri"], params={k: v for k, v in back.items() if v})

            threading.Thread(target=browser).start()

        def post(url, data, timeout):
            exchanged.append(data)
            return httpx2.Response(200, json=token)

        monkeypatch.setattr(google.webbrowser, "open", visit)
        monkeypatch.setattr(google.httpx2, "post", post)
        return exchanged

    return install


def test_connecting_keeps_the_permission(consent, tmp_path):
    granted = {"refresh_token": "r", "scope": " ".join(SCOPES)}
    exchanged = consent({**granted, "refresh_token_expires_in": 7 * 24 * 3600})
    connect_google(SETTINGS, tmp_path)
    account = GoogleAccount("id", "segreto", tmp_path)
    assert all(account.allows(scope) for scope in SCOPES)
    assert 6 <= (account.expires - datetime.now()).days <= 7
    assert exchanged[0]["code"] == "c" and len(exchanged[0]["code_verifier"]) >= 43


@pytest.mark.parametrize(
    ("token", "answer", "message"),
    [
        ({}, {"state": "altro"}, "non viene"),
        ({}, {"code": "", "error": "access_denied"}, "access_denied"),
        ({"error": "invalid_client"}, {}, "invalid_client"),
        ({"refresh_token": "r", "scope": CONTACTS_SCOPE}, {}, "calendario"),
    ],
)
def test_refused_connections(consent, tmp_path, token, answer, message):
    consent(token, **answer)
    with pytest.raises(ConfigError, match=message):
        connect_google(SETTINGS, tmp_path)
    assert not (tmp_path / "google.json").exists()


def test_waiting_for_the_consent_can_be_stopped(monkeypatch, tmp_path):
    monkeypatch.setattr(google.webbrowser, "open", lambda url: None)
    with pytest.raises(ConfigError, match="Nessun consenso"):
        connect_google(SETTINGS, tmp_path, stopped=lambda: True)


def test_connecting_needs_the_client(tmp_path):
    with pytest.raises(ConfigError, match="JARVIS_GOOGLE_ID"):
        connect_google(Settings(), tmp_path)
    assert "segreto" not in repr(SETTINGS)
