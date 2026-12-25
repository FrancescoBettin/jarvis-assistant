"""Il Mac dell'utente: le stesse cose di pc.py, con quello che macOS offre già.

La prima volta macOS chiede il permesso di comandare altre app: va concesso al Terminale.
"""

import subprocess
import threading
from collections.abc import Iterable
from pathlib import Path

import psutil

from jarvis import pc
from jarvis.pc import App, Computer, Window
from jarvis.toolkit import ToolError

APP_FOLDERS = (
    Path("/Applications"),
    Path("/Applications/Utilities"),
    Path("/System/Applications"),
    Path("/System/Applications/Utilities"),
    Path.home() / "Applications",
)
PLAYERS = ("Spotify", "Music")  # qui non si premono tasti multimediali: si parla a questi due
PLAYER_COMMANDS = {
    pc.PLAY_PAUSE: "playpause",
    pc.NEXT: "next track",
    pc.PREVIOUS: "previous track",
}


class MacComputer(Computer):
    def __init__(self, own_windows: tuple[str, ...] = ("Jarvis",)) -> None:
        super().__init__(own_windows)
        self._shutdown: threading.Timer | None = None

    # Programmi

    def _installed(self) -> list[App]:
        return [App(app.stem, str(app)) for folder in APP_FOLDERS for app in folder.glob("*.app")]

    def open(self, app: App) -> None:
        subprocess.Popen(["open", app.id])

    def windows(self, name: str) -> list[Window]:
        """Su Mac si chiude il programma intero: una voce sola, se è aperto."""
        app = pc.find_app(name, (App(running, "") for running in _running()), exact=True)
        return [Window(0, app.name, app.name)] if app else []

    def close(self, windows: Iterable[Window]) -> None:
        for window in windows:  # come Cmd+Q: un documento non salvato viene comunque segnalato
            _script(f'tell application "{_quoted(window.title)}" to quit')

    # Audio

    def press(self, key: int, times: int = 1) -> None:
        if key == pc.MUTE:
            _script("set volume output muted not (output muted of (get volume settings))")
        elif key in (pc.VOLUME_UP, pc.VOLUME_DOWN):
            change = times * pc.VOLUME_STEP * (1 if key == pc.VOLUME_UP else -1)
            _script(
                f"set volume output volume ((output volume of (get volume settings)) + ({change}))"
            )
        else:
            running = _running()
            player = next((player for player in PLAYERS if player in running), None)
            if not player:
                raise ToolError("Su Mac comando la musica di Spotify e Musica, e sono chiusi")
            _script(f'tell application "{player}" to {PLAYER_COMMANDS[key]}')

    def set_volume(self, percent: int) -> None:
        _script(f"set volume output volume {percent}")

    # Sessione

    def lock(self) -> None:
        """Spegne lo schermo: se poi serve la password lo decidono le impostazioni di macOS."""
        subprocess.run(["pmset", "displaysleepnow"], timeout=10)

    def shut_down(self, restart: bool = False) -> None:
        self.cancel_shutdown()
        command = f'tell application "System Events" to {"restart" if restart else "shut down"}'
        self._shutdown = threading.Timer(pc.SHUTDOWN_DELAY, _script, [command])
        self._shutdown.daemon = True
        self._shutdown.start()

    def cancel_shutdown(self) -> bool:
        waiting, self._shutdown = self._shutdown, None
        if not waiting or not waiting.is_alive():
            return False
        waiting.cancel()
        return True

    def sleep(self) -> None:
        subprocess.Popen(["pmset", "sleepnow"])


def _running() -> set[str]:
    """I programmi aperti, con il nome della cartella .app che li contiene."""
    names = set()
    for process in psutil.process_iter(["exe"]):
        app, inside, _ = (process.info["exe"] or "").partition(".app/Contents/MacOS/")
        if inside and ".app/" not in app:  # non gli aiutanti dentro un'altra app
            names.add(app.rsplit("/", 1)[-1])
    return names


def _quoted(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _script(command: str) -> None:
    done = subprocess.run(["osascript", "-e", command], capture_output=True, timeout=30)
    if done.returncode:
        raise ToolError("macOS non ha accettato il comando: controlla i permessi di Automazione")
