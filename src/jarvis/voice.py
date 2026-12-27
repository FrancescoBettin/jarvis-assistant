"""Conversazione a voce: si dice "Svegliati Jarvis", o si tiene premuto un tasto, e si parla.

Ciò che succede diventa eventi, che il terminale stampa e il pannello mostra.
"""

import asyncio
import logging
import re
import sys
import time
from collections.abc import Callable, Coroutine
from typing import Any

import numpy as np

from jarvis.audio import MIC_RATE, Microphone, Speaker
from jarvis.brain import Brain, BrainError, Sources, TextDelta, ToolCall, TurnDone
from jarvis.config import Settings
from jarvis.echo import MAX_DELAY, remove_echo
from jarvis.listening import (
    SpeechDetector,
    after_wake_phrase,
    is_dismissal,
    is_interruption,
    plain,
)
from jarvis.panel import Panel
from jarvis.speech import VOICE_RATE, SentenceSplitter, SpeechToText, TextToSpeech
from jarvis.voiceprint import Voiceprint, speech_seconds

log = logging.getLogger(__name__)

VK_RCONTROL = 0xA3
KVK_RIGHT_OPTION = 0x3D  # i portatili Apple non hanno il Ctrl destro
TALK_KEY = "Option destro" if sys.platform == "darwin" else "Ctrl destro"
KEY_POLL = 0.015
RELEASE_TAIL = 0.15  # si tende a lasciare il tasto un attimo prima di finire
MIN_SPEECH = 0.5  # secondi: sotto, è solo un colpetto per zittire Jarvis

LISTEN_INTERVAL = 0.1
MICROPHONE_INTERVAL = 1
ASLEEP_PAUSE, AWAKE_PAUSE = 0.5, 0.9  # silenzio che chiude una frase; una domanda ha più pause
AWAKE_SECONDS = 12  # senza che nessuno parli, poi serve di nuovo "Svegliati Jarvis"
ECHO_TAIL = 0.3  # la voce di Jarvis resta nella stanza un attimo dopo la fine
GREETING, FAREWELL = "Eccomi.", "Va bene, resto in attesa."

# Mentre parla, ogni tanto riascolta gli ultimi secondi per sentire se lo si interrompe
INTERRUPT_WINDOW = round(2.5 * MIC_RATE)
INTERRUPT_INTERVAL = 0.5
AUDIBLE = 0.002  # volume sotto cui, tolta la voce di Jarvis, non resta nessuno

# Per imparare la voce dell'utente
LEARN_PHRASES, LEARN_SPEECH = 3, 1.5  # frasi, e secondi di voce per ciascuna
_LEARN = re.compile(r"(impara|memorizza|riconosci) la mia voce")
_FORGET = re.compile(r"(dimentica|cancella) la mia voce|ascolta tutti")
TELL_ME = (
    "Volentieri. Dimmi tre frasi, una alla volta: raccontami per esempio cosa hai fatto oggi. "
    "Comincia pure."
)
NEXT_PHRASE = ("Bene, un'altra.", "Ancora una.")
LONGER = "Questa era troppo corta: dimmi una frase più lunga."
LEARNED = "Fatto. Da ora, a mani libere, rispondo solo a te."
FORGOTTEN = "Va bene, ora ascolto chiunque mi chiami."


def talk_key_pressed() -> bool:
    import ctypes

    if sys.platform == "darwin":
        services = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        pressed = services.CGEventSourceKeyState
        pressed.argtypes, pressed.restype = [ctypes.c_int32, ctypes.c_uint16], ctypes.c_bool
        return pressed(0, KVK_RIGHT_OPTION)  # 0: lo stato della sessione in corso
    return bool(ctypes.windll.user32.GetAsyncKeyState(VK_RCONTROL) & 0x8000)


def print_event(event: dict[str, Any]) -> None:
    match event:
        case {"type": "user", "text": text}:
            print(f"\ntu> {text}\njarvis> ", end="", flush=True)
        case {"type": "text" | "error", "text": text}:
            print(text, end="", flush=True)
        case {"type": "microphone", "problem": problem} if problem:
            print(f"\n{problem}.")
        case {"type": "silence"}:
            print("(non ho sentito niente)")
        case {"type": "stranger"}:
            print("\n(ho sentito una voce che non è la tua)")
        case {"type": "done", "heard": heard, "voice": voice}:
            times = [f"capito in {heard:.1f}s"] if heard is not None else []
            times += [f"voce dopo {voice:.1f}s"] if voice is not None else []
            print(f"\n({', '.join(times)})" if times else "")


class VoiceSession:
    def __init__(
        self,
        brain: Brain,
        stt: Any,
        tts: Any,
        microphone: Any,
        speaker: Any,
        key_pressed: Callable[[], bool] = talk_key_pressed,
        emit: Callable[[dict[str, Any]], None] = print_event,
        detector: Any = None,
        name: str = "Jarvis",
        voiceprint: Any = None,
    ) -> None:
        self.muted = False  # risponde solo per iscritto
        self.hands_free = detector is not None  # ascolta anche senza tasto
        self._name = name
        self._voiceprint = voiceprint
        self._lessons: list[np.ndarray] | None = None  # le frasi da cui sta imparando la voce
        self._saying = ""  # il testo della risposta in corso
        self._brain = brain
        self._stt = stt
        self._tts = tts
        self._microphone = microphone
        self._speaker = speaker
        self._output = speaker  # dove va la risposta in corso: qui o sul telefono
        self._key_pressed = key_pressed
        self._emit = emit
        self._reply: asyncio.Task[None] | None = None
        self._replacing = asyncio.Lock()
        self._detector = detector
        self._recording = False  # il tasto è premuto
        self._awake = False  # chiamato a voce: ogni frase è per lui

    async def run(self) -> None:
        try:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(self._watch_key())
                tasks.create_task(self._watch_microphone())
                if self._detector:
                    tasks.create_task(self._watch_voice())
                    tasks.create_task(self._watch_interruptions())
        finally:
            await self._replace_reply(None)

    async def _watch_key(self) -> None:
        while True:
            await self._wait_key(True)
            self._recording = True
            interrupting = self._speaker.speaking
            self._speaker.stop()
            # Se Jarvis stava parlando, l'audio appena prima del tasto è la sua voce
            self._microphone.start(preroll=not interrupting)
            await self._replace_reply(None)
            self._state("listening")
            started = time.perf_counter()
            await self._wait_key(False)
            held = time.perf_counter() - started
            await asyncio.sleep(RELEASE_TAIL)
            audio = self._microphone.stop()
            if held >= MIN_SPEECH:
                await self._replace_reply(self.reply_to(audio))
            else:
                self._rest()
            self._recording = False

    async def _watch_microphone(self) -> None:
        """Avvisa se il microfono non funziona: altrimenti Jarvis sarebbe sordo senza dirlo."""
        known = ""
        while True:
            if (problem := self._microphone.problem) != known:
                known = problem
                self._emit({"type": "microphone", "problem": problem})
            await asyncio.sleep(MICROPHONE_INTERVAL)

    async def _watch_voice(self) -> None:
        """Aspetta di essere chiamato, poi ascolta finché la conversazione non si spegne."""
        deaf_until = last_voice = 0.0
        while True:
            await asyncio.sleep(LISTEN_INTERVAL)
            audio, now = self._microphone.read(), time.perf_counter()
            if self._engaged:  # mentre Jarvis parla sentirebbe sé stesso
                deaf_until = now + ECHO_TAIL
            if now < deaf_until or not self.hands_free:
                self._detector.reset()
                last_voice = now
                continue
            pause = AWAKE_PAUSE if self._awake else ASLEEP_PAUSE
            try:
                phrase = await asyncio.to_thread(self._detector.push, audio, pause)
                if phrase is not None:
                    await self._hear(phrase)
            except Exception:  # una frase persa non deve lasciare Jarvis sordo
                log.exception("Errore durante l'ascolto")
            if self._detector.hearing or phrase is not None:
                last_voice = now
            elif self._awake and now - last_voice > AWAKE_SECONDS:
                self._awake, self._lessons = False, None
                self._rest()

    async def _watch_interruptions(self) -> None:
        """Mentre Jarvis parla dalle casse, sente se lo si chiama: tace e ascolta."""
        while True:
            await asyncio.sleep(INTERRUPT_INTERVAL)
            if not self.hands_free or self._recording or not self._speaker.speaking:
                continue
            heard = self._microphone.recent(INTERRUPT_WINDOW)
            played = self._speaker.played(INTERRUPT_WINDOW + MAX_DELAY)
            reply = self._reply
            try:
                text = await asyncio.to_thread(self._overheard, heard, played)
            except Exception:  # al massimo resta il tasto
                log.exception("Errore durante l'ascolto delle interruzioni")
                continue
            if reply is self._reply and is_interruption(text, self._saying, self._name):
                self._awake = True
                await self.stop()

    def _overheard(self, heard: np.ndarray, played: np.ndarray) -> str:
        """Cosa ha detto chi parla insieme a Jarvis."""
        voice = remove_echo(heard, played)
        if np.sqrt(np.mean(voice**2)) < AUDIBLE:
            return ""
        return self._stt.transcribe(voice, expected=self._name)

    @property
    def _engaged(self) -> bool:
        """Occupato con una domanda o una risposta."""
        return self._recording or (self._reply is not None and not self._reply.done())

    async def _hear(self, phrase: np.ndarray) -> None:
        """Una frase detta a mani libere: chiamata, domanda, congedo o niente che lo riguardi."""
        start = time.perf_counter()
        expected = None if self._awake else self._name
        text = await asyncio.to_thread(self._stt.transcribe, phrase, expected=expected)
        heard = time.perf_counter() - start
        if self._engaged or not self.hands_free:  # nel frattempo è arrivato altro
            return
        if self._lessons is not None:
            await self._learn(phrase)
            return
        request = after_wake_phrase(text, self._name)
        if request is None:
            if not self._awake or not text:
                return  # non è per Jarvis: il testo si dimentica qui
            request = text
        if self._voiceprint and not await asyncio.to_thread(self._voiceprint.accepts, phrase):
            self._emit({"type": "stranger"})
            return
        self._awake = not is_dismissal(request, self._name)
        if not self._awake:
            await self._replace_reply(self._say(FAREWELL))
        elif not request:
            await self._replace_reply(self._say(GREETING))
        else:
            await self._replace_reply(self._answer(request, start, heard))

    def _about_voice(self, request: str) -> str | None:
        """La risposta a "impara la mia voce" e "dimentica la mia voce", dette o scritte."""
        if not self._voiceprint:
            return None
        if _FORGET.search(plain(request)):
            self._voiceprint.forget()
            return FORGOTTEN
        if not _LEARN.search(plain(request)):
            return None
        if not self.hands_free:
            return "Per imparare la tua voce devo poterti ascoltare: accendi prima l'ascolto."
        self._lessons, self._awake = [], True
        return TELL_ME

    async def _learn(self, phrase: np.ndarray) -> None:
        """Una delle frasi da cui imparare la voce dell'utente."""
        if speech_seconds(phrase) < LEARN_SPEECH:
            await self._replace_reply(self._say(LONGER))
            return
        self._lessons.append(phrase)
        if len(self._lessons) < LEARN_PHRASES:
            await self._replace_reply(self._say(NEXT_PHRASE[len(self._lessons) - 1]))
            return
        lessons, self._lessons = self._lessons, None
        await asyncio.to_thread(self._voiceprint.learn, lessons)
        await self._replace_reply(self._say(LEARNED))

    async def _say(self, text: str) -> None:
        """Una battuta di servizio, che non entra nella conversazione."""
        if self.muted:
            return
        self._saying = text
        self._speaker.play(await asyncio.to_thread(self._tts.synthesize, text))
        self._state("speaking")
        await self._speaker.wait_done()

    async def announce(self, text: str) -> None:
        """Dice qualcosa di sua iniziativa, appena non c'è una conversazione in corso."""
        while self._engaged or self._detector_hearing:
            await asyncio.sleep(LISTEN_INTERVAL)
        await self._replace_reply(self._say(text))

    @property
    def _detector_hearing(self) -> bool:
        return self._awake and self._detector.hearing

    async def ask(self, text: str, output: Any = None) -> asyncio.Task[None]:
        """Domanda scritta: prende il posto dell'eventuale risposta in corso.

        output è dove far sentire la risposta, se non dalle casse del PC.
        """
        return await self._replace_reply(self._answer(text), output)

    async def hear(self, audio: np.ndarray, output: Any) -> asyncio.Task[None]:
        """Domanda registrata altrove, per esempio sul telefono."""
        return await self._replace_reply(self.reply_to(audio), output)

    async def stop(self) -> None:
        """Interrompe la risposta in corso."""
        await self._replace_reply(None)
        self._rest()

    async def reset(self) -> None:
        """Comincia una conversazione nuova."""
        await self._replace_reply(None)
        await self._brain.reset()
        self._rest()

    def mute(self, muted: bool) -> None:
        self.muted = muted
        if muted:
            self._speaker.stop()

    @property
    def _silent(self) -> bool:
        return self.muted if self._output is self._speaker else self._output.muted

    def listen(self, enabled: bool) -> None:
        """Accende o spegne l'ascolto a mani libere."""
        self.hands_free = enabled and self._detector is not None
        if not self.hands_free:
            self._awake = False
            if not self._engaged:
                self._rest()

    def _rest(self) -> None:
        """Torna ad aspettare: una domanda, se è stato chiamato, o di essere chiamato."""
        self._state("listening" if self._awake else "idle")

    def _state(self, state: str) -> None:
        self._emit({"type": "state", "state": state})

    async def _replace_reply(
        self, answer: Coroutine[Any, Any, None] | None, output: Any = None
    ) -> asyncio.Task[None] | None:
        async with self._replacing:
            if self._reply:
                self._reply.cancel()
                await asyncio.gather(self._reply, return_exceptions=True)
            self._output.stop()
            self._output = output or self._speaker
            self._reply = asyncio.create_task(self._run_reply(answer)) if answer else None
            return self._reply

    async def _run_reply(self, answer: Coroutine[Any, Any, None]) -> None:
        self._state("thinking")
        try:
            await answer
        except Exception:
            log.exception("Errore durante la risposta")
            text = "Qualcosa è andato storto: i dettagli sono nel terminale."
            self._emit({"type": "error", "text": text})
        self._rest()

    async def _wait_key(self, pressed: bool) -> None:
        while self._key_pressed() != pressed:
            await asyncio.sleep(KEY_POLL)

    async def reply_to(self, audio: np.ndarray) -> None:
        """Trascrive la domanda e risponde."""
        start = time.perf_counter()
        text = await asyncio.to_thread(self._stt.transcribe, audio)
        heard = time.perf_counter() - start
        if not text:
            self._emit({"type": "silence"})
            return
        await self._answer(text, start, heard)

    async def _answer(
        self, text: str, start: float | None = None, heard: float | None = None
    ) -> None:
        """Chiede al cervello e legge la risposta frase per frase."""
        start = start or time.perf_counter()
        self._emit({"type": "user", "text": text})
        if (reply := self._about_voice(text)) is not None:
            self._emit({"type": "text", "text": reply})
            await self._say(reply)
            return
        sentences: asyncio.Queue[str | None] = asyncio.Queue()
        async with asyncio.TaskGroup() as tasks:
            thinking = tasks.create_task(self._think(text, sentences))
            speaking = tasks.create_task(self._speak(sentences))
        first_audio = speaking.result()
        voice = first_audio - start if first_audio else None
        self._emit({"type": "done", "model": thinking.result(), "heard": heard, "voice": voice})
        await self._output.wait_done()

    async def _think(self, text: str, sentences: asyncio.Queue[str | None]) -> str | None:
        """Restituisce il modello che ha risposto."""
        self._saying = ""
        splitter, answered_by = SentenceSplitter(), None
        try:
            from_phone = self._output is not self._speaker
            async for event in self._brain.ask(text, from_phone=from_phone):
                match event:
                    case TextDelta(text=delta):
                        self._emit({"type": "text", "text": delta})
                        self._saying += delta
                        for sentence in splitter.push(delta):
                            sentences.put_nowait(sentence)
                    case ToolCall(name=name):
                        self._emit({"type": "tool", "name": name})
                    case Sources(pages=pages):
                        self._emit({"type": "sources", "pages": pages})
                    case TurnDone(model=model):
                        answered_by = model
            for sentence in splitter.flush():
                sentences.put_nowait(sentence)
        except BrainError as e:
            self._emit({"type": "error", "text": str(e)})
            sentences.put_nowait(str(e))
        sentences.put_nowait(None)
        return answered_by

    async def _speak(self, sentences: asyncio.Queue[str | None]) -> float | None:
        """Restituisce il momento in cui è partita la voce."""
        first_audio = None
        while (sentence := await sentences.get()) is not None:
            if self._silent:
                continue
            samples = await asyncio.to_thread(self._tts.synthesize, sentence)
            if self._silent:  # zittito mentre generava
                continue
            self._output.play(samples)
            if first_audio is None:
                first_audio = time.perf_counter()
                self._state("speaking")
        return first_audio


async def talk(
    brain: Brain,
    settings: Settings,
    panel: Panel | None = None,
    background: Callable[[Any, Any, VoiceSession], Coroutine[Any, Any, None]] | None = None,
) -> None:
    """Conversa finché non viene fermato, mostrando il pannello se c'è.

    background riceve orecchie, voce e sessione, e lavora accanto alla conversazione.
    """

    async def load(work: Coroutine[Any, Any, Any]) -> Any:
        result = await work
        if panel:
            panel.loaded(1 / 4)
        return result

    print("Carico i modelli vocali...")
    stt, tts, detector, _ = await asyncio.gather(
        load(asyncio.to_thread(SpeechToText)),
        load(asyncio.to_thread(TextToSpeech, settings.voice, settings.voice_speed)),
        load(asyncio.to_thread(SpeechDetector)),
        load(brain.prepare()),
    )

    def key_pressed() -> bool:
        return talk_key_pressed() or (panel is not None and panel.talk_held)

    def emit(event: dict[str, Any]) -> None:
        print_event(event)
        if panel:
            panel.emit(event)

    with (
        Microphone(settings.microphone) as microphone,
        Speaker(VOICE_RATE, settings.speaker) as speaker,
    ):
        session = VoiceSession(
            brain,
            stt,
            tts,
            microphone,
            speaker,
            key_pressed,
            emit,
            detector,
            settings.name,
            Voiceprint(),
        )
        if panel:
            panel.attach(session, microphone, speaker)
        print(
            f"Pronto ({brain.models[0]}).\n"
            f"Di' «Svegliati {settings.name}», oppure tieni premuto {TALK_KEY} mentre parli.\n"
            f"Un colpetto allo stesso tasto zittisce {settings.name}. Ctrl+C per uscire."
        )
        async with asyncio.TaskGroup() as tasks:
            if background:
                tasks.create_task(background(stt, tts, session))
            tasks.create_task(session.run())
