"""Everything BMO says: the queue of lines, the moving mouth, and being interrupted."""
import re
import threading
import time

import numpy as np

from bmo.arabic_speech import arabic_result
from bmo.brain import is_arabic_text, strip_speech_tags
from bmo.core.devices import best_sr, get_in_dev, sd
from bmo.core.shared import CFG, S
from bmo.faces import emotion_from_reply, strip_emotion_tags
from bmo.log import get_log

wake_log = get_log("WAKE")

CHUNK = 1280       # the wake word model takes 80 ms at a time,
SR    = 16000      # at this rate


def to_16k(audio, rate):
    """One microphone chunk at the wake word model's rate."""
    if rate == SR:
        return audio
    step = len(audio) / CHUNK
    return audio[np.arange(0, len(audio), step)[:CHUNK].astype(int)]


class LipSync:
    """Opens and closes BMO's mouth once per syllable while a sentence plays."""
    PER_SECOND = 3.8     # BMO's voice says about this many syllables a second

    def __init__(self, faces, text):
        self.faces = faces
        self.syllables = [max(1, len(re.findall(r"[aeiouy]+", w.lower()))) for w in text.split()]
        self._stop, self._thread = threading.Event(), None

    def start(self):
        """Call this the moment the sound starts."""
        if self.faces and not self._thread:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        for n in self.syllables:
            if self._stop.is_set():
                break
            self.faces.set_volume(0.9 if n > 1 else 0.75)       # open for 60% of the syllable
            self._stop.wait(n / self.PER_SECOND * 0.60)
            if self._stop.is_set():
                break
            self.faces.set_volume(0.05)                         # and nearly closed for the rest
            self._stop.wait(n / self.PER_SECOND * 0.40)
        self.faces.set_volume(0.0)


class Speaking:
    """The part of the agent that talks."""

    # The model sometimes writes these alone instead of as a [TAG]; they aren't meant to be said.
    _BARE_EMOTION_WORDS = {
        "laugh", "lol", "haha", "happy", "sad", "angry", "excited",
        "confused", "in_love", "love", "meme", "sleep", "music",
        "calm", "sarcasm", "sarcastic", "shocked", "surprise",
    }

    def enqueue(self, text):
        with self._tts_lock:
            self._tts_q.append(text)
        self._tts_ready.set()   # wake TTS worker immediately — no polling delay

        # Detect emotion from the raw text (including [TAG]) for the face
        # Don't overwrite 'rude' — let it stay until speaking is done
        if self._bmo_faces and self._bmo_faces._emotion != "rude":
            self._bmo_faces.set_emotion(emotion_from_reply(text) or "idle")

    def _say_result(self, text):
        """Say an English result line, in Arabic when that's BMO's language."""
        if self._language == "arabic":
            text = arabic_result(text, CFG.get("arabic_dialect", "saudi"))
        self.enqueue(text)

    def speak_reply(self, reply, arabic):
        """Say a brain reply: emotion tag to the face, the rest to the voice.
        Used for spoken turns and for questions from the phone remote."""
        # Clean the reply so the voice can speak the whole thought without breaking
        safe_reply = reply.replace("<think>", "").replace("</think>", "")
        if is_arabic_text(safe_reply):
            # Defensive net: if the model still slips a Latin-script name into
            # an Arabic sentence despite the persona instruction, fix it up so
            # it doesn't sound (or synthesize) wrong.
            for latin, arab in (("Ahmed", "أحمد"), ("Ahmad", "أحمد")):
                safe_reply = safe_reply.replace(latin, arab)
        else:
            safe_reply = safe_reply.replace("Ahmed", "Ahmad")

        # Extract emotion tag if present — but never overwrite 'rude'
        extracted_emotion = None
        for tag in ["[HAPPY]", "[SAD]", "[ANGRY]", "[EXCITED]", "[CONFUSED]", "[LAUGH]", "[IN_LOVE]"]:
            if tag in safe_reply:
                extracted_emotion = tag.strip("[]").lower()
                safe_reply = safe_reply.replace(tag, "")
        cur_em = self._bmo_faces._emotion if self._bmo_faces else None
        if extracted_emotion and self._bmo_faces and cur_em != "rude":
            self._bmo_faces.set_emotion(extracted_emotion)

        # Split long responses into sentences so TTS doesn't drop anything after newlines.
        # Also filter out bare emotion words (the model sometimes writes "LAUGH" alone).
        if arabic and self.diacritizer and not self._fish_arabic:
            safe_reply = self.diacritizer(safe_reply) or safe_reply
        sentences = [s.strip() for s in re.split(r'(?<=[.!?؟])\s+|\n+', safe_reply) if s.strip()]
        sentences = [s for s in sentences
                     if s.lower().strip(".,!?; ") not in self._BARE_EMOTION_WORDS]
        if arabic and self._fish_arabic and sentences:
            # One request: no gap between sentences, and the tone carries through.
            self.enqueue(" ".join(sentences))
        else:
            for s in sentences:
                self.enqueue(s)
        return extracted_emotion

    def _tts_idle(self):
        # Queue first, then busy: the worker sets busy before it pops, so this
        # order can never see "empty queue, not busy" while a line is starting.
        return not self._tts_q and not self._tts_busy.is_set()

    def _stop_speaking(self):
        with self._tts_lock:
            self._tts_q.clear()
        self.stop_tts.set()
        self.voice.stop()

    def _do_interrupt(self, _=None):
        self.interrupted.set()
        self._stop_speaking()
        self._clear_media()
        self._set_state(S.IDLE, "Interrupted.")
        if self._bmo_faces:
            self._bmo_faces.set_emotion("confused")

    def _tts_worker(self):
        while True:
            try:
                self._tts_worker_iteration()
            except Exception as e:
                get_log("TTS").warning(f"Worker error (recovered): {e}")
                self._tts_busy.clear()
                if self._bmo_faces:
                    self._bmo_faces.set_speaking(False)
                    self._bmo_faces.set_volume(0.0)

    def _tts_worker_iteration(self):
        """Say the next line, or wait for one."""
        text = None
        with self._tts_lock:
            if self._tts_q:
                self._tts_busy.set()     # before it leaves the queue: see _tts_idle
                text = self._tts_q.pop(0)
                if not text:
                    self._tts_busy.clear()
        if not text:
            # Block here until enqueue() fires _tts_ready — zero CPU, zero delay
            self._tts_ready.wait(timeout=1.0)
            self._tts_ready.clear()
            return
        self.stop_tts.clear()
        line = strip_emotion_tags(text)     # the [TAG]s are for the face
        lips = LipSync(self._bmo_faces, line)

        def on_start():
            self._set_state(S.SPEAK, strip_speech_tags(line))
            if self._bmo_faces:
                self._bmo_faces.set_speaking(True)
            lips.start()

        try:
            self.voice.say(line, self.stop_tts, on_start=on_start)
        finally:
            lips.stop()
        # Before busy clears: conversation mode reads these the moment BMO is quiet.
        if time.time() - self._last_tts_end > 3:
            self._last_said.clear()     # a new reply, not the rest of the last one
        self._last_said.append(strip_speech_tags(line))
        self._last_tts_end = time.time()
        self._tts_busy.clear()
        if self._bmo_faces:
            self._bmo_faces.set_speaking(False)
            self._bmo_faces.set_volume(0.0)
        if not self._tts_q:     # that was the last sentence
            if self._bmo_faces:
                self._bmo_faces.set_emotion("idle")
            self._set_state(S.IDLE, self._idle_status(CFG.get("wake_word_model", "alexa")))

    def _tts_done(self):
        """Everything is said, or somebody interrupted it."""
        return self._tts_idle() or self.interrupted.is_set()

    def _wait_tts(self) -> bool:
        """Wait until BMO finished talking. True when "hey bmo" cut it short."""
        if self.oww:
            try:
                return self._wake_word_while_talking()
            except Exception as e:
                wake_log.warning(f"TTS listen error: {e}")
        while not self._tts_done():
            time.sleep(0.1)
        return False

    def _wake_word_while_talking(self):
        """Listen for the wake word over BMO's own voice; True when somebody said it."""
        in_dev = get_in_dev()
        in_sr = best_sr(in_dev)
        in_chunk = int(CHUNK * (in_sr / SR))
        # Deliberately NOT the same as the normal wake_threshold: BMO's own
        # voice (it says its own name constantly) bleeds into the mic while
        # speaking, so a threshold tuned low enough for reliable real wake-ups
        # in a quiet room will also self-trigger on BMO's own TTS output and
        # cut its own sentence off. This listener only needs to catch a loud,
        # deliberate "hey bmo" over BMO's own speaker — so it gets its own,
        # much stricter threshold instead of inheriting the tuned-down one.
        threshold = CFG.get("wake_threshold_during_tts", 0.6)
        with sd.InputStream(samplerate=in_sr, channels=1, dtype="int16",
                            blocksize=in_chunk, device=in_dev) as stream:
            while not self._tts_done():
                if stream.read_available < in_chunk:
                    sd.sleep(10)
                    continue
                data, _ = stream.read(in_chunk)
                audio = np.frombuffer(data, dtype=np.int16).flatten()
                woke = self._wake_word_in(to_16k(audio, in_sr), threshold)
                if woke:
                    wake_log.info(f"'{woke[0]}' detected during TTS!")
                    self.oww.reset()
                    self._do_interrupt()
                    return True
        return False

    def _wake_word_in(self, audio, threshold):
        """(model name, score) when the wake word is in this chunk, else None."""
        if not self.oww or np.max(np.abs(audio)) <= 20:     # nothing but silence
            return None
        self.oww.predict(audio)
        for name in self.oww.prediction_buffer:
            score = list(self.oww.prediction_buffer[name])[-1]
            if score > threshold:
                return name, score
        return None
