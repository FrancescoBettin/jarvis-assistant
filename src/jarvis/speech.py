"""Da voce a testo (Whisper) e da testo a voce (Kokoro), entrambi in locale."""

import hashlib
import logging
import os
import re
import sys
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import httpx2
import numpy as np

log = logging.getLogger(__name__)

MODELS_DIR = Path(__file__).resolve().parents[2] / "models"
KOKORO_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"
KOKORO_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
WESPEAKER_URL = (
    "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/"
    "voxceleb_resnet34_LM.onnx"
)
MODELS = {  # indirizzo e impronta SHA-256
    "kokoro-v1.0.onnx": (
        KOKORO_URL + "kokoro-v1.0.onnx",
        "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a",
    ),
    "voices-v1.0.bin": (
        KOKORO_URL + "voices-v1.0.bin",
        "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
    ),
    "voxceleb_resnet34_LM.onnx": (
        WESPEAKER_URL,
        "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068",
    ),
}
VOICE_RATE = 24_000
# Kokoro lascia fino a mezzo secondo di silenzio in coda a ogni pezzo: a metà frase è una pausa
# innaturale. Secondi da tenere, secondo la punteggiatura con cui il pezzo finisce
SENTENCE_PAUSE, CLAUSE_PAUSE = 0.32, 0.1
HEAD_PAUSE = 0.03
SILENCE = 0.01  # ampiezza sotto cui è silenzio


def model_file(name: str) -> Path:
    """Il file del modello, scaricato e verificato la prima volta."""
    path = MODELS_DIR / name
    if path.exists():
        return path
    url, expected = MODELS[name]
    print(f"Scarico {name} (solo la prima volta)...")
    MODELS_DIR.mkdir(exist_ok=True)
    partial = path.with_suffix(".part")
    digest = hashlib.sha256()
    with (
        httpx2.stream("GET", url, follow_redirects=True) as response,
        partial.open("wb") as file,
    ):
        response.raise_for_status()
        for chunk in response.iter_bytes():
            digest.update(chunk)
            file.write(chunk)
    if digest.hexdigest() != expected:
        partial.unlink()
        raise RuntimeError(f"{name}: download corrotto, riprova")
    partial.replace(path)
    return path


def _expose_cuda_libraries() -> None:
    """Whisper e Kokoro cercano le DLL di CUDA nel PATH: indica quelle installate con pip."""
    packages = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    folders = [str(folder) for folder in packages.glob("*/bin")]
    os.environ["PATH"] = os.pathsep.join([*folders, os.environ.get("PATH", "")])


def _has_gpu() -> bool:
    import ctranslate2

    return ctranslate2.get_cuda_device_count() > 0


class SpeechToText:
    def __init__(self) -> None:
        _expose_cuda_libraries()
        from faster_whisper import WhisperModel

        self.on_gpu = _has_gpu()
        if not self.on_gpu:  # inutile scaricare il modello grande
            self._model = self._small(WhisperModel)
            return
        try:
            self._model = WhisperModel("large-v3-turbo", device="cuda", compute_type="int8_float16")
            self.transcribe(np.zeros(16_000, np.float32), vad=False)  # carica le DLL e scalda
        except (RuntimeError, ValueError) as e:
            log.warning("GPU non utilizzabile, uso la CPU con un modello più piccolo: %s", e)
            self.on_gpu, self._model = False, self._small(WhisperModel)

    @staticmethod
    def _small(model: Callable[..., Any]) -> Any:
        return model("small", device="cpu", compute_type="int8")

    def transcribe(self, audio: np.ndarray, vad: bool = True, expected: str | None = None) -> str:
        """expected suggerisce una parola insolita che potrebbe esserci."""
        # Il VAD scarta i silenzi, su cui Whisper tende a inventare frasi
        segments, _ = self._model.transcribe(
            audio,
            language="it",
            beam_size=1,
            vad_filter=vad,
            condition_on_previous_text=False,
            hotwords=expected,
        )
        return " ".join(segment.text.strip() for segment in segments)


# Parole che la pronuncia italiana di espeak storpia: si leggono all'inglese
_ENGLISH = re.compile(
    r"(?<![\w'’-])(jarvis|smartphone|smart|live|update|download|upload|password|wi-?fi|browser|"
    r"playlist|backup|gaming|meeting|reset|budget|youtube|github|claude|groq|openai|tailscale|"
    r"bluetooth|cloud|show|notebook|gamer|influencer|follower|share|playstation|xbox|steam|upgrade|"
    r"hardware|touchscreen|dashboard|deadline|performance|outlook|edge|framework|debug|bug|release|"
    r"file|widget)(?![\w'’-])",
    re.IGNORECASE,
)


def parse_voice(voice: str) -> dict[str, float]:
    """Le voci da mescolare con il loro peso: "im_nicola:0.6,bm_george:0.4", o una sola."""
    weights = {}
    for part in voice.split(","):
        name, _, weight = part.strip().partition(":")
        weights[name] = float(weight or 1)
    total = sum(weights.values())
    if min(weights.values()) < 0 or not total > 0:
        raise ValueError(f"Pesi non validi: {voice}")
    return {name: weight / total for name, weight in weights.items()}


def _with_pause(samples: np.ndarray, text: str) -> np.ndarray:
    """Lascia attorno alla voce solo la pausa che la punteggiatura richiede."""
    loud = np.flatnonzero(np.abs(samples) > SILENCE)
    if not loud.size:
        return samples
    pause = SENTENCE_PAUSE if text[-1] in ".!?…:" else CLAUSE_PAUSE
    start = max(0, loud[0] - round(HEAD_PAUSE * VOICE_RATE))
    voice = samples[start : loud[-1] + round(pause * VOICE_RATE)]
    missing = loud[-1] + round(pause * VOICE_RATE) - len(samples)
    return np.pad(voice, (0, max(0, missing)))


class TextToSpeech:
    def __init__(self, voice: str, speed: float) -> None:
        self._speed = speed
        self._lock = threading.Lock()
        gpu = ["CUDAExecutionProvider"] if _has_gpu() else []  # senza, onnxruntime protesta
        self._kokoro = self._load(*gpu, "CPUExecutionProvider")
        weights = parse_voice(voice)
        if unknown := weights.keys() - set(self._kokoro.get_voices()):
            raise ValueError(f"Voce sconosciuta: {', '.join(unknown)}")
        self._style = sum(
            self._kokoro.get_voice_style(name) * np.float32(weight)
            for name, weight in weights.items()
        )
        try:
            self.synthesize("Buongiorno, sono pronto.")  # la prima frase è più lenta
        except Exception as e:  # onnxruntime non ha una classe base per i suoi errori
            log.warning("GPU non utilizzabile per la voce, uso la CPU: %s", e)
            self._kokoro = self._load("CPUExecutionProvider")

    @staticmethod
    def _load(*providers: str):
        _expose_cuda_libraries()
        import onnxruntime
        from kokoro_onnx import Kokoro

        onnxruntime.set_default_logger_severity(3)  # solo errori: gli avvisi riempiono la chat
        model, voices = (str(model_file(name)) for name in KOKORO_FILES)
        # Senza GPU onnxruntime ripiega da solo sulla CPU
        session = onnxruntime.InferenceSession(model, providers=list(providers))
        return Kokoro.from_session(session, voices)

    def synthesize(self, text: str) -> np.ndarray:
        """L'audio di una frase, a VOICE_RATE."""
        text = speakable(text)
        if not any(c.isalnum() for c in text):
            return np.zeros(0, np.float32)
        with self._lock:
            samples, _ = self._kokoro.create(
                self._phonemes(text), voice=self._style, speed=self._speed, is_phonemes=True
            )
        return _with_pause(samples, text)

    def _phonemes(self, text: str) -> str:
        """La pronuncia: italiana, tranne le parole di _ENGLISH."""
        pieces = [
            self._kokoro.tokenizer.phonemize(piece, "en-gb" if i % 2 else "it")
            for i, piece in enumerate(_ENGLISH.split(text))
            if piece.strip()
        ]
        # espeak segna i cambi di lingua con "(en)" e "(it)", che Kokoro leggerebbe ad alta voce
        phonemes = re.sub(r"\([a-z-]+\)", "", " ".join(pieces))
        return re.sub(r"\s+([,.;:!?…])", r"\1", phonemes)


# Come si dice un'unità dopo un numero: al singolare, con l'articolo, e al plurale
_UNITS = {
    "km/h": ("un chilometro orario", "chilometri orari"),
    "m/s": ("un metro al secondo", "metri al secondo"),
    "km²": ("un chilometro quadrato", "chilometri quadrati"),
    "m²": ("un metro quadro", "metri quadri"),
    "mq": ("un metro quadro", "metri quadri"),
    "km": ("un chilometro", "chilometri"),
    "cm": ("un centimetro", "centimetri"),
    "mm": ("un millimetro", "millimetri"),
    "m": ("un metro", "metri"),
    "kg": ("un chilo", "chili"),
    "g": ("un grammo", "grammi"),
    "l": ("un litro", "litri"),
    "ml": ("un millilitro", "millilitri"),
    "h": ("un'ora", "ore"),
    "min": ("un minuto", "minuti"),
    "kWh": ("un chilowattora", "chilowattora"),
    "MB": ("un mega", "mega"),
    "GB": ("un giga", "giga"),
    "TB": ("un tera", "tera"),
    "€": ("un euro", "euro"),
}
_MONTHS = (
    "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre"
).split()
_TITLES = {
    "dott.ssa": "dottoressa",
    "prof.ssa": "professoressa",
    "sig.ra": "signora",
    "dott.": "dottor",
    "prof.": "professor",
    "sig.": "signor",
    "ing.": "ingegner",
    "avv.": "avvocato",
}
# Sigle che la voce leggerebbe come parole
_ACRONYMS = {"GPU": "gi pi u", "HDMI": "acca di emme i", "AI": "a i", "IA": "i a"}


def _any_of(words: Iterable[str]) -> str:
    """Le più lunghe prima, altrimenti "km" nasconderebbe "km/h"."""
    return "|".join(sorted(map(re.escape, words), key=len, reverse=True))


def _spoken_amount(match: re.Match[str]) -> str:
    one, many = _UNITS[match["unit"]]
    return one if match["number"] == "1" else f"{match['number']} {many}"


def _spoken_price(match: re.Match[str]) -> str:
    price = "un euro" if match["euros"] == "1" else f"{match['euros']} euro"
    cents = int(match["cents"])
    return f"{price} e {cents}" if cents else price


def _spoken_time(match: re.Match[str]) -> str:
    hours, minutes = int(match["hours"]), match["minutes"]
    spoken = "una" if hours == 1 else str(hours)
    return spoken if minutes == "00" else f"{spoken} e {minutes}"


def _spoken_date(match: re.Match[str]) -> str:
    day, month, year = int(match["day"]), int(match["month"]), match["year"]
    if not (1 <= day <= 31 and 1 <= month <= 12):
        return match[0]
    spoken = f"{'primo' if day == 1 else day} {_MONTHS[month - 1]}"
    return f"{spoken} {year}" if year else spoken


_NUMBER = r"\d[\d.]*(?:,\d+)?"
# Senza l'anno può essere anche un voto, "8/10": è una data solo dopo una di queste parole
_BEFORE_DATE = r"(?:(?<=\bil )|(?<=\b[adn]al )|(?<=\b[dn]el )|(?<=\bal )|(?<=l['’])|(?<=dì ))"

# L'ordine conta: ogni regola lavora sul risultato delle precedenti
_SPOKEN: list[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]]] = [
    (re.compile(r"https?://\S+"), ""),
    (re.compile(r"[*_#`]+"), ""),
    # Emoji, con i caratteri invisibili che le combinano
    (re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\ufe0f\u200d\u20e3]"), ""),
    # Date e orari
    (re.compile(r"\b(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})\b"), _spoken_date),
    (
        re.compile(r"(?<![\d/])(?P<day>\d{1,2})/(?P<month>\d{1,2})/(?P<year>\d{4})(?![\d/])"),
        _spoken_date,
    ),
    (
        re.compile(
            _BEFORE_DATE + r"(?P<day>\d{1,2})/(?P<month>\d{1,2})(?P<year>)(?![\d/])", re.IGNORECASE
        ),
        _spoken_date,
    ),
    (
        re.compile(r"(?<![\d:.,])(?P<hours>[01]?\d|2[0-3]):(?P<minutes>[0-5]\d)(?![\d:])"),
        _spoken_time,
    ),
    # Prezzi e misure
    (re.compile(rf"€\s*({_NUMBER})"), r"\1 €"),
    (
        re.compile(r"(?<![\d.,])(?P<euros>\d[\d.]*),(?P<cents>\d{2})\s*(?:€|euro\b)"),
        _spoken_price,
    ),
    (
        re.compile(rf"(?<![\d.,])(?P<number>{_NUMBER})\s*(?P<unit>{_any_of(_UNITS)})(?![\w/²])"),
        _spoken_amount,
    ),
    (re.compile(r"(?<![\w-])-(?=\d)"), "meno "),
    (re.compile(r"\s*°\s*C?\b|\s*°"), " gradi"),
    (re.compile(r"\s*%"), " per cento"),
    (re.compile(r"(?<=\d)/(?=\d)"), " su "),
    # Abbreviazioni e sigle
    (
        re.compile(rf"\b({_any_of(_TITLES)})(?=\s)", re.IGNORECASE),
        lambda match: _TITLES[match[1].lower()],
    ),
    (re.compile(r"\becc\.(?=\s*[a-zà-ù,;)])"), "eccetera"),
    (re.compile(r"\becc\."), "eccetera."),
    (re.compile(r"\b(?:ad|per) es\."), "per esempio"),
    (re.compile(r"\bn\.\s*(?=\d)"), "numero "),
    (re.compile(rf"\b({_any_of(_ACRONYMS)})\b"), lambda match: _ACRONYMS[match[1]]),
    # Segni che in una frase sono pause o congiunzioni
    (re.compile(r"\be/o\b"), "e o"),
    (re.compile(r"(?<=[a-zà-ù])/(?=[a-zà-ù])"), " o "),
    (re.compile(r"\s+&\s+"), " e "),
    (re.compile(r"\s*(?:→|->|⇒)\s*|\s+[–—-]\s+"), ", "),
    (re.compile(r"^\s*\(|\)(?=\s*(?:[.,;:!?]|$))"), ""),
    (re.compile(r"\s*\(|\)"), ", "),
    (re.compile(r"\s+(?=[.,;:!?…])"), ""),
    (re.compile(r"\s+"), " "),
]


def speakable(text: str) -> str:
    """Il testo come va pronunciato, senza simboli né markdown."""
    for pattern, spoken in _SPOKEN:
        text = pattern.sub(spoken, text)
    return text.strip()


class SentenceSplitter:
    """Divide in pezzi da pronunciare il testo che arriva in streaming.

    Taglia a fine frase, perché l'intonazione scorra. Alle virgole solo nelle frasi lunghe: un
    pezzo va generato tutto prima di sentirlo, quindi il primo dev'essere più breve degli altri.
    """

    _BREAK = re.compile(r"[.!?…:]\s+|\n+|[,;]\s+")
    _ABBREVIATION = re.compile(rf"\b({_any_of(_TITLES)}|es\.|n\.)$", re.IGNORECASE)
    _MIN_FIRST_CLAUSE = 45  # caratteri prima di poter tagliare a una virgola
    _MIN_CLAUSE = 140

    def __init__(self) -> None:
        self._buffer = ""
        self._min_clause = self._MIN_FIRST_CLAUSE

    def push(self, text: str) -> list[str]:
        """Aggiunge testo e restituisce i pezzi completati."""
        self._buffer += text
        pieces, start = [], 0
        for match in self._BREAK.finditer(self._buffer):
            if match[0][0] in ",;" and match.start() - start < self._min_clause:
                continue
            if self._ABBREVIATION.search(self._buffer[start : match.start() + 1]):
                continue  # "il dott. Rossi" non è finito
            if piece := self._buffer[start : match.end()].strip():
                pieces.append(piece)
                self._min_clause = self._MIN_CLAUSE
            start = match.end()
        self._buffer = self._buffer[start:]
        return pieces

    def flush(self) -> list[str]:
        """Quello che resta a fine risposta."""
        rest, self._buffer = self._buffer.strip(), ""
        return [rest] if rest else []
