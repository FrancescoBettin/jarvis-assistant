"""Le domande su cui Jarvis ragiona a lungo, mentre la conversazione va avanti.

Ci pensa un cervello a parte, con più impegno e più tempo. Alla fine Jarvis dice la sintesi;
l'analisi completa si legge nel pannello, in data/ragionamenti e su Telegram.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field

from jarvis.brain import Brain, BrainError, TextDelta
from jarvis.config import Settings
from jarvis.toolkit import Tool, ToolError, tool

log = logging.getLogger(__name__)

TIMEOUT = 10 * 60
MAX_WAITING = 2  # domande in coda, oltre a quella su cui sta ragionando
MAX_REMEMBERED = 3_000  # caratteri di analisi che restano nella conversazione
SEPARATOR = re.compile(r"^\s*-{3,}\s*$", re.MULTILINE)
PROMPT = """\
Ragiona a fondo su questa richiesta, con calma: considera le alternative, i pro e i contro, ciò \
che potrebbe andare storto e ciò che non sai. Se puoi, cerca sul web i dati \
decisivi, con al massimo tre ricerche. Non fare domande: se manca qualcosa, dichiara cosa \
hai supposto.

Rispondi in due parti, separate da una riga con solo tre trattini:
1. la conclusione, in due o tre frasi da leggere ad alta voce, con una raccomandazione chiara;
2. l'analisi completa, da leggere sullo schermo: qui puoi dilungarti e usare titoli ed elenchi, \
ma come testo semplice, senza markdown.

La richiesta: {question}"""


@dataclass(frozen=True)
class Outcome:
    summary: str
    analysis: str


def thinker_settings(settings: Settings) -> Settings:
    """Le impostazioni di chi ragiona: gli stessi modelli, con più impegno."""
    return replace(settings, effort="high")


def split_answer(text: str) -> Outcome:
    """Se il modello ha dimenticato i trattini, la sintesi è il primo paragrafo."""
    parts = SEPARATOR.split(text.strip(), maxsplit=1)
    if len(parts) == 1:
        parts = text.strip().split("\n\n", 1)
    summary, analysis = parts[0].strip(), parts[-1].strip()
    return Outcome(summary or analysis.split("\n\n")[0], analysis)


class Reasoner:
    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._questions: asyncio.Queue[str] = asyncio.Queue(MAX_WAITING)

    def tool(self) -> Tool:
        @tool
        async def reason(
            question: Annotated[
                str,
                Field(
                    min_length=10,
                    max_length=4_000,
                    description="La richiesta completa, comprensibile da sola, con tutti i dati "
                    "utili emersi nella conversazione",
                ),
            ],
        ) -> str:
            """Ragiona a fondo su una questione, in sottofondo, per qualche minuto.

            Usalo quando l'utente chiede di ragionarci, pensarci bene o analizzare a fondo, o per
            decisioni complesse in cui una risposta immediata sarebbe superficiale; in questo
            secondo caso prima proponiglielo. Non dà subito il risultato: di' in una frase che ci
            stai pensando e che lo avviserai, senza anticipare conclusioni.
            """
            try:
                self._questions.put_nowait(question)
            except asyncio.QueueFull:
                raise ToolError("Sto già ragionando su altre domande: riprova tra poco") from None
            return "Ho cominciato a ragionarci: tra qualche minuto l'utente sarà avvisato."

        return reason

    async def run(
        self,
        thinker: Brain,
        finished: Callable[[str, Outcome], Awaitable[None]],
        failed: Callable[[str], Awaitable[None]],
        show: Callable[[str, dict[str, Any]], None],
    ) -> None:
        """Ragiona su una domanda alla volta, finché non viene fermato."""
        while True:
            question = await self._questions.get()
            show("reasoning", {"domanda": question})
            try:
                outcome = await self._think(thinker, question)
                show(
                    "reasoning",
                    {
                        "domanda": question,
                        "sintesi": outcome.summary,
                        "analisi": outcome.analysis,
                    },
                )
                await finished(question, outcome)
            except Exception as e:  # la prossima domanda merita lo stesso una risposta
                if isinstance(e, TimeoutError):
                    problem = "ci stavo mettendo troppo"
                elif isinstance(e, BrainError):
                    problem = str(e)
                else:
                    log.exception("Errore durante un ragionamento")
                    problem = "errore imprevisto, i dettagli sono nel terminale"
                show("reasoning", {"domanda": question, "problema": problem})
                await failed(problem)

    async def _think(self, thinker: Brain, question: str) -> Outcome:
        try:
            async with asyncio.timeout(TIMEOUT):
                events = thinker.ask(PROMPT.format(question=question))
                text = "".join([e.text async for e in events if isinstance(e, TextDelta)])
        finally:
            await thinker.reset()
        if not text.strip():
            raise BrainError("il modello non ha risposto")
        outcome = split_answer(text)
        await asyncio.to_thread(self._save, question, outcome)
        return outcome

    def _save(self, question: str, outcome: Outcome) -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        words = "-".join(re.findall(r"\w+", question.lower())[:6])[:60]
        file = self._folder / f"{datetime.now():%Y-%m-%d %H.%M.%S} {words}.txt"
        file.write_text(
            f"{question}\n\n{outcome.summary}\n\n{outcome.analysis}\n", encoding="utf-8"
        )
