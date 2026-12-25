import numpy as np
import pytest

from jarvis.audio import MIC_RATE
from jarvis.echo import MAX_DELAY, remove_echo
from jarvis.listening import is_interruption
from jarvis.voiceprint import Voiceprint, speech_seconds

N = 2 * MIC_RATE


def noise(count, seed):
    white = np.random.default_rng(seed).normal(size=count)
    return np.convolve(white, np.exp(-np.arange(60) / 12), "same") / 20


@pytest.mark.parametrize("delay", [0, 3000, 11_000])
def test_jarvis_voice_is_removed_and_the_user_stays(delay):
    played = noise(N + MAX_DELAY, 1)
    room = np.random.default_rng(2).normal(size=1500) * np.exp(-np.arange(1500) / 300) * 0.05
    room[0] = 0.6
    delayed = np.concatenate([np.zeros(delay), played])
    echo = np.convolve(delayed, room)[MAX_DELAY : MAX_DELAY + N]
    user = noise(N, 3) * 0.1
    left = remove_echo((echo + user).astype(np.float32), played.astype(np.float32))
    assert np.std(left - user) < 0.1 * np.std(echo)
    assert np.corrcoef(left, user)[0, 1] > 0.8


def test_with_nothing_playing_the_microphone_is_untouched():
    heard = noise(N, 1).astype(np.float32)
    assert remove_echo(heard, np.zeros(N + MAX_DELAY, np.float32)) is heard


@pytest.mark.parametrize(
    ("heard", "saying", "interrupts"),
    [
        ("Jarvis, basta", "Domani piove", True),
        ("Giarvis", "Domani piove", True),
        ("aspetta un attimo", "Domani piove", True),
        ("domani piove", "Domani piove", False),
        ("basta cliccare qui", "Per salvare basta cliccare qui", False),
        ("sono Jarvis", "Buongiorno, sono Jarvis", False),
        ("", "Domani piove", False),
    ],
)
def test_interruptions(heard, saying, interrupts):
    assert is_interruption(heard, saying) is interrupts


def test_only_clearly_different_voices_are_refused(tmp_path, monkeypatch):
    voice = Voiceprint(tmp_path / "voce.npy")
    long, short = noise(N, 1).astype(np.float32), np.zeros(N, np.float32)
    short[:4000] = 0.1
    assert speech_seconds(long) > 1.5
    assert speech_seconds(short) == pytest.approx(0.25, abs=0.05)

    monkeypatch.setattr(Voiceprint, "_embed", lambda self, audio: np.array([1.0, 0.0]))
    assert voice.accepts(long)  # non conosce ancora nessuno
    voice.learn([long])
    assert Voiceprint(tmp_path / "voce.npy").known

    monkeypatch.setattr(Voiceprint, "_embed", lambda self, audio: np.array([0.0, 1.0]))
    assert not voice.accepts(long)
    assert voice.accepts(short)  # troppo poco per giudicare
    voice.forget()
    assert voice.accepts(long) and not Voiceprint(tmp_path / "voce.npy").known
