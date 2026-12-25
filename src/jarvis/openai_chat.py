"""Modelli dietro un'API compatibile con le Chat Completions di OpenAI (di base Groq)."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Sequence
from typing import Any

from openai import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    omit,
)

from jarvis.brain import (
    BrainError,
    Event,
    ModelUnavailable,
    TextDelta,
    ToolCall,
    Turn,
    TurnDone,
    system_prompt,
)
from jarvis.config import Settings
from jarvis.toolkit import Tool

log = logging.getLogger(__name__)

MAX_TOKENS, MAX_TOKENS_HIGH = 2_048, 5_000  # per risposta, ragionamento compreso
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
SIGNATURE = "extra_content"  # il campo delle chiamate ai tool in cui Gemini mette la firma
NO_SIGNATURE = {"google": {"thought_signature": "skip_thought_signature_validator"}}
# Secondi di silenzio del servizio prima di passare al modello di riserva
PATIENCE, PATIENCE_HIGH = 15, 120
MAX_STEPS = 6  # chiamate al modello per turno: evita loop infiniti di tool


class OpenAIChat:
    key_name = "JARVIS_GROQ_KEY"

    def __init__(
        self, settings: Settings, tools: Sequence[Tool], client: AsyncOpenAI | None = None
    ) -> None:
        # Nessun nuovo tentativo dell'SDK: se c'è un limite è più rapido il modello di riserva
        key, url = self._access(settings)
        deep = settings.effort == "high"
        self._max_tokens = MAX_TOKENS_HIGH if deep else MAX_TOKENS
        self._client = client or AsyncOpenAI(
            api_key=key,
            base_url=url,
            max_retries=0,
            timeout=PATIENCE_HIGH if deep else PATIENCE,
        )
        self._effort = settings.effort
        self._system = system_prompt(settings)
        self._tools = {tool.name: tool for tool in tools}

    @staticmethod
    def _access(settings: Settings) -> tuple[str, str]:
        """Chiave e indirizzo del servizio."""
        return settings.api_key, settings.base_url

    def _messages(self, past: list[Turn], turn: Turn, context: str) -> list[dict[str, Any]]:
        return [
            {"role": "system", "content": self._system},
            *(_plain(message) for past_turn in past for message in past_turn),
            # Dopo la storia, così il prefisso resta uguale e il servizio può tenerlo in cache
            {"role": "system", "content": context},
            *(_plain(message) for message in turn),
        ]

    async def prepare(self) -> None:
        pass

    async def reset(self) -> None:
        pass  # la storia arriva a ogni richiesta

    async def close(self) -> None:
        await self._client.close()

    async def run(
        self, model: str, past: list[Turn], turn: Turn, context: str
    ) -> AsyncGenerator[Event]:
        tokens = 0
        retried = False
        for step in range(1, MAX_STEPS + 1):
            text, finish_reason = "", None
            calls: dict[int, dict[str, Any]] = {}
            try:
                async with await self._client.chat.completions.create(
                    model=model,
                    messages=self._messages(past, turn, context),
                    tools=[tool.definition for tool in self._tools.values()] or omit,
                    reasoning_effort=self._effort,
                    max_completion_tokens=self._max_tokens,
                    stream=True,
                ) as stream:
                    async for chunk in stream:
                        tokens += _total_tokens(chunk)
                        if not chunk.choices:
                            continue
                        choice = chunk.choices[0]
                        finish_reason = choice.finish_reason or finish_reason
                        for part in choice.delta.tool_calls or []:
                            _merge_tool_call(calls, part)
                        if choice.delta.content:
                            text += choice.delta.content
                            yield TextDelta(choice.delta.content)
            except APIError as e:
                # Groq risponde così quando il modello scrive una chiamata a un tool malformata
                bad_tool_call = isinstance(e.body, dict) and "failed_generation" in e.body
                if bad_tool_call and not text and not retried:
                    log.warning("Chiamata a un tool malformata, riprovo: %s", e)
                    retried = True
                    continue
                raise ModelUnavailable(_describe(e, self.key_name)) from e

            if finish_reason == "stop" and not calls:
                turn.append({"role": "assistant", "content": text})
                yield TurnDone(model, step, tokens)
                return
            if finish_reason not in ("tool_calls", "stop"):
                raise BrainError(f"Risposta interrotta ({finish_reason}).")

            for call in calls.values():
                yield ToolCall(call["function"]["name"])
            results = await asyncio.gather(*(self._run_tool(call) for call in calls.values()))
            turn += [
                {"role": "assistant", "content": text or None, "tool_calls": list(calls.values())},
                *results,
            ]

        raise BrainError(f"Mi sono fermato dopo {MAX_STEPS} passaggi senza arrivare in fondo.")

    async def _run_tool(self, call: dict[str, Any]) -> dict[str, Any]:
        name = call["function"]["name"]
        if name in self._tools:
            content = await self._tools[name].run(call["function"]["arguments"])
        else:
            content = f"Errore: tool sconosciuto: {name}"
        return {"role": "tool", "tool_call_id": call["id"], "content": content}


class GeminiChat(OpenAIChat):
    """Gemini, dall'indirizzo compatibile con OpenAI.

    A ogni chiamata a un tool Gemini allega una firma del suo ragionamento, e la rivuole indietro.
    """

    key_name = "JARVIS_GEMINI_KEY"

    @staticmethod
    def _access(settings: Settings) -> tuple[str, str]:
        return settings.gemini_key, GEMINI_URL

    def _messages(self, past: list[Turn], turn: Turn, context: str) -> list[dict[str, Any]]:
        return [
            {"role": "system", "content": f"{self._system}\n\n{context}"},
            *(_signed(message) for past_turn in (*past, turn) for message in past_turn),
        ]


def _plain(message: dict[str, Any]) -> dict[str, Any]:
    """Senza le firme di Gemini, che gli altri servizi potrebbero rifiutare."""
    if not message.get("tool_calls"):
        return message
    calls = [{k: v for k, v in c.items() if k != SIGNATURE} for c in message["tool_calls"]]
    return {**message, "tool_calls": calls}


def _signed(message: dict[str, Any]) -> dict[str, Any]:
    """Una chiamata fatta da un altro modello non ha firma: serve quella che salta il controllo."""
    if not message.get("tool_calls"):
        return message
    first, *others = message["tool_calls"]  # la firma va solo sulla prima
    return {**message, "tool_calls": [{SIGNATURE: NO_SIGNATURE, **first}, *others]}


def _describe(error: APIError, key_name: str) -> str:
    match error:
        case AuthenticationError():
            return f"Chiave API non valida: controlla {key_name} nel file .env."
        case PermissionDeniedError():
            return "La chiave API non ha i permessi necessari."
        case NotFoundError():
            return "Modello non trovato: controlla JARVIS_MODELS."
        case RateLimitError():
            return "Limite di richieste raggiunto, riprova più tardi."
        case APITimeoutError():
            return "Il modello non risponde."
        case APIConnectionError():
            return "Non riesco a raggiungere l'API: controlla la connessione."
        case _:
            return f"Errore dell'API: {error.message}"


def _merge_tool_call(calls: dict[int, dict[str, Any]], part: Any) -> None:
    """Ricompone una chiamata a un tool, che nello streaming può arrivare a pezzi."""
    index = part.index
    if index is None:  # Gemini non le numera, ma le manda intere: ogni id è una chiamata nuova
        index = len(calls) if part.id else len(calls) - 1
    call = calls.setdefault(
        index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
    )
    call["id"] = part.id or call["id"]
    if signature := (part.model_extra or {}).get(SIGNATURE):
        call[SIGNATURE] = signature
    if part.function:
        call["function"]["name"] += part.function.name or ""
        call["function"]["arguments"] += part.function.arguments or ""


def _total_tokens(chunk: Any) -> int:
    """Token usati, che il servizio può comunicare in fondo allo stream."""
    if chunk.usage:
        return chunk.usage.total_tokens
    # Groq li mette in un campo suo
    groq = getattr(chunk, "x_groq", None) or {}
    return (groq.get("usage") or {}).get("total_tokens", 0)
