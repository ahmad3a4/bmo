"""What BMO does without being asked: gestures it sees, alarms, the evening check-in, its inner life."""
import random
import re
import time

from bmo.brain import is_arabic_text
from bmo.core.shared import CFG, S
from bmo.journal import checkin_questions
from bmo.log import get_log


class Presence:
    """The part of the agent that notices things and speaks up by itself."""

    # ─── Alarms and the evening check-in ─────────────────────────────────────
    def _alarm_rang(self, line):
        """An alarm just rang: listen for "snooze" or "I'm up" without the wake word."""
        self.ai.note_spoken(line)     # so "okay okay" makes sense to the brain
        if self.state == S.IDLE and not self._listen_for_reply:
            self._listen_for_reply = True

    def _checkin_fire(self):
        """Called by JournalManager once/day. Only asks if BMO is idle —
        returns False (meaning: try again in 30s) otherwise."""
        if self.state != S.IDLE or not self._tts_idle() or self._listen_for_reply:
            return False
        question = random.choice(checkin_questions(self._language, CFG.get("arabic_dialect", "saudi")))
        self.ai.note_spoken(question)     # so the brain knows what the answer is about
        self.enqueue(question)
        self._checkin_pending  = True
        self._checkin_deadline = time.time() + 240  # 4 min to reply
        self._listen_for_reply = True
        return True

    # ─── Gestures ────────────────────────────────────────────────────────────
    _LOVE_BACK = {"amman": ["وأنا كمان بحبك كتير!", "يا عمري! بحبك أكتر!"],
                  "saudi": ["وأنا بعد أحبك واجد!", "يا بعد قلبي! أحبك أكثر!"],
                  "english": ["I love you too!", "Aww, love you more!"]}

    def _gesture_should_look(self):
        """Look only when a gesture could do something (saves the CPU for listening)."""
        if self.state == S.WARMUP:
            return False
        return (bool(self._pending_confirm) or not self._tts_idle()
                or (self.state == S.IDLE and not self.recording.is_set()))

    def _on_gesture(self, g):
        """A hand sign from the camera (on its own thread)."""
        arabic = self._language == "arabic"
        dialect = CFG.get("arabic_dialect", "saudi")
        talking = not self._tts_idle()
        if g == "palm":
            if talking:
                self._do_interrupt()       # ✋ stop talking
            return
        if g in ("thumb_up", "thumb_down"):
            pending = self._pending_confirm
            if pending and time.time() < pending["until"]:
                # The main loop does it, just like a spoken yes/no.
                self._gesture_reply = "yes" if g == "thumb_up" else "no"
                self._listen_for_reply = False
                self._stop_recording.set()
                self._gesture_ev.set()
                return
            if not talking and self.state == S.IDLE and self._bmo_faces:
                self._bmo_faces.set_emotion("happy" if g == "thumb_up" else "sad")
            return
        if talking or self.state != S.IDLE or self.recording.is_set() or self._pending_confirm:
            return
        if g == "wave":
            self._gesture_ev.set()       # BMO listens, as if it heard "hey BMO"
        elif g == "victory":
            act = {"action": "take_selfie"}
            if arabic:
                act.update(lang="ar", dialect=dialect)
            self._run_action(act, "selfie")
            if self.state == S.THINK:
                self._set_state(S.IDLE, "Selfie done.")
        elif g == "love":
            if self._bmo_faces:
                self._bmo_faces.set_emotion("in_love")
            self.enqueue(random.choice(self._LOVE_BACK[dialect if arabic and dialect in self._LOVE_BACK
                                                       else "english"]))

    def _gesture_trigger(self):
        """What woke _wait_for_trigger: a wave (listen) or a thumbs answer."""
        self._gesture_ev.clear()
        if self._gesture_reply:
            return "GESTURE_REPLY"
        self._listen_for_reply = False
        if self._bmo_faces:
            self._bmo_faces.set_emotion("happy")
        return "WAVE"

    def _take_gesture_reply(self):
        """A thumbs up/down answered "are you sure?": do what a spoken yes/no does.
        Returns whether BMO was interrupted while saying the result."""
        word, self._gesture_reply = self._gesture_reply, None
        self._gesture_ev.clear()
        pending = self._pending_confirm
        get_log("GESTURE").info(f"Thumbs {'up' if word == 'yes' else 'down'} → {word}")
        if word and pending:
            self._answer_confirm(word, pending["text"], pending.get("who"))
        interrupted = self._wait_tts()
        self._maybe_power_off()
        return interrupted

    # ─── The 6-7 meme ────────────────────────────────────────────────────────
    # Arabic in Arabic letters: the Arabic voices (Fish, and the offline Piper) read
    # it right; "Six seven" in Latin letters would trip the offline one.
    _SIX_SEVEN = {"arabic": ["سِكْس... سِفِن!", "سِكْس سِفِن! سِكْس سِفِن!", "سِكْسْ... سِفِنْ! يَلّا مَعي!"],
                  "english": ["Six... seven!", "Six seven! Six seven!", "SIX... SEVEN!"]}

    def _six_seven(self, act):
        """BMO does the 6-7 move on its face and says it."""
        if self._bmo_faces:
            self._bmo_faces.six_seven(4.5)
        arabic = act.get("lang") == "ar" or self._language == "arabic"
        get_log("67").info("Six seven!")
        return random.choice(self._SIX_SEVEN["arabic" if arabic else "english"])

    # ─── Inner life callbacks ────────────────────────────────────────────────
    def _life_can_speak(self):
        if self.state != S.IDLE or not self._tts_idle() or self.recording.is_set():
            return False
        if self._listen_for_reply or self._checkin_pending:
            return False
        if self._spotify_playing or (self._ambient and self._ambient.is_active()):
            return False
        media = getattr(self.skills, "media", None)
        if media and media.is_active():  # selfie preview, a photo or meme on screen
            return False
        games = getattr(self.skills, "games", None)
        return not (games and games.running)

    def _life_say(self, text, expect_reply=False):
        if not self._life_can_speak():
            return False
        self.ai.note_spoken(text)
        if is_arabic_text(text):
            self.speak_reply(text, True)     # with vowel marks, for the voices that need them
        else:
            for s in [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]:
                self.enqueue(s)
        if expect_reply:
            self._listen_for_reply = True
        return True

    def _life_face(self, emotion):
        f = self._bmo_faces
        if f and f._emotion in ("idle", "sleep", "sad") and f._emotion != emotion and self._life_can_speak():
            f.set_emotion(emotion)
