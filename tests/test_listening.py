import numpy as np
import pytest

from jarvis.listening import FRAME, FRAME_SECONDS, SpeechDetector, after_wake_phrase, is_dismissal


@pytest.mark.parametrize(
    ("text", "request_"),
    [
        ("Svegliati Jarvis.", ""),
        ("Sveglia, Jarvis!", ""),
        ("Ehi, svegliati Jarvis, sono a casa.", "sono a casa."),
        # Come Whisper lo ha scritto davvero, con voci sintetiche e rumore
        ("Sveglia ti di Jarvis.", ""),
        ("e i svegliatiggiarvi sono a casa.", "sono a casa."),
        ("Svegliati già Arvis che tempo fa domani.", "che tempo fa domani."),
        ("E svegliate già, vi sono a casa.", "sono a casa."),
        ("Buongiorno Jarvis.", "Buongiorno."),
        ("Buongiorno, Jarvis! Che tempo fa?", "Buongiorno. Che tempo fa?"),
        ("Buon giorno Giarvis", "Buongiorno."),
    ],
)
def test_wake_phrase(text, request_):
    assert after_wake_phrase(text) == request_


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Svegliati che è tardi.",
        "Sono le otto, svegliati Giacomo.",
        "Ieri ho visto un film con Jarvis e Iron Man.",
        "Sveglia i ragazzi, per favore.",
        "Buongiorno a tutti.",
        "Buongiorno Giacomo, come va?",
        "Buongiorno, sono Gianni.",
    ],
)
def test_other_phrases_do_not_wake(text):
    assert after_wake_phrase(text) is None


@pytest.mark.parametrize(
    "text", ["Grazie.", "Basta così, grazie", "Vai in attesa!", "Ok, a dopo Jarvis"]
)
def test_dismissals(text):
    assert is_dismissal(text)


@pytest.mark.parametrize(
    "text", ["", "Grazie, e domani?", "Chi ha detto basta?", "Basta un minuto?"]
)
def test_questions_are_not_dismissals(text):
    assert not is_dismissal(text)


@pytest.fixture
def detector():
    detector = SpeechDetector()
    # Voce finta: ogni campione vale la probabilità che sia voce
    detector._probabilities = lambda window: window[::FRAME]
    return detector


def sound(seconds, voice):
    return np.full(round(seconds / FRAME_SECONDS) * FRAME, voice, np.float32)


def feed(detector, audio):
    """A blocchi da 100 ms, come arrivano dal microfono."""
    phrases = [detector.push(audio[i : i + 1600], 0.5) for i in range(0, len(audio), 1600)]
    return [phrase for phrase in phrases if phrase is not None]


def test_detector_cuts_phrases_at_pauses(detector):
    talk = [sound(1, 0), sound(1, 0.9), sound(0.3, 0), sound(1, 0.9), sound(1, 0), sound(0.8, 0.9)]
    [first, second] = feed(detector, np.concatenate([*talk, sound(1, 0)]))
    # La pausa breve resta nella frase; mezzo secondo prima e dopo
    assert len(first) / 16_000 == pytest.approx(3.2, abs=0.1)
    assert len(second) / 16_000 == pytest.approx(1.7, abs=0.2)
    assert not detector.hearing


def test_detector_ignores_short_noises(detector):
    assert feed(detector, np.concatenate([sound(1, 0), sound(0.13, 0.9), sound(1, 0)])) == []


def test_detector_does_not_wait_forever(detector):
    assert len(feed(detector, sound(21, 0.9))) == 1
