"""Ascolto a mani libere: quando qualcuno parla, e se sta chiamando o congedando Jarvis.

Tutto avviene sul PC. Il rilevatore di voce è leggero e resta sempre in funzione; Whisper lavora
solo sulle frasi che trova.
"""

import re
import unicodedata
from collections import deque
from difflib import SequenceMatcher
from itertools import pairwise

import numpy as np

FRAME = 512  # campioni che il rilevatore esamina alla volta: 32 ms a 16 kHz
FRAME_SECONDS = FRAME / 16_000
CONTEXT_FRAMES = 16  # audio precedente che gli serve per orientarsi
PREROLL_FRAMES = 15  # mezzo secondo prima della voce, per non perdere l'attacco
START_FRAMES = 3  # voce di fila per considerarla l'inizio di una frase
MIN_SPEECH_FRAMES = 8
MAX_FRAMES = round(20 / FRAME_SECONDS)
SPEECH, SILENCE = 0.5, 0.35  # probabilità: in mezzo, vale quello che si stava già sentendo


class SpeechDetector:
    """Ritaglia le frasi dall'audio continuo del microfono."""

    def __init__(self) -> None:
        # Non "from faster_whisper.vad import ...": prenderebbe i lock dei moduli in ordine inverso
        # rispetto a SpeechToText, che si carica in un altro thread, e a volte sarebbe un deadlock
        from faster_whisper import vad

        self._probabilities = vad.get_vad_model()
        self.reset()

    def reset(self) -> None:
        self.hearing = False  # qualcuno sta parlando
        self._rest = np.zeros(0, np.float32)
        self._context = np.zeros(CONTEXT_FRAMES * FRAME, np.float32)
        self._frames: deque[np.ndarray] = deque(maxlen=PREROLL_FRAMES)
        self._speech = 0
        self._silence = 0

    def push(self, samples: np.ndarray, pause: float) -> np.ndarray | None:
        """Aggiunge audio; restituisce una frase quando è seguita da pause secondi di silenzio."""
        samples = np.concatenate([self._rest, samples])
        count = len(samples) // FRAME
        new, self._rest = samples[: count * FRAME], samples[count * FRAME :]
        if not count:
            return None
        window = np.concatenate([self._context, new])
        self._context = window[-CONTEXT_FRAMES * FRAME :]
        probabilities = np.ravel(self._probabilities(window))[-count:]
        for frame, probability in zip(new.reshape(-1, FRAME), probabilities, strict=True):
            self._frames.append(frame)
            if probability >= SPEECH:
                self._speech += 1
                self._silence = 0
            elif probability < SILENCE:
                self._silence += 1
                if not self.hearing:
                    self._speech = 0
            if not self.hearing and self._speech >= START_FRAMES:
                self.hearing = True
                self._frames = deque(self._frames)  # da qui conserva tutto
            if self.hearing and (
                self._silence * FRAME_SECONDS >= pause or len(self._frames) >= MAX_FRAMES
            ):
                audio, speech = np.concatenate(self._frames), self._speech
                self.reset()
                return audio if speech >= MIN_SPEECH_FRAMES else None
        return None


WAKE_WORDS = ("svegliati", "sveglia")
GREETING = "buongiorno"  # chiama anche lui, ma è già una richiesta
WAKE_SIMILARITY = 0.82  # più alta perde chiamate nel rumore
WAKE_MAX_WORDS = 5  # Whisper a volte spezza la frase: "sveglia ti già Arvis"

_DISMISSAL = re.compile(
    r"(ok |va bene |no )?"
    r"(grazie|basta( cosi)?|a dopo|puoi andare|torna a dormire|"
    r"((vai|torna|resta|mettiti|rimani) )?in (attesa|standby|stand by))"
    r"( grazie| cosi)*"
)


def plain(text: str) -> str:
    """Minuscole e senza accenti."""
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _sound(text: str) -> str:
    """Le sole lettere, scrivendo uguali i suoni che Whisper scrive in modi diversi."""
    letters = re.sub(r"[^a-z]", "", plain(text))
    return re.sub(r"g+i(?=[aeou])", "j", letters).replace("z", "s")


def after_wake_phrase(text: str, name: str = "Jarvis") -> str | None:
    """Quello che segue "Svegliati Jarvis", anche niente; None se Jarvis non è stato chiamato.

    "Buongiorno Jarvis" lo chiama allo stesso modo, ma il saluto resta nella richiesta.
    """
    words = list(re.finditer(r"\w+", text))
    greeting_sound = _sound(GREETING + name)
    sounds = (*(_sound(word + name) for word in WAKE_WORDS), greeting_sound)
    best, end, greeting = 0.0, 0, ""
    for first in range(len(words)):
        for last in range(first, min(first + WAKE_MAX_WORDS, len(words))):
            sound = _sound(text[words[first].start() : words[last].end()])
            for wake in sounds:
                similarity = SequenceMatcher(None, sound, wake, autojunk=False).ratio()
                if similarity > best:
                    best, end = similarity, words[last].end()
                    greeting = "Buongiorno. " if wake == greeting_sound else ""
    if best < WAKE_SIMILARITY:
        return None
    return (greeting + re.sub(r"^\W+", "", text[end:])).strip()


_STOP = {"basta", "stop", "fermati", "ferma", "zitto", "silenzio", "aspetta"}
NAME_SIMILARITY = 0.8


def is_interruption(heard: str, saying: str, name: str = "Jarvis") -> bool:
    """Se chi parla sopra a Jarvis lo sta chiamando o fermando.

    Le parole che Jarvis sta dicendo non contano: può essere rimasta un po' della sua voce.
    """
    own, wanted = {_sound(word) for word in re.findall(r"\w+", saying)}, _sound(name)
    words = [_sound(word) for word in re.findall(r"\w+", heard)]
    if any(word in _STOP and word not in own for word in words):
        return True
    pairs = [first + second for first, second in pairwise(words)]
    return wanted not in own and any(
        SequenceMatcher(None, sound, wanted, autojunk=False).ratio() >= NAME_SIMILARITY
        for sound in words + pairs
    )


def is_dismissal(text: str, name: str = "Jarvis") -> bool:
    """Se il testo è solo un congedo, come "grazie", "basta così" o "vai in attesa"."""
    words = " ".join(word for word in re.findall(r"\w+", plain(text)) if word != plain(name))
    return _DISMISSAL.fullmatch(words) is not None
