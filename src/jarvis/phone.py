"""Jarvis sul telefono: la stessa conversazione del PC, con microfono e voce del telefono.

Ci si arriva solo da Tailscale, la rete privata tra i dispositivi dell'utente, che inoltra qui le
richieste in https e dice chi le manda. Il server resta in ascolto solo su questo PC.
"""

import asyncio
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import av
import numpy as np
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from jarvis.audio_format import decode_audio, encode_voice
from jarvis.config import ConfigError
from jarvis.panel import MAX_QUESTION, WEB_DIR, Panel, secured
from jarvis.speech import VOICE_RATE

PORT = 8771
MAX_RECORDING = 3_000_000  # byte: un minuto ne occupa meno di uno
CONSENT_WAIT = 5 * 60
TAILSCALE = shutil.which("tailscale") or (
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    if sys.platform == "darwin"
    else "C:/Program Files/Tailscale/tailscale.exe"
)


def tailscale_installed() -> bool:
    return Path(TAILSCALE).exists()


def read_account() -> tuple[str, str]:
    """L'account Tailscale di questo PC e il suo nome nella rete."""
    try:
        done = subprocess.run(
            [TAILSCALE, "status", "--json"], capture_output=True, timeout=10, check=True
        )
        status = json.loads(done.stdout)
        me = status["Self"]
        login = status["User"][str(me["UserID"])]["LoginName"]
        host = me["DNSName"].rstrip(".").lower()
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as e:
        raise ConfigError("Tailscale non è collegato: aprilo e accedi.") from e
    if not login or not host:
        raise ConfigError("Tailscale non è collegato: aprilo e accedi.")
    return login, host


def phone_address() -> str:
    """L'indirizzo a cui il telefono trova Jarvis; vuoto se non è ancora pubblicato."""
    if not tailscale_installed():
        return ""
    try:
        done = subprocess.run(
            [TAILSCALE, "serve", "status", "--json"], capture_output=True, timeout=10, check=True
        )
        for site, served in (json.loads(done.stdout).get("Web") or {}).items():
            host, _, port = site.rpartition(":")
            proxy = served["Handlers"].get("/", {}).get("Proxy", "")
            if port == "443" and proxy.endswith(f":{PORT}"):
                return f"https://{host}"
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, AttributeError):
        pass
    return ""


def connect_phone() -> str:
    """Pubblica Jarvis nella rete privata, una volta per tutte. Restituisce l'indirizzo.

    Se l'https è da attivare Tailscale scrive il link per farlo e aspetta: lo si apre nel browser.
    """
    if not tailscale_installed():
        raise ConfigError("Prima installa Tailscale su questo computer")
    read_account()  # dice se manca l'accesso
    process = subprocess.Popen(
        [TAILSCALE, "serve", "--bg", str(PORT)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
    )
    limit = threading.Timer(CONSENT_WAIT, process.kill)
    limit.start()
    try:
        with process:
            for line in process.stdout:
                print(line.rstrip())
                if link := re.search(r"https://login\.tailscale\.com/\S+", line):
                    webbrowser.open(link[0])
    finally:
        limit.cancel()
    if address := phone_address():
        return address
    raise ConfigError(
        "Tailscale non ha pubblicato Jarvis: nella sua console, alla voce DNS, attiva MagicDNS e "
        "i certificati HTTPS, poi riprova"
    )


class PhoneSpeaker:
    """La voce mandata al telefono: si comporta come Speaker, ma l'audio parte in rete.

    Il telefono non dice quando ha finito di parlare: lo si calcola dalla durata.
    """

    def __init__(self, muted: bool) -> None:
        self.muted = muted
        self._pieces: asyncio.Queue[np.ndarray | None] = asyncio.Queue()
        self._ends = 0.0

    @property
    def speaking(self) -> bool:
        return time.monotonic() < self._ends

    def play(self, samples: np.ndarray) -> None:
        if len(samples):
            self._ends = max(self._ends, time.monotonic()) + len(samples) / VOICE_RATE
            self._pieces.put_nowait(samples)

    def stop(self) -> None:
        """Un pezzo vuoto dice al telefono di tacere."""
        if self.speaking:
            self._ends = 0.0
            self._pieces.put_nowait(np.zeros(0, np.float32))

    async def wait_done(self) -> None:
        while self.speaking:
            await asyncio.sleep(max(0.01, self._ends - time.monotonic()))

    def close(self) -> None:
        self.stop()  # se la risposta è stata interrotta
        self._pieces.put_nowait(None)

    async def stream(self) -> AsyncGenerator[bytes]:
        """I pezzi, ciascuno preceduto dalla sua lunghezza in quattro byte."""
        while (samples := await self._pieces.get()) is not None:
            data = await asyncio.to_thread(encode_voice, samples) if len(samples) else b""
            yield len(data).to_bytes(4) + data


class Phone:
    def __init__(self, panel: Panel) -> None:
        self._panel = panel
        self._account: tuple[str, str] | None = None
        routes = [
            Route("/", self._page),
            Route("/events", panel.events),
            Route("/ask", self._ask, methods=["POST"]),
            Route("/action", self._action, methods=["POST"]),
            Mount("/", StaticFiles(directory=WEB_DIR)),
        ]
        self.app = self._only_the_user(secured(Starlette(routes=routes)))

    def _only_the_user(self, app: ASGIApp) -> ASGIApp:
        """Fa passare solo l'account Tailscale di questo PC, e solo dalla pagina di Jarvis."""

        async def guarded(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await app(scope, receive, send)
                return
            try:
                self._account = self._account or await asyncio.to_thread(read_account)
            except ConfigError as e:
                await PlainTextResponse(str(e), 503)(scope, receive, send)
                return
            login, host = self._account
            headers = Headers(scope=scope)
            reading = scope["method"] in ("GET", "HEAD")
            if (
                headers.get("host") != host
                or headers.get("tailscale-user-login") != login
                or not (reading or headers.get("origin") == f"https://{host}")
            ):
                await PlainTextResponse("Vietato", 403)(scope, receive, send)
                return
            await app(scope, receive, send)

        return guarded

    async def _page(self, _: Request) -> Response:
        return FileResponse(WEB_DIR / "phone.html")

    async def _ask(self, request: Request) -> Response:
        """Una domanda, scritta o registrata. La risposta è la voce, man mano che è pronta."""
        session = self._panel.session
        if session is None:
            return PlainTextResponse(self._panel.not_ready, 409)
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_RECORDING:
                return PlainTextResponse("Messaggio troppo lungo", 413)
        speaker = PhoneSpeaker(muted=request.query_params.get("voice") == "0")
        if request.headers.get("content-type", "").startswith("audio/"):
            try:
                audio = await asyncio.to_thread(decode_audio, bytes(body))
            except (av.FFmpegError, IndexError):
                return PlainTextResponse("Registrazione illeggibile", 400)
            reply = await session.hear(audio, speaker)
        else:
            text = body.decode(errors="replace").strip()
            if not 0 < len(text) <= MAX_QUESTION:
                return PlainTextResponse("Domanda non valida", 400)
            reply = await session.ask(text, speaker)
        # Se il telefono perde la linea la risposta va avanti: la ritrova nella conversazione
        reply.add_done_callback(lambda _: speaker.close())
        return StreamingResponse(speaker.stream(), media_type="application/octet-stream")

    async def _action(self, request: Request) -> Response:
        """Dal telefono si comanda la conversazione, non il microfono e le casse del PC."""
        try:
            action: Any = await request.json()
        except ValueError:
            return PlainTextResponse("JSON non valido", 400)
        match action:
            case {"action": "position" | "stop" | "reset"}:
                return await self._panel.perform(action, from_phone=True)
        return PlainTextResponse("Azione non valida", 400)
