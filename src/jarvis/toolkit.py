"""Trasforma una funzione async in un tool che il modello può chiamare."""

import inspect
import json
import logging
from collections.abc import Awaitable, Callable

import pydantic

log = logging.getLogger(__name__)


class ToolError(Exception):
    """Errore previsto di un tool: il messaggio viene letto dal modello."""


class Tool:
    """Nome, descrizione e schema vengono dalla firma e dalla docstring della funzione."""

    def __init__(self, func: Callable[..., Awaitable[str]]) -> None:
        self.name = func.__name__
        self._call = pydantic.validate_call(func)
        self.definition = {
            "type": "function",
            "function": {
                "name": self.name,
                "description": inspect.getdoc(func) or "",
                "parameters": pydantic.TypeAdapter(self._call).json_schema(),
            },
        }

    async def call(self, arguments: str = "") -> str:
        """Esegue il tool con gli argomenti JSON scritti dal modello, dopo averli validati."""
        try:
            kwargs = json.loads(arguments or "{}")
            if not isinstance(kwargs, dict):
                raise ToolError("Gli argomenti devono essere un oggetto JSON")
            return await self._call(**kwargs)
        except ValueError as e:  # JSON malformato o argomenti che non rispettano lo schema
            raise ToolError(f"Argomenti non validi: {e}") from e

    async def run(self, arguments: str) -> str:
        """Come call, ma un errore diventa testo per il modello, che può spiegarlo o riprovare."""
        try:
            return await self.call(arguments)
        except ToolError as e:
            log.warning("Tool %s: %s", self.name, e)
            return f"Errore: {e}"
        except Exception as e:
            log.exception("Errore imprevisto nel tool %s", self.name)
            return f"Errore interno: {type(e).__name__}"


tool = Tool  # da usare come decoratore: @tool
