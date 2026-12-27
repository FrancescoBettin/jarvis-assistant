"""Jarvis su Telegram: messaggi e vocali, da ovunque, solo dalla chat dell'utente.

Il PC chiede a Telegram se c'è posta (long polling): non serve aprire porte verso internet.
"""

import asyncio
import logging
import secrets
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

import httpx2
import numpy as np
from pydantic import Field

from jarvis.audio_format import decode_audio, encode_voice
from jarvis.phone_position import Fix, read_fix
from jarvis.speech import SentenceSplitter
from jarvis.toolkit import Tool, ToolError, tool

log = logging.getLogger(__name__)

API = "https://api.telegram.org"
POLL_SECONDS = 25
MAX_LENGTH = 4000  # Telegram ne accetta 4096
MAX_VOICE_SECONDS = 300
RETRY_SECONDS = 5

# Risponde a un testo con la risposta e, a parte, gli indirizzi delle fonti
Answer = Callable[[str], Awaitable[tuple[str, str]]]


class TelegramError(Exception):
    """Senza l'indirizzo della richiesta, che contiene il token."""

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class Telegram:
    def __init__(self, token: str, chat_id: int | None) -> None:
        self._token = token
        self._chat_id = chat_id
        self.located: Callable[[Fix], Awaitable[None]] | None = None  # posizione condivisa
        self._client = httpx2.AsyncClient(base_url=API, timeout=POLL_SECONDS + 15)

    @property
    def paired(self) -> bool:
        return self._chat_id is not None

    async def close(self) -> None:
        await self._client.aclose()

    async def _call(self, method: str, files: dict | None = None, **params: Any) -> Any:
        try:
            response = await self._client.post(
                f"/bot{self._token}/{method}", data=params, files=files
            )
            answer = response.json()
        except (httpx2.HTTPError, ValueError) as e:
            raise TelegramError(f"Telegram non raggiungibile ({type(e).__name__})") from None
        if not answer.get("ok"):
            raise TelegramError(str(answer.get("description")), response.status_code)
        return answer["result"]

    async def invite(self) -> tuple[str, str]:
        """Il link per presentarsi al bot, e il codice che contiene.

        Chiunque può scrivere al bot, solo l'utente lo conosce.
        """
        name, code = (await self._call("getMe"))["username"], secrets.token_urlsafe(12)
        return f"https://t.me/{name}?start={code}", code

    async def wait_for(self, code: str) -> int:
        """La chat da cui arriva il codice."""
        offset = 0
        while True:
            updates = await self._call("getUpdates", offset=offset, timeout=POLL_SECONDS)
            for update in updates:
                offset = update["update_id"] + 1
                message = update.get("message") or {}
                chat = message.get("chat") or {}
                if message.get("text") == f"/start {code}" and chat.get("type") == "private":
                    await self._call("getUpdates", offset=offset, timeout=0)  # letto
                    await self._call("sendMessage", chat_id=chat["id"], text="Eccomi, ti vedo.")
                    return chat["id"]

    async def send(self, text: str) -> None:
        """Manda un messaggio all'utente."""
        for start in range(0, len(text), MAX_LENGTH):
            await self._call(
                "sendMessage", chat_id=self._chat_id, text=text[start : start + MAX_LENGTH]
            )

    async def run(
        self, answer: Answer, stt: Any, tts: Any, report: Callable[[str], None] = lambda _: None
    ) -> None:
        """Risponde ai messaggi finché non viene fermato.

        report riceve il problema in corso, vuoto quando il collegamento funziona.
        """
        offset = 0
        greeted = False
        while True:
            try:
                if not greeted:
                    print(f"Telegram: collegato come @{(await self._call('getMe'))['username']}")
                    greeted = True
                updates = await self._call(
                    "getUpdates",
                    offset=offset,
                    timeout=POLL_SECONDS,
                    allowed_updates='["message", "edited_message"]',
                )
                report("")
                for update in updates:
                    offset = update["update_id"] + 1  # letto, anche se poi qualcosa va storto
                    if moved := update.get("edited_message"):
                        await self._follow(moved)
                    else:
                        await self._receive(update.get("message") or {}, answer, stt, tts)
            except TelegramError as e:
                if e.status in (401, 404):
                    print("Telegram: token non valido, controlla JARVIS_TELEGRAM_TOKEN.")
                    report("token non valido")
                    return
                log.error("Telegram: %s", e)
                report(str(e))
                await asyncio.sleep(RETRY_SECONDS)
            except Exception:
                log.exception("Errore con un messaggio di Telegram")
                await asyncio.sleep(RETRY_SECONDS)

    async def _follow(self, message: dict[str, Any]) -> bool:
        """La posizione in tempo reale: arriva in un messaggio, che poi cambia a ogni spostamento.

        Restituisce se la sta seguendo. Gli altri messaggi corretti si ignorano.
        """
        chat = message.get("chat", {})
        if chat.get("type") != "private" or chat["id"] != self._chat_id:
            return False
        if self.located is None or "location" not in message or "venue" in message:
            return False
        fix = read_fix(message)
        await self.located(fix)
        return bool(fix.until)

    async def _receive(
        self,
        message: dict[str, Any],
        answer: Answer,
        stt: Any,
        tts: Any,
    ) -> None:
        chat = message.get("chat", {})
        if chat.get("type") != "private":
            return
        if self._chat_id is None:
            line = f"JARVIS_TELEGRAM_CHAT={chat['id']}"
            print(f"Telegram: per collegare questa chat scrivi {line} nel file .env e riavvia.")
            await self._call(
                "sendMessage",
                chat_id=chat["id"],
                text=f"Per collegarmi scrivi {line} nel file .env e riavvia Jarvis.",
            )
            return
        if chat["id"] != self._chat_id:
            return
        if "location" in message:
            # Un punto fermo può essere un posto qualsiasi: conta solo quella in tempo reale
            live = "live_period" in message["location"] and await self._follow(message)
            await self.send(
                "Ti seguo: chiedimi quando vuoi dov'è il telefono."
                if live
                else "Per seguirti mi serve la posizione in tempo reale, non un punto fermo."
            )
            return
        text, voice = message.get("text", ""), message.get("voice")
        if voice:
            if voice["duration"] > MAX_VOICE_SECONDS:
                await self.send("Il vocale è troppo lungo: riesco ad ascoltarne cinque minuti.")
                return
            audio = await asyncio.to_thread(decode_audio, await self._download(voice["file_id"]))
            text = await asyncio.to_thread(stt.transcribe, audio)
            if not text:
                await self.send("Non ho capito il vocale, riprova.")
                return
            await self.send(f"🎙️ {text}")
        if not text:
            await self.send("Per ora capisco messaggi scritti e vocali.")
            return
        if text == "/start":
            await self.send("Eccomi. Scrivimi o mandami un vocale.")
            return
        await self._call("sendChatAction", chat_id=self._chat_id, action="typing")
        reply, links = await answer(text)
        await self.send(f"{reply}\n\n{links}".strip())
        if voice:
            spoken = await asyncio.to_thread(_speak, tts, reply)
            await self._call(
                "sendVoice",
                files={"voice": ("jarvis.ogg", spoken, "audio/ogg")},
                chat_id=self._chat_id,
            )

    async def _download(self, file_id: str) -> bytes:
        path = (await self._call("getFile", file_id=file_id))["file_path"]
        try:
            response = await self._client.get(f"/file/bot{self._token}/{path}")
        except httpx2.HTTPError as e:
            raise TelegramError(f"Vocale non scaricato ({type(e).__name__})") from None
        if response.status_code != 200:
            raise TelegramError("Vocale non scaricato", response.status_code)
        return response.content


def telegram_tool(telegram: Telegram) -> Tool:
    @tool
    async def send_to_telegram(
        text: Annotated[str, Field(min_length=1, description="Il testo completo da inviare")],
    ) -> str:
        """Manda un testo sul Telegram dell'utente, e solo a lui.

        Usalo quando chiede di ricevere qualcosa sul telefono o su Telegram.
        """
        try:
            await telegram.send(text)
        except TelegramError as e:
            raise ToolError(f"Messaggio non inviato: {e}") from e
        return "Inviato."

    return send_to_telegram


def _speak(tts: Any, text: str) -> bytes:
    splitter = SentenceSplitter()
    pieces = [*splitter.push(text), *splitter.flush()]
    return encode_voice(np.concatenate([tts.synthesize(piece) for piece in pieces]))
