"""Il cervello: tiene la conversazione e sceglie il modello che risponde.

Non sa nulla di terminale o audio: produce eventi che l'interfaccia (chat o voce) consuma man mano
che arrivano. Come si parla con ciascun modello lo sanno i provider.
"""

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from jarvis.config import Settings
from jarvis.guard import Guard

log = logging.getLogger(__name__)

MAX_TURNS = 8  # turni passati da ricordare: i piani gratuiti limitano i token al minuto

INSTANT = "istantaneo"  # al posto del modello, per i comandi che non ne hanno bisogno

WEEKDAYS = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")

SYSTEM_PROMPT = """\
Sei {name}, l'assistente personale di {user}. Parli italiano, con tono calmo, competente e un \
umorismo asciutto e discreto.

Le tue risposte verranno lette ad alta voce: scrivi prosa naturale, senza markdown, elenchi, \
emoji o URL, con unità di misura e simboli a parole e numeri arrotondati. Di norma bastano una o \
due frasi; dilungati solo se ti viene chiesto.

Usa i tool quando servono dati attuali o un'azione sul PC. Non dire di aver fatto qualcosa se il \
tool non lo ha confermato, e se non sai una cosa dillo.

Se il modello con cui funzioni raggiunge i limiti di utilizzo o non è disponibile, il programma \
passa da solo al successivo tra quelli configurati, e alla domanda dopo riprova con il preferito. \
Non lo decidi tu: il preferito lo sceglie l'utente, dal pannello."""


class BrainError(Exception):
    """Il turno non è andato a buon fine: il messaggio è pensato per l'utente."""


class ModelUnavailable(BrainError):
    """Il problema è del modello o del suo servizio: ha senso provarne un altro."""


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolCall:
    name: str


@dataclass(frozen=True)
class TurnDone:
    model: str
    requests: int
    tokens: int  # ingresso e uscita; 0 se il servizio non li comunica


@dataclass(frozen=True)
class Sources:
    """Le pagine web da cui viene la risposta, con titolo e indirizzo."""

    pages: list[dict[str, str]]


Event = TextDelta | ToolCall | Sources | TurnDone
Turn = list[dict[str, Any]]  # messaggi nel formato Chat Completions, dalla domanda alla risposta


class Provider(Protocol):
    async def prepare(self) -> None:
        """Apre in anticipo le connessioni lente."""

    def run(self, model: str, past: list[Turn], turn: Turn, context: str) -> AsyncGenerator[Event]:
        """Risponde alla domanda in turn, aggiungendovi i messaggi prodotti.

        context sono le informazioni del momento: data, ora e memoria.

        Se un altro modello si è fermato a metà, turn contiene già i risultati dei suoi tool.
        """

    async def reset(self) -> None:
        """Dimentica la conversazione."""

    async def close(self) -> None: ...


def system_prompt(settings: Settings) -> str:
    prompt = SYSTEM_PROMPT.format(name=settings.name, user=settings.user_name or "chi ti parla")
    if settings.personality:
        prompt += (
            "\n\nCarattere e modi che l'utente ha scelto per te. Prevalgono sul tono descritto "
            f"sopra, non sulle altre regole:\n{settings.personality}"
        )
    return prompt


class Brain:
    def __init__(
        self,
        providers: dict[str, Provider],
        clock: Callable[[], datetime] = datetime.now,
        guard: Guard | None = None,
        memory: Callable[[], list[str]] = list,
        shortcut: Callable[[str], Awaitable[str | None]] | None = None,
    ) -> None:
        """providers associa a ogni modello, in ordine di preferenza, il servizio che lo offre.

        shortcut risponde da solo alle richieste che non hanno bisogno di un modello.
        """
        self._providers = providers
        self._models = tuple(providers)
        self._clock = clock
        self._turns: list[Turn] = []
        self._guard = guard or Guard()
        self._memory = memory
        self._shortcut = shortcut
        self._answering = asyncio.Lock()  # voce e Telegram condividono la conversazione

    @property
    def models(self) -> tuple[str, ...]:
        """I modelli in ordine di preferenza."""
        return self._models

    def prefer(self, model: str) -> None:
        """Mette un modello davanti agli altri, che restano di riserva."""
        self._models = (model, *(m for m in self._models if m != model))

    async def prepare(self) -> None:
        try:
            await self._providers[self._models[0]].prepare()
        except ModelUnavailable as e:
            log.warning("%s non è pronto: %s", self._models[0], e)  # ci penserà la riserva

    async def reset(self) -> None:
        """Comincia una conversazione nuova."""
        async with self._answering:
            self._turns.clear()
            for provider in set(self._providers.values()):
                await provider.reset()
            self._guard.forget()

    async def close(self) -> None:
        for provider in set(self._providers.values()):
            await provider.close()

    def _add(self, turn: Turn) -> None:
        self._turns = [*self._turns, turn][-MAX_TURNS:]

    async def add_exchange(self, question: str, answer: str, outside_text: bool) -> None:
        """Aggiunge alla conversazione uno scambio avvenuto altrove.

        outside_text dice se chi ha risposto ha letto testi scritti da altri.
        """
        async with self._answering:
            self._guard.read_outside_text = self._guard.read_outside_text or outside_text
            self._add(
                [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
            )

    async def ask(self, text: str, from_phone: bool = False) -> AsyncGenerator[Event]:
        """Un turno di conversazione. Entra nella storia solo se arriva in fondo."""
        async with self._answering, aclosing(self._ask(text, from_phone)) as events:
            async for event in events:
                yield event

    async def _ask(self, text: str, from_phone: bool) -> AsyncGenerator[Event]:
        self._guard.new_request(text, from_phone)
        turn: Turn = [{"role": "user", "content": text}]
        if self._shortcut and (answer := await self._shortcut(text)) is not None:
            yield TextDelta(answer)
            self._add([*turn, {"role": "assistant", "content": answer}])
            yield TurnDone(INSTANT, 0, 0)
            return
        now = self._clock()
        context = f"Data e ora attuali: {WEEKDAYS[now.weekday()]} {now:%d/%m/%Y %H:%M}."
        # I modelli sbagliano a calcolare il giorno della settimana: meglio darglielo pronto
        days = (now + timedelta(days=n) for n in range(1, 8))
        context += (
            f" Prossimi giorni: {', '.join(f'{WEEKDAYS[d.weekday()]} {d:%d/%m}' for d in days)}."
        )
        if memory := self._memory():
            context += "\nCose che l'utente ti ha chiesto di ricordare:\n" + "\n".join(memory)
        last = self._models[-1]
        for model in self._models:
            answering = False
            answer = self._providers[model].run(model, self._turns, turn, context)
            try:
                # aclosing: se l'ascoltatore smette a metà, la risposta si interrompe subito
                async with aclosing(answer) as events:
                    async for event in events:
                        answering = answering or isinstance(event, TextDelta)
                        if isinstance(event, TurnDone):
                            self._add(turn)
                            if self._guard.sources:
                                yield Sources(self._guard.sources)
                        yield event
                return
            except ModelUnavailable as e:
                if answering or model == last:
                    raise
                log.warning("%s non disponibile, passo al prossimo modello: %s", model, e)
