import numpy as np
import pytest

from jarvis import audio
from jarvis.audio import SILENT, STALLED, Microphone, find_device
from jarvis.config import ConfigError


def device(name, inputs, outputs, hostapi=0):
    return {
        "name": name,
        "max_input_channels": inputs,
        "max_output_channels": outputs,
        "hostapi": hostapi,
    }


DEVICES = [
    device("Microfono (Realtek)", 2, 0),
    device("Cuffie (Jabra)", 0, 2),
    device("Microfono (Jabra)", 1, 0, hostapi=1),
    device("Microfono (Jabra)", 1, 0),
]


@pytest.fixture(autouse=True)
def devices(monkeypatch):
    class Default:
        hostapi = 0

    monkeypatch.setattr(audio.sd, "query_devices", lambda: DEVICES)
    monkeypatch.setattr(audio.sd, "default", Default)


def test_devices_are_found_by_part_of_the_name():
    assert find_device("", "input") is None
    assert find_device("jabra", "input") == 3
    assert find_device("jabra", "output") == 1


def test_unknown_device_lists_the_connected_ones():
    with pytest.raises(ConfigError, match=r"Blue.*Realtek.*Jabra"):
        find_device("Blue", "input")


@pytest.fixture
def after(monkeypatch):
    """Fa passare del tempo, poi arriva un blocco di audio; restituisce il problema segnalato."""

    class Clock:
        now = 100.0

        def monotonic(self):
            return self.now

    clock = Clock()
    monkeypatch.setattr(audio, "time", clock)
    monkeypatch.setattr(audio.sd, "InputStream", lambda **_: None)
    microphone = Microphone()

    def wait(seconds, sample=None):
        clock.now += seconds
        if sample is not None:
            microphone._on_audio(np.full((800, 1), sample, np.float32))
        return microphone.problem

    return wait


def test_a_working_microphone_may_be_quiet(after):
    assert after(1, 0.001) == ""
    assert after(SILENT + 1, 0.0) == ""


def test_a_microphone_that_only_gives_zeros_is_reported(after):
    assert after(1, 0.0) == ""
    assert "silenzio" in after(SILENT, 0.0)
    assert after(1, 0.001) == ""


def test_an_unplugged_microphone_is_reported(after):
    assert after(1, 0.001) == ""
    assert "non risponde" in after(STALLED + 1)


def test_a_missing_microphone_is_explained(monkeypatch):
    def fail(**_):
        raise audio.sd.PortAudioError("Invalid device")

    monkeypatch.setattr(audio.sd, "InputStream", fail)
    with pytest.raises(ConfigError, match="microfono"):
        Microphone()
