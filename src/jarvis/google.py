"""Collegamento all'account Google dell'utente, con il suo consenso dato nel browser (OAuth).

Si fa una volta sola, con `jarvis --google`. Il permesso resta in data/.
https://developers.google.com/identity/protocols/oauth2/native-app
"""

import base64
import hashlib
import json
import secrets
import time
import webbrowser
from collections.abc import Callable
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2

from jarvis.config import DATA_DIR, ConfigError, Settings
from jarvis.toolkit import ToolError

CONSENT_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CONTACTS_SCOPE = "https://www.googleapis.com/auth/contacts.readonly"
# Leggere e scrivere impegni, solo sui calendari dell'utente
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events.owned"
SCOPES = (CONTACTS_SCOPE, CALENDAR_SCOPE)
FILE = "google.json"
CONSENT_TIMEOUT = 5 * 60
HTTP_TIMEOUT = 15.0
CONNECT = "premi Ricollega nel pannello, o esegui uv run jarvis --google"


class GoogleAccount:
    def __init__(self, client_id: str, secret: str, folder: Path = DATA_DIR) -> None:
        self._client_id, self._secret = client_id, secret
        self._file = folder / FILE
        self._token, self._expires = "", 0.0

    def _kept(self) -> dict[str, str]:
        try:
            kept = json.loads(self._file.read_text(encoding="utf-8"))
            return kept if "refresh_token" in kept else {}
        except (OSError, ValueError, TypeError):
            return {}

    @property
    def expires(self) -> datetime | None:
        """Quando servirà un nuovo consenso; None se Google non lo ha detto."""
        written = self._kept().get("expires")
        return datetime.fromisoformat(written) if written else None

    def allows(self, scope: str) -> bool:
        # I primi collegamenti non dicevano i permessi: c'era solo quello per la rubrica
        return scope in self._kept().get("scope", CONTACTS_SCOPE).split()

    def refresh(self) -> None:
        """Dopo un nuovo consenso, il permesso di prima non vale più."""
        self._token, self._expires = "", 0.0

    async def token(self, client: httpx2.AsyncClient, scope: str) -> str:
        """Il permesso temporaneo da allegare alle richieste, rinnovato quando scade."""
        if not (kept := self._kept()):
            raise ToolError(f"Account Google da collegare: {CONNECT}")
        if not self.allows(scope):
            raise ToolError(f"A Google manca un permesso: {CONNECT}")
        if time.monotonic() < self._expires:
            return self._token
        response = await client.post(
            TOKEN_URL,
            data={
                "client_id": self._client_id,
                "client_secret": self._secret,
                "refresh_token": kept["refresh_token"],
                "grant_type": "refresh_token",
            },
        )
        if response.status_code in (400, 401):  # scaduto o revocato
            raise ToolError(f"Collegamento a Google scaduto: {CONNECT}")
        response.raise_for_status()
        answer = response.json()
        self._token = answer["access_token"]
        self._expires = time.monotonic() + answer["expires_in"] - 60
        return self._token


def connect_google(
    settings: Settings, folder: Path = DATA_DIR, stopped: Callable[[], bool] = lambda: False
) -> None:
    """Chiede il consenso nel browser e conserva il permesso.

    stopped dice se smettere di aspettare.
    """
    if not (settings.google_id and settings.google_secret):
        raise ConfigError(
            "Prima compila JARVIS_GOOGLE_ID e JARVIS_GOOGLE_SECRET nel file .env: "
            "nel README c'è come ottenerli."
        )
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    with HTTPServer(("127.0.0.1", 0), _Landing) as server:
        address = f"http://127.0.0.1:{server.server_port}"
        consent = {
            "client_id": settings.google_id,
            "redirect_uri": address,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "state": state,
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent",  # altrimenti la seconda volta non dà un permesso duraturo
        }
        url = f"{CONSENT_URL}?{urlencode(consent)}"
        print(f"Dai il consenso nel browser. Se non si apre, vai su:\n{url}")
        webbrowser.open(url)
        code = _wait_for_code(server, state, stopped)
    try:
        response = httpx2.post(
            TOKEN_URL,
            data={
                "client_id": settings.google_id,
                "client_secret": settings.google_secret,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": address,
                "grant_type": "authorization_code",
            },
            timeout=HTTP_TIMEOUT,
        )
        answer = response.json()
    except (httpx2.HTTPError, ValueError) as e:
        raise ConfigError(f"Google non raggiungibile ({type(e).__name__}).") from None
    if "refresh_token" not in answer:
        reason = answer.get("error_description") or answer.get("error") or response.status_code
        raise ConfigError(f"Google ha rifiutato il collegamento: {reason}")
    if missing := set(SCOPES) - set(answer.get("scope", "").split()):
        what = "la rubrica" if CONTACTS_SCOPE in missing else "il calendario"
        raise ConfigError(f"Manca il permesso per {what}: riprova e spunta tutte le caselle.")
    folder.mkdir(exist_ok=True)
    kept = {"refresh_token": answer["refresh_token"], "scope": answer["scope"]}
    if seconds := answer.get("refresh_token_expires_in"):
        expires = datetime.now() + timedelta(seconds=seconds)
        kept["expires"] = expires.isoformat(timespec="minutes")
    (folder / FILE).write_text(json.dumps(kept), encoding="utf-8")


class _Landing(BaseHTTPRequestHandler):
    """La pagina su cui Google rimanda il browser dopo il consenso."""

    def do_GET(self) -> None:
        answer = {name: values[0] for name, values in parse_qs(urlsplit(self.path).query).items()}
        if "state" in answer:  # e non, per esempio, la richiesta dell'icona
            self.server.answer = answer
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Puoi chiudere questa pagina e tornare a Jarvis.")

    def log_message(self, *_) -> None:  # stamperebbe il codice nel terminale
        pass


def _wait_for_code(server: HTTPServer, state: str, stopped: Callable[[], bool]) -> str:
    server.answer, server.timeout = None, 1
    deadline = time.monotonic() + CONSENT_TIMEOUT
    while server.answer is None:
        if stopped() or time.monotonic() > deadline:
            raise ConfigError("Nessun consenso ricevuto: riprova.")
        server.handle_request()
    if not secrets.compare_digest(server.answer["state"].encode(), state.encode()):
        raise ConfigError("La risposta non viene dalla richiesta di Jarvis: riprova.")
    if "code" not in server.answer:
        raise ConfigError(f"Consenso non dato ({server.answer.get('error', 'motivo ignoto')}).")
    return server.answer["code"]
