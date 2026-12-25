"""Cervello e provider OpenAI, con l'SDK vero e un trasporto HTTP finto che risponde in SSE."""

import json
from datetime import datetime

import httpx2
import openai
import pytest

from jarvis.brain import MAX_TURNS, Brain, BrainError, TextDelta, ToolCall, TurnDone
from jarvis.config import Settings
from jarvis.openai_chat import MAX_STEPS, NO_SIGNATURE, GeminiChat, OpenAIChat
from jarvis.toolkit import ToolError, tool

BAD_TOOL_CALL = {"message": "Invalid tool call generated", "failed_generation": {"reason": "boh"}}


def say(*parts, finish="stop"):
    """Una risposta di solo testo, un delta per parte."""
    return [{"content": part} for part in parts], finish


def use(*calls, finish="tool_calls"):
    """Una risposta che chiama dei tool, con gli argomenti spezzati in due delta."""
    deltas = []
    for i, (name, arguments) in enumerate(calls):
        half = len(arguments) // 2
        head = {"name": name, "arguments": arguments[:half]}
        deltas += [
            {"tool_calls": [{"index": i, "id": f"c{i}", "type": "function", "function": head}]},
            {"tool_calls": [{"index": i, "function": {"arguments": arguments[half:]}}]},
        ]
    return deltas, finish


def sse(deltas, finish):
    base = {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "test"}
    chunks = [{"index": 0, "delta": delta, "finish_reason": None} for delta in deltas]
    events = [{**base, "choices": [chunk]} for chunk in chunks]
    last = {"index": 0, "delta": {}, "finish_reason": finish}
    events.append({**base, "choices": [last], "x_groq": {"usage": {"total_tokens": 50}}})
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"


@tool
async def double(n: int) -> str:
    """Raddoppia un numero."""
    return str(n * 2)


@tool
async def broken() -> str:
    """Fallisce sempre."""
    raise ToolError("servizio giù")


@pytest.fixture
def make_brain():
    def _make(*replies):
        requests, queue = [], list(replies)

        def handler(request):
            requests.append(json.loads(request.content))
            reply = queue.pop(0)
            if isinstance(reply[0], int):
                return httpx2.Response(reply[0], json={"error": reply[1]})
            return httpx2.Response(
                200, text=sse(*reply), headers={"content-type": "text/event-stream"}
            )

        client = openai.AsyncOpenAI(
            api_key="test",
            base_url="https://llm.test/v1",
            max_retries=0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        )
        chat = OpenAIChat(Settings(user_name="Tony"), [double, broken], client)
        brain = Brain(
            {"grande": chat, "piccolo": chat},
            clock=lambda: datetime(2026, 12, 24, 22, 30),
        )
        return brain, requests

    return _make


async def collect(brain, prompt):
    return [event async for event in brain.ask(prompt)]


def user_messages(request):
    return [m["content"] for m in request["messages"] if m["role"] == "user"]


async def test_streams_text_and_sends_context(make_brain):
    brain, requests = make_brain(say("Buona", "sera"))

    events = await collect(brain, "ciao")

    assert events == [TextDelta("Buona"), TextDelta("sera"), TurnDone("grande", 1, 50)]
    system, clock, user = requests[0]["messages"]
    assert "Tony" in system["content"]
    assert clock["role"] == "system" and "giovedì 24/12/2026 22:30" in clock["content"]
    assert "venerdì 25/12" in clock["content"] and "giovedì 31/12" in clock["content"]
    assert user == {"role": "user", "content": "ciao"}


async def test_remembers_only_recent_turns(make_brain):
    brain, requests = make_brain(*[say("ok")] * (MAX_TURNS + 2))

    for i in range(MAX_TURNS + 2):
        await collect(brain, str(i))

    assert user_messages(requests[1]) == ["0", "1"]
    assert user_messages(requests[-1]) == [str(i) for i in range(1, MAX_TURNS + 2)]


async def test_reset_forgets_everything(make_brain):
    brain, requests = make_brain(say("ok"), say("ok"))

    await collect(brain, "segreto")
    await brain.reset()
    await collect(brain, "ciao")

    assert user_messages(requests[1]) == ["ciao"]


async def test_tool_results_go_back_to_the_model(make_brain):
    brain, requests = make_brain(use(("double", '{"n": 4}'), ("broken", "{}")), say("Otto"))

    events = await collect(brain, "doppio di 4?")

    assert events == [
        ToolCall("double"),
        ToolCall("broken"),
        TextDelta("Otto"),
        TurnDone("grande", 2, 100),
    ]
    assistant, first, second = requests[1]["messages"][-3:]
    assert [c["function"]["arguments"] for c in assistant["tool_calls"]] == ['{"n": 4}', "{}"]
    assert first == {"role": "tool", "tool_call_id": "c0", "content": "8"}
    assert second == {"role": "tool", "tool_call_id": "c1", "content": "Errore: servizio giù"}


@pytest.mark.parametrize(
    "call",
    [("double", '{"n": "x"}'), ("double", '{"n": '), ("double", "[4]"), ("missing", "{}")],
)
async def test_wrong_tool_calls_are_explained_to_the_model(make_brain, call):
    brain, requests = make_brain(use(call), say("ok"))

    await collect(brain, "prova")

    assert requests[1]["messages"][-1]["content"].startswith("Errore: ")


async def test_malformed_tool_call_is_retried_once(make_brain):
    brain, requests = make_brain((400, BAD_TOOL_CALL), say("ok"))
    assert (await collect(brain, "prova"))[0] == TextDelta("ok")
    assert len(requests) == 2

    brain, requests = make_brain(*[(400, BAD_TOOL_CALL)] * 2, (400, {"message": "no"}))
    with pytest.raises(BrainError):
        await collect(brain, "prova")
    assert [r["model"] for r in requests] == ["grande", "grande", "piccolo"]


@pytest.mark.parametrize(
    "reply", [say("mah", finish="length"), use(("double", '{"n": 1}'), finish="length")]
)
async def test_failed_turn_leaves_no_trace(make_brain, reply):
    brain, requests = make_brain(reply, say("ok"))

    with pytest.raises(BrainError):
        await collect(brain, "fallisce")
    await collect(brain, "riprova")

    assert user_messages(requests[1]) == ["riprova"]


async def test_interrupted_turn_leaves_no_trace(make_brain):
    brain, requests = make_brain(say("lunga", "risposta"), say("ok"))

    turn = brain.ask("interrompimi")
    await anext(turn)
    await turn.aclose()
    await collect(brain, "riprova")

    assert user_messages(requests[1]) == ["riprova"]


async def test_endless_tool_loop_is_stopped(make_brain):
    brain, requests = make_brain(*[use(("double", '{"n": 1}'))] * MAX_STEPS)

    with pytest.raises(BrainError):
        await collect(brain, "all'infinito")

    assert len(requests) == MAX_STEPS


@pytest.mark.parametrize("status", [401, 404, 429, 503])
async def test_falls_back_to_the_next_model(make_brain, status):
    brain, requests = make_brain((status, {"message": "no"}), say("ok"), say("ok"))

    events = await collect(brain, "ciao")
    await collect(brain, "ancora")

    assert events[-1] == TurnDone("piccolo", 1, 50)
    # Al turno dopo si riprova col preferito
    assert [r["model"] for r in requests] == ["grande", "piccolo", "grande"]


async def test_fallback_does_not_repeat_tools(make_brain):
    brain, requests = make_brain(use(("double", '{"n": 4}')), (429, {"message": "no"}), say("8"))

    events = await collect(brain, "doppio di 4?")

    assert events == [ToolCall("double"), TextDelta("8"), TurnDone("piccolo", 1, 50)]
    assert requests[2]["messages"][-1]["content"] == "8"


async def test_error_surfaces_when_every_model_fails(make_brain):
    brain, requests = make_brain(*[(429, {"message": "limite"})] * 2)

    with pytest.raises(BrainError, match="Limite"):
        await collect(brain, "ciao")

    assert len(requests) == 2


async def test_preferred_model_goes_first(make_brain):
    brain, requests = make_brain(say("ok"))

    brain.prefer("piccolo")
    await collect(brain, "ciao")

    assert brain.models == ("piccolo", "grande")
    assert requests[0]["model"] == "piccolo"


async def test_gemini_gets_its_signatures_back_and_groq_does_not():
    """Un tool chiamato da Groq, uno da Gemini, poi di nuovo Groq: ognuno riceve ciò che accetta."""
    signature = {"google": {"thought_signature": "firma"}}
    # Come fa davvero Gemini: due chiamate intere, senza index, con la firma solo sulla prima
    deltas = [
        {"tool_calls": [{"id": f"g{n}", "type": "function", "function": function}]}
        for n in (2, 3)
        for function in [{"name": "double", "arguments": f'{{"n": {n}}}'}]
    ]
    deltas[0]["tool_calls"][0]["extra_content"] = signature
    finish = "stop"
    replies = [
        use(("double", '{"n": 1}')),
        (429, {"message": "limite"}),
        (deltas, finish),
        say("Quattro."),
        say("Prego."),
    ]
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        reply = replies.pop(0)
        if isinstance(reply[0], int):
            return httpx2.Response(reply[0], json={"error": reply[1]})
        return httpx2.Response(200, text=sse(*reply), headers={"content-type": "text/event-stream"})

    client = openai.AsyncOpenAI(
        api_key="test",
        base_url="https://llm.test/v1",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    groq = OpenAIChat(Settings(), [double], client)
    gemini = GeminiChat(Settings(), [double], client)
    brain = Brain({"gpt": groq, "gemini-x": gemini})
    assert [e async for e in brain.ask("raddoppia")][-1].model == "gemini-x"
    assert [e async for e in brain.ask("grazie")][-1].model == "gpt"

    def signatures(request):
        calls = [c for m in request["messages"] for c in m.get("tool_calls") or []]
        return [c.get("extra_content") for c in calls]

    assert signatures(requests[2]) == [NO_SIGNATURE]
    assert signatures(requests[3]) == [NO_SIGNATURE, signature, None]
    results = [m["content"] for m in requests[3]["messages"] if m["role"] == "tool"]
    assert results == ["2", "4", "6"]
    assert signatures(requests[4]) == [None, None, None]
    assert [m["role"] for m in requests[3]["messages"]].count("system") == 1
    await brain.close()


def test_gemini_needs_its_own_key(monkeypatch):
    for name in ("JARVIS_MODELS", "JARVIS_VOICE_SPEED", "JARVIS_EFFORT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JARVIS_GEMINI_KEY", "")
    assert not any(m.startswith("gemini") for m in Settings.from_env().models)
    monkeypatch.delenv("JARVIS_GROQ_KEY")
    monkeypatch.setenv("JARVIS_GEMINI_KEY", "g")
    models = Settings.from_env().models
    assert "gemini-3.8-flash" in models and "openai/gpt-oss-120b" not in models
    assert "'g'" not in repr(Settings.from_env())
