"""Toglie dal microfono la voce di Jarvis, per sentire chi gli parla sopra.

Quello che esce dalle casse lo sappiamo: resta da capire con che ritardo e con quali riflessioni
della stanza torna al microfono. È un filtro lineare, che si trova con i minimi quadrati.
"""

import numpy as np

from jarvis.audio import MIC_RATE

MAX_DELAY = round(0.8 * MIC_RATE)  # dall'uscita dal programma al rientro dal microfono
TAPS = round(0.1 * MIC_RATE)  # quanto riverbero considerare
MARGIN = round(0.02 * MIC_RATE)  # il ritardo stimato può cadere su una riflessione
STABILITY = 5e-4  # frazione di rumore aggiunta alla diagonale, per risolvere il sistema


def remove_echo(heard: np.ndarray, played: np.ndarray) -> np.ndarray:
    """heard senza la parte che viene da played.

    I due audio finiscono nello stesso momento, e played comincia almeno MAX_DELAY prima.
    """
    if not played.any():
        return heard
    n = len(heard)
    size = _power_of_two(len(played) + n)
    match = np.fft.irfft(np.fft.rfft(played, size) * np.conj(np.fft.rfft(heard, size)), size)
    start = int(np.argmax(np.abs(match[: len(played) - n + 1]))) + MARGIN
    # source[TAPS - 1 + t] è ciò che le casse suonavano quando il microfono sentiva heard[t]
    source = np.pad(played, (TAPS, MARGIN + TAPS))[start + 1 : start + TAPS + n]

    size = _power_of_two(len(source) + n)
    spectrum = np.fft.rfft(source, size)
    autocorrelation = np.fft.irfft(np.abs(spectrum) ** 2, size)[:TAPS]
    crosscorrelation = np.fft.irfft(spectrum * np.conj(np.fft.rfft(heard, size)), size)
    autocorrelation[0] = autocorrelation[0] * (1 + STABILITY) + 1e-9
    distance = np.abs(np.subtract.outer(np.arange(TAPS), np.arange(TAPS)))
    room = np.linalg.solve(autocorrelation[distance], crosscorrelation[TAPS - 1 :: -1][:TAPS])
    echo = np.fft.irfft(spectrum * np.fft.rfft(room, size), size)[TAPS - 1 : TAPS - 1 + n]
    return (heard - echo).astype(np.float32)


def _power_of_two(n: int) -> int:
    return 1 << (n - 1).bit_length()
