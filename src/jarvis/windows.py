"""Finestre mobili del pannello: le ricerche dentro un sito, e le schede di Jarvis come la posta.

Quasi nessun sito si lascia mostrare dentro un'altra pagina: qui si vedono i risultati, trovati con
la ricerca di Groq. Fa eccezione YouTube, che ha un player fatto apposta e non chiede chiavi.
Quali finestre sono aperte, e in che ordine, lo si sa qui; dove sono sullo schermo, solo la pagina.
"""

import asyncio
import re
import webbrowser
from collections.abc import Callable
from typing import Annotated, Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2
from pydantic import Field

from jarvis.config import Settings
from jarvis.guard import Guard
from jarvis.places import HTTP_TIMEOUT, USER_AGENT
from jarvis.search import can_search, find_pages
from jarvis.toolkit import Tool, ToolError, tool

MAX_WINDOWS = 6  # poi si chiude quella più indietro
MAX_RESULTS = 8
YOUTUBE = "youtube.com"
OEMBED_URL = "https://www.youtube.com/oembed"  # titolo e canale di un video: https://oembed.com
DOMAIN = re.compile(r"([a-z0-9-]+\.)+[a-z]{2,}")

# Le schede: il titolo, e gli altri modi di chiamarle a voce
CARDS = {
    "posta": ("Posta", {"mail", "email", "postaelettronica"}),
    "agenda": ("Agenda", {"impegni"}),
    "calendario": ("Calendario", set()),
    "telefono": ("Telefono", {"mappa", "mappatelefono", "mappadeltelefono"}),
    "percorso": ("Percorso", {"mappa", "strada"}),
}

Result = dict[str, str]


def _host(url: str) -> str:
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return ""
    return host.removeprefix("www.") if parts.scheme in ("http", "https") else ""


def _belongs(url: str, site: str) -> bool:
    host = _host(url)
    return host == site or host.endswith(f".{site}")


def _video_id(url: str) -> str:
    """Il video di un indirizzo di YouTube, vuoto se è un'altra pagina."""
    parts = urlsplit(url)
    found = parse_qs(parts.query).get("v", [""])[0] if parts.path == "/watch" else ""
    return found if re.fullmatch(r"[\w-]{11}", found) else ""


async def _videos(pages: list[dict[str, str]]) -> list[Result]:
    """Solo i video che esistono e si possono vedere fuori da YouTube."""
    ids = list(dict.fromkeys(filter(None, (_video_id(page["url"]) for page in pages))))

    async with httpx2.AsyncClient(
        timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT}
    ) as client:

        async def describe(video: str) -> Result | None:
            url = f"https://www.youtube.com/watch?v={video}"
            try:
                response = await client.get(OEMBED_URL, params={"url": url, "format": "json"})
                response.raise_for_status()
                about = response.json()
                return {
                    "titolo": about["title"],
                    "da": about["author_name"],
                    "url": url,
                    "video": video,
                }
            except (httpx2.HTTPError, ValueError, KeyError):
                return None

        found = await asyncio.gather(*map(describe, ids[:MAX_RESULTS]))
    return [video for video in found if video]


class Windows:
    def __init__(self, settings: Settings, guard: Guard) -> None:
        self._settings, self._guard = settings, guard
        self._last_id = 0
        self.entries: list[dict[str, Any]] = []  # l'ultima è quella davanti
        self.changed: Callable[[], None] = lambda: None
        # Per ogni scheda che si può aprire, il suo sito: vuoto se non ne ha, None se ora non c'è
        self.cards: dict[str, Callable[[], str | None]] = {}
        self.on_screen: Callable[[], bool] = lambda: False  # c'è un pannello aperto su questo PC

    # Cosa si può fare con una finestra: dal pannello con il mouse, o a voce

    async def act(self, what: str, window: int, n: int | None = None) -> bool:
        """front, close, go o pick, che sceglie il risultato n; False se non c'è più."""
        entry = next((entry for entry in self.entries if entry["id"] == window), None)
        if entry is None:
            return False
        match what:
            case "front":
                self.entries.remove(entry)
                self.entries.append(entry)
            case "close":
                self.entries.remove(entry)
            case "go" if entry["url"]:
                url = entry["url"]
                if playing := entry.get("aperto"):
                    entry["aperto"] = ""  # continua nel browser
                    url = f"https://www.youtube.com/watch?v={playing}"
                await asyncio.to_thread(webbrowser.open, url)
            case "pick" if n is not None and 0 <= n < len(entry.get("risultati", [])):
                result = entry["risultati"][n]
                if "video" in result:
                    entry["aperto"] = result["video"]
                else:
                    await asyncio.to_thread(webbrowser.open, result["url"])
            case _:
                return False
        self.changed()
        return True

    def _add(self, entry: dict[str, Any]) -> dict[str, Any]:
        self._last_id += 1
        entry = {"id": self._last_id, **entry}
        self.entries = [*self.entries, entry][-MAX_WINDOWS:]
        self.changed()
        return entry

    def available(self, card: str) -> bool:
        return card in self.cards and self.cards[card]() is not None

    def open_card(self, card: str) -> bool:
        """Apre una scheda, o la porta davanti; False se ora non c'è niente da mostrare."""
        if not self.available(card):
            return False
        url = self.cards[card]()
        if entry := next((entry for entry in self.entries if entry["tipo"] == card), None):
            entry["url"] = url
            self.entries = [*(e for e in self.entries if e is not entry), entry]
            self.changed()
        else:
            self._add({"tipo": card, "sito": CARDS[card][0], "url": url})
        return True

    def close_card(self, card: str) -> None:
        kept = [entry for entry in self.entries if entry["tipo"] != card]
        if len(kept) < len(self.entries):
            self.entries = kept
            self.changed()

    async def close_all(self) -> None:
        self.entries.clear()
        self.changed()

    def named(self, name: str) -> int | None:
        """La finestra più avanti di un sito o di una scheda, come "youtube" o "posta"."""
        said = name.replace(" ", "").lower()
        for entry in reversed(self.entries):
            if said in CARDS.get(entry["tipo"], ("", set()))[1]:
                return entry["id"]
            site = entry["sito"].lower()
            if said in (site.replace(".", ""), site, site.split(".")[0]):
                return entry["id"]
        return None

    def card_named(self, name: str) -> str | None:
        """La scheda che si può aprire con quel nome."""
        said = name.replace(" ", "").lower()
        for card, (title, others) in CARDS.items():
            if (said == title.lower() or said in others) and self.available(card):
                return card
        return None

    # Ricerca

    async def _search(self, site: str, query: str) -> tuple[list[Result], str]:
        """I risultati e, se non ce ne sono, perché."""
        if not can_search(self._settings):
            return [], "Per vedere qui i risultati serve la chiave di Groq."
        where = f"{YOUTUBE}/watch" if site == YOUTUBE else site
        pages = await find_pages(self._settings, f"site:{where} {query}")
        if pages is None:
            return [], "La ricerca non è disponibile in questo momento."
        pages = [page for page in pages if _belongs(page["url"], site)]
        if site == YOUTUBE:
            found = await _videos(pages)
        else:
            found = [{"titolo": page["title"], "da": "", "url": page["url"]} for page in pages]
        return found[:MAX_RESULTS], "" if found else "Qui non ho trovato niente da mostrare."

    def tool(self) -> Tool:
        @tool
        async def search_site(
            site: Annotated[
                str, Field(description="Dominio del sito, per esempio youtube.com o amazon.it")
            ],
            query: Annotated[str, Field(min_length=2, max_length=200, description="Cosa cercare")],
            url: Annotated[
                str,
                Field(
                    description="Dove porta il tasto del sito: la sua pagina dei risultati, come "
                    "https://www.amazon.it/s?k=cuffie. Vuoto per YouTube, o se non sai com'è fatta"
                ),
            ] = "",
        ) -> str:
            """Cerca dentro un sito e mostra i risultati in una finestra sullo schermo del PC.

            Usalo quando l'utente chiede di aprire un sito e cercarci qualcosa, o vuole un video.
            Dalla finestra può aprire il sito vero. Per rispondere a una domanda usa search_web.
            """
            site = site.strip().lower().removeprefix("www.")
            if not DOMAIN.fullmatch(site):
                raise ToolError(f"{site} non è il dominio di un sito")
            if not self._guard.allows_site(site):
                raise ToolError(
                    "Bloccato per sicurezza: dopo aver letto testi scritti da altri si aprono solo "
                    "siti che l'utente ha appena nominato. Se serve, chiediglielo"
                )
            if site == YOUTUBE:
                url = f"https://www.youtube.com/results?{urlencode({'search_query': query})}"
            elif not _belongs(url, site):
                url = f"https://{site}"

            if self._guard.from_phone:
                found, problem = await self._search(site, query)
                if not found:
                    raise ToolError(problem)
                self._guard.sources += [{"title": r["titolo"], "url": r["url"]} for r in found]
                return f"Trovati {len(found)} risultati: l'utente ne vede già i link."
            if not self.on_screen():
                if not await asyncio.to_thread(webbrowser.open, url):
                    raise ToolError("Il browser non si è aperto")
                return "Aperto nel browser, perché il pannello è chiuso."

            # Subito, vuota: i risultati arrivano un attimo dopo
            entry = {
                "tipo": "ricerca",
                "sito": "YouTube" if site == YOUTUBE else site,
                "titolo": query,
                "url": url,
                "risultati": [],
                "aperto": "",  # il video che si sta guardando
                "nota": "Cerco…",
            }
            entry = self._add(entry)
            found, problem = [], "Ricerca interrotta."
            try:
                found, problem = await self._search(site, query)
            finally:  # anche se l'utente ha interrotto Jarvis
                entry["risultati"], entry["nota"] = found, problem
                self.changed()
            if not found:
                return f"Finestra aperta, ma senza risultati: {problem} C'è il tasto per il sito."
            # Senza i titoli, che sono testi scritti da altri: li vede l'utente
            return (
                f"Finestra aperta con {len(found)} risultati, che l'utente sta già vedendo: dillo "
                "in poche parole. Può sceglierne uno dicendo per esempio «apri il secondo»."
            )

        return search_site
