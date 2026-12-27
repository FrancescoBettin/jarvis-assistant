"""Configurazione guidata, con `jarvis --configura`: domande nel terminale che compilano il .env.

Per ogni servizio spiega cosa fare, apre la pagina giusta e prova la chiave prima di salvarla.
"""

import asyncio
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import webbrowser
from collections.abc import Callable
from getpass import getpass
from pathlib import Path
from typing import Any

import httpx2
import segno
from dotenv import dotenv_values, set_key

from jarvis import google
from jarvis.config import DATA_DIR, NAME, ConfigError, Settings
from jarvis.mail import Mailbox
from jarvis.phone import connect_phone, phone_address
from jarvis.telegram import Telegram, TelegramError
from jarvis.toolkit import ToolError

ROOT = DATA_DIR.parent
TIMEOUT = 15.0
TELEGRAM_WAIT = 5 * 60
GEMINI_MODELS = "https://generativelanguage.googleapis.com/v1beta/models"
TAILSCALE = "https://tailscale.com/download"

PHONE_STEPS = """Jarvis sul telefono, in due passi.

1. Installa Tailscale ed entra con lo stesso account del computer.
Android: https://play.google.com/store/apps/details?id=com.tailscale.ipn
iPhone: https://apps.apple.com/app/tailscale/id1470499037

2. Con Tailscale attivo e Jarvis acceso, apri questo indirizzo in Chrome o in Safari, e dal menu \
scegli «Aggiungi a schermata Home»:
{address}"""

BOLD, DIM, GREEN, YELLOW, RESET = "\033[1m", "\033[2m", "\033[32m", "\033[33m", "\033[0m"

PROBLEMS = (ConfigError, ToolError, TelegramError, OSError)


# Il file .env


class EnvFile:
    def __init__(self, root: Path = ROOT) -> None:
        self._file, self._example = root / ".env", root / ".env.example"

    def __getitem__(self, key: str) -> str:
        return (dotenv_values(self._file).get(key) or "") if self._file.exists() else ""

    def save(self, **values: str) -> None:
        if not self._file.exists():
            shutil.copyfile(self._example, self._file)
            self._file.chmod(0o600)  # contiene le chiavi; su Windows bastano i permessi utente
        for key, value in values.items():
            set_key(self._file, key, value)

    @property
    def has_brain(self) -> bool:
        """Se c'è almeno un modello che può rispondere."""
        return bool(self["JARVIS_GROQ_KEY"] or self["JARVIS_GEMINI_KEY"])


# Domande


def title(text: str) -> None:
    print(f"\n{BOLD}{text}{RESET}\n{'─' * len(text)}")


def good(text: str) -> None:
    print(f"{GREEN}✓ {text}{RESET}")


def bad(problem: object) -> None:
    print(f"{YELLOW}✗ {str(problem).removesuffix('.')}.{RESET}")


def ask(question: str, default: str = "") -> str:
    hint = f" {DIM}[{default}]{RESET}" if default else ""
    return input(f"{question}{hint}: ").strip() or default


def ask_secret(question: str) -> str:
    """Come ask, ma ciò che si incolla non resta scritto nel terminale."""
    typed = getpass(f"{question} {DIM}(incolla e premi Invio: non si vede){RESET}: ")
    secret = "".join(c for c in typed if c.isprintable()).strip()
    if secret:
        print(f"{DIM}  ricevuti {len(secret)} caratteri{RESET}")
    elif typed:  # nelle vecchie finestre Ctrl+V non incolla
        print("  Non è arrivato niente: per incollare usa il tasto destro del mouse.")
        return ask_secret(question)
    return secret


def yes(question: str, default: bool = True) -> bool:
    answer = input(f"{question} {DIM}[{'S/n' if default else 's/N'}]{RESET}: ").strip().lower()
    return answer.startswith(("s", "y")) if answer else default


def visit(what: str, url: str) -> None:
    """Un passo da fare sul web: apre la pagina e aspetta."""
    print(f"\n• {what}\n  {DIM}{url}{RESET}")
    input("  Invio per aprire la pagina...")
    webbrowser.open(url)
    input("  Invio quando hai fatto...")


def until_valid(attempt: Callable[[], str | None]) -> None:
    """Ripete finché attempt riesce, e dice com'è andata; None se l'utente ha saltato."""
    while True:
        try:
            done = attempt()
        except PROBLEMS as e:
            bad(e)
            if not yes("Riprovi?"):
                return
        else:
            good(done) if done else print("Saltato.")
            return


def wanted(what: str, ready: bool) -> bool:
    """Se configurare un servizio: di base sì, a meno che non ci sia già."""
    if ready:
        return yes(f"{what}: già configurato. Lo rifai?", default=False)
    return yes(f"{what}: lo configuri?")


# I passi


def save_identity(env: EnvFile, user_name: str, name: str) -> None:
    if not re.fullmatch(NAME, name := name or Settings.name):
        raise ConfigError("Il nome dell'assistente dev'essere una parola sola, da 3 a 20 lettere")
    env.save(JARVIS_USER_NAME=user_name, JARVIS_NAME=name)


def set_identity(env: EnvFile) -> None:
    user_name = ask("Come ti chiami", env["JARVIS_USER_NAME"])
    while not re.fullmatch(
        NAME, name := ask("Come vuoi chiamare l'assistente", env["JARVIS_NAME"] or Settings.name)
    ):
        bad("Dev'essere una parola sola, da 3 a 20 lettere")
    save_identity(env, user_name, name)


def set_models(env: EnvFile) -> None:
    print(
        "I modelli che ragionano stanno su internet, e si usano con una chiave gratuita.\n"
        "Ne basta una. Con entrambe, quando la prima è al limite subentra la seconda."
    )
    while True:
        if wanted(
            "\nGroq, consigliato: serve anche per cercare sul web", bool(env["JARVIS_GROQ_KEY"])
        ):
            visit(
                "Accedi, premi «Create API Key», dalle un nome e copia la chiave: si vede una "
                "volta sola.",
                "https://console.groq.com/keys",
            )
            until_valid(lambda: _set_groq(env))
        print(
            "\nQuando risponde Gemini riceve tutta la conversazione, agenda e posta comprese, e\n"
            "nel piano gratuito Google la usa per migliorare i suoi prodotti."
        )
        if wanted("Gemini, di riserva", bool(env["JARVIS_GEMINI_KEY"])):
            visit("Accedi, crea una chiave e copiala.", "https://aistudio.google.com/apikey")
            until_valid(lambda: _set_gemini(env))
        if env.has_brain:
            return
        bad("Senza almeno una delle due chiavi Jarvis non può rispondere")


def _set_groq(env: EnvFile) -> str | None:
    return save_groq(env, key) if (key := ask_secret("Chiave di Groq")) else None


def save_groq(env: EnvFile, key: str) -> str:
    if not key:
        raise ConfigError("Incolla la chiave")
    check_key("Groq", f"{Settings.base_url}/models", {"Authorization": f"Bearer {key}"})
    env.save(JARVIS_GROQ_KEY=key)
    return "Groq funziona"


def _set_gemini(env: EnvFile) -> str | None:
    return save_gemini(env, key) if (key := ask_secret("Chiave di Gemini")) else None


def save_gemini(env: EnvFile, key: str) -> str:
    if not key:
        raise ConfigError("Incolla la chiave")
    check_key("Gemini", GEMINI_MODELS, {"x-goog-api-key": key})
    env.save(JARVIS_GEMINI_KEY=key)
    return "Gemini funziona"


def set_google(env: EnvFile, data: Path = DATA_DIR) -> None:
    ready = bool(env["JARVIS_GOOGLE_SECRET"]) and (data / google.FILE).exists()
    if not wanted("Calendario e rubrica di Google", ready):
        return
    if not (env["JARVIS_GOOGLE_ID"] and env["JARVIS_GOOGLE_SECRET"]) or yes(
        "Vuoi creare un nuovo client? Con no, rinnovo solo il consenso", default=False
    ):
        _create_google_client()
        until_valid(lambda: _connect_google(env, data, new=True))
    else:
        until_valid(lambda: _connect_google(env, data, new=False))


def _create_google_client() -> None:
    console = "https://console.cloud.google.com"
    print(
        "Google dà questi dati solo a un'applicazione registrata: la registri a tuo nome, gratis\n"
        "e una volta sola. Sono sei passi, una decina di minuti. Usa sempre lo stesso account; i\n"
        "nomi delle voci possono cambiare un po'."
    )
    visit(
        "Crea un progetto e chiamalo «Jarvis». Poi controlla che in alto sia selezionato quello.",
        f"{console}/projectcreate",
    )
    visit(
        "Premi «Abilita» per la People API: è la rubrica.",
        f"{console}/apis/library/people.googleapis.com",
    )
    visit(
        "Premi «Abilita» per la Google Calendar API.",
        f"{console}/apis/library/calendar-json.googleapis.com",
    )
    visit(
        "Premi «Inizia»: scrivi il nome dell'app e la tua email, e come pubblico scegli «Esterno».",
        f"{console}/auth/overview",
    )
    visit(
        "Premi «Pubblica app». Se preferisci lasciarla «In fase di test», aggiungi la tua email\n"
        "  agli utenti di test: il collegamento andrà rinnovato ogni sette giorni.",
        f"{console}/auth/audience",
    )
    visit(
        "Crea un client di tipo «App desktop» e copia ID e secret. Non chiudere la finestra\n"
        "  prima di averli incollati qui: il secret si vede solo in quel momento.",
        f"{console}/auth/clients",
    )


def _connect_google(env: EnvFile, data: Path, new: bool) -> str | None:
    client_id, secret = env["JARVIS_GOOGLE_ID"], env["JARVIS_GOOGLE_SECRET"]
    if new:
        if not (client_id := ask("ID client")):
            return None
        if not (secret := ask_secret("Secret")):
            return None
    print(
        "\nOra il consenso: spunta tutte le caselle. Google avvisa che l'app non è verificata,\n"
        "perché è la tua: si prosegue da «Avanzate»."
    )
    return save_google(env, data, client_id, secret)


def save_google(env: EnvFile, data: Path, google_id: str, secret: str) -> str:
    """Senza secret rinnova il consenso con quello che c'è già."""
    if not google_id.endswith(".apps.googleusercontent.com"):
        raise ConfigError("L'ID client finisce con .apps.googleusercontent.com: ricontrolla")
    if google_id == env["JARVIS_GOOGLE_ID"]:
        secret = secret or env["JARVIS_GOOGLE_SECRET"]
    if not secret:
        raise ConfigError("Incolla anche il secret")
    google.connect_google(Settings(google_id=google_id, google_secret=secret), data)
    env.save(JARVIS_GOOGLE_ID=google_id, JARVIS_GOOGLE_SECRET=secret)
    return "Google è collegato"


def set_telegram(env: EnvFile) -> None:
    ready = bool(env["JARVIS_TELEGRAM_TOKEN"] and env["JARVIS_TELEGRAM_CHAT"])
    if not wanted("Telegram, per parlargli dal telefono e ricevere gli avvisi", ready):
        return
    visit(
        "Scrivi /newbot a BotFather, scegli un nome e un nome utente che finisca con «bot», e\n"
        "  copia il token.",
        "https://t.me/BotFather",
    )
    until_valid(lambda: _set_telegram(env))


def _set_telegram(env: EnvFile) -> str | None:
    return save_telegram(env, token) if (token := ask_secret("Token del bot")) else None


def save_telegram(env: EnvFile, token: str) -> str:
    if not re.fullmatch(r"\d+:[\w-]+", token):
        raise ConfigError("Il token è fatto così: 123456789:ABC... Ricopialo da BotFather")
    chat = asyncio.run(pair_telegram(token))
    env.save(JARVIS_TELEGRAM_TOKEN=token, JARVIS_TELEGRAM_CHAT=str(chat))
    return "Telegram è collegato: risponderà solo a te"


async def pair_telegram(token: str) -> int:
    """La chat dell'utente: quella da cui arriva il codice contenuto nel link."""
    bot = Telegram(token, None)
    try:
        link, code = await bot.invite()
        print(f"\n• Apri il tuo bot e premi «Avvia», così so qual è la tua chat.\n  {link}")
        webbrowser.open(link)
        print("  Ti aspetto...")
        async with asyncio.timeout(TELEGRAM_WAIT):
            return await bot.wait_for(code)
    except TimeoutError:
        raise ConfigError("Non è arrivato nessun messaggio") from None
    except TelegramError as e:
        if e.status in (401, 404):
            raise ConfigError("Telegram non riconosce il token: ricopialo") from None
        if e.status == 409:
            raise ConfigError("Un altro Jarvis sta già usando questo bot: spegnilo") from None
        raise
    finally:
        await bot.close()


def set_mail(env: EnvFile) -> None:
    ready = bool(env["JARVIS_MAIL_USER"] and env["JARVIS_MAIL_PASSWORD"])
    if not wanted("Posta, in sola lettura", ready):
        return
    if yes("È Gmail?"):
        visit(
            "Serve la verifica in due passaggi: attivala, se non c'è.",
            "https://myaccount.google.com/signinoptions/twosv",
        )
        visit(
            "Crea una password per le app e copiala. Non è quella dell'account.",
            "https://myaccount.google.com/apppasswords",
        )
        server = Settings.mail_server
    else:
        server = ask("Server IMAP, per esempio imap.example.com", env["JARVIS_MAIL_SERVER"])
    until_valid(lambda: _set_mail(env, server))


def _set_mail(env: EnvFile, server: str) -> str | None:
    user = ask("Indirizzo email", env["JARVIS_MAIL_USER"])
    if not user or not (password := ask_secret("Password")):
        return None
    return save_mail(env, user, password, server)


def save_mail(env: EnvFile, mail_user: str, password: str, mail_server: str) -> str:
    if not (mail_user and password):
        raise ConfigError("Servono indirizzo e password")
    server = mail_server or Settings.mail_server
    asyncio.run(Mailbox(server, mail_user, password).after({}))  # entra, senza scaricare messaggi
    env.save(JARVIS_MAIL_USER=mail_user, JARVIS_MAIL_PASSWORD=password, JARVIS_MAIL_SERVER=server)
    return "La posta è collegata"


def set_phone(env: EnvFile) -> None:
    if not wanted("Jarvis sul telefono, come un'app", bool(phone_address())):
        return
    visit(
        "Passa da Tailscale, una rete privata e gratuita tra i tuoi dispositivi. Installalo su\n"
        "  questo computer e accedi.",
        TAILSCALE,
    )
    print("\nSe si apre una pagina di Tailscale, dai il consenso: serve alla connessione sicura.")
    until_valid(lambda: save_phone(env))
    if address := phone_address():
        print(f"\n{PHONE_STEPS.format(address=address)}")


def save_phone(env: EnvFile) -> str:
    """Pubblica la pagina per il telefono e, se c'è Telegram, manda lì i link per installarla."""
    address = connect_phone()
    if not (env["JARVIS_TELEGRAM_TOKEN"] and env["JARVIS_TELEGRAM_CHAT"]):
        return "Il computer è pronto per il telefono"
    try:
        asyncio.run(_send_links(env, PHONE_STEPS.format(address=address)))
    except TelegramError:  # restano i codici da inquadrare
        return "Il computer è pronto per il telefono, ma su Telegram i link non sono arrivati"
    return "I link sono arrivati su Telegram: puoi continuare da lì"


async def _send_links(env: EnvFile, text: str) -> None:
    bot = Telegram(env["JARVIS_TELEGRAM_TOKEN"], int(env["JARVIS_TELEGRAM_CHAT"]))
    try:
        await bot.send(text)
    finally:
        await bot.close()


def finish(env: EnvFile, root: Path = ROOT) -> None:
    print("Scarico i modelli per ascoltare e parlare: fino a 2 GB, una volta sola.")
    if subprocess.run([sys.executable, "-m", "jarvis", "--prepara"], cwd=root).returncode:
        bad("La voce non è pronta, e il motivo è qui sopra. Jarvis ci riproverà all'avvio")
    desktop = yes("\nMetto Jarvis sulla scrivania?")
    startup = yes("Lo avvio all'accensione del computer?", default=False)
    if desktop or startup:
        try:
            create_shortcuts(root, desktop, startup)
        except PROBLEMS as e:
            bad(e)


def check_key(service: str, url: str, headers: dict[str, str]) -> None:
    try:
        response = httpx2.get(url, headers=headers, timeout=TIMEOUT)
    except UnicodeEncodeError:
        raise ConfigError("La chiave contiene caratteri strani: ricopiala") from None
    except httpx2.HTTPError:
        raise ConfigError(f"{service} non è raggiungibile: controlla la connessione") from None
    if response.status_code in (400, 401, 403):
        raise ConfigError(f"{service} non accetta questa chiave: ricopiala")
    if response.is_error:
        raise ConfigError(f"{service} ha un problema ({response.status_code}): riprova tra poco")


# Collegamenti per avviare Jarvis

# I percorsi arrivano dall'ambiente: così spazi e virgolette non contano
WINDOWS_SHORTCUTS = """
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
foreach ($place in $env:JARVIS_PLACES -split ',') {
    $link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath($place)) 'Jarvis.lnk'))
    if ($link.WorkingDirectory -eq $env:JARVIS_ROOT) { continue }
    $link.TargetPath = $env:ComSpec
    $link.Arguments = '/c title Jarvis (chiudi per spegnerlo) & "' +
        $env:JARVIS_PYTHON + '" -m jarvis || pause'
    $link.WorkingDirectory = $env:JARVIS_ROOT
    $link.IconLocation = (Join-Path $env:JARVIS_ROOT 'src\\jarvis\\web\\icon.ico') + ',0'
    $link.WindowStyle = 7
    $link.Save()
}
"""


def create_shortcuts(root: Path, desktop: bool, startup: bool) -> None:
    """Sulla scrivania e all'accensione. Quelli che avviano già questo Jarvis non si toccano."""
    if sys.platform != "win32":
        create_mac_shortcuts(root, Path.home(), desktop, startup)
        return
    places = [name for name, on in (("Desktop", desktop), ("Startup", startup)) if on]
    paths = {
        "JARVIS_PLACES": ",".join(places),
        "JARVIS_ROOT": str(root),
        "JARVIS_PYTHON": sys.executable,
    }
    done = subprocess.run(
        ["powershell", "-NoProfile", "-Command", WINDOWS_SHORTCUTS],
        env=os.environ | paths,
        capture_output=True,
    )
    if done.returncode:
        raise ConfigError("Windows non ha creato i collegamenti")


def create_mac_shortcuts(root: Path, home: Path, desktop: bool, startup: bool) -> None:
    """Passano dal Terminale perché è a lui che macOS concede microfono e automazione."""
    if desktop:
        _write_starter(root, home / "Desktop")
    if startup:
        at_login = _write_starter(root, root / "data")
        agents = home / "Library" / "LaunchAgents"
        agents.mkdir(parents=True, exist_ok=True)
        agent = {
            "Label": "jarvis.avvio",
            "ProgramArguments": ["/usr/bin/open", "-a", "Terminal", str(at_login)],
            "RunAtLoad": True,
        }
        (agents / "jarvis.avvio.plist").write_bytes(plistlib.dumps(agent))


def _write_starter(root: Path, folder: Path) -> Path:
    file = folder / "Jarvis.command"
    folder.mkdir(exist_ok=True)
    python = shlex.quote(sys.executable)
    file.write_text(
        f"#!/bin/bash\ncd {shlex.quote(str(root))} && exec {python} -m jarvis\n",
        encoding="utf-8",
        newline="\n",
    )
    file.chmod(0o755)
    return file


def prepare_models() -> None:
    """Scarica i modelli vocali e li prova. Gira in un processo a parte, che poi libera la GPU."""
    from jarvis.speech import SpeechToText, TextToSpeech, model_file
    from jarvis.voiceprint import MODEL

    print("Udito...")
    ears = SpeechToText()
    print("Voce...")
    TextToSpeech(os.getenv("JARVIS_VOICE") or Settings.voice, Settings.voice_speed)
    model_file(MODEL)
    good(f"La voce è pronta. Per capirti usa {'la scheda video' if ears.on_gpu else 'la CPU'}")


STEPS: tuple[tuple[str, Callable[[EnvFile], None]], ...] = (
    ("Tu e lui", set_identity),
    ("Intelligenza", set_models),
    ("Google", set_google),
    ("Telegram", set_telegram),
    ("Telefono", set_phone),
    ("Posta", set_mail),
    ("Voce e avvio", finish),
)


def run_wizard() -> bool:
    """Fa tutte le domande; restituisce se poi accendere Jarvis."""
    print(
        f"\n{BOLD}J.A.R.V.I.S.{RESET}\n"
        "Ti faccio qualche domanda, un passo per volta. Le risposte restano nel file .env, su\n"
        "questo computer. Invio accetta la risposta tra parentesi o salta; Ctrl+C interrompe, e\n"
        "quello che hai già fatto resta."
    )
    env = EnvFile()
    for number, (name, step) in enumerate(STEPS, 1):
        title(f"{number}/{len(STEPS)}  {name}")
        step(env)
    print(f"\n{BOLD}Fatto.{RESET} Per cambiare qualcosa, da {ROOT}:\nuv run jarvis --configura")
    print("Se Jarvis è già acceso, riavvialo dal suo tasto di accensione.")
    return yes("Lo accendo ora?")


# I passi per il programma di installazione (installer/setup.py)

SHOWN = {  # i valori che si possono rileggere; delle chiavi si dice solo se ci sono
    "user_name": "JARVIS_USER_NAME",
    "name": "JARVIS_NAME",
    "google_id": "JARVIS_GOOGLE_ID",
    "mail_user": "JARVIS_MAIL_USER",
    "mail_server": "JARVIS_MAIL_SERVER",
}


def read_state(env: EnvFile, data: Path = DATA_DIR) -> dict[str, Any]:
    def has(*keys: str) -> bool:
        return all(env[key] for key in keys)

    address = phone_address()
    return {
        "values": {name: env[key] for name, key in SHOWN.items()},
        "done": {
            "identita": has("JARVIS_NAME"),
            "groq": has("JARVIS_GROQ_KEY"),
            "gemini": has("JARVIS_GEMINI_KEY"),
            "google": has("JARVIS_GOOGLE_ID", "JARVIS_GOOGLE_SECRET")
            and (data / google.FILE).exists(),
            "telegram": has("JARVIS_TELEGRAM_TOKEN", "JARVIS_TELEGRAM_CHAT"),
            "telefono": bool(address),
            "posta": has("JARVIS_MAIL_USER", "JARVIS_MAIL_PASSWORD"),
        },
        "phone": {
            "address": address,
            "codes": [qr_code(TAILSCALE), qr_code(address)] if address else [],
        },
        "brain": env.has_brain,
    }


def qr_code(text: str) -> list[str]:
    """Le righe del codice da inquadrare, un carattere per quadretto: 1 è scuro."""
    return ["".join(map(str, row)) for row in segno.make_qr(text).matrix]


def _finish(env: EnvFile, values: dict[str, str]) -> None:
    if values.get("desktop") or values.get("startup"):
        create_shortcuts(ROOT, bool(values.get("desktop")), bool(values.get("startup")))
    if values.get("launch"):
        launch()


def launch() -> None:
    if sys.platform == "win32":
        from jarvis.cli import relaunch

        relaunch(dict(os.environ), window=True)
    else:  # dal Terminale, che ha il permesso di usare il microfono
        subprocess.run(["open", "-a", "Terminal", _write_starter(ROOT, ROOT / "data")], check=True)


ACTIONS: dict[str, Callable[[EnvFile, dict[str, str]], object]] = {
    "stato": lambda env, values: None,
    "identita": lambda env, values: save_identity(env, **values),
    "groq": lambda env, values: save_groq(env, **values),
    "gemini": lambda env, values: save_gemini(env, **values),
    "google": lambda env, values: save_google(env, DATA_DIR, **values),
    "telegram": lambda env, values: save_telegram(env, **values),
    "telefono": lambda env, values: save_phone(env),
    "posta": lambda env, values: save_mail(env, **values),
    "fine": _finish,
}


def run_step(name: str, values: dict[str, str], env: EnvFile | None = None) -> dict[str, Any]:
    """Un passo solo, senza domande. Restituisce com'è andata e, se bene, il nuovo stato."""
    env = env or EnvFile()
    try:
        said = ACTIONS[name](env, values)
    except PROBLEMS as e:
        return {"ok": False, "message": f"{str(e).removesuffix('.')}."}
    if name == "stato":
        return read_state(env)
    return {"ok": True, "message": said or "", "state": read_state(env)}
