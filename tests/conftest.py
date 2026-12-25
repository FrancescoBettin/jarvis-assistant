import pytest


@pytest.fixture(autouse=True)
def groq_key(monkeypatch):
    """Senza una chiave le impostazioni non sono valide: chi prova proprio questo la toglie."""
    monkeypatch.setenv("JARVIS_GROQ_KEY", "x")
