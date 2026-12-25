"""Microfono e altoparlanti."""

import asyncio
import threading
import time
from collections import deque

import numpy as np
import sounddevice as sd

from jarvis.config import ConfigError

MIC_RATE = 16_000  # quella che vuole Whisper
MIC_BLOCK = 800  # 50 ms
PREROLL_BLOCKS = 6  # 300 ms prima del tasto, per non perdere l'inizio della frase
UNREAD_BLOCKS = 200  # 10 s: se nessuno li legge, i più vecchi si perdono
RECENT_BLOCKS = 60  # 3 s, per sentire chi interrompe Jarvis
STALLED = 3  # secondi senza audio: il microfono è stato scollegato
PLAYED_SECONDS = 4  # quanto ricordare di ciò che esce dalle casse, per toglierlo dal microfono
SILENT = 10  # secondi di zeri fin dall'avvio: un microfono vero ha sempre un po' di fruscio


def _loudness(samples: np.ndarray) -> float:
    return float(np.sqrt(np.mean(samples**2)))


def find_device(wanted: str, kind: str) -> int | None:
    """Il dispositivo il cui nome contiene wanted; None, cioè il predefinito, se non è indicato.

    kind è "input" o "output".
    """
    if not wanted:
        return None
    # Windows elenca ogni dispositivo più volte, una per ciascun sistema audio: ne basta uno
    names = {
        i: device["name"]
        for i, device in enumerate(sd.query_devices())
        if device[f"max_{kind}_channels"] > 0 and device["hostapi"] == sd.default.hostapi
    }
    for i, name in names.items():
        if wanted.lower() in name.lower():
            return i
    what = "microfono" if kind == "input" else "altoparlante"
    raise ConfigError(
        f"Nessun {what} si chiama «{wanted}». Quelli collegati: {', '.join(names.values())}."
    )


class Microphone:
    """Resta aperto, perché l'avvio richiede tempo, ma l'audio non letto né registrato si perde."""

    def __init__(self, name: str = "") -> None:
        self.level = 0.0  # volume dell'ultimo blocco, per l'interfaccia
        self._lock = threading.Lock()
        self._preroll: deque[np.ndarray] = deque(maxlen=PREROLL_BLOCKS)
        self._recording: list[np.ndarray] | None = None
        self._unread: deque[np.ndarray] = deque(maxlen=UNREAD_BLOCKS)
        self._recent: deque[np.ndarray] = deque(maxlen=RECENT_BLOCKS)
        self._opened = self._last_block = time.monotonic()
        self._heard = False  # è arrivato qualcosa di diverso da zero
        device = find_device(name, "input")
        try:
            self._stream = sd.InputStream(
                samplerate=MIC_RATE,
                channels=1,
                blocksize=MIC_BLOCK,
                device=device,
                callback=self._on_audio,
            )
        except sd.PortAudioError as e:
            raise ConfigError(
                "Non riesco ad aprire il microfono: controlla che sia collegato e che nelle "
                f"impostazioni, alla voce Privacy e sicurezza, le app possano usarlo. ({e})"
            ) from e

    def __enter__(self) -> "Microphone":
        self._stream.start()
        self._opened = self._last_block = time.monotonic()
        return self

    def __exit__(self, *_: object) -> None:
        self._stream.close()

    def _on_audio(self, data: np.ndarray, *_: object) -> None:
        block = data[:, 0].copy()
        self._last_block = time.monotonic()
        self._heard = self._heard or bool(block.any())
        self.level = _loudness(block)
        with self._lock:
            self._unread.append(block)
            self._recent.append(block)
            if self._recording is None:
                self._preroll.append(block)
            else:
                self._recording.append(block)

    @property
    def problem(self) -> str:
        """Perché Jarvis non può sentire; vuoto se va tutto bene."""
        now = time.monotonic()
        if now - self._last_block > STALLED:
            return "Il microfono non risponde più: ricollegalo e riavvia Jarvis"
        if not self._heard and now - self._opened > SILENT:
            return "Dal microfono arriva solo silenzio: controlla che non sia spento o bloccato"
        return ""

    def start(self, preroll: bool = True) -> None:
        with self._lock:
            self._recording = list(self._preroll) if preroll else []
            self._preroll.clear()

    def read(self) -> np.ndarray:
        """L'audio arrivato dall'ultima lettura, per l'ascolto continuo."""
        with self._lock:
            blocks = list(self._unread)
            self._unread.clear()
        return np.concatenate(blocks) if blocks else np.zeros(0, np.float32)

    def recent(self, count: int) -> np.ndarray:
        """Gli ultimi count campioni, che restano da leggere anche per read."""
        with self._lock:
            blocks = list(self._recent)
        audio = np.concatenate([np.zeros(count, np.float32), *blocks])
        return audio[-count:]

    def stop(self) -> np.ndarray:
        with self._lock:
            blocks, self._recording = self._recording or [], None
        return np.concatenate(blocks) if blocks else np.zeros(0, np.float32)


class Speaker:
    """Riproduce in ordine l'audio che riceve; stop() lo zittisce all'istante."""

    def __init__(self, rate: int, name: str = "") -> None:
        self.level = 0.0
        self._lock = threading.Lock()
        self._queue: deque[np.ndarray] = deque()
        self._rate = rate
        self._played = np.zeros(PLAYED_SECONDS * rate, np.float32)  # la fine è adesso
        device = find_device(name, "output")
        try:
            self._stream = sd.OutputStream(
                samplerate=rate, channels=1, device=device, callback=self._on_request
            )
        except sd.PortAudioError as e:
            raise ConfigError(
                f"Non riesco ad aprire le casse: controlla che siano collegate. ({e})"
            ) from e

    def __enter__(self) -> "Speaker":
        self._stream.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stream.close()

    def _on_request(self, out: np.ndarray, frames: int, *_: object) -> None:
        out.fill(0)
        filled = 0
        with self._lock:
            while self._queue and filled < frames:
                head = self._queue[0]
                n = min(len(head), frames - filled)
                out[filled : filled + n, 0] = head[:n]
                filled += n
                if n == len(head):
                    self._queue.popleft()
                else:
                    self._queue[0] = head[n:]
            self._played = np.concatenate([self._played[frames:], out[:, 0]])
        self.level = _loudness(out)

    @property
    def speaking(self) -> bool:
        with self._lock:
            return bool(self._queue)

    def played(self, count: int) -> np.ndarray:
        """Gli ultimi count campioni usciti, alla frequenza del microfono."""
        with self._lock:
            samples = self._played
        times = np.arange(-count, 0) / MIC_RATE + len(samples) / self._rate
        return np.interp(times, np.arange(len(samples)) / self._rate, samples).astype(np.float32)

    def play(self, samples: np.ndarray) -> None:
        with self._lock:
            self._queue.append(samples)

    def stop(self) -> None:
        with self._lock:
            self._queue.clear()

    async def wait_done(self) -> None:
        while self.speaking:
            await asyncio.sleep(0.05)
