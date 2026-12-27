"""Configurazione da variabili d'ambiente (o file .env)."""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

# Quello che Jarvis ricorda tra un avvio e l'altro: resta fuori da git
DATA_DIR = Path(__file__).resolve().parents[2] / "data"

NAME = r"[^\W\d_]{3,20}"  # una parola sola: si dice per chiamarlo
EFFORT_LEVELS = ("low", "medium", "high")
WIDGETS = {  # come si chiamano nel .env e nella pagina
    "meteo": "weather",
    "telefono": "phone",
    "computer": "system",
    "servizi": "services",
    "percorso": "route",
    "agenda": "agenda",
    "compleanni": "birthdays",
    "promemoria": "reminders",
    "posta": "mail",
    "appunti": "notes",
    "ragionamenti": "reasoning",
}
MAX_PERSONALITY = 1_500  # caratteri: viaggia con ogni domanda


class ConfigError(Exception):
    """Configurazione non valida: il messaggio è pensato per l'utente."""


def is_gemini(model: str) -> bool:
    """Gemini usa la sua chiave, gli altri modelli l'API di base_url."""
    return model.startswith("gemini-")


def read_personality(file: Path = DATA_DIR / "personalita.txt") -> str:
    """Il carattere scritto dall'utente. Le righe che iniziano con # sono spiegazioni."""
    try:
        lines = file.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return ""
    text = "\n".join(line for line in lines if not line.lstrip().startswith("#")).strip()
    if len(text) > MAX_PERSONALITY:
        raise ConfigError(f"{file.name} è troppo lungo: al massimo {MAX_PERSONALITY} caratteri.")
    return text


def _list(name: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in os.getenv(name, "").split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    api_key: str = field(default="", repr=False)
    base_url: str = "https://api.groq.com/openai/v1"
    gemini_key: str = field(default="", repr=False)
    # In ordine di preferenza: i successivi fanno da riserva
    models: tuple[str, ...] = (
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "gemini-3.5-flash-lite",
        "gemini-3.8-flash",
    )
    effort: str = "low"
    name: str = "Jarvis"  # anche per chiamarlo: "Svegliati Jarvis"
    color: str = "#2f9dff"
    widgets: tuple[str, ...] = tuple(WIDGETS.values())  # quelli da mostrare, in ordine
    personality: str = field(default="", repr=False)
    user_name: str = ""
    city: str = ""
    # Voci di Kokoro, anche mescolate: l'italiano di Nicola con il timbro britannico di Lewis
    voice: str = "im_nicola:0.6,bm_lewis:0.4"
    voice_speed: float = 1.05
    microphone: str = ""  # parte del nome; vuoto, quello predefinito di Windows
    speaker: str = ""
    telegram_token: str = field(default="", repr=False)
    telegram_chat: int | None = None  # l'unica a cui Jarvis risponde
    calendars: tuple[str, ...] = field(default=(), repr=False)  # indirizzi iCal, segreti
    mail_server: str = "imap.gmail.com"
    mail_user: str = ""
    mail_password: str = field(default="", repr=False)
    google_id: str = ""  # per la rubrica
    google_secret: str = field(default="", repr=False)
    notices: int = 30  # minuti di anticipo sugli impegni; 0, nessun avviso
    news: tuple[str, ...] = ("https://www.ansa.it/sito/ansait_rss.xml",)  # feed RSS

    @classmethod
    def from_env(cls) -> "Settings":
        api_key = os.getenv("JARVIS_GROQ_KEY", "")
        models = _list("JARVIS_MODELS")
        gemini_key = os.getenv("JARVIS_GEMINI_KEY", "").strip()

        def usable(model: str) -> bool:
            return bool(gemini_key if is_gemini(model) else api_key)

        models = tuple(m for m in models or cls.models if usable(m))
        if not models:
            raise ConfigError(
                "I modelli in JARVIS_MODELS richiedono JARVIS_GROQ_KEY o, per Gemini, "
                "JARVIS_GEMINI_KEY nel file .env: le chiede uv run jarvis --configura."
            )
        try:
            speed = float(
                (os.getenv("JARVIS_VOICE_SPEED") or str(cls.voice_speed)).replace(",", ".")
            )
        except ValueError:
            speed = 0.0
        if not 0.7 <= speed <= 1.5:
            raise ConfigError("JARVIS_VOICE_SPEED dev'essere tra 0.7 (calma) e 1.5 (svelta).")
        effort = os.getenv("JARVIS_EFFORT") or cls.effort
        if effort not in EFFORT_LEVELS:
            raise ConfigError(
                f"JARVIS_EFFORT={effort!r} non valido: usa uno tra {', '.join(EFFORT_LEVELS)}."
            )
        name = os.getenv("JARVIS_NAME", "").strip() or cls.name
        if not re.fullmatch(NAME, name):
            raise ConfigError("JARVIS_NAME dev'essere una parola sola, da 3 a 20 lettere.")
        color = os.getenv("JARVIS_COLOR", "").strip().lower() or cls.color
        if not re.fullmatch(r"#[0-9a-f]{6}", color):
            raise ConfigError("JARVIS_COLOR dev'essere un colore come #2f9dff.")
        widgets = tuple(widget.lower() for widget in _list("JARVIS_WIDGETS")) or tuple(WIDGETS)
        if unknown := set(widgets) - set(WIDGETS):
            raise ConfigError(
                f"JARVIS_WIDGETS: {', '.join(sorted(unknown))} non esiste. "
                f"Si può scegliere tra {', '.join(WIDGETS)}."
            )
        notices = os.getenv("JARVIS_NOTICES", "").strip() or str(cls.notices)
        if notices == "no":
            notices = "0"
        if not notices.isdecimal() or int(notices) > 24 * 60:
            raise ConfigError("JARVIS_NOTICES dev'essere un numero di minuti, oppure no.")
        news = _list("JARVIS_NEWS") or cls.news
        if news == ("no",):
            news = ()
        if not all(feed.startswith(("https://", "http://")) for feed in news):
            raise ConfigError("JARVIS_NEWS dev'essere un elenco di indirizzi RSS, oppure no.")
        chat = os.getenv("JARVIS_TELEGRAM_CHAT", "").strip()
        if chat and not chat.isdecimal():
            raise ConfigError("JARVIS_TELEGRAM_CHAT dev'essere un numero: lo dice Jarvis al bot.")
        return cls(
            api_key=api_key,
            base_url=os.getenv("JARVIS_BASE_URL") or cls.base_url,
            gemini_key=gemini_key,
            models=models,
            effort=effort,
            name=name,
            color=color,
            widgets=tuple(WIDGETS[widget] for widget in widgets),
            personality=read_personality(),
            user_name=os.getenv("JARVIS_USER_NAME", ""),
            city=os.getenv("JARVIS_CITY", ""),
            voice=os.getenv("JARVIS_VOICE") or cls.voice,
            voice_speed=speed,
            microphone=os.getenv("JARVIS_MICROPHONE", "").strip(),
            speaker=os.getenv("JARVIS_SPEAKER", "").strip(),
            telegram_token=os.getenv("JARVIS_TELEGRAM_TOKEN", "").strip(),
            telegram_chat=int(chat) if chat else None,
            calendars=_list("JARVIS_CALENDARS"),
            mail_server=os.getenv("JARVIS_MAIL_SERVER") or cls.mail_server,
            mail_user=os.getenv("JARVIS_MAIL_USER", "").strip(),
            mail_password=os.getenv("JARVIS_MAIL_PASSWORD", ""),
            google_id=os.getenv("JARVIS_GOOGLE_ID", "").strip(),
            google_secret=os.getenv("JARVIS_GOOGLE_SECRET", "").strip(),
            notices=int(notices),
            news=news,
        )
