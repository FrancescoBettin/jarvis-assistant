"""Gli avvisi che Jarvis dà da solo: impegni in arrivo, compleanni, Google da ricollegare."""

import json
import logging
import math
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

from jarvis.agenda import Agenda
from jarvis.contacts import Contacts
from jarvis.google import GoogleAccount
from jarvis.toolkit import ToolError

log = logging.getLogger(__name__)

TODAY_HOUR, TOMORROW_HOUR = 9, 18  # quando ricordare i compleanni di oggi e di domani
VOICE_HOURS = range(8, 22)  # fuori da qui avvisa solo su Telegram
KEPT = timedelta(days=9)  # quanto ricordare gli avvisi già dati
EXPIRY_NOTICE = timedelta(days=1)

Due = Iterator[tuple[str, str]]  # ciò che distingue l'avviso, e il testo da dire


class Notices:
    def __init__(
        self,
        file: Path,
        minutes: int,
        agenda: Agenda | None,
        contacts: Contacts | None,
        account: GoogleAccount | None,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._file = file
        self._minutes = minutes
        self._agenda, self._contacts, self._account = agenda, contacts, account
        self._clock = clock
        try:
            self._given: dict[str, str] = dict(json.loads(file.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):  # al peggio un avviso si ripete
            self._given = {}

    async def due(self) -> list[str]:
        """Gli avvisi da dare adesso, ciascuno una volta sola anche se Jarvis si riavvia."""
        now = self._clock()
        found = [*self._expiry(now)]
        for source in (self._events, self._birthdays):
            try:
                found += await source(now)
            except ToolError as e:  # lo dice già la spia del servizio
                log.info("Avvisi incompleti: %s", e)
        new = {key: text for key, text in found if key not in self._given}
        if new:
            recent = {k: v for k, v in self._given.items() if v >= (now - KEPT).isoformat()}
            self._given = recent | dict.fromkeys(new, now.isoformat())
            self._file.parent.mkdir(exist_ok=True)
            self._file.write_text(json.dumps(self._given, ensure_ascii=False), encoding="utf-8")
        return [*new.values()]

    async def _events(self, now: datetime) -> list[tuple[str, str]]:
        if not self._agenda:
            return []
        found = []
        for event in await self._agenda.events(now.date(), 2):
            if not event["ora"][0].isdigit():  # tutto il giorno
                continue
            begins = datetime.fromisoformat(f"{event['data']}T{event['ora']}")
            left = math.ceil((begins - now).total_seconds() / 60)
            if 0 < left <= self._minutes:
                when = "un minuto" if left == 1 else f"{left} minuti"
                where = f", {event['luogo']}" if event["luogo"] else ""
                found.append(
                    (f"{begins} {event['titolo']}", f"Tra {when}: {event['titolo']}{where}.")
                )
        return found

    async def _birthdays(self, now: datetime) -> list[tuple[str, str]]:
        if not self._contacts or now.hour not in range(TODAY_HOUR, VOICE_HOURS.stop):
            return []
        today = now.date().isoformat()
        found = []
        for birthday in await self._contacts.birthdays(now.date(), 2):
            is_today = birthday["data"] == today
            if not is_today and now.hour < TOMORROW_HOUR:
                continue
            day = "Oggi" if is_today else "Domani"
            age = f", compie {birthday['compie']} anni" if "compie" in birthday else ""
            text = f"{day} è il compleanno di {birthday['nome']}{age}."
            found.append((f"{day} {birthday['data']} {birthday['nome']}", text))
        return found

    def _expiry(self, now: datetime) -> Due:
        expires = self._account.expires if self._account else None
        if expires and expires - now <= EXPIRY_NOTICE:
            text = "Il collegamento a Google è scaduto"
            if expires > now:
                text = "Il collegamento a Google sta per scadere"
            yield f"google {expires}", f"{text}: premi Ricollega nel pannello."
