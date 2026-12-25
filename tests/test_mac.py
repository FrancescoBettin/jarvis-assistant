"""I comandi per macOS: con un sistema finto ovunque, e con quello vero su un Mac."""

import sys
from types import SimpleNamespace

import pytest

from jarvis import mac, pc
from jarvis.mac import MacComputer
from jarvis.toolkit import ToolError


@pytest.fixture
def scripts(monkeypatch):
    run = []
    monkeypatch.setattr(mac, "_script", run.append)
    return run


def running(monkeypatch, *paths):
    processes = [SimpleNamespace(info={"exe": path}) for path in paths]
    monkeypatch.setattr(mac.psutil, "process_iter", lambda _: processes)


def test_closes_a_running_app(monkeypatch, scripts):
    running(
        monkeypatch,
        None,
        "/usr/sbin/cupsd",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/A.app/Contents/Frameworks/Helper.app/Contents/MacOS/Helper",
    )
    computer = MacComputer()
    assert computer.windows("helper") == computer.windows("spotify") == []
    computer.close(computer.windows("chrome"))
    assert scripts == ['tell application "Google Chrome" to quit']


def test_volume_and_music(monkeypatch, scripts):
    running(monkeypatch)
    computer = MacComputer()
    computer.press(pc.VOLUME_DOWN, 5)
    assert "+ (-10)" in scripts.pop()
    with pytest.raises(ToolError, match="chiusi"):
        computer.press(pc.NEXT)
    running(monkeypatch, "/Applications/Spotify.app/Contents/MacOS/Spotify")
    computer.press(pc.NEXT)
    assert scripts == ['tell application "Spotify" to next track']


def test_shutdown_can_be_cancelled(scripts):
    computer = MacComputer()
    assert not computer.cancel_shutdown()
    computer.shut_down()
    assert computer.cancel_shutdown() and not computer.cancel_shutdown()
    assert scripts == []


@pytest.mark.skipif(sys.platform != "darwin", reason="serve un Mac")
def test_real_mac():
    from jarvis.voice import talk_key_pressed

    assert MacComputer().find("Safari", exact=True)
    assert talk_key_pressed() is False
