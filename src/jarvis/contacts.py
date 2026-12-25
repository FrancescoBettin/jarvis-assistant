"""I contatti Google dell'utente, in sola lettura, e i loro compleanni.

Restano in memoria: su disco non se ne conserva una copia.
https://developers.google.com/people/api/rest/v1/people.connections/list
"""

import json
import re
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated, Any

import httpx2
from pydantic import Field

from jarvis.brain import WEEKDAYS
from jarvis.google import CONTACTS_SCOPE, HTTP_TIMEOUT, GoogleAccount
from jarvis.listening import plain
from jarvis.toolkit import Tool, ToolError, tool

CONTACTS_URL = "https://people.googleapis.com/v1/people/me/connections"
FIELDS = "names,nicknames,phoneNumbers,emailAddresses,birthdays"
PAGE_SIZE = 1_000
CACHE_SECONDS = 60 * 60
MAX_FOUND = 5


@dataclass(frozen=True)
class Contact:
    name: str
    nickname: str = ""
    phones: tuple[str, ...] = ()
    emails: tuple[str, ...] = ()
    birthday: tuple[int, int] | None = None  # mese e giorno
    birth_year: int | None = None  # spesso non è indicato


class Contacts:
    def __init__(self, account: GoogleAccount) -> None:
        self._account = account
        self._contacts: list[Contact] = []
        self._read_at = float("-inf")

    def refresh(self) -> None:
        """Alla prossima domanda rilegge la rubrica."""
        self._read_at = float("-inf")

    async def all(self) -> list[Contact]:
        if time.monotonic() - self._read_at > CACHE_SECONDS:
            self._contacts = await self._download()
            self._read_at = time.monotonic()
        return self._contacts

    async def _download(self) -> list[Contact]:
        found: list[Contact] = []
        params: dict[str, Any] = {"personFields": FIELDS, "pageSize": PAGE_SIZE}
        try:
            async with httpx2.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                token = await self._account.token(client, CONTACTS_SCOPE)
                headers = {"Authorization": f"Bearer {token}"}
                while True:
                    response = await client.get(CONTACTS_URL, params=params, headers=headers)
                    if response.status_code == 403:
                        raise ToolError("Google rifiuta: controlla che la People API sia attiva")
                    response.raise_for_status()
                    page = response.json()
                    found += [c for person in page.get("connections", []) if (c := _read(person))]
                    if not page.get("nextPageToken"):
                        return found
                    params["pageToken"] = page["nextPageToken"]
        except httpx2.HTTPError as e:
            raise ToolError(f"Contatti Google non raggiungibili ({type(e).__name__})") from None

    async def birthdays(self, first: date, days: int) -> list[dict[str, Any]]:
        """I compleanni in ordine di data. "compie" c'è solo se si conosce l'anno di nascita."""
        found = []
        for contact in await self.all():
            if contact.birthday is None:
                continue
            for year in range(first.year, (first + timedelta(days=days)).year + 1):
                day = _in_year(contact.birthday, year)
                if first <= day < first + timedelta(days=days):
                    age = year - contact.birth_year if contact.birth_year else None
                    found.append(
                        {
                            "data": day.isoformat(),
                            "giorno": WEEKDAYS[day.weekday()],
                            "nome": contact.name,
                            **({"compie": age} if age else {}),
                        }
                    )
        return sorted(found, key=lambda birthday: (birthday["data"], birthday["nome"]))


def _in_year(birthday: tuple[int, int], year: int) -> date:
    try:
        return date(year, *birthday)
    except ValueError:  # 29 febbraio in un anno non bisestile
        return date(year, 2, 28)


def _read(person: dict[str, Any]) -> Contact | None:
    def values(field: str, key: str = "value") -> tuple[str, ...]:
        return tuple(dict.fromkeys(item[key] for item in person.get(field, []) if item.get(key)))

    names = values("names", "displayName")
    if not names:
        return None
    birthday, year = None, None
    for written in person.get("birthdays", []):
        day = written.get("date") or {}
        try:
            date(2000, day["month"], day["day"])  # bisestile: il 29 febbraio è valido
        except (KeyError, ValueError):  # manca, o è scritto solo a parole
            continue
        birthday, year = (day["month"], day["day"]), day.get("year") or None
        break
    return Contact(
        name=names[0],
        nickname=next(iter(values("nicknames")), ""),
        phones=tuple(dict.fromkeys(map(_grouped, values("phoneNumbers")))),
        emails=values("emailAddresses"),
        birthday=birthday,
        birth_year=year,
    )


def _grouped(phone: str) -> str:
    """347 123 4567: a gruppi, perché la voce non lo legga come un solo numero enorme."""
    digits = re.sub(r"[^\d+]", "", phone).removeprefix("+39")
    prefix = "+" if digits.startswith("+") else ""
    digits = digits.replace("+", "")
    groups = re.findall(r"\d{3}(?=\d{3})|\d+", digits)
    return prefix + " ".join(groups) if digits else phone


def contact_tools(contacts: Contacts) -> list[Tool]:
    @tool
    async def find_contact(
        name: Annotated[str, Field(min_length=2, description="Nome, cognome o soprannome")],
    ) -> str:
        """Telefono, email e compleanno di una persona nella rubrica dell'utente.

        Riferisci solo ciò che ha chiesto. Se le persone trovate sono più d'una, chiedi quale.
        """
        words = re.findall(r"\w+", plain(name))
        found = [
            contact
            for contact in await contacts.all()
            if words and all(word in plain(f"{contact.name} {contact.nickname}") for word in words)
        ]
        if not found:
            return "Nessun contatto con questo nome."
        described = [_describe(contact) for contact in found[:MAX_FOUND]]
        if len(found) > MAX_FOUND:
            described.append({"altri_trovati": len(found) - MAX_FOUND})
        return json.dumps(described, ensure_ascii=False)

    @tool
    async def get_birthdays(
        days: Annotated[int, Field(ge=1, le=366, description="Quanti giorni guardare")] = 30,
    ) -> str:
        """I prossimi compleanni delle persone nella rubrica, da oggi."""
        found = await contacts.birthdays(date.today(), days)
        return json.dumps(found, ensure_ascii=False) if found else "Nessun compleanno."

    return [find_contact, get_birthdays]


def _describe(contact: Contact) -> dict[str, Any]:
    described: dict[str, Any] = {
        "nome": contact.name,
        "soprannome": contact.nickname,
        "telefoni": contact.phones,
        "email": contact.emails,
    }
    if contact.birthday:
        month, day = contact.birthday
        year = f"/{contact.birth_year}" if contact.birth_year else ""
        described["compleanno"] = f"{day:02}/{month:02}{year}"
    return {key: value for key, value in described.items() if value}
