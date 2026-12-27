"""Il pannello: una pagina web locale che mostra la conversazione e la comanda.

La pagina riceve gli eventi in streaming (Server-Sent Events) e manda le azioni con una POST.
Microfono, voce e modelli restano qui in Python: il browser è solo lo schermo.
"""

import asyncio
import gc
import json
import logging
import socket
import subprocess
import sys
import webbrowser
from collections import deque
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager, nullcontext, suppress
from datetime import date
from pathlib import Path
from typing import Any

import httpx2
import uvicorn
from starlette.applications import Starlette
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from jarvis.brain import Brain
from jarvis.config import DATA_DIR, ConfigError, Settings
from jarvis.places import user_location, windows_position
from jarvis.toolkit import ToolError
from jarvis.tools import fetch_weather, read_system_status

log = logging.getLogger(__name__)

HOST, PORT = "127.0.0.1", 8770  # solo da questo PC
WEB_DIR = Path(__file__).parent / "web"
EDGE = Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe")
EDGE_PROFILE = DATA_DIR / "edge"

MAX_TURNS = 50  # turni mostrati
MAX_QUESTION = 4000  # caratteri
MAX_PENDING = 1000  # eventi in attesa prima di considerare bloccata una pagina
LEVEL_INTERVAL = 1 / 30
SYSTEM_INTERVAL = 5
WEATHER_INTERVAL, WEATHER_RETRY = 30 * 60, 60
POSITION_INTERVAL, POSITION_RETRY = 30 * 60, 60
ASK_BROWSER = sys.platform != "win32"  # la posizione: Windows la dà senza chiedere

SECURITY_HEADERS = {
    "Cache-Control": "no-cache",
    # Di fuori ci sono solo i pezzi della mappa, e copertine e player di YouTube; data: è l'immagine
    # vuota che usa Leaflet
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; "
    "img-src 'self' data: https://tile.openstreetmap.org https://i.ytimg.com; "
    "frame-src https://www.youtube-nocookie.com",
    "Cross-Origin-Resource-Policy": "same-origin",
}

Page = asyncio.Queue[dict[str, Any] | None]  # eventi per una pagina aperta; None la scollega


def secured(app: ASGIApp) -> ASGIApp:
    """Aggiunge a ogni risposta le regole di sicurezza per il browser."""

    async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
        async def send_secured(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(SECURITY_HEADERS)
            await send(message)

        await app(scope, receive, send_secured)

    return wrapped


def _only_from_panel(app: ASGIApp, hosts: set[str]) -> ASGIApp:
    """Un sito qualsiasi può mandare richieste a localhost: accetta solo quelle del pannello."""

    async def guarded(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        same_origin = headers.get("origin") == f"http://{host}"
        if host not in hosts or (scope["method"] not in ("GET", "HEAD") and not same_origin):
            await PlainTextResponse("Vietato", 403)(scope, receive, send)
            return
        await app(scope, receive, send)

    return guarded


class PortBusy(ConfigError):
    """La porta è occupata, di solito da un altro Jarvis."""


class _Server(uvicorn.Server):
    def capture_signals(self):  # Ctrl+C lo gestisce già asyncio.Runner
        return nullcontext()


@asynccontextmanager
async def serve(app: ASGIApp, port: int) -> AsyncIterator[None]:
    """Tiene acceso un server, raggiungibile solo da questo PC."""
    try:
        listener = socket.create_server((HOST, port))
    except OSError as e:
        raise PortBusy(f"La porta {port} è occupata: forse Jarvis è già acceso.") from e
    server = _Server(
        uvicorn.Config(app, log_level="error", lifespan="off", timeout_graceful_shutdown=2)
    )
    serving = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        yield
    finally:
        server.should_exit = True
        await asyncio.gather(serving, return_exceptions=True)


class Panel:
    def __init__(self, brain: Brain, port: int = PORT, settings: Settings | None = None) -> None:
        self.talk_held = False  # il pulsante per parlare è premuto
        self.services: Any = None  # agenda, rubrica e appunti, per i riquadri che si toccano
        self._brain = brain
        self._settings = settings or Settings()
        self._port = port
        self.session: Any = None
        self._microphone: Any = None
        self._speaker: Any = None
        self._state = "starting"
        self._loaded = 0.0
        self._microphone_problem = ""
        self._backup = ""  # il modello di riserva che ha risposto per ultimo al posto del preferito
        self._turns: deque[dict[str, Any]] = deque(maxlen=MAX_TURNS)
        self._widgets: dict[str, dict[str, Any]] = {}
        self._pages: set[Page] = set()
        self._windows = 0  # pagine aperte su questo PC, senza contare il telefono
        self._orders: asyncio.Queue[str] = asyncio.Queue()  # close, restart o shutdown
        self._moved = asyncio.Event()
        user_location.changed = self._moved.set
        routes = [
            Route("/events", self.events),
            Route("/month", self._month),
            Route("/mail", self._mail),
            Route("/agenda", self._agenda),
            Route("/action", self._action, methods=["POST"]),
            Mount("/", StaticFiles(directory=WEB_DIR, html=True)),
        ]
        self._app = Starlette(routes=routes)
        self.app = _only_from_panel(secured(self._app), {f"{HOST}:{port}", f"localhost:{port}"})

    @asynccontextmanager
    async def open(self, window: bool = True) -> AsyncIterator["Panel"]:
        """Avvia il server e apre la finestra; all'uscita chiude tutto."""
        async with serve(self.app, self._port):
            updates = [
                asyncio.create_task(self._send_levels()),
                asyncio.create_task(self._update_system()),
                asyncio.create_task(self._update_weather()),
            ]
            if not ASK_BROWSER:
                updates.append(asyncio.create_task(self._update_position()))
            try:
                print(f"Pannello: {self._url}")
                if window:
                    await asyncio.to_thread(_open_window, self._url)
                yield self
            finally:
                for update in updates:
                    update.cancel()
                self.disconnect()
                await asyncio.gather(*updates, return_exceptions=True)

    @property
    def _url(self) -> str:
        return f"http://{HOST}:{self._port}"

    async def run_until_exit(self, work: Coroutine[Any, Any, None]) -> bool:
        """Esegue work finché dal pannello non si spegne; restituisce se poi va riavviato.

        Con close si ferma solo work: il pannello resta, in attesa di essere riacceso.
        """
        working = asyncio.create_task(work)
        ordered = asyncio.create_task(self._orders.get())
        try:
            await asyncio.wait({working, ordered}, return_when=asyncio.FIRST_COMPLETED)
            if working.done():
                await working  # se è fallito, l'errore prosegue
                return False
        finally:
            working.cancel()
            ordered.cancel()
            await asyncio.gather(working, ordered, return_exceptions=True)
        order = ordered.result()
        if order == "close":
            del working, work  # tengono in vita i modelli, e quindi la memoria della GPU
            self._detach()
        while order == "close":
            order = await self._orders.get()
        return order == "restart"

    def disconnect(self) -> None:
        """Scollega le pagine aperte, che altrimenti terrebbero acceso il server."""
        for page in self._pages:
            _disconnect(page)

    def loaded(self, share: float) -> None:
        """Aggiunge una quota al caricamento, che va da 0 a 1."""
        self._loaded = min(1.0, self._loaded + share)
        self._send(self._snapshot())

    def attach(self, session: Any, microphone: Any, speaker: Any) -> None:
        """Da qui in poi Jarvis è pronto e il pannello lo può comandare."""
        self.session, self._microphone, self._speaker = session, microphone, speaker
        self._state = "idle"
        self._send(self._snapshot())

    def _detach(self) -> None:
        """Il contrario di attach: Jarvis è spento, resta solo la schermata."""
        self.session = self._microphone = self._speaker = None
        self.talk_held = False
        self._microphone_problem = ""
        self._state = "off"
        gc.collect()
        self._send(self._snapshot())

    @property
    def watched(self) -> bool:
        """C'è almeno una pagina aperta su questo PC."""
        return self._windows > 0

    @property
    def not_ready(self) -> str:
        """Perché non si può ancora parlare con Jarvis."""
        return "Jarvis è spento" if self._state == "off" else "Jarvis si sta ancora accendendo"

    def emit(self, event: dict[str, Any]) -> None:
        """Riceve gli eventi della conversazione, li ricorda e li inoltra alle pagine aperte."""
        match event:
            case {"type": "state", "state": state}:
                self._state = state
            case {"type": "microphone", "problem": problem}:
                self._microphone_problem = problem
            case {"type": "user", "text": text}:
                self._turns.append(
                    {
                        "user": text,
                        "text": "",
                        "tools": [],
                        "sources": [],
                        "error": "",
                        "model": None,
                    }
                )
            case {"type": "text", "text": text} if self._turns:
                self._turns[-1]["text"] += text
            case {"type": "tool", "name": name} if self._turns:
                self._turns[-1]["tools"].append(name)
            case {"type": "sources", "pages": pages} if self._turns:
                self._turns[-1]["sources"] = pages
            case {"type": "error", "text": text} if self._turns:
                self._turns[-1]["error"] = text
            case {"type": "done", "model": model} if self._turns:
                self._turns[-1]["model"] = model
        self._send(event)
        # I comandi istantanei non passano da un modello
        if event["type"] == "done" and event["model"] in self._brain.models:
            backup = "" if event["model"] == self._brain.models[0] else event["model"]
            if backup != self._backup:
                self._backup = backup
                self._send({"type": "backup", "model": backup})

    def show(self, name: str, data: dict[str, Any]) -> None:
        """Aggiorna un riquadro."""
        self._widgets[name] = data
        self._send({"type": "widget", "name": name, "data": data})

    def _snapshot(self) -> dict[str, Any]:
        return {
            "type": "snapshot",
            "name": self._settings.name,
            "color": self._settings.color,
            "layout": self._settings.widgets,
            "ask_position": ASK_BROWSER,
            "state": self._state,
            "loaded": self._loaded,
            "microphone": self._microphone_problem,
            "models": self._brain.models,
            "backup": self._backup,
            "muted": bool(self.session and self.session.muted),
            "hands_free": bool(self.session and self.session.hands_free),
            "turns": list(self._turns),
            "widgets": self._widgets,
        }

    def _send(self, event: dict[str, Any]) -> None:
        for page in self._pages:
            if page.qsize() >= MAX_PENDING:
                _disconnect(page)  # si ricollegherà da sola, ripartendo dallo snapshot
            else:
                page.put_nowait(event)

    async def events(self, request: Request) -> Response:
        async def stream() -> AsyncGenerator[str]:
            page: Page = asyncio.Queue()
            page.put_nowait(self._snapshot())
            on_this_pc = request.app is self._app  # e non dal telefono
            self._pages.add(page)
            self._windows += on_this_pc
            try:
                while (event := await page.get()) is not None:
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            finally:
                self._pages.discard(page)
                if on_this_pc:
                    self._windows -= 1
                    # Chi teneva premuto il pulsante potrebbe essere sparito
                    self.talk_held = False

        return StreamingResponse(stream(), media_type="text/event-stream")

    async def _month(self, request: Request) -> Response:
        """Gli impegni di un mese, come 2026-12."""
        try:
            first = date.fromisoformat(f"{request.query_params.get('month', '')}-01")
        except ValueError:
            return PlainTextResponse("Mese non valido", 400)
        if self.services is None:
            return PlainTextResponse(self.not_ready, 409)
        return JSONResponse(await self.services.month(first))

    async def _mail(self, request: Request) -> Response:
        """Le ultime email o quelle che contengono cerca; con uid una sola, o il suo riassunto."""
        services, query = self.services, request.query_params
        if services is None:
            return PlainTextResponse(self.not_ready, 409)
        if (uid := query.get("uid")) is None:
            return await self._answer(lambda: services.mail_list(query.get("cerca", "")[:200]))
        if not uid.isdecimal():
            return PlainTextResponse("Email non valida", 400)
        read = services.mail_summary if "riassunto" in query else services.mail_message
        return await self._answer(lambda: read(int(uid)))

    async def _agenda(self, request: Request) -> Response:
        return await self._answer(lambda: self.services.agenda_ahead())

    async def _answer(self, read: Callable[[], Awaitable[Any]]) -> Response:
        if self.services is None:
            return PlainTextResponse(self.not_ready, 409)
        try:
            return JSONResponse(await read())
        except ToolError as e:
            return PlainTextResponse(str(e), 409)

    async def _action(self, request: Request) -> Response:
        try:
            action = await request.json()
        except ValueError:
            return PlainTextResponse("JSON non valido", 400)
        # Queste solo da qui, non dal telefono, e anche mentre Jarvis si accende
        match action:
            case {"action": "close" | "restart" | "shutdown" as order}:
                self._orders.put_nowait(order)
            case {"action": "google"} if self.services:  # il consenso si dà nel browser di qui
                self.services.reconnect_google()
            case {"action": "windows", "do": "open", "card": str(card)} if self.services:
                if not self.services.windows.open_card(card):
                    return PlainTextResponse("Qui non c'è ancora niente da mostrare", 409)
            case {"action": "windows", "do": str(what), "id": int(window)} if self.services:
                n = action.get("n")
                if not await self.services.windows.act(what, window, n if type(n) is int else None):
                    return PlainTextResponse("Questa finestra non c'è più", 409)
            case {"action": "window"}:
                if not self._windows:
                    await asyncio.to_thread(_open_window, self._url)
            case {"action": "message", "uid": int(uid)} if self.services:
                return await self._do(self.services.show_message(uid))
            case {"action": "route", "to": str(place)} if self.services and place.strip():
                return await self._do(self.services.routes.show_to(place[:300]))
            case {
                "action": "add_event",
                "title": str(title),
                "start": str(start),
                "minutes": int(minutes),
                "place": str(place),
            } if self.services and 5 <= minutes <= 24 * 60:
                work = self.services.add_event(title[:200], start, minutes, place[:200])
                return await self._do(work)
            case {"action": "delete_event", "id": str(identifier)} if self.services and identifier:
                return await self._do(self.services.delete_event(identifier))
            case _:
                return await self.perform(action)
        return Response(status_code=204)

    async def _do(self, work: Awaitable[None]) -> Response:
        try:
            await work
        except ToolError as e:
            return PlainTextResponse(str(e), 409)
        return Response(status_code=204)

    async def perform(self, action: Any, from_phone: bool = False) -> Response:
        match action:
            case {
                "action": "position",
                "latitude": int() | float() as latitude,
                "longitude": int() | float() as longitude,
            } if abs(latitude) <= 90 and abs(longitude) <= 180:
                await user_location.move(latitude, longitude, from_phone)
                return Response(status_code=204)
        if self.session is None:
            return PlainTextResponse(self.not_ready, 409)
        match action:
            case {
                "action": "discard",
                "kind": "note" | "reminder" | "route" as kind,
                "entry": str(entry),
            } if self.services:
                if not self.services.discard(kind, entry):
                    return PlainTextResponse("Questa voce non c'è più", 409)
            case {"action": "ask", "text": str(text)} if 0 < len(text.strip()) <= MAX_QUESTION:
                await self.session.ask(text.strip())
            case {"action": "talk", "held": bool(held)}:
                self.talk_held = held
            case {"action": "mute", "muted": bool(muted)}:
                self.session.mute(muted)
                self._send(self._snapshot())
            case {"action": "listen", "enabled": bool(enabled)}:
                self.session.listen(enabled)
                self._send(self._snapshot())
            case {"action": "model", "model": str(model)} if model in self._brain.models:
                self._brain.prefer(model)
                self._backup = ""
                self._send(self._snapshot())
            case {"action": "stop"}:
                await self.session.stop()
            case {"action": "reset"}:
                await self.session.reset()
                self._turns.clear()
                self._send(self._snapshot())
            case _:
                return PlainTextResponse("Azione non valida", 400)
        return Response(status_code=204)

    async def _send_levels(self) -> None:
        """Il volume di chi sta parlando, per animare il reattore."""
        while True:
            await asyncio.sleep(LEVEL_INTERVAL)
            source = {"listening": self._microphone, "speaking": self._speaker}.get(self._state)
            if self._pages and source:
                self._send({"type": "level", "level": round(source.level, 4)})

    async def _update_system(self) -> None:
        while True:
            if self._pages:
                await self._update_widget("system", lambda: asyncio.to_thread(read_system_status))
            await asyncio.sleep(SYSTEM_INTERVAL if self._pages else 1)

    async def _update_position(self) -> None:
        while True:
            try:
                await user_location.move(*await windows_position())
                wait = POSITION_INTERVAL
            except Exception as e:  # all'accensione la rete può non esserci ancora
                log.warning("Windows non dà la posizione: %r", e)
                wait = POSITION_RETRY
            await asyncio.sleep(wait)

    async def _update_weather(self) -> None:
        async def read() -> dict[str, Any] | None:
            place = await user_location.current()
            return await fetch_weather(place) if place else None

        while True:
            self._moved.clear()
            updated = await self._update_widget("weather", read)
            with suppress(TimeoutError):  # subito se la posizione cambia
                async with asyncio.timeout(WEATHER_INTERVAL if updated else WEATHER_RETRY):
                    await self._moved.wait()

    async def _update_widget(self, name: str, read: Callable[[], Awaitable[dict | None]]) -> bool:
        """Un riquadro che non si aggiorna non deve fermare Jarvis: resta il dato di prima."""
        try:
            data = await read()
        except Exception as e:
            log.warning("Riquadro %s non aggiornato: %s", name, e)
            return False
        if data is None:  # non c'è ancora niente da mostrare
            return False
        self.show(name, data)
        return True


def _disconnect(page: Page) -> None:
    while not page.empty():
        page.get_nowait()
    page.put_nowait(None)


async def reopen_window(port: int = PORT) -> bool:
    """Chiede al Jarvis già acceso di mostrare la finestra; False se non risponde."""
    url = f"http://{HOST}:{port}"
    try:
        async with httpx2.AsyncClient(headers={"Origin": url}) as client:
            response = await client.post(f"{url}/action", json={"action": "window"})
    except httpx2.HTTPError:
        return False
    return response.status_code == 204


def _open_window(url: str) -> None:
    """Con Edge, a schermo intero e senza barre; se manca, nel browser predefinito.

    Il profilo è a parte perché un Edge già aperto ignorerebbe --start-fullscreen.
    """
    try:
        subprocess.Popen(
            [
                EDGE,
                f"--app={url}",
                "--start-fullscreen",
                "--autoplay-policy=no-user-gesture-required",  # i video chiesti a voce
                f"--user-data-dir={EDGE_PROFILE}",
                "--no-first-run",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        webbrowser.open(url)
