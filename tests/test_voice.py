import asyncio
from contextlib import suppress

import numpy as np
import pytest

from jarvis import voice as voice_module
from jarvis.brain import BrainError, TextDelta, ToolCall, TurnDone
from jarvis.speech import (
    CLAUSE_PAUSE,
    HEAD_PAUSE,
    SENTENCE_PAUSE,
    VOICE_RATE,
    SentenceSplitter,
    _with_pause,
    parse_voice,
    speakable,
)
from jarvis.voice import VoiceSession

AUDIO = np.zeros(16_000, np.float32)


class FakeBrain:
    def __init__(self, *events):
        self.events, self.asked = events, []

    async def ask(self, text, from_phone=False):
        self.asked.append(text)
        for event in self.events:
            if isinstance(event, Exception):
                raise event
            yield event
            await asyncio.sleep(0)


class FakeSpeech:
    """Fa da STT e da TTS: l'"audio" di una frase è la frase stessa."""

    def __init__(self, heard="ciao"):
        self.heard = heard

    def transcribe(self, audio, expected=None):
        return self.heard

    def synthesize(self, text):
        return text


class FakeMicrophone:
    problem = ""

    def __init__(self):
        self.prerolls = []

    def start(self, preroll):
        self.prerolls.append(preroll)

    def stop(self):
        return AUDIO


class FakeDetector:
    """L'"audio" letto dal microfono è già la frase, o None nel silenzio."""

    hearing = False

    def push(self, phrase, pause):
        return phrase

    def reset(self):
        pass


class FakeSpeaker:
    """Con endless=True parla finché non viene zittito."""

    def __init__(self, endless=False):
        self.played, self.speaking, self.endless = [], False, endless

    def play(self, samples):
        self.played.append(samples)
        self.speaking = self.endless

    def stop(self):
        self.speaking = False

    async def wait_done(self):
        while self.speaking:
            await asyncio.sleep(0.01)


def session(brain, speaker, heard="ciao", key=lambda: False):
    speech = FakeSpeech(heard)
    return VoiceSession(brain, speech, speech, FakeMicrophone(), speaker, key)


async def test_reply_is_spoken_sentence_by_sentence():
    brain = FakeBrain(TextDelta("Buona"), TextDelta("sera. Come"), TextDelta(" va?"))
    speaker = FakeSpeaker()

    await session(brain, speaker, heard="salve").reply_to(AUDIO)

    assert brain.asked == ["salve"]
    assert speaker.played == ["Buonasera.", "Come va?"]


async def test_silence_does_not_reach_the_brain():
    brain, speaker = FakeBrain(), FakeSpeaker()
    await session(brain, speaker, heard="").reply_to(AUDIO)
    assert brain.asked == [] and speaker.played == []


async def test_errors_are_spoken():
    speaker = FakeSpeaker()
    await session(FakeBrain(BrainError("Mi sono perso.")), speaker).reply_to(AUDIO)
    assert speaker.played == ["Mi sono perso."]


async def test_key_starts_a_turn_and_a_tap_silences_jarvis():
    pressed = False
    brain, speaker = FakeBrain(TextDelta("Bla bla.")), FakeSpeaker(endless=True)
    voice = session(brain, speaker, key=lambda: pressed)
    running = asyncio.create_task(voice.run())

    pressed = True
    await asyncio.sleep(0.6)
    pressed = False
    await asyncio.sleep(0.4)
    assert speaker.speaking

    pressed = True
    await asyncio.sleep(0.1)
    pressed = False
    await asyncio.sleep(0.3)
    assert not speaker.speaking
    assert len(brain.asked) == 1
    # La seconda volta stava parlando Jarvis: niente audio precedente al tasto
    assert voice._microphone.prerolls == [True, False]

    running.cancel()
    with suppress(asyncio.CancelledError):
        await running


async def finished(voice):
    async with asyncio.timeout(2):
        await asyncio.gather(voice._reply, return_exceptions=True)


async def test_events_follow_a_written_question():
    brain = FakeBrain(ToolCall("orologio"), TextDelta("Le tre."), TurnDone("modello", 1, 10))
    voice, seen = session(brain, FakeSpeaker()), []
    voice._emit = seen.append

    await voice.ask("Che ore sono?")
    await finished(voice)

    assert [event.get("state", event["type"]) for event in seen] == [
        "thinking", "user", "tool", "text", "speaking", "done", "idle",
    ]  # fmt: skip
    assert seen[-2]["model"] == "modello"


async def test_a_new_question_replaces_the_answer_in_progress():
    brain, speaker = FakeBrain(TextDelta("Bla.")), FakeSpeaker(endless=True)
    voice = session(brain, speaker)
    await voice.ask("prima")
    await asyncio.sleep(0.05)
    first = voice._reply
    assert speaker.speaking

    await voice.ask("seconda")
    assert first.cancelled() and not speaker.speaking
    await asyncio.sleep(0.05)
    assert brain.asked == ["prima", "seconda"]
    voice.mute(True)
    await finished(voice)


async def test_muted_jarvis_only_writes():
    speaker = FakeSpeaker()
    voice, seen = session(FakeBrain(TextDelta("Ciao.")), speaker), []
    voice._emit = seen.append
    voice.mute(True)
    await voice.ask("ciao")
    await finished(voice)
    assert speaker.played == []
    assert {"type": "text", "text": "Ciao."} in seen


@pytest.fixture
async def hands_free(monkeypatch):
    """Una sessione in ascolto; say() pronuncia una frase e aspetta la reazione."""
    monkeypatch.setattr(voice_module, "LISTEN_INTERVAL", 0.005)
    monkeypatch.setattr(voice_module, "ECHO_TAIL", 0)
    monkeypatch.setattr(voice_module, "AWAKE_SECONDS", 0.3)
    heard, speaker = [], FakeSpeaker()
    voice = session(FakeBrain(TextDelta("Fatto.")), speaker)
    voice._detector, voice.hands_free = FakeDetector(), True
    voice._stt.transcribe = lambda phrase, expected=None: phrase
    voice._microphone.read = lambda: heard.pop() if heard else None

    async def say(text):
        heard.append(text)
        await asyncio.sleep(0.1)
        return speaker.played

    voice.say = say
    running = asyncio.create_task(voice.run())
    yield voice
    running.cancel()
    with suppress(asyncio.CancelledError):
        await running


async def test_jarvis_ignores_what_is_not_for_him(hands_free):
    assert await hands_free.say("Che tempo fa domani?") == []
    assert hands_free._brain.asked == []


async def test_wake_then_talk_then_dismiss(hands_free):
    assert await hands_free.say("Svegliati, Jarvis!") == ["Eccomi."]
    await hands_free.say("Che ore sono?")
    await hands_free.say("E domani?")
    assert hands_free._brain.asked == ["Che ore sono?", "E domani?"]
    assert (await hands_free.say("Grazie."))[-1] == "Va bene, resto in attesa."
    await hands_free.say("Passami il sale")
    assert len(hands_free._brain.asked) == 2


async def test_wake_and_question_in_one_breath(hands_free):
    await hands_free.say("Svegliati Jarvis, che ore sono?")
    assert hands_free._brain.asked == ["che ore sono?"]


async def test_jarvis_goes_back_to_sleep_after_a_silence(hands_free):
    await hands_free.say("Svegliati Jarvis")
    assert hands_free._awake
    await asyncio.sleep(0.4)
    assert not hands_free._awake


async def test_hands_free_can_be_turned_off(hands_free):
    hands_free.listen(False)
    assert await hands_free.say("Svegliati Jarvis") == []


async def test_unexpected_errors_are_reported():
    voice, seen = session(FakeBrain(RuntimeError("boh")), FakeSpeaker()), []
    voice._emit = seen.append
    await voice.ask("ciao")
    await finished(voice)
    assert [event["type"] for event in seen[-2:]] == ["error", "state"]


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("Sono 2,7 °C, percepiti -3°C.", "Sono 2,7 gradi, percepiti meno 3 gradi."),
        ("CPU al 7 %, vento a 9 km/h", "CPU al 7 per cento, vento a 9 chilometri orari"),
        ("**Ecco** 6 GB liberi", "Ecco 6 giga liberi"),
        ("tra 10-12 minuti", "tra 10-12 minuti"),
        ("alle 10:30, alle 18:00, all'1:00", "alle 10 e 30, alle 18, all'una"),
        ("alle 09:05", "alle 9 e 05"),
        ("durata 1:02:03", "durata 1:02:03"),
        ("Costa 12,50 €.", "Costa 12 euro e 50."),
        ("€12,50 o 1.200,00 euro", "12 euro e 50 o 1.200 euro"),
        ("1 € e 1,5 €", "un euro e 1,5 euro"),
        ("5 km, 1 kg e 80 m²", "5 chilometri, un chilo e 80 metri quadri"),
        ("rete 5G", "rete 5G"),
        ("Il 25/12 e il 1/5/2027", "Il 25 dicembre e il primo maggio 2027"),
        ("dal 3/1 al 6/1", "dal 3 gennaio al 6 gennaio"),
        ("scade il 2026-12-31", "scade il 31 dicembre 2026"),
        ("voto 8/10", "voto 8 su 10"),
        ("il dott. Rossi e la prof.ssa Neri", "il dottor Rossi e la professoressa Neri"),
        ("la sig.ra Bianchi", "la signora Bianchi"),
        ("pane, latte ecc.", "pane, latte eccetera."),
        ("pane ecc. dal fornaio, ad es. oggi", "pane eccetera dal fornaio, per esempio oggi"),
        ("Fatto 👍🏽. Bene!", "Fatto. Bene!"),
        ("il file (quello nuovo) è pronto", "il file, quello nuovo, è pronto"),
        ("il file (quello nuovo).", "il file, quello nuovo."),
        ("luci e/o tende, mattina/sera", "luci e o tende, mattina o sera"),
        ("Roma – Milano", "Roma, Milano"),
        ("GPU al 40%", "gi pi u al 40 per cento"),
    ],
)
def test_speakable(written, spoken):
    assert speakable(written) == spoken


def test_splitter_keeps_numbers_together():
    splitter = SentenceSplitter()
    assert splitter.push("Costa 3.") == []
    assert splitter.push("50 euro. Po") == ["Costa 3.50 euro."]
    assert splitter.push("co") == []
    assert splitter.flush() == ["Poco"]
    assert splitter.flush() == []


def test_splitter_does_not_stop_at_abbreviations():
    splitter = SentenceSplitter()
    text = "Hai visita dal dott. Rossi al n. 5. Poi sei libero. "
    assert [piece for char in text for piece in splitter.push(char)] == [
        "Hai visita dal dott. Rossi al n. 5.",
        "Poi sei libero.",
    ]


async def test_microphone_problems_are_reported_once():
    voice, seen = session(FakeBrain(), FakeSpeaker()), []
    voice._emit = seen.append
    voice._microphone.problem = "scollegato"
    running = asyncio.create_task(voice.run())
    await asyncio.sleep(0.05)
    running.cancel()
    with suppress(asyncio.CancelledError):
        await running
    assert [e for e in seen if e["type"] == "microphone"] == [
        {"type": "microphone", "problem": "scollegato"}
    ]


def test_splitter_breaks_long_sentences_at_commas():
    splitter = SentenceSplitter()
    text = (
        "Domani, 25 dicembre a Padova, la mattina sarà avvolta dalla nebbia, con minime sui due "
        "gradi, massime sugli otto, niente pioggia. "
    )
    pieces = [piece for char in text for piece in splitter.push(char)]
    assert pieces == [
        "Domani, 25 dicembre a Padova, la mattina sarà avvolta dalla nebbia,",
        "con minime sui due gradi, massime sugli otto, niente pioggia.",
    ]


@pytest.mark.parametrize(("text", "pause"), [("Fatto.", SENTENCE_PAUSE), ("e poi,", CLAUSE_PAUSE)])
@pytest.mark.parametrize("silence", [0.0, 0.5])
def test_pauses_follow_the_punctuation(text, pause, silence):
    quiet = np.zeros(round(silence * VOICE_RATE), np.float32)
    spoken = np.ones(VOICE_RATE, np.float32)
    seconds = len(_with_pause(np.concatenate([quiet, spoken, quiet]), text)) / VOICE_RATE
    assert seconds == pytest.approx(1 + pause + min(silence, HEAD_PAUSE), abs=0.001)


def test_voices_can_be_mixed():
    assert parse_voice("im_nicola") == {"im_nicola": 1}
    assert parse_voice("im_nicola:3, bm_george:1") == {"im_nicola": 0.75, "bm_george": 0.25}
    for wrong in ("im_nicola:0", "im_nicola:2,bm_george:-1", "im_nicola:molto"):
        with pytest.raises(ValueError):
            parse_voice(wrong)


# Interruzioni e voce dell'utente


@pytest.fixture
def interruptible(monkeypatch, hands_free):
    """Una sessione in cui Jarvis parla senza fermarsi e overheard è ciò che dice l'utente."""
    speaker, microphone = hands_free._speaker, hands_free._microphone
    speaker.endless = True
    monkeypatch.setattr(voice_module, "ECHO_TAIL", 0.05)
    speaker.play = lambda samples: setattr(speaker, "speaking", True)
    speaker.played = lambda count: np.zeros(count, np.float32)
    microphone.recent = lambda count: np.ones(count, np.float32)
    hands_free.overheard = ""
    hands_free._stt.transcribe = lambda audio, expected=None: hands_free.overheard
    monkeypatch.setattr(voice_module, "INTERRUPT_INTERVAL", 0.01)
    return hands_free


@pytest.mark.parametrize(
    ("overheard", "stopped"),
    [("Jarvis", True), ("Basta!", True), ("fatto", False), ("che bella giornata", False)],
)
async def test_calling_jarvis_while_he_speaks_silences_him(interruptible, overheard, stopped):
    await interruptible.ask("ciao")
    await asyncio.sleep(0.6)
    assert interruptible._speaker.speaking
    interruptible.overheard = overheard
    await asyncio.sleep(0.15)
    assert interruptible._speaker.speaking is not stopped
    assert interruptible._awake is stopped
    await interruptible.stop()


class FakeVoiceprint:
    """Riconosce le frasi che cominciano con "io"."""

    known, learned = False, None

    def accepts(self, phrase):
        return not self.known or phrase.startswith("io")

    def learn(self, phrases):
        self.known, self.learned = True, phrases

    def forget(self):
        self.known = False


async def test_jarvis_learns_a_voice_and_ignores_the_others(hands_free, monkeypatch):
    monkeypatch.setattr(voice_module, "AWAKE_SECONDS", 5)
    monkeypatch.setattr(voice_module, "speech_seconds", lambda phrase: len(phrase) / 5)
    seen, hands_free._voiceprint = [], FakeVoiceprint()
    hands_free._emit = seen.append
    await hands_free.say("Svegliati Jarvis, impara la mia voce")
    await hands_free.say("breve")
    for phrase in ("io sono andato al mare", "io ho mangiato la pizza", "io ho letto un libro"):
        await hands_free.say(phrase)
    assert len(hands_free._voiceprint.learned) == 3
    assert hands_free._brain.asked == []

    await hands_free.say("compra adesso")
    assert hands_free._brain.asked == [] and {"type": "stranger"} in seen
    await hands_free.say("io vorrei sapere che ore sono")
    assert hands_free._brain.asked == ["io vorrei sapere che ore sono"]

    await hands_free.ask("Dimentica la mia voce")
    await finished(hands_free)
    assert not hands_free._voiceprint.known
