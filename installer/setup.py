"""Il programma di installazione: una finestra che installa Jarvis e poi lo configura.

Contiene il codice di Jarvis e uv, che scarica Python e le librerie. Le chiavi le prova e le salva
il Jarvis appena installato (wizard.py, con --passo): qui ci sono solo le pagine. Usa soltanto la
libreria standard, così il programma resta piccolo. Si crea con build.py.
"""

import ctypes
import json
import os
import platform
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import traceback
import urllib.request
import webbrowser
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, ttk

WINDOWS = sys.platform == "win32"
BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).parent / "build"))
UV = BUNDLE / ("uv.exe" if WINDOWS else "uv")
VC_REDIST = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
PANEL_PORT = 8770
NEEDED_GB = 7
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

DEEP, FIELD, LINE = "#020b17", "#0b1c2f", "#1d4a75"
ARC, ICE, MIST = "#2f9dff", "#dcf1ff", "#86abc9"
GOOD, WARN = "#43e08f", "#ffc27a"
FONT = "Segoe UI" if WINDOWS else "Helvetica Neue"

GOOGLE = "https://console.cloud.google.com"


class Problem(Exception):
    """Qualcosa che non va, spiegato per l'utente."""


# Installazione


def check_computer() -> None:
    if WINDOWS:
        if os.environ.get("PROCESSOR_ARCHITECTURE") != "AMD64":
            raise Problem("Serve un PC a 64 bit con processore Intel o AMD.")
    elif int(platform.mac_ver()[0].split(".")[0]) < 14:
        raise Problem("Serve macOS 14 o successivo.")


def jarvis_running() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PANEL_PORT), timeout=0.3):
            return True
    except OSError:
        return False


def check_folder(folder: Path) -> None:
    if (folder / ".git").exists():
        raise Problem("Questa è la cartella di sviluppo, con git: scegline un'altra.")
    if folder.exists() and any(folder.iterdir()) and not (folder / "src" / "jarvis").exists():
        raise Problem("La cartella contiene altro: scegline una vuota o nuova.")
    existing = next(parent for parent in (folder, *folder.parents) if parent.exists())
    installed = (folder / ".venv").exists()
    if not installed and shutil.disk_usage(existing).free < NEEDED_GB * 1e9:
        raise Problem(f"Servono circa {NEEDED_GB} GB liberi su questo disco.")


def python_of(folder: Path) -> Path:
    return folder / ".venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")


def clean_environment() -> dict[str, str]:
    """Senza ciò che PyInstaller prepara per sé, che confonderebbe il Python di Jarvis."""
    changed = ("TCL_LIBRARY", "TK_LIBRARY", "PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV")
    kept = {key: value for key, value in os.environ.items() if key not in changed}
    for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        kept.pop(name, None)
        if original := os.environ.get(f"{name}_ORIG"):
            kept[name] = original
    return kept | {"PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1"}


def start(command: list[str | Path], folder: Path) -> subprocess.Popen:
    return subprocess.Popen(
        [str(part) for part in command],
        cwd=folder,
        env=clean_environment(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW,
    )


def install(folder: Path, say: Callable[[str], None], started: Callable[[subprocess.Popen], None]):
    """Mette in folder il programma e ciò che gli serve. Chiavi e dati, se ci sono, restano."""
    check_computer()
    check_folder(folder)
    say("Copio Jarvis...")
    folder.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(folder / "src", ignore_errors=True)  # il codice vecchio va via tutto
    with zipfile.ZipFile(BUNDLE / "jarvis.zip") as package:
        package.extractall(folder)
    if WINDOWS:
        install_vc_redist(say)
    say("Scarico Python e le librerie: qualche minuto...")
    process = start([UV, "sync", "--locked", "--no-dev"], folder)
    started(process)
    lines = []
    for line in process.stdout:
        if line := line.strip():
            lines.append(line)
            say(line)
    if process.wait():
        raise Problem("Installazione non riuscita. " + " ".join(lines[-3:]))


def install_vc_redist(say: Callable[[str], None]) -> None:
    """Le librerie di Microsoft che servono ai modelli vocali: su un Windows nuovo mancano."""
    if (Path(os.environ["SystemRoot"]) / "System32" / "msvcp140_1.dll").exists():
        return
    say("Installo le librerie Visual C++ di Microsoft: Windows chiede conferma...")
    with tempfile.TemporaryDirectory() as folder:
        setup = Path(folder) / "vc_redist.x64.exe"
        urllib.request.urlretrieve(VC_REDIST, setup)
        # Da PowerShell perché chiede i permessi di amministratore, che un avvio diretto rifiuta
        command = (
            "exit (Start-Process $env:JARVIS_SETUP '/install /passive /norestart' "
            "-Verb RunAs -Wait -PassThru).ExitCode"
        )
        done = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            env=os.environ | {"JARVIS_SETUP": str(setup)},
            creationflags=NO_WINDOW,
        )
    if done.returncode not in (0, 1638, 3010):  # già presente, o da completare al riavvio
        raise Problem("Le librerie Visual C++ non si sono installate: riprova e dai la conferma.")


def ask_jarvis(
    folder: Path,
    step: str,
    values: dict[str, str] | None = None,
    started: Callable[[subprocess.Popen], None] = lambda _: None,
) -> dict:
    """Fa fare un passo al Jarvis installato. I valori passano da stdin: contengono le chiavi."""
    process = start([python_of(folder), "-m", "jarvis", "--passo", step], folder)
    started(process)
    output, _ = process.communicate(json.dumps(values or {}))
    lines = output.strip().splitlines()
    try:
        return json.loads(lines[-1])
    except (IndexError, ValueError):
        detail = lines[-1] if lines else "nessuna risposta"
        raise Problem(f"Qualcosa è andato storto: {detail}") from None


# Pagine


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    secret: bool = False


@dataclass(frozen=True)
class Page:
    name: str
    title: str
    text: str
    step: str = ""  # il passo di wizard.py che prova e salva
    todo: tuple[tuple[str, str], ...] = ()  # cosa fare sul web, e dove
    fields: tuple[Field, ...] = ()
    button: str = "Prova e salva"
    busy: str = "Controllo..."
    optional: bool = True
    skips: int = 1  # di quante pagine va avanti chi salta
    codes: bool = False  # mostra i codici da inquadrare con il telefono


PAGES = (
    Page(
        "Tu e lui",
        "Tu e lui",
        "Le risposte restano in un file su questo computer. Per il meteo Jarvis usa la tua "
        "posizione: su Mac, alla prima accensione, il browser ti chiede il permesso.",
        "identita",
        fields=(
            Field("user_name", "Come ti chiami"),
            Field(
                "name", "Il nome dell'assistente: una parola sola, quella che dirai per svegliarlo"
            ),
        ),
        button="Salva",
        optional=False,
    ),
    Page(
        "Groq",
        "Groq: l'intelligenza",
        "I modelli che ragionano stanno su internet e si usano con una chiave personale, gratuita. "
        "Serve questa o quella di Gemini, alla pagina dopo. Groq è consigliata: con questa Jarvis "
        "cerca anche sul web.",
        "groq",
        (
            (
                "Accedi, premi «Create API Key», dalle un nome e copia la chiave: si vede una "
                "volta sola.",
                "https://console.groq.com/keys",
            ),
        ),
        (Field("key", "Chiave di Groq", secret=True),),
    ),
    Page(
        "Gemini",
        "Gemini: la riserva",
        "Risponde quando Groq è al limite. Riceve tutta la conversazione, agenda e posta comprese, "
        "e nel piano gratuito Google la usa per migliorare i suoi prodotti: se non ti va, salta.",
        "gemini",
        (("Accedi, crea una chiave e copiala.", "https://aistudio.google.com/apikey"),),
        (Field("key", "Chiave di Gemini", secret=True),),
    ),
    Page(
        "Google: progetto",
        "Calendario e rubrica di Google",
        "Google li dà solo a un'applicazione registrata: la registri a tuo nome, gratis e una "
        "volta sola. Una decina di minuti, sempre con lo stesso account. I nomi delle voci "
        "possono cambiare un po'.",
        todo=(
            (
                "Crea un progetto, per esempio «Jarvis», e controlla che in alto sia selezionato.",
                f"{GOOGLE}/projectcreate",
            ),
            (
                "Premi «Abilita» per la People API, cioè la rubrica.",
                f"{GOOGLE}/apis/library/people.googleapis.com",
            ),
            (
                "Premi «Abilita» per la Google Calendar API.",
                f"{GOOGLE}/apis/library/calendar-json.googleapis.com",
            ),
            (
                "Premi «Inizia»: nome dell'app, la tua email e, come pubblico, «Esterno».",
                f"{GOOGLE}/auth/overview",
            ),
        ),
        button="Avanti",
        skips=2,
    ),
    Page(
        "Google: accesso",
        "Collega Google a Jarvis",
        "Ultimi due passi nella console, poi il consenso.",
        "google",
        (
            (
                "Premi «Pubblica app». Se la lasci in fase di test, aggiungi la tua email agli "
                "utenti di test: il collegamento andrà rinnovato ogni sette giorni.",
                f"{GOOGLE}/auth/audience",
            ),
            (
                "Crea un client di tipo «App desktop» e copia subito ID e secret: il secret si "
                "vede solo in quel momento.",
                f"{GOOGLE}/auth/clients",
            ),
        ),
        (Field("google_id", "ID client"), Field("secret", "Secret", secret=True)),
        "Collega Google",
        "Dai il consenso nel browser e spunta tutte le caselle. Google avvisa che l'app non è "
        "verificata, perché è la tua: prosegui da «Avanzate».",
    ),
    Page(
        "Telegram",
        "Telegram",
        "Per scrivergli e mandargli vocali da ovunque, a computer acceso, e ricevere promemoria e "
        "avvisi sul telefono.",
        "telegram",
        (
            (
                "Scrivi /newbot a BotFather, scegli un nome e un nome utente che finisca con "
                "«bot», e copia il token.",
                "https://t.me/BotFather",
            ),
        ),
        (Field("token", "Token del bot", secret=True),),
        "Collega il bot",
        "Tra poco si apre il tuo bot: premi «Avvia», così Jarvis sa qual è la tua chat e non "
        "risponde ad altri.",
    ),
    Page(
        "Telefono: Tailscale",
        "Jarvis sul telefono",
        "Come un'app: tocchi il reattore e parli, anche fuori casa, a computer acceso. Passa da "
        "Tailscale, una rete privata tra i tuoi dispositivi, gratuita per uso personale.",
        "telefono",
        (
            (
                "Installa Tailscale su questo computer, aprilo e accedi.",
                "https://tailscale.com/download",
            ),
            (
                "Se vuoi, cambia nome al computer: con la connessione sicura finisce in un "
                "registro pubblico.",
                "https://login.tailscale.com/admin/machines",
            ),
        ),
        button="Collega il telefono",
        busy="Se si apre una pagina di Tailscale, dai il consenso: serve alla connessione sicura.",
        skips=2,
    ),
    Page(
        "Telefono: app",
        "Ora prendi il telefono",
        "Inquadra i codici con la fotocamera, uno alla volta.",
        button="Avanti",
        codes=True,
    ),
    Page(
        "Posta",
        "Posta",
        "In sola lettura: ti avvisa delle email che contano, non risponde e non cancella.",
        "posta",
        (
            (
                "Per Gmail serve la verifica in due passaggi: attivala, se non c'è.",
                "https://myaccount.google.com/signinoptions/twosv",
            ),
            (
                "Crea una password per le app e copiala. Non è quella dell'account.",
                "https://myaccount.google.com/apppasswords",
            ),
        ),
        (
            Field("mail_user", "Indirizzo email"),
            Field("password", "Password per le app", secret=True),
            Field("mail_server", "Server IMAP, solo se non è Gmail"),
        ),
    ),
)


class Setup(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Installa Jarvis")
        self.configure(bg=DEEP)
        self._scale = self.winfo_fpixels("1i") / (96 if WINDOWS else 72)
        width, height = (
            min(round(860 * self._scale), self.winfo_screenwidth()),
            min(round(700 * self._scale), self.winfo_screenheight() - 90),
        )
        left, top = (
            (self.winfo_screenwidth() - width) // 2,
            (self.winfo_screenheight() - height) // 3,
        )
        self.geometry(f"{width}x{height}+{left}+{top}")
        self.minsize(width, min(height, round(560 * self._scale)))
        self._style()

        self.folder = Path.home() / "Jarvis"
        self.state_: dict = {"values": {}, "done": {}, "brain": False, "phone": {"codes": []}}
        self._said = ""  # com'è andato l'ultimo passo
        self.failure = ""  # l'ultimo problema mostrato, per la prova automatica
        self._events: queue.Queue[Callable[[], None]] = queue.Queue()
        self._process: subprocess.Popen | None = None  # il lavoro della pagina
        self._voice: subprocess.Popen | None = None
        self._voice_state, self._voice_text = "", ""
        self._visit = 0  # cambia a ogni pagina: chi risponde tardi non tocca quella nuova

        self._sidebar = tk.Frame(self, bg=DEEP, width=self._px(190))
        self._sidebar.pack(side="left", fill="y", padx=(self._px(24), 0), pady=self._px(28))
        self._sidebar.pack_propagate(False)
        self._voice_line = self._label(self, "", MIST, 9)
        self._voice_line.pack(side="bottom", anchor="w", padx=self._px(24), pady=(0, self._px(12)))
        self._body = tk.Frame(self, bg=DEEP)
        self._body.pack(side="left", fill="both", expand=True, padx=self._px(28), pady=self._px(28))
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(50, self._drain)
        self.show_welcome()

    # Aspetto

    def _px(self, size: int) -> int:
        return round(size * self._scale)

    def _style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")  # l'unico tema che lascia scegliere i colori ovunque
        style.configure(
            "TButton", background=FIELD, foreground=ICE, bordercolor=LINE, lightcolor=FIELD,
            darkcolor=FIELD, focuscolor=ARC, font=(FONT, 11), padding=(self._px(14), self._px(6)),
        )  # fmt: skip
        style.map(
            "TButton",
            background=[("disabled", DEEP), ("active", LINE)],
            foreground=[("disabled", LINE)],
        )
        style.configure(
            "Main.TButton", background=ARC, foreground=DEEP, lightcolor=ARC, darkcolor=ARC
        )
        style.map("Main.TButton", background=[("disabled", FIELD), ("active", ICE)])
        style.configure("Small.TButton", font=(FONT, 10), padding=(self._px(10), self._px(3)))
        style.configure(
            "TEntry", fieldbackground=FIELD, foreground=ICE, insertcolor=ICE, bordercolor=LINE,
            lightcolor=LINE, darkcolor=LINE, padding=self._px(6),
        )  # fmt: skip
        style.map("TEntry", bordercolor=[("focus", ARC)], lightcolor=[("focus", ARC)])
        style.configure(
            "TCheckbutton", background=DEEP, foreground=ICE, indicatorbackground=FIELD,
            indicatorforeground=ARC, font=(FONT, 11),
        )  # fmt: skip
        style.map("TCheckbutton", background=[("active", DEEP)])
        style.configure("TProgressbar", background=ARC, troughcolor=FIELD, bordercolor=DEEP)

    def _label(self, parent: tk.Misc, text: str, color: str = ICE, size: int = 11) -> tk.Label:
        return tk.Label(
            parent, text=text, bg=DEEP, fg=color, font=(FONT, size), justify="left", anchor="w"
        )

    def _paragraph(self, text: str, color: str = MIST, below: int = 14) -> tk.Label:
        label = self._label(self._body, text, color)
        label.pack(fill="x", pady=(0, self._px(below)))
        label.bind("<Configure>", lambda e: label.configure(wraplength=e.width))
        return label

    def _clear(self, title: str, current: int) -> None:
        self._visit += 1
        self._stop(self._process)
        self._process = None
        for frame in (self._body, self._sidebar):
            for child in frame.winfo_children():
                child.destroy()
        self._label(self._sidebar, "J.A.R.V.I.S.", ARC, 16).pack(fill="x", pady=(0, self._px(20)))
        names = ("Installazione", *(page.name for page in PAGES), "Fine")
        for i, name in enumerate(names):
            done = i > 0 and i <= len(PAGES) and self.state_["done"].get(PAGES[i - 1].step)
            color = ICE if i == current else GOOD if done else MIST
            text = f"{'✓' if done else '›' if i == current else ' '}  {name}"
            self._label(self._sidebar, text, color).pack(fill="x", pady=self._px(3))
        self._label(self._body, title, ICE, 19).pack(fill="x", pady=(0, self._px(8)))

    def _footer(self) -> tk.Frame:
        footer = tk.Frame(self._body, bg=DEEP)
        footer.pack(side="bottom", fill="x", pady=(self._px(12), 0))
        return footer

    def _message(self) -> Callable[[str, str], None]:
        """Sopra i pulsanti, dove si vede sempre."""
        label = self._label(self._body, "", MIST)
        label.pack(side="bottom", fill="x")
        label.bind("<Configure>", lambda e: label.configure(wraplength=e.width))

        def say(text: str, color: str = MIST) -> None:
            self.failure = text if color == WARN else ""
            label.configure(text=text, fg=color)

        return say

    # Lavori in sottofondo: solo il thread della finestra può toccarla

    def _drain(self) -> None:
        while True:
            try:
                self._events.get_nowait()()
            except queue.Empty:
                break
        self.after(50, self._drain)

    def _work(
        self,
        work: Callable[[], object],
        done: Callable[[object], None],
        failed: Callable[[str], None],
    ) -> None:
        visit = self._visit

        def finish(answer: Callable[[], None]) -> None:
            self._events.put(lambda: answer() if visit == self._visit else None)

        def run() -> None:
            try:
                result = work()
            except Problem as e:
                message = str(e)
                finish(lambda: failed(message))
            except Exception as e:  # la finestra non ha un terminale in cui morire
                traceback.print_exc()
                message = f"Qualcosa è andato storto: {e}"
                finish(lambda: failed(message))
            else:
                finish(lambda: done(result))

        threading.Thread(target=run, daemon=True).start()

    def _stop(self, process: subprocess.Popen | None) -> None:
        if process and process.poll() is None:
            process.kill()

    def _started(self, process: subprocess.Popen) -> None:
        self._process = process

    def close(self) -> None:
        self._stop(self._process)
        self._stop(self._voice)
        self.destroy()

    # Installazione

    def show_welcome(self) -> None:
        self._clear("Installiamo Jarvis", 0)
        self._paragraph(
            "Preparo tutto io: Python, le librerie e i modelli per ascoltare e parlare. Poi ti "
            "guido, una pagina alla volta, a collegare i servizi che vuoi. Servono circa "
            f"{NEEDED_GB} GB e una connessione."
        )
        self._paragraph(
            "Se Jarvis c'è già, lo aggiorno: chiavi e dati restano dove sono.", below=20
        )
        self._label(self._body, "Dove lo metto", MIST, 10).pack(fill="x")
        row = tk.Frame(self._body, bg=DEEP)
        row.pack(fill="x", pady=(self._px(4), self._px(20)))
        chosen = tk.StringVar(value=str(self.folder))
        entry = ttk.Entry(row, textvariable=chosen, font=(FONT, 11))
        entry.pack(side="left", fill="x", expand=True)

        def choose() -> None:
            if picked := filedialog.askdirectory(parent=self, mustexist=True):
                folder = Path(picked)
                inside = folder.name.lower() == "jarvis" or (folder / "src" / "jarvis").exists()
                chosen.set(str(folder if inside else folder / "Jarvis"))

        browse = ttk.Button(row, text="Sfoglia...", style="Small.TButton", command=choose)
        browse.pack(side="left", padx=(self._px(8), 0))
        bar = ttk.Progressbar(self._body, mode="indeterminate")
        say = self._message()

        def failed(problem: str) -> None:
            bar.pack_forget()
            go.configure(state="normal", text="Riprova")
            entry.configure(state="normal")
            browse.configure(state="normal")
            say(problem, WARN)

        def begin() -> None:
            if jarvis_running():
                say("Jarvis è acceso: spegnilo dal suo tasto di accensione e riprova.", WARN)
                return
            self.folder = Path(chosen.get().strip()).expanduser()
            if not self.folder.is_absolute():
                say("Scrivi il percorso completo della cartella.", WARN)
                return
            for control in (go, entry, browse):
                control.configure(state="disabled")
            bar.pack(fill="x", pady=(0, self._px(10)))
            bar.start(12)
            say("Comincio...")
            visit = self._visit

            def report(text: str) -> None:
                self._events.put(lambda: say(text[:160]) if visit == self._visit else None)

            def work() -> dict:
                install(self.folder, report, self._started)
                return ask_jarvis(self.folder, "stato")

            self._work(work, self._installed, failed)

        go = ttk.Button(self._footer(), text="Installa", style="Main.TButton", command=begin)
        go.pack(side="right")
        self.go = go

    def _installed(self, state: dict) -> None:
        self.state_ = state
        self.prepare_voice()
        self.show_page(0)

    # Voce: si scarica mentre si compila il resto

    def prepare_voice(self) -> None:
        self._voice_state = "running"
        self._voice_text = "Intanto scarico i modelli per ascoltare e parlare, fino a 2 GB..."
        self._voice_line.configure(text=self._voice_text, fg=MIST)
        self._voice = start([python_of(self.folder), "-m", "jarvis", "--prepara"], self.folder)
        self._voice.stdin.close()

        def follow(process: subprocess.Popen) -> None:
            lines = [line.strip() for line in process.stdout if line.strip()]
            ready = process.wait() == 0
            self._events.put(lambda: self._voice_ready(ready, lines[-1] if lines else ""))

        threading.Thread(target=follow, args=[self._voice], daemon=True).start()

    def _voice_ready(self, ready: bool, last: str) -> None:
        self._voice_state = "done" if ready else "failed"
        self._voice_text = (
            "La voce è pronta."
            if ready
            else f"La voce non è pronta, e ci riproverà all'avvio di Jarvis. {last[:120]}"
        )
        self._voice_line.configure(text=self._voice_text, fg=GOOD if ready else WARN)

    # Configurazione

    def show_page(self, index: int) -> None:
        if index == len(PAGES):
            self.show_end()
            return
        page = PAGES[index]
        self._clear(page.title, index + 1)
        footer = self._footer()
        say = self._message()
        self._paragraph(page.text)

        for number, (what, url) in enumerate(page.todo, 1):
            row = tk.Frame(self._body, bg=DEEP)
            row.pack(fill="x", pady=(0, self._px(6)))
            self._label(row, f"{number}.", ARC).pack(side="left", anchor="n")
            ttk.Button(
                row,
                text="Apri",
                style="Small.TButton",
                command=lambda url=url: webbrowser.open(url),
            ).pack(side="right", anchor="n", padx=(self._px(10), 0))
            label = self._label(row, what)
            label.pack(side="left", fill="x", expand=True, padx=(self._px(8), 0))
            label.bind("<Configure>", lambda e, label=label: label.configure(wraplength=e.width))

        if page.codes:
            self._show_codes(say)
        done = self.state_["done"].get(page.step)
        self.entries: dict[str, ttk.Entry] = {}
        for field in page.fields:
            self._label(self._body, field.label, MIST, 10).pack(fill="x", pady=(self._px(8), 0))
            entry = ttk.Entry(self._body, font=(FONT, 11), show="•" if field.secret else "")
            entry.insert(0, self.state_["values"].get(field.key, ""))
            entry.pack(fill="x", pady=(self._px(3), 0))
            self.entries[field.key] = entry

        def failed(problem: str) -> None:
            self.save.configure(state="normal")
            say(problem, WARN)

        def finished(answer: object) -> None:
            if not answer["ok"]:
                failed(answer["message"])
                return
            self.state_, self._said = answer["state"], answer["message"]
            self.show_page(index + 1)

        def submit(*_: object) -> None:
            if str(self.save["state"]) == "disabled":
                return
            values = {key: entry.get().strip() for key, entry in self.entries.items()}
            self.save.configure(state="disabled")
            say(page.busy)
            self._work(
                lambda: ask_jarvis(self.folder, page.step, values, self._started), finished, failed
            )

        def advance() -> None:
            self.show_page(index + 1)

        self.save = ttk.Button(
            footer,
            text=page.button,
            style="Main.TButton",
            command=submit if page.step else advance,
        )
        self.save.pack(side="right")
        if done and page.optional:
            say("Già collegato: compila solo per cambiarlo.", GOOD)
        for entry in self.entries.values():
            entry.bind("<Return>", submit)

        back = ttk.Button(footer, text="Indietro", command=lambda: self.show_page(index - 1))
        back.configure(state="normal" if index else "disabled")
        back.pack(side="left")
        if page.optional and not page.codes:
            ttk.Button(
                footer,
                text="Avanti" if done else "Salta",
                command=lambda: self.show_page(index + (1 if done else page.skips)),
            ).pack(side="right", padx=self._px(8))

    def _show_codes(self, say: Callable[[str, str], None]) -> None:
        """Dove installare Tailscale e l'indirizzo di Jarvis, da inquadrare con il telefono."""
        phone = self.state_["phone"]
        if not phone["codes"]:
            say("Prima collega Tailscale, nella pagina precedente.", MIST)
            return
        row = tk.Frame(self._body, bg=DEEP)
        row.pack(fill="x")
        steps = (
            "1. Installa Tailscale ed entra con lo stesso account del computer.",
            "2. Con Tailscale attivo e Jarvis acceso, apri la sua pagina.",
        )
        for column, (text, code) in enumerate(zip(steps, phone["codes"], strict=True)):
            row.columnconfigure(column, weight=1, uniform="code")
            label = self._label(row, text)
            label.grid(row=0, column=column, sticky="new", padx=(0, self._px(20)))
            label.bind("<Configure>", lambda e, label=label: label.configure(wraplength=e.width))
            self._draw_code(row, code).grid(row=1, column=column, sticky="w", pady=self._px(12))
        self._paragraph(f"L'indirizzo di Jarvis è {phone['address']}", ICE)
        self._paragraph(
            "Per averlo come un'app, dal menu di Chrome, o da Condividi in Safari, scegli "
            "«Aggiungi a schermata Home»."
        )
        if self._said:
            say(self._said, GOOD)
            self._said = ""

    def _draw_code(self, parent: tk.Misc, code: list[str]) -> tk.Canvas:
        """Scuro su chiaro, con quattro quadretti di margine: così lo legge ogni fotocamera."""
        dot = self._px(200) // (len(code) + 8)
        side = dot * (len(code) + 8)
        canvas = tk.Canvas(parent, width=side, height=side, bg="white", highlightthickness=0)
        for y, line in enumerate(code, 4):
            for x, dark in enumerate(line, 4):
                if dark == "1":
                    corner = (x * dot, y * dot, (x + 1) * dot, (y + 1) * dot)
                    canvas.create_rectangle(*corner, fill="black", width=0)
        return canvas

    # Fine

    def show_end(self) -> None:
        self._clear("Ci siamo", len(PAGES) + 1)
        footer = self._footer()
        say = self._message()
        for page in filter(lambda page: page.optional and page.step, PAGES):
            done = self.state_["done"].get(page.step)
            name = page.name.partition(":")[0]
            text = f"✓  {name}" if done else f"–  {name}: saltato"
            self._label(self._body, text, GOOD if done else MIST).pack(fill="x", pady=self._px(2))
        self._paragraph("", below=0)
        desktop, startup = tk.BooleanVar(value=True), tk.BooleanVar(value=False)
        self.desktop = desktop
        for text, choice in (
            ("Metti l'icona di Jarvis sulla scrivania", desktop),
            ("Avvialo all'accensione del computer", startup),
        ):
            ttk.Checkbutton(self._body, text=text, variable=choice).pack(
                anchor="w", pady=self._px(4)
            )
        self._paragraph("", below=0)
        if not WINDOWS:
            self._paragraph(
                "Alla prima accensione macOS chiede il microfono per il Terminale, dove gira "
                "Jarvis: di' di sì."
            )
        self._paragraph("Per cambiare qualcosa o aggiornarlo, riapri questo programma.")

        def finish(launch: bool) -> None:
            if not self.state_["brain"]:
                say("Manca la chiave di Groq o di Gemini: senza, Jarvis non risponde.", WARN)
                return
            if self._voice_state == "running":
                say("Aspetta che la voce sia pronta: a che punto è lo vedi in basso.", WARN)
                return
            values = {
                "desktop": "si" if desktop.get() else "",
                "startup": "si" if startup.get() else "",
                "launch": "si" if launch else "",
            }
            say("Un attimo...")
            self._work(
                lambda: ask_jarvis(self.folder, "fine", values),
                lambda answer: self.close() if answer["ok"] else say(answer["message"], WARN),
                lambda problem: say(problem, WARN),
            )

        ttk.Button(footer, text="Indietro", command=lambda: self.show_page(len(PAGES) - 1)).pack(
            side="left"
        )
        ttk.Button(
            footer, text="Accendi Jarvis", style="Main.TButton", command=lambda: finish(True)
        ).pack(side="right")
        ttk.Button(footer, text="Chiudi", command=lambda: finish(False)).pack(
            side="right", padx=self._px(8)
        )


def self_test(folder: Path) -> int:
    """Installa davvero in folder e sfoglia tutte le pagine, senza nessuno davanti."""
    app = Setup()
    app.folder = folder
    app.show_welcome()
    outcome = ["tempo scaduto"]

    def check() -> None:
        if app.failure:
            outcome[0] = app.failure
        elif app._voice_state in ("", "running"):
            app.after(500, check)
            return
        elif app._voice_state == "failed":
            outcome[0] = app._voice_text
        else:
            # Il telefono qui non c'è: codici finti, per vedere se la pagina ci sta
            address = "https://un-computer-dal-nome-lungo.tail1234.ts.net"
            app.state_["phone"] = {"address": address, "codes": [["10" * 16] * 33] * 2}
            for index in range(len(PAGES) + 1):
                app.show_page(index)
                app.update()
                if app._body.winfo_reqheight() > app._body.winfo_height():
                    outcome[0] = f"La pagina {index + 1} non sta nella finestra"
                    app.close()
                    return
            app.show_page(0)
            app.entries["user_name"].insert(0, "Anna")
            app.save.invoke()
            app.after(500, saved)
            return
        app.close()

    def saved() -> None:
        if not app.failure and not app.state_["done"].get("identita"):
            app.after(500, saved)
            return
        outcome[0] = app.failure
        app.close()

    app.go.invoke()
    app.after(500, check)
    app.after(20 * 60 * 1000, app.close)
    app.mainloop()
    if outcome[0]:
        (folder.parent / "prova.txt").write_text(outcome[0], encoding="utf-8")
    return 1 if outcome[0] else 0


def main() -> int:
    if WINDOWS:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # altrimenti la finestra è sfocata
        # PyInstaller aggiunge la sua cartella alla ricerca delle DLL: Jarvis la erediterebbe
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    if sys.argv[1:2] == ["--prova"]:
        return self_test(Path(sys.argv[2]).resolve())
    Setup().mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
