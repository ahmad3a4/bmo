"""Conversation mode: BMO answers without its wake word.

Turned on by voice ("وضع المحادثة", "conversation mode"), BMO listens for
speech itself, so a back-and-forth needs no "hey BMO" each time. It can't hear
speech while it talks, while music or lo-fi plays, or while a game or a reel
is running. Words that aren't for it (people talking to each other, a phone
call, the TV) get a one-word yes/no check first, far cheaper than the full
brain prompt, and BMO stays quiet when the answer is no. After some minutes
with nobody talking to it, it goes back to the wake word on its own.
"""
import collections
import re
import time

import numpy as np

from bmo.vad import Endpointer, FRAME_S, HAS_VAD
from bmo.log import get_log

log = get_log("CONVO")

# What the agent says; Arabic comes from arabic_speech.arabic_result().
ON = "Conversation mode is on: just talk to me, no need to say hey BMO. Say stop conversation mode when you're done."
ALREADY_ON = "Conversation mode is already on. Just talk to me!"
OFF = "Conversation mode is off. Say hey BMO when you need me."
ALREADY_OFF = "Conversation mode is already off."
TIMED_OUT = "Nobody talked to me for a while, so conversation mode is off. Say hey BMO when you need me."
NO_VAD = "I can't do conversation mode: the webrtcvad speech detector isn't installed."

STATUS = {"english": "Conversation mode: just talk to me", "arabic": "وضع المحادثة: احكي معي عادي"}

# Saying BMO's name settles it: the words are for BMO.
NAME = re.compile(r"\bb\.?\s?m\.?\s?o\b|\bbimo\b|\bbeemo\b|بيمو|بي\s?مو", re.I)


class ConversationMode:
    def __init__(self, cfg):
        self.on = False
        minutes = cfg.get("conversation_timeout_minutes", 10)
        self.timeout = max(0.0, float(minutes if minutes is not None else 10)) * 60
        self.max_seconds = float(cfg.get("conversation_max_seconds", 15))
        self.available = HAS_VAD
        self.last_active = 0.0
        if cfg.get("conversation_mode") and self.available:
            self.on = True
            self.touch()

    def turn_on(self):
        if not self.available:
            return NO_VAD
        self.touch()
        if self.on:
            return ALREADY_ON
        self.on = True
        log.info("Conversation mode on: listening without the wake word.")
        return ON

    def turn_off(self, timed_out=False):
        if not self.on:
            return ALREADY_OFF
        self.on = False
        log.info("Conversation mode off" + (" (nobody talked to BMO)." if timed_out else "."))
        return TIMED_OUT if timed_out else OFF

    def touch(self):
        """Someone talked to BMO: the quiet-minutes clock starts again."""
        self.last_active = time.time()

    def expired(self, now=None):
        return bool(self.on and self.timeout
                    and (now or time.time()) - self.last_active > self.timeout)

    def status(self, language):
        return STATUS["arabic" if language == "arabic" else "english"]


def for_bmo(text, since_spoke, last_said, ask):
    """Were these overheard words said to BMO? `ask(messages)` is a short brain
    request returning text (or None when the brain is down). True or False."""
    if NAME.search(text or ""):
        return True
    if since_spoke is None:
        ago = "hasn't spoken yet"
    elif since_spoke < 90:
        ago = f"last spoke {int(since_spoke)} seconds ago"
    else:
        ago = f"last spoke {int(since_spoke // 60)} minutes ago"
    said = f', saying: "{last_said[:200]}"' if last_said and since_spoke is not None and since_spoke < 600 else ""
    prompt = (
        "BMO is a small robot assistant in a room with people. Its conversation mode is on, so it "
        "hears what is said near it without its wake word, and must decide whether the words are for it.\n"
        f"BMO {ago}{said}.\n"
        f'Just heard: "{text}"\n'
        "Say yes if the words are said to BMO: a question or request for an assistant, a reply or "
        "follow-up to what BMO said, or talk to or about BMO. Say no if people are talking to each "
        "other, someone is on the phone, it is a TV or video, singing, or a fragment that means "
        "nothing on its own.\nAnswer with one word: yes or no.")
    reply = None
    try:
        reply = ask([{"role": "user", "content": prompt}])
    except Exception as e:
        log.warning(f"Check failed: {e}")
    m = re.search(r"\b(yes|no)\b|\b(نعم|أيوه|ايوه)\b|\b(لا)\b", (reply or "").lower())
    if not m:
        # No answer: a reply right after BMO spoke is likely for it, anything else isn't.
        return since_spoke is not None and since_spoke < 30
    return m.group(1) == "yes" or bool(m.group(2))


class SpeechCatcher:
    """Finds speech in the wake-word loop's audio and records it there, in the
    same mic stream, with the second before it, so no word is lost to
    reopening the mic. feed() returns "start" when someone starts talking and
    "done" when they stop; take() gives the recording."""
    ONSET = 7          # voiced 30 ms frames out of the last 10 (room noise peaks at 3)
    WARMUP = 5         # frames after a reset the high-pass filter needs to settle
    PRE_S = 1.0        # kept from before the onset: the first word
    MIN_VOICED_S = 0.4  # shorter is a cough, a laugh or a door

    def __init__(self, raw_sr, silence_s=1.0, max_s=15.0, aggressiveness=2):
        self.raw_sr = raw_sr
        self.silence_s = silence_s
        self.max_s = max_s
        self._mode = aggressiveness
        self.reset()

    def reset(self):
        self.capturing = False
        self.full = False        # stopped at max_s, not at a pause
        self._pre = collections.deque()
        self._pre_n = 0
        self._raw = []
        self._raw_n = 0
        self._rest = np.zeros(0, np.float32)
        self._onset = collections.deque(maxlen=10)
        self._det = Endpointer(16000, aggressiveness=self._mode)   # frame classifier
        self._seen = 0
        self._ep = None

    @property
    def voiced_seconds(self):
        return self._ep.voiced_seconds if self._ep else 0.0

    def feed(self, raw, audio16):
        """raw: int16 at raw_sr (what gets recorded); audio16: the same at 16 kHz."""
        if self.capturing:
            self._raw.append(raw)
            self._raw_n += len(raw)
        else:
            self._pre.append(raw)
            self._pre_n += len(raw)
            while self._pre and self._pre_n - len(self._pre[0]) >= self.PRE_S * self.raw_sr:
                self._pre_n -= len(self._pre.popleft())

        frames = np.concatenate([self._rest, audio16.astype(np.float32) / 32768.0])
        n = int(16000 * FRAME_S)
        used = len(frames) // n * n
        self._rest = frames[used:]
        event = None
        for i in range(0, used, n):
            frame = frames[i:i + n]
            if self.capturing:
                if self._ep.push(frame):
                    return "done"
                continue
            voiced = self._det._is_speech(frame)
            self._seen += 1
            if self._seen <= self.WARMUP:
                continue
            self._onset.append(voiced)
            if sum(self._onset) >= self.ONSET:
                self.capturing = True
                self._ep = Endpointer(16000, silence_s=self.silence_s, aggressiveness=self._mode,
                                      started=True)
                self._ep.voiced_frames = sum(self._onset)
                self._raw = list(self._pre)
                self._raw_n = self._pre_n
                event = "start"
        if self.capturing and self._raw_n >= self.max_s * self.raw_sr:
            self.full = True
            return "done"
        return event

    def take(self):
        """The recording as float32 (n, 1) at raw_sr, like the recorder's buffer."""
        if not self._raw:
            return None
        audio = np.concatenate(self._raw).astype(np.float32) / 32768.0
        return audio.reshape(-1, 1)
