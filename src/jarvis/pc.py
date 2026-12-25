"""Il PC dell'utente: programmi, volume, musica, blocco e spegnimento.

Tutto con quello che Windows offre già: l'elenco dei programmi è quello del menu Start e chiudere
una finestra equivale a premerne la X, quindi un documento non salvato viene comunque segnalato.
"""

import ctypes
import json
import logging
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from ctypes import wintypes
from dataclasses import dataclass
from difflib import SequenceMatcher

import psutil

from jarvis.listening import plain
from jarvis.toolkit import ToolError

log = logging.getLogger(__name__)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
APPS_COMMAND = (
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
    "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"
)
RELOAD = 60  # secondi: prima di rileggere i programmi per uno che non si trova
SIMILARITY = 0.85
VENDORS = {"google", "microsoft", "mozilla", "adobe"}  # "chrome" è "Google Chrome"
SHUTDOWN_DELAY = 30

# Tasti multimediali: valgono per qualsiasi programma stia suonando
MUTE, VOLUME_DOWN, VOLUME_UP = 0xAD, 0xAE, 0xAF
NEXT, PREVIOUS, PLAY_PAUSE = 0xB0, 0xB1, 0xB3
VOLUME_STEP = 2  # punti percentuali per pressione

WM_CLOSE = 0x0010
DWMWA_CLOAKED = 14


@dataclass(frozen=True)
class App:
    name: str
    id: str


@dataclass(frozen=True)
class Window:
    handle: int
    title: str
    process: str  # senza .exe

    def belongs_to(self, name: str) -> bool:
        """Di solito il titolo finisce con il nome del programma: "Documento1 - Word"."""
        wanted, program = words(name), words(self.title.replace("—", "-").split(" - ")[-1])
        if not wanted:
            return False
        return (
            program[-len(wanted) :] == wanted
            or words(self.process) == wanted
            or "".join(words(self.process)) == "".join(wanted)
        )


def words(text: str) -> list[str]:
    return "".join(c if c.isalnum() else " " for c in plain(text)).split()


def find_app(name: str, apps: Iterable[App], exact: bool = False) -> App | None:
    """Il programma che si intende con name. Con exact, solo se non c'è dubbio."""
    wanted = words(name)
    if not wanted:
        return None
    best, score = None, 0.0
    for app in apps:
        listed = words(app.name)
        if listed == wanted or (listed[:1] and listed[0] in VENDORS and listed[1:] == wanted):
            return app
        if exact:
            continue
        if set(wanted) <= set(listed):  # vince il nome con meno altre parole
            found = 2 - (len(listed) - len(wanted)) / 10
        else:
            found = SequenceMatcher(None, "".join(wanted), "".join(listed)).ratio()
        if found > score:
            best, score = app, found
    return best if score >= SIMILARITY else None


class Computer:
    def __init__(self, own_windows: tuple[str, ...] = ("Jarvis",)) -> None:
        """own_windows sono gli inizi dei titoli delle finestre di Jarvis, da non chiudere."""
        self._own_windows = own_windows
        self._apps: list[App] = []
        self._loaded = float("-inf")

    # Programmi

    def find(self, name: str, exact: bool = False) -> App | None:
        found = find_app(name, self._apps, exact)
        if not found and time.monotonic() - self._loaded > RELOAD:  # forse appena installato
            self._apps, self._loaded = self._installed(), time.monotonic()
            found = find_app(name, self._apps, exact)
        return found

    def _installed(self) -> list[App]:
        return _installed_apps()

    def open(self, app: App) -> None:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app.id}"])

    def windows(self, name: str) -> list[Window]:
        """Le finestre aperte del programma."""
        return [
            window
            for window in _open_windows()
            if window.belongs_to(name) and not window.title.startswith(self._own_windows)
        ]

    def close(self, windows: Iterable[Window]) -> None:
        for window in windows:
            _user32().PostMessageW(window.handle, WM_CLOSE, 0, 0)

    # Audio

    def press(self, key: int, times: int = 1) -> None:
        for _ in range(times):
            _user32().keybd_event(key, 0, 0, 0)
            _user32().keybd_event(key, 0, 2, 0)

    def set_volume(self, percent: int) -> None:
        self.press(VOLUME_DOWN, 100 // VOLUME_STEP)
        self.press(VOLUME_UP, round(percent / VOLUME_STEP))

    # Sessione

    def lock(self) -> None:
        _user32().LockWorkStation()

    def shut_down(self, restart: bool = False) -> None:
        _shutdown("/r" if restart else "/s", "/t", str(SHUTDOWN_DELAY))

    def cancel_shutdown(self) -> bool:
        """False se non c'era nessuno spegnimento in corso."""
        try:
            _shutdown("/a")
        except ToolError:
            return False
        return True

    def sleep(self) -> None:
        subprocess.Popen(
            ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], creationflags=NO_WINDOW
        )


def this_computer(own_windows: tuple[str, ...]) -> Computer:
    if sys.platform == "darwin":
        from jarvis.mac import MacComputer

        return MacComputer(own_windows)
    return Computer(own_windows)


def _shutdown(*arguments: str) -> None:
    done = subprocess.run(
        ["shutdown", *arguments], capture_output=True, creationflags=NO_WINDOW, timeout=10
    )
    if done.returncode:
        raise ToolError("Windows non ha accettato il comando")


def _installed_apps() -> list[App]:
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-Command", APPS_COMMAND],
            capture_output=True,
            creationflags=NO_WINDOW,
            timeout=15,
            check=True,
        )
        listed = json.loads(done.stdout.decode("utf-8-sig"))
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        log.warning("Elenco dei programmi non disponibile: %s", e)
        return []
    return [
        App(app["Name"], app["AppID"])
        for app in listed
        # Il menu Start contiene anche collegamenti a siti e programmi per disinstallare
        if not app["AppID"].startswith(("http://", "https://"))
        and not {"disinstalla", "uninstall"} & set(words(app["Name"]))
    ]


def _user32() -> "ctypes.WinDLL":
    return ctypes.windll.user32


def _open_windows() -> list[Window]:
    """Le finestre che l'utente vede, anche ridotte a icona."""
    user32, dwm = _user32(), ctypes.windll.dwmapi
    found: list[Window] = []

    def visit(handle: int, _: int) -> bool:
        length = user32.GetWindowTextLengthW(wintypes.HWND(handle))
        if not length or not user32.IsWindowVisible(wintypes.HWND(handle)):
            return True
        # Le app dello Store sospese risultano visibili ma sono nascoste ("cloaked")
        cloaked = wintypes.DWORD()
        dwm.DwmGetWindowAttribute(
            wintypes.HWND(handle), DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
        )
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(wintypes.HWND(handle), title, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(handle), ctypes.byref(pid))
        try:
            process = psutil.Process(pid.value).name().removesuffix(".exe")
        except psutil.Error:
            return True
        if not cloaked.value and title.value != "Program Manager":  # quella è la scrivania
            found.append(Window(handle, title.value, process))
        return True

    callback: Callable = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
    user32.EnumWindows(callback, 0)
    return found
