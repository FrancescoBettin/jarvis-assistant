"""Nome, colore, carattere e riquadri scelti dall'utente."""

import pytest

from jarvis.brain import system_prompt
from jarvis.commands import Commands
from jarvis.config import ConfigError, Settings, read_personality
from jarvis.guard import Guard
from jarvis.listening import after_wake_phrase, is_dismissal
from jarvis.personal import create_personal_files


def test_name_color_and_widgets(monkeypatch):
    monkeypatch.setenv("JARVIS_NAME", "Friday")
    monkeypatch.setenv("JARVIS_COLOR", "#FF5500")
    monkeypatch.setenv("JARVIS_WIDGETS", "posta, meteo")
    settings = Settings.from_env()
    assert (settings.name, settings.color) == ("Friday", "#ff5500")
    assert settings.widgets == ("mail", "weather")
    assert system_prompt(settings).startswith("Sei Friday,")


@pytest.mark.parametrize(
    ("variable", "value"),
    [("JARVIS_NAME", "Al 9000"), ("JARVIS_COLOR", "rosso"), ("JARVIS_WIDGETS", "meteo,borsa")],
)
def test_wrong_choices_are_explained(monkeypatch, variable, value):
    monkeypatch.setenv(variable, value)
    with pytest.raises(ConfigError, match=variable):
        Settings.from_env()


def test_another_name_can_be_called():
    assert after_wake_phrase("Svegliati Friday, che ore sono?", "Friday") == "che ore sono?"
    assert after_wake_phrase("Buongiorno Friday", "Friday") == "Buongiorno."
    assert after_wake_phrase("Svegliati Jarvis", "Friday") is None
    assert is_dismissal("Grazie Friday", "Friday")
    assert not is_dismissal("Friday", "Friday")


def test_new_files_have_no_effect_until_edited(tmp_path):
    create_personal_files(tmp_path)
    file = tmp_path / "personalita.txt"
    assert read_personality(file) == ""
    file.write_text("# nota\nSii ironico.\n", encoding="utf-8")
    create_personal_files(tmp_path)  # non deve sovrascriverlo
    assert read_personality(file) == "Sii ironico."
    assert "Sii ironico." in system_prompt(Settings(personality="Sii ironico."))
    file.write_text("a" * 2000, encoding="utf-8")
    with pytest.raises(ConfigError, match="troppo lungo"):
        read_personality(file)


async def test_example_commands_do_nothing(tmp_path):
    create_personal_files(tmp_path)
    assert await Commands(Guard(), file=tmp_path / "comandi.txt")("modalità lavoro") is None
