"""Riconosce la voce dell'utente, per non rispondere alla TV o ad altre persone. Tutto sul PC.

È un filtro, non una serratura: una registrazione o una voce molto simile passano.

Modello: WeSpeaker ResNet34-LM, addestrato su VoxCeleb, licenza CC BY 4.0
(https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM). L'idea e la soglia vengono da
OpenUltron (Apache 2.0).
"""

import logging
from functools import cached_property, lru_cache
from pathlib import Path

import numpy as np

from jarvis.audio import MIC_RATE
from jarvis.config import DATA_DIR
from jarvis.speech import model_file

log = logging.getLogger(__name__)

MODEL = "voxceleb_resnet34_LM.onnx"
SAME_VOICE = 0.3  # somiglianza, da -1 a 1: voci diverse stanno di solito sotto 0.2
MIN_SPEECH = 0.8  # secondi di voce: con meno non si può giudicare

# Come il modello vuole l'audio: 80 bande mel su finestre di 25 ms ogni 10 ms (come in Kaldi)
FRAME, HOP, FFT, BANDS = 400, 160, 512, 80


@lru_cache
def _mel_filters() -> np.ndarray:
    def mel(hertz: np.ndarray | float) -> np.ndarray:
        return 1127 * np.log1p(np.asarray(hertz) / 700)

    edges = np.linspace(mel(20.0), mel(MIC_RATE / 2), BANDS + 2)
    low, center, high = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    bins = mel(np.arange(FFT // 2) * MIC_RATE / FFT)
    return np.clip(
        np.minimum((bins - low) / (center - low), (high - bins) / (high - center)), 0, None
    )


def _features(audio: np.ndarray) -> np.ndarray:
    frames = np.lib.stride_tricks.sliding_window_view(audio * 32768.0, FRAME)[::HOP]
    frames = frames - frames.mean(axis=1, keepdims=True)
    previous = np.concatenate([frames[:, :1], frames[:, :-1]], axis=1)
    windowed = (frames - 0.97 * previous) * np.hamming(FRAME)
    power = np.abs(np.fft.rfft(windowed, FFT))[:, : FFT // 2] ** 2
    bands = np.log(np.maximum(power @ _mel_filters().T, 1.2e-7))
    return (bands - bands.mean(axis=0)).astype(np.float32)


def speech_seconds(audio: np.ndarray) -> float:
    """Quanto si parla davvero: un "sì" in una registrazione lunga è quasi tutto silenzio."""
    blocks = audio[: len(audio) // 320 * 320].reshape(-1, 320)
    if not len(blocks):
        return 0.0
    loudness = np.sqrt(np.mean(blocks**2, axis=1))
    return float(np.sum(loudness > max(0.15 * loudness.max(), 1e-4)) * 320 / MIC_RATE)


class Voiceprint:
    """L'impronta della voce dell'utente. Finché non la impara, tutti vengono ascoltati."""

    def __init__(self, file: Path = DATA_DIR / "voce.npy") -> None:
        self._file = file
        self._owner = np.load(file) if file.exists() else None

    @property
    def known(self) -> bool:
        return self._owner is not None

    @cached_property
    def _model(self):
        import onnxruntime

        return onnxruntime.InferenceSession(
            str(model_file(MODEL)), providers=["CPUExecutionProvider"]
        )

    def _embed(self, audio: np.ndarray) -> np.ndarray:
        [found] = self._model.run(None, {"feats": _features(audio)[None]})
        return found[0] / np.linalg.norm(found[0])

    def learn(self, recordings: list[np.ndarray]) -> None:
        average = np.mean([self._embed(audio) for audio in recordings], axis=0)
        self._owner = average / np.linalg.norm(average)
        self._file.parent.mkdir(exist_ok=True)
        np.save(self._file, self._owner)

    def forget(self) -> None:
        self._owner = None
        self._file.unlink(missing_ok=True)

    def similarity(self, audio: np.ndarray) -> float:
        return float(self._embed(audio) @ self._owner)

    def accepts(self, audio: np.ndarray) -> bool:
        """False solo se è chiaramente un'altra voce: nel dubbio Jarvis ascolta."""
        if not self.known or speech_seconds(audio) < MIN_SPEECH:
            return True
        try:
            return self.similarity(audio) >= SAME_VOICE
        except Exception:  # un modello guasto non deve rendere Jarvis sordo
            log.exception("Riconoscimento della voce non riuscito")
            return True
