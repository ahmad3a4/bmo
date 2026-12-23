"""
BMO itself: starts every part, then waits for someone to talk to it, listens and answers.

What the parts do is in bmo/core/:
  listening.py   wake word, conversation mode, recording
  speaking.py    the queue of lines to say, the moving mouth, being interrupted
  actions.py     owner lock, "are you sure?", the brain, running a skill
  commands.py    memory, journal, quiet mode, voice and face ID
  presence.py    gestures, alarms, check-in and the inner life
  screen.py      the face and everything else on the screen
"""
import collections
import os
import re
import sys
import threading
import time
from dataclasses import dataclass

import sounddevice as sd

from bmo import alarm_phrases, backup, voice_commands
from bmo.alarms import AlarmManager
from bmo.brain import STT, BMOBrain, Diacritizer, is_arabic_text, is_whisper_phantom, turn_prompt
from bmo.conversation import ConversationMode
from bmo.core.actions import Actions
from bmo.core.commands import Commands
from bmo.core.devices import LEDController, SoundFX
from bmo.core.listening import Listening
from bmo.core.presence import Presence
from bmo.core.screen import Screen
from bmo.core.shared import CFG, S
from bmo.core.speaking import Speaking
from bmo.core.voices import build_voice
from bmo.face_id import FaceIDManager
from bmo.faces import BMOFaces
from bmo.journal import JournalManager
from bmo.life import LifeEngine
from bmo.mcp_client import MCPHub
from bmo.paths import WAKEWORD_DIR
from bmo.semantic_memory import SemanticMemory
from bmo.skills import SkillsRouter
from bmo.skills.tools import STOP_TALKING, match_fast
from bmo.voiceprint import VoiceIDManager
from bmo.log import PRIVATE, get_log

bmo_log = get_log("BMO")
oww_log = get_log("OWW")
timing_log = get_log("TIMING")

RUDE = ("fuck you", "fuck u", "screw you", "f you", "go to hell", "kiss my ass", "suck my", "up yours")


@dataclass
class Turn:
    """One thing somebody said, and who said it."""
    text: str
    wav: str            # the recording
    voice: str | None   # whose voice it is; only this opens the owner's things
    speaker: str | None  # the voice, or else the face the camera saw
    arabic: bool        # answer in Arabic?


class ARIAAgent(Listening, Speaking, Actions, Commands, Presence, Screen):
    def __init__(self, headless=False):
        self.headless = headless
        self._make_state()
        self.led = LEDController(CFG)
        self.sfx = SoundFX(CFG.get("sound_effects", True))
        self.led.set(S.WARMUP)
        self._make_brain()
        self._make_skills()
        self._make_ears()
        self._make_inner_life()
        self._make_instagram()
        self.voice = build_voice(self._language, self.skills.selfie)
        self._bmo_faces = BMOFaces(canvas=None, sat_boost=CFG.get("face_saturation_boost", 1.0),
                                   val_boost=CFG.get("face_brightness_boost", 1.0))
        self.oww = self._load_wake_word(CFG.get("wake_word_model", "alexa"))
        if CFG.get("backup_enabled", True):
            backup.start(CFG)       # a daily copy of data/ and config.json

        threading.Thread(target=self._tts_worker, daemon=True).start()
        threading.Thread(target=self._main_loop,  daemon=True).start()
        self._watch_gestures()
        try:
            from bmo.app import start_bmo_app
            start_bmo_app(self, CFG.get("web_port", 8080))
        except Exception as e:
            get_log("API").warning(f"Failed to start BMO Web App: {e}")

        if not headless:
            self._start_gui()       # runs until the window closes; without a screen it returns
        if self.headless:
            bmo_log.info(f"Running headless. Say '{CFG.get('wake_word_model', 'alexa')}' to activate.")
            try:
                while not self._exiting:
                    time.sleep(1)
            except KeyboardInterrupt:
                self.quit()

    # ─── Starting up ─────────────────────────────────────────────────────────
    def _make_state(self):
        """Everything the parts keep track of. First, because an alarm that is due
        rings (and speaks) while the rest is still starting."""
        self.state     = S.WARMUP
        self._name     = CFG.get("assistant_name", "BMO")
        self._language = CFG.get("language", "english").lower()
        self._exiting  = False
        # Speaking
        self._tts_q       = []
        self._tts_lock    = threading.Lock()
        self._tts_busy    = threading.Event()
        self._tts_ready   = threading.Event()     # wakes the worker instantly on enqueue
        self.stop_tts     = threading.Event()
        self.interrupted  = threading.Event()
        self._last_tts_end = 0.0                       # when BMO last stopped talking
        self._last_said   = collections.deque(maxlen=3)  # ...and what it said
        # Listening
        self.ptt_ev       = threading.Event()
        self.recording    = threading.Event()
        self._stop_recording = threading.Event()
        self._mic_down    = False   # the microphone dropped out and hasn't come back yet
        self._mic_named   = False   # the "input_device" from config.json has been seen
        self._listen_for_reply = False  # BMO asked something itself: listen once without the wake word
        self._voice       = None    # a recording conversation mode caught: (audio, sr)
        self._voice_addressed = False   # the wake word was heard in it
        self._catcher = self._held = None
        # From _record(): "strong" / "weak" / "none" per the VAD, None if it isn't available.
        self._last_rec_evidence = None
        self._last_voice_name = None
        # Gestures: a wave wakes BMO, a thumbs up/down answers "are you sure?".
        self.gestures       = None
        self._gesture_ev    = threading.Event()   # wakes _wait_for_trigger
        self._gesture_reply = None                # "yes" / "no", taken by the main loop
        # A risky action waiting for "yes" ({"act", "until", "text"}), and a
        # power-off to do once BMO has said goodbye.
        self._pending_confirm = None
        self._poweroff_after  = False
        self._checkin_pending  = False
        self._checkin_deadline = 0.0
        # The screen
        self._root      = None
        self._bmo_faces = None
        self._hud       = None
        self._ambient   = None
        self._spotify_playing   = False
        self._spotify_last_poll = 0

    def _make_brain(self):
        bmo_log.info("Initialising AI stack...")
        self.stt = STT(
            model_name=CFG.get("whisper_model", "tiny.en"),
            groq_api_key=CFG.get("groq_api_key", ""),   # ⚡ Groq cloud STT
            # "auto" = bilingual: Whisper detects the language of each utterance.
            language={"arabic": "ar", "auto": None}.get(self._language, "en"),
            # Measured on 25 real Saudi speakers: 38.6% word errors vs 43.3% for turbo,
            # and no slower on English (0.42 s vs 0.48 s median).
            groq_model=("whisper-large-v3" if self._language in ("arabic", "auto") else "whisper-large-v3-turbo"),
            prompt=CFG.get("stt_prompt", ""),
            local_model=CFG.get("local_whisper_model") or None,
            preload=CFG.get("stt_local_preload", True),
        )
        self.ai    = BMOBrain(CFG)           # Groq-first, Ollama fallback
        # Fish S2 speaks Arabic: it acts out voice directions and reads plain dialect
        # well, so the brain writes expressively and without vowel marks.
        self._fish_arabic = bool(CFG.get("fish_audio_api_key") and CFG.get("fish_audio_enabled", True)
                                 and self._language in ("arabic", "auto"))
        # Dialect vowel marks for spoken Arabic, by a second small model (see Diacritizer).
        tk_model = CFG.get("arabic_tashkeel_model", "")
        self.diacritizer = (Diacritizer(CFG["groq_api_key"], tk_model, CFG.get("arabic_dialect", "saudi"))
                            if (self._language in ("arabic", "auto") and CFG.get("arabic_brain_tashkeel", True)
                                and tk_model and CFG.get("groq_api_key")) else None)

    def _make_skills(self):
        self.skills = SkillsRouter(CFG, self.enqueue,
                                   ai_summarise=self.ai.summarise)
        # MCP servers from config.json: their tools join the brain's own.
        self.mcp = MCPHub(CFG.get("mcp_servers"), CFG.get("mcp_max_result_chars", 3000))
        self.skills.mcp = self.mcp if self.mcp.enabled else None
        # Phones in the room send BMO questions through a QR code on its screen.
        self.remote = None
        if CFG.get("phone_remote", True):
            from bmo.remote import PhoneRemote
            self.remote = PhoneRemote(self, port=CFG.get("web_port", 8080), cfg=CFG)
            get_log("REMOTE").info(f"Phone remote: {self.remote.url()}", extra=PRIVATE)
        self.skills.remote = self.remote
        # Reels: film, edit, preview, and post only after a yes.
        from bmo.reels import ReelMaker
        self.reels = ReelMaker(self, CFG)
        self.skills.reels = self.reels
        self.skills.set_brain(self.ai)   # expose brain for "brain status" command
        self.alarms = AlarmManager(speak_cb=self.enqueue, language=self._language,
                                   dialect=CFG.get("arabic_dialect", "saudi"), on_ring=self._alarm_rang)
        self.skills.set_alarms(self.alarms)
        self.skills.six_seven = self._six_seven   # the 6-7 meme: face animation + line
        self.skills.wipe_memory = self._wipe_memory

    def _make_ears(self):
        """Who is talking (voice and face), and conversation mode."""
        self.voiceid = VoiceIDManager(
            enabled=CFG.get("voice_id_enabled", True),
            threshold=CFG.get("voice_id_threshold", 0.75),
        )
        self.faceid = FaceIDManager(
            enabled=CFG.get("face_id_enabled", True),
            threshold=CFG.get("face_id_threshold", 70.0),
        )
        # Conversation mode: BMO answers speech without the wake word (bmo/conversation.py).
        self.convo = ConversationMode(CFG)
        self.skills.convo = self.convo

    def _make_inner_life(self):
        """The journal, moods and diary, and what BMO remembers of past chats."""
        self.journal = JournalManager(
            on_fire=self._checkin_fire,
            checkin_time=CFG.get("checkin_time", "21:30"),
            enabled=CFG.get("checkin_enabled", True),
            dialect=CFG.get("arabic_dialect", "saudi"),
        )
        self.life = LifeEngine(
            CFG,
            say=self._life_say,
            can_speak=self._life_can_speak,
            look=self.faceid.look,
            set_face=self._life_face,
        )
        self.semantic_memory = SemanticMemory(
            embed_model=CFG.get("semantic_embed_model", "all-minilm"),
            enabled=CFG.get("semantic_memory_enabled", True),
            relevance_threshold=CFG.get("semantic_recall_threshold", 0.35),
        )

    def _make_instagram(self):
        self.instagram = None
        try:
            from bmo.instagram.scheduler import InstagramScheduler
            self.instagram = InstagramScheduler(CFG, speak_cb=self._say_result if CFG.get("instagram_announce", True) else None)
            self.skills.set_instagram(self.instagram)
            bmo_log.info("Instagram scheduler active.")
        except ImportError as e:
            bmo_log.warning(f"Instagram is off, a package is missing: {e}")
        except Exception as e:
            bmo_log.warning(f"Instagram init error: {e}")

    def _load_wake_word(self, name):
        """The wake word model, or None: then BMO only listens after Enter."""
        try:
            import openwakeword
            from openwakeword.model import Model
        except ImportError:
            oww_log.warning("openwakeword not installed — PTT mode (press Enter).")
            return None
        try:
            path = os.path.join(WAKEWORD_DIR, f"{name}.onnx")
            if not os.path.exists(path):
                try:
                    path = openwakeword.get_pretrained_model_paths([name])[0]
                except Exception:
                    oww_log.warning(f"Model not found for '{name}' — PTT mode.")
                    return None
            oww_log.info(f"Loading: {path}")
            model = Model(wakeword_model_paths=[path])
            oww_log.info(f"Wake word '{name}' active.")
            return model
        except Exception as e:
            oww_log.warning(f"Wake word unavailable: {e} — PTT mode.")
            return None

    def _watch_gestures(self):
        """Hand signs through the camera."""
        if not CFG.get("gestures_enabled", True):
            return
        try:
            from bmo.camera import has_camera
            if has_camera():
                from bmo.gestures import GestureWatcher
                self.gestures = GestureWatcher(self._on_gesture, self._gesture_should_look,
                                               min_score=CFG.get("gesture_min_score", 0.55),
                                               min_hand=CFG.get("gesture_min_hand", 0.08))
        except Exception as e:
            get_log("GESTURE").warning(f"Off: {e}")

    def _greet(self):
        ww = CFG.get("wake_word_model", "alexa")
        if self._language != "arabic":
            self.enqueue(f"Hey hey, it's BMO! I'm alive and I'm awesome — say {ww} if you wanna talk to me!")
        elif CFG.get("arabic_dialect", "saudi") == "amman":
            self.enqueue(f"هَلَا هَلَا! أَنَا بِيمُو، جَاهِزْ وَمَبْسُوطْ. احْكِي {ww} إِذَا بِدَّكْ تِحْكِي مَعِي!")
        else:
            self.enqueue(f"هَلَا هَلَا! أَنَا بِيمُو، جَاهِزْ وَمِسْتَانِسْ. قُولْ {ww} إِذَا تَبِي تْكَلِّمْنِي!")

    def _warm_brain(self):
        """Load Ollama's model early, but only without Groq (it takes a lot of power and RAM)."""
        try:
            if self.ai.ollama and not self.ai.groq:
                get_log("WARMUP").info("Warming up Ollama locally...")
                self.ai.ollama.ask("System warmup.")
                self.ai.ollama.reset()
        except Exception as e:
            get_log("WARMUP").warning(f"Ollama didn't warm up: {e}")

    # ─── The main loop ───────────────────────────────────────────────────────
    def _main_loop(self):
        # The local Whisper (used while Groq's speech models rest) loads in the background.
        self._set_state(S.WARMUP, "Warming up systems...")
        self._greet()
        threading.Thread(target=self._warm_brain, daemon=True).start()
        self._wait_tts()
        self.life.start()
        again = False      # "hey bmo" cut the last answer short: listen at once
        while True:
            now, again = again, False
            try:
                again = self._one_turn(now)
            except Exception as e:
                bmo_log.exception("This turn failed.")
                self._set_state(S.ERROR, f"Error: {str(e)[:40]}")
                self.sfx.play("error")
                time.sleep(2)

    def _one_turn(self, now=False):
        """Wait to be called (unless `now`), listen, answer. Returns whether to listen
        again at once, because "hey bmo" cut the answer short."""
        if now:
            src = "WAKE"
            self.interrupted.clear()
        else:
            src = self._wait_for_trigger()
            if src == "RETRY":
                return False
            # (Overheard speech may not be for BMO: the QR code or photo
            # on screen stays until BMO knows it is.)
            if src != "VOICE":
                self._clear_media()
            if self.interrupted.is_set():
                self.interrupted.clear()
                return False
        if src == "GESTURE_REPLY" or self._gesture_reply:
            return self._take_gesture_reply()

        # Conversation mode already recorded it; otherwise listen now.
        wav = self._save_voice() if src == "VOICE" else self._record(ptt=(src == "PTT"))
        overheard = src == "VOICE" and not self._voice_addressed
        if self._gesture_reply:   # a thumbs up/down came while BMO listened
            return self._take_gesture_reply()
        if not wav:
            self._set_state(S.IDLE, "No audio detected.")
            return False

        # Always transcribe: on this mic a voice across the room sits barely
        # above the fan noise, where the VAD can't see it but Whisper can.
        doubtful = overheard or self._last_rec_evidence in ("weak", "none")
        turn = self._understand(wav, overheard, doubtful)
        if not turn.text:
            if doubtful:
                self._no_speech(src)
                return False
            self.enqueue("ما سمعت إشي، احكيها كمان مرة." if self._language == "arabic"
                         else "I did not detect any speech. Please repeat.")
            return self._wait_tts()

        # Overheard without the wake word: was it for BMO? "Six seven" always is, no questions asked.
        joins_in = (match_fast(turn.text) or {}).get("action") == "six_seven"
        if overheard and not joins_in and not self._overheard_for_me(turn.text):
            self._set_state(S.IDLE, self._idle_status(CFG.get("wake_word_model", "alexa")))
            return False
        if src == "VOICE":
            self._clear_media()   # it is for BMO after all
        if self.convo.on:
            self.convo.touch()    # someone is talking to BMO: stay in conversation mode
        get_log("USER").info(f"{turn.text}" + (f" (speaker: {turn.speaker})" if turn.speaker else ""), extra=PRIVATE)
        self.interrupted.clear()
        return self._answer(turn)

    def _understand(self, wav, overheard, doubtful):
        """What was said, and by whom."""
        self._set_state(S.THINK, "Thinking...")
        # Speaker ID (voice) and face ID (camera) both run in parallel
        # with STT — adds zero serial latency either way.
        who = {}

        def ask(key, identify, *args):
            who[key] = identify(*args)
        checks = [threading.Thread(target=ask, args=("voice", self.voiceid.identify, wav), daemon=True)]
        if not overheard:     # not for every word overheard in the room: it takes the camera
            checks.append(threading.Thread(target=ask, args=("face", self.faceid.identify), daemon=True))
        for c in checks:
            c.start()
        t0 = time.time()
        text = self.stt.run(wav)
        timing_log.info(f"STT: {time.time() - t0:.2f}s")
        for c in checks:
            c.join(timeout=2.0)
        voice = who.get("voice")
        self._last_voice_name = voice   # who asked (a reel offers to post later)

        if text and not re.search(r"[^\W_]", text):
            text = ""  # punctuation only, e.g. "." from noise
        if text and doubtful and is_whisper_phantom(text):
            get_log("STT").info(f"Ignoring '{text}': what Whisper hears in silence.", extra=PRIVATE)
            text = ""
        # Reply in Arabic: always in Arabic mode, or when spoken to in Arabic.
        # Whisper's label first: a Saudi speaker mixing in English words can be
        # mostly Latin letters yet still Arabic (seen in testing).
        arabic = self._language == "arabic" or (
            self._language == "auto"
            and ((self.stt.last_language or "").lower() in ("arabic", "ar") or is_arabic_text(text or "")))
        # Voice ID wins when both fire — it's cheaper and already
        # proven out; face ID just fills in when the voice is unknown.
        return Turn(text, wav, voice, voice or who.get("face"), arabic)

    def _answer(self, turn):
        """The plain cases first, from the quickest to the brain. Returns like _one_turn."""
        life = self.life.context_for(turn.speaker)
        self.life.on_user_interaction(turn.speaker, turn.text)
        low = turn.text.lower()

        # The answer to "are you sure?"
        if self._pending_confirm and self._answer_confirm(low, turn.text, turn.voice):
            return self._finish(chime=False)
        if self._checkin_pending:
            self._log_checkin(turn.text)
        if any(t in low for t in RUDE) and self._bmo_faces:
            self._bmo_faces.set_emotion("rude")

        # Just "stop" / "shut up": stop talking (and pause the music,
        # which is what "stop" usually means when nothing is being said).
        # Longer sentences with "stop" in them go to the brain.
        if STOP_TALKING.match(turn.text):
            self._do_interrupt()
            self.interrupted.clear()  # left set, it would swallow the next wake word
            if self._spotify_playing and re.search(r"stop|وقف", low):
                self._run_action({"action": "pause_spotify"}, turn.text, speak=False)
            self._set_state(S.IDLE, "Okay, quiet.")
            return False

        # Memory, journal, BMO's day, voice and face ID
        command = voice_commands.match(turn.text)
        if command and self._voice_command(*command, turn.text, turn.wav, turn.voice, turn.speaker, turn.arabic):
            return self._wait_tts()
        # Alarms, reminders and timers
        alarm = self._check_alarm_shortcut(turn.text)
        if alarm:
            self.enqueue(alarm)
            return self._wait_tts()
        # A few exact phrases skip the brain
        fast = match_fast(turn.text)
        if (fast and fast.get("action") == "mcp_call"
                and not (self.skills.mcp and self.skills.mcp.owns(fast.get("tool")))):
            fast = None   # e.g. an email phrase with no Gmail server: the brain answers
        if fast:
            self._do_action(fast, turn.text, turn.voice, arabic=turn.arabic)
            return self._finish()

        # Facts ("my name is ...") only from the owner, so a guest
        # saying their name doesn't replace the owner's.
        if self._may_learn(turn.speaker):
            self.ai.learn(turn.text)
        return self._ask_brain(turn, *life)

    def _ask_brain(self, turn, life_context, followup):
        """The brain decides: just chat, or call a skill."""
        t0 = time.time()
        prompt = turn_prompt(turn.text, turn.arabic, turn.speaker,
                             # the brain vowels its own replies only when
                             # there is no separate vowel-marking model
                             tashkeel=(CFG.get("arabic_brain_tashkeel", True)
                                       and not self.diacritizer and not self._fish_arabic),
                             expressive=self._fish_arabic,
                             dialect=CFG.get("arabic_dialect", "saudi"))
        if life_context:
            prompt = life_context + prompt
            self.life.followup_asked(followup)

        reply, spoke, results = None, False, []
        if CFG.get("brain_tools", True):
            reply, spoke, results = self._brain_turn(prompt, turn.text, turn.voice, turn.arabic)
        if reply is None:
            # Offline, or Groq failed: the phrase table, then plain chat.
            action = self.skills.match_intent(turn.text)
            if action:
                self._do_action(action, turn.text, turn.voice, arabic=turn.arabic)
                return self._finish()
            reply = self.ai.ask(prompt, keep=turn.text, guest=not self._may_hear_private(turn.voice))
        timing_log.info(f"LLM: {time.time() - t0:.2f}s | Reply: {reply}", extra=PRIVATE)
        self.semantic_memory.remember_async(turn.text)  # background — never blocks the reply
        if reply and not spoke:
            self.speak_reply(reply, turn.arabic)
        elif not spoke:
            self.enqueue(results[-1] if results else "Done!")
        return self._finish()

    def _finish(self, chime=True):
        """Wait until the answer is said. Returns whether "hey bmo" cut it short."""
        cut = self._wait_tts()
        if chime:
            self.sfx.play("done")
        self._maybe_power_off()
        return cut

    def _log_checkin(self, text):
        """The answer to "how was your day?", for the journal."""
        self._checkin_pending = False
        # Only a real answer: "set an alarm for seven" says nothing about their day.
        if (time.time() <= self._checkin_deadline and not STOP_TALKING.match(text)
                and not voice_commands.declines(text) and not voice_commands.match(text)
                and not match_fast(text) and not alarm_phrases.parse(text)):
            mood = self.journal.add_entry(text)
            get_log("JOURNAL").info(f"Logged check-in (mood: {mood}).", extra=PRIVATE)
            self.ai._refresh_system_prompt()  # so BMO can reference it this session

    def quit(self, poweroff=False):
        if self._exiting:
            return
        self._exiting = True
        self.alarms.stop()
        if self.gestures:
            self.gestures.stop()
        self.led.off()
        # Stop piper + any active audio BEFORE exit to prevent ALSA crash
        try:
            self.voice.shutdown()
        except Exception as e:
            bmo_log.debug(f"Stopping the voice: {e}")
        try:
            sd.stop()
        except Exception as e:
            bmo_log.debug(f"Stopping the sound: {e}")
        bmo_log.info("Shutting down.")
        if self._root:
            try:
                self._root.quit()
            except Exception as e:
                bmo_log.debug(f"Closing the window: {e}")

        if poweroff:
            os.system("sudo shutdown -h now")

        sys.exit(0)
