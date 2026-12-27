"""Avvio di Jarvis: pannello con la voce, solo voce (--voce) o chat da terminale (--chat)."""

import argparse
import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import nullcontext

from dotenv import find_dotenv, load_dotenv

from jarvis.brain import Brain, BrainError, Provider, Sources, TextDelta, ToolCall, TurnDone
from jarvis.commands import Commands
from jarvis.config import ConfigError, Settings, is_gemini
from jarvis.guard import Guard
from jarvis.personal import create_personal_files
from jarvis.places import user_location
from jarvis.reasoning import thinker_settings
from jarvis.search import can_search, search_tool
from jarvis.services import Services
from jarvis.toolkit import Tool
from jarvis.tools import basic_tools

DIM, RESET = "\033[2m", "\033[0m"
HELP = (
    "/nuova ricomincia la conversazione, /modello mostra o cambia il modello, /esci chiude.\n"
    "Ctrl+C interrompe una risposta."
)


def build_brain(
    settings: Settings,
    tools: Sequence[Tool] = (),
    guard: Guard | None = None,
    memory: Callable[[], list[str]] = list,
    shortcut: Commands | None = None,
) -> Brain:
    # Import qui: l'SDK è pesante, e si carica solo se serve
    from jarvis.openai_chat import GeminiChat, OpenAIChat

    providers: dict[str, Provider] = {}
    for kind in (OpenAIChat, GeminiChat):
        if mine := [m for m in settings.models if is_gemini(m) == (kind is GeminiChat)]:
            providers |= dict.fromkeys(mine, kind(settings, tools))
    return Brain(
        {model: providers[model] for model in settings.models},
        guard=guard,
        memory=memory,
        shortcut=shortcut,
    )


def build_thinker(settings: Settings, services: Services) -> Brain:
    """Il cervello che ragiona a lungo: può solo cercare sul web."""
    guard = Guard()
    tools = [search_tool(settings, guard, retries=2)] if can_search(settings) else []
    return build_brain(thinker_settings(settings), tools, guard, lambda: services.notebook.memory)


async def print_turn(brain: Brain, text: str) -> None:
    start = time.perf_counter()
    first_text: float | None = None
    print("jarvis> ", end="", flush=True)
    async for event in brain.ask(text):
        match event:
            case TextDelta(text=delta):
                if first_text is None:
                    first_text = time.perf_counter() - start
                print(delta, end="", flush=True)
            case ToolCall(name=name):
                print(f"{DIM}[{name}]{RESET} ", end="", flush=True)
            case Sources(pages=pages):
                print("".join(f"\n{DIM}{page['url']}{RESET}" for page in pages), end="")
            case TurnDone(model=model, requests=requests, tokens=tokens):
                total = time.perf_counter() - start
                first = f"{first_text:.1f}s" if first_text is not None else "n/d"
                print(
                    f"\n{DIM}{model} | primo testo {first}, totale {total:.1f}s | "
                    f"richieste: {requests}, token: {tokens or 'n/d'}{RESET}"
                )


def choose_model(brain: Brain, choice: str) -> None:
    """Senza scelta elenca i modelli, con un numero passa a quello indicato."""
    if choice:
        if not choice.isdecimal() or not 1 <= int(choice) <= len(brain.models):
            print(f"Scegli un numero da 1 a {len(brain.models)}.")
            return
        brain.prefer(brain.models[int(choice) - 1])
    for i, model in enumerate(brain.models, 1):
        print(f"{i}. {model}{' (in uso)' if i == 1 else ''}")


def repl(runner: asyncio.Runner, brain: Brain) -> None:
    while True:
        try:
            text = input("\ntu> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        match text.split():
            case []:
                continue
            case ["/esci"]:
                return
            case ["/modello", *choice]:
                choose_model(brain, " ".join(choice))
                continue
            case ["/nuova"]:
                runner.run(brain.reset())
                print("Conversazione azzerata.")
                continue
        try:
            runner.run(print_turn(brain, text))
        except KeyboardInterrupt:
            print(f"\n{DIM}interrotto{RESET}")
        except BrainError as e:
            print(f"\n{e}")


async def converse(
    brain: Brain, settings: Settings, services: Services, with_panel: bool, window: bool
) -> bool:
    """Conversa finché non viene fermato; restituisce se poi va riavviato."""
    # Import qui: caricano librerie pesanti, inutili alla chat
    from jarvis.panel import Panel, PortBusy, reopen_window, serve
    from jarvis.phone import PORT, Phone, tailscale_installed
    from jarvis.voice import talk

    adviser = build_brain(settings)  # valuta la posta: senza tool, non può farsi manovrare
    thinker = build_thinker(settings, services)
    try:
        if with_panel:
            async with Panel(brain, settings=settings).open(window) as panel:
                panel.services = services
                services.windows.on_screen = lambda: panel.watched
                phone = serve(Phone(panel).app, PORT) if tailscale_installed() else nullcontext()
                async with phone:
                    try:
                        return await panel.run_until_exit(
                            talk(
                                brain,
                                settings,
                                panel,
                                lambda stt, tts, session: services.run(
                                    brain,
                                    adviser,
                                    thinker,
                                    stt,
                                    tts,
                                    session.announce,
                                    panel.show,
                                ),
                            )
                        )
                    finally:
                        panel.disconnect()
        else:
            await talk(
                brain,
                settings,
                background=lambda stt, tts, session: services.run(
                    brain,
                    adviser,
                    thinker,
                    stt,
                    tts,
                    session.announce,
                    lambda name, data: None,
                ),
            )
            return False
    except PortBusy:
        if not await reopen_window():
            raise
        print("Jarvis è già acceso: ecco la finestra.")
        return False
    finally:
        await adviser.close()
        await thinker.close()


def relaunch(environment: dict[str, str], window: bool = False) -> None:
    """Accende Jarvis in un processo nuovo, con il terminale ridotto a icona.

    Su Mac prende il posto di questo, nello stesso terminale.
    """
    options = [] if window else ["--senza-finestra"]
    if sys.platform != "win32":
        os.execve(sys.executable, [sys.executable, "-m", "jarvis", *options], environment)
    minimized = subprocess.STARTUPINFO(
        dwFlags=subprocess.STARTF_USESHOWWINDOW,
        wShowWindow=7,  # SW_SHOWMINNOACTIVE
    )
    subprocess.Popen(
        "cmd /c title Jarvis (chiudi per spegnerlo) & "
        f'"{sys.executable}" -m jarvis {" ".join(options)} || pause',
        env=environment,
        startupinfo=minimized,
        creationflags=subprocess.CREATE_NEW_CONSOLE,
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="jarvis", description="Assistente personale")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--voce", action="store_true", help="solo voce, senza pannello")
    mode.add_argument("--chat", action="store_true", help="chat scritta nel terminale")
    mode.add_argument("--google", action="store_true", help="collega contatti e calendario Google")
    mode.add_argument("--telefono", action="store_true", help="collega il telefono, una volta sola")
    mode.add_argument("--configura", action="store_true", help="configurazione guidata")
    mode.add_argument("--passo", help=argparse.SUPPRESS)  # dal programma di installazione
    mode.add_argument("--prepara", action="store_true", help=argparse.SUPPRESS)
    # Dopo un riavvio la finestra è già aperta e si ricollega da sola
    parser.add_argument("--senza-finestra", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.chat and sys.platform not in ("win32", "darwin"):
        parser.error("voce e pannello funzionano solo su Windows e Mac: usa --chat")

    logging.basicConfig(level=logging.ERROR, format="%(levelname)s %(name)s: %(message)s")
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    environment = dict(os.environ)  # senza .env, che un riavvio deve rileggere
    if args.passo:
        from jarvis.wizard import run_step

        answer = run_step(args.passo, json.load(sys.stdin))
        print(f"\n{json.dumps(answer, ensure_ascii=False)}")
        return
    if args.configura:  # prima di leggere il .env, che può mancare o essere sbagliato
        from jarvis.wizard import run_wizard

        try:
            launch = run_wizard()
        except (KeyboardInterrupt, EOFError):
            print("\nConfigurazione interrotta: per riprenderla ripeti il comando di prima.")
            return
        if launch:
            relaunch(environment, window=True)
        return
    load_dotenv(find_dotenv(usecwd=True))
    if args.prepara:
        from jarvis.wizard import prepare_models

        prepare_models()
        return

    try:
        settings = Settings.from_env()
    except ConfigError as e:
        sys.exit(str(e))

    if args.google:
        from jarvis.google import connect_google

        try:
            connect_google(settings)
        except ConfigError as e:
            sys.exit(str(e))
        print("Google collegato. Se Jarvis è acceso, riavvialo.")
        return

    if args.telefono:
        from jarvis.phone import connect_phone

        try:
            print(f"Fatto. Sul telefono, con Tailscale acceso, apri {connect_phone()}")
        except ConfigError as e:
            sys.exit(str(e))
        return

    create_personal_files()
    user_location.default_city = settings.city
    guard = Guard()
    services = Services(settings, guard)
    commands = (
        Commands(guard, name=settings.name, windows=services.windows)
        if sys.platform in ("win32", "darwin")
        else None
    )
    tools = [*basic_tools(guard), *services.tools, *(commands.tools() if commands else [])]
    if commands:
        tools += services.calendar_tools(commands.propose)
    if not args.chat:  # nella chat nessuno guarda l'orologio
        tools += services.background_tools
    brain = build_brain(settings, tools, guard, lambda: services.notebook.memory, commands)
    restart = False
    with asyncio.Runner() as runner:
        try:
            if args.chat:
                runner.run(brain.prepare())
                print(f"Jarvis online ({brain.models[0]}).\n{HELP}")
                repl(runner, brain)
            else:
                restart = runner.run(
                    converse(
                        brain,
                        settings,
                        services,
                        with_panel=not args.voce,
                        window=not args.senza_finestra,
                    )
                )
        except KeyboardInterrupt:
            print("\nA presto.")
        except ConfigError as e:
            sys.exit(str(e))
        finally:
            runner.run(services.close())
            runner.run(brain.close())
    if restart:  # solo ora porta, microfono e GPU sono liberi
        relaunch(environment)
