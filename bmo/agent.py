#!/usr/bin/env python3
"""
ARIA — Advanced Raspberry Intelligence Assistant
Main agent: wake word detection, voice pipeline, GPIO LEDs, sound FX.

Usage:
  python aria.py              # normal mode
  python aria.py --headless   # no GUI (Raspberry Pi without screen)
  python aria.py --test       # self-test and exit
"""
import os, sys, re, json, random, wave, time, threading, traceback, argparse, subprocess, glob, shutil
import collections
import sounddevice as sd
import numpy as np
try:
    from openwakeword.model import Model as OWWModel
    HAS_OWW = True
except ImportError:
    OWWModel = None
    HAS_OWW = False
    print("[OWW] openwakeword not installed — PTT mode only (press Enter).", flush=True)

from bmo.brain  import turn_prompt, Diacritizer, strip_speech_tags
from bmo.arabic_speech import arabic_result, SELFIE_LINES
from bmo.brain  import (STT, OllamaAI, BMOBrain, ARIAVoice, GroqVoice, FishVoice, LocalS2Voice, BilingualVoice,
                        ARABIC_REPLY_RULE, is_arabic_text, is_whisper_phantom)
from bmo.skills import SkillsRouter
from bmo.skills.tools import build_tools, to_action, match_fast, STOP_TALKING, CONFIRM, YES, NO
from bmo.mcp_client import MCPHub
from bmo.alarms import AlarmManager
from bmo.journal import JournalManager, CHECKIN_QUESTIONS
from bmo.semantic_memory import SemanticMemory
from bmo.voiceprint import VoiceIDManager
from bmo.face_id import FaceIDManager
from bmo.life import LifeEngine
from bmo.vad import Endpointer
from bmo.config import load_config
from bmo.paths import PROJECT_ROOT, VOICES_DIR, WAKEWORD_DIR, FACES_DIR

try:
    import arabic_reshaper
    from bidi import get_display
    HAS_RTL = True
except ImportError:
    HAS_RTL = False

_ARABIC_CHARS = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")


def rtl_for_tk(text, measure, width):
    """Tk draws text left to right with unjoined letters, so Arabic came out
    backwards. Join the letters (reshape) and put each line in display order
    (bidi). Lines are broken here, in reading order, so a long sentence starts
    on the top line instead of Tk wrapping the reversed text."""
    if not (HAS_RTL and _ARABIC_CHARS.search(text or "")):
        return text
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and measure(arabic_reshaper.reshape(trial)) > width:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return "\n".join(get_display(arabic_reshaper.reshape(line)) for line in lines)

# ─── BMO Extended Modules (graceful fallback if missing) ────────────────────
try:
    from bmo.faces import BMOFaces
    HAS_BMO_FACES = True
except ImportError:
    HAS_BMO_FACES = False

try:
    from bmo.hud import BMOHud
    HAS_BMO_HUD = True
except ImportError:
    HAS_BMO_HUD = False



try:
    from bmo.media import MediaDisplay
    HAS_MEDIA = True
except ImportError:
    HAS_MEDIA = False

try:
    from bmo.games import GamesLauncher
    HAS_GAMES = True
except ImportError:
    HAS_GAMES = False

try:
    from bmo.ambient import AmbientMode
    HAS_AMBIENT = True
except ImportError:
    HAS_AMBIENT = False

try:
    from bmo.instagram.scheduler import InstagramScheduler
    HAS_INSTAGRAM = True
except ImportError:
    HAS_INSTAGRAM = False

# ─── Config ───────────────────────────────────────────────────────────────────
CFG     = load_config()
TMP_WAV = "/tmp/aria_in.wav"

# ─── Audio device helpers ─────────────────────────────────────────────────────
def resolve_device(key, inp=True):
    req = CFG.get(key)
    if req in (None, "", "default"):
        return None
    try:
        devs = sd.query_devices()
        ck   = "max_input_channels" if inp else "max_output_channels"
        if str(req).isdigit():
            idx = int(req)
            return idx if 0 <= idx < len(devs) else None
        low = str(req).lower()
        for i, d in enumerate(devs):
            if d.get(ck, 0) > 0 and low in d.get("name", "").lower():
                return i
    except Exception:
        pass
    return None

def get_in_dev():
    return resolve_device("input_device", inp=True)

def best_sr(dev):
    for r in [CFG.get("input_sample_rate"), 48000, 44100, 16000]:
        if not r:
            continue
        try:
            sd.check_input_settings(device=dev, samplerate=r,
                                     channels=1, dtype="int16")
            return r
        except Exception:
            pass
    return 44100

def _build_arabic_voice():
    """Your PC (s2.cpp) -> Fish Audio -> [Groq Orpheus Saudi] -> local Piper, each falling back to the next."""
    # BMO's own trained Arabic Piper voice (voice_training/arabic/) is the offline
    # backup: same character as the Fish voice, just less clear. With it, Orpheus
    # (a different speaker) is skipped.
    own = CFG.get("arabic_voice_model", "")
    has_own = bool(own) and os.path.isfile(os.path.join(VOICES_DIR, f"{own}.onnx"))
    if own and not has_own:
        print(f"[TTS] arabic_voice_model {own!r} not in voices/ yet — using kareem as the offline voice.", flush=True)
    voice = piper = ARIAVoice(
        voice_model=own if has_own else CFG.get("arabic_fallback_voice_model", "ar_JO-kareem-low"),
        robotic_fx=False,           # Robotic FX garbles Arabic phonemes
        voices_dir=VOICES_DIR,
    )
    if has_own:
        print(f"[TTS] Offline Arabic voice: BMO's own Piper voice ({own}).", flush=True)
    groq_key = CFG.get("groq_api_key", "")
    if groq_key and not has_own:
        voice = GroqVoice(
            groq_key,
            model=CFG.get("arabic_tts_model", "canopylabs/orpheus-arabic-saudi"),
            voice=CFG.get("arabic_tts_voice", "sultan"),
            fallback=voice,
            aplay_device=piper._aplay_dev,  # same real output device Piper found
        )
    # fish_audio_enabled: false keeps the key but skips Fish (e.g. to hear BMO's own voice alone).
    fish_key = CFG.get("fish_audio_api_key", "") if CFG.get("fish_audio_enabled", True) else ""
    if fish_key:
        voice = FishVoice(
            fish_key,
            reference_id=CFG.get("fish_audio_voice", "33c6142c55624bd2a60957e7cef89286"),
            model=CFG.get("fish_audio_model", "s2.1-pro"),
            fallback=voice,
            aplay_device=piper._aplay_dev,
        )
    # Same voice on your own PC (s2.cpp), unlimited; Fish cloud covers for it when the PC is off.
    pc_url = CFG.get("pc_tts_url", "")
    ref = CFG.get("pc_tts_reference", "")
    ref = ref if os.path.isabs(ref) else os.path.join(PROJECT_ROOT, ref)
    if pc_url and os.path.isfile(ref):
        txt = os.path.splitext(ref)[0] + ".txt"
        ref_text = open(txt, encoding="utf-8").read().strip() if os.path.isfile(txt) else ""
        voice = LocalS2Voice(pc_url, ref, ref_text, fallback=voice, aplay_device=piper._aplay_dev)
    elif pc_url:
        print(f"[TTS] pc_tts_url is set but the reference clip {ref} is missing.", flush=True)
    if not (groq_key or fish_key or pc_url):
        print("[TTS] No Fish Audio or Groq key — using local Arabic Piper voice only.", flush=True)
    return voice


# ─── LED helper (optional gpiozero) ──────────────────────────────────────────
class LEDController:
    def __init__(self, cfg):
        self.enabled = cfg.get("led_enabled", False)
        self.leds    = {}
        if not self.enabled:
            return
        try:
            from gpiozero import LED
            pins = {
                "idle":  cfg.get("led_idle_pin",   17),
                "listen": cfg.get("led_listen_pin", 27),
                "think": cfg.get("led_think_pin",   22),
                "speak": cfg.get("led_speak_pin",   23),
            }
            self.leds = {name: LED(pin) for name, pin in pins.items()}
            print("[LED] GPIO LEDs ready.", flush=True)
        except Exception as e:
            print(f"[LED] GPIO unavailable: {e}", flush=True)
            self.enabled = False

    def set(self, state):
        if not self.enabled:
            return
        for name, led in self.leds.items():
            if name == state:
                led.on()
            else:
                led.off()

    def off(self):
        for led in self.leds.values():
            try:
                led.off()
            except Exception:
                pass

# ─── Sound Effects ────────────────────────────────────────────────────────────
class SoundFX:
    SOUNDS = {
        "wake":    "sounds/wake.wav",
        "done":    "sounds/done.wav",
        "error":   "sounds/error.wav",
    }

    def __init__(self, enabled=True):
        self.enabled = enabled
        base = PROJECT_ROOT
        self._paths = {k: os.path.join(base, v) for k, v in self.SOUNDS.items()}

    last_play = 0.0   # conversation mode doesn't take BMO's own chimes for speech

    def play(self, name):
        if not self.enabled:
            return
        path = self._paths.get(name)
        if path and os.path.exists(path):
            self.last_play = time.time()
            try:
                p = subprocess.Popen(["aplay", "-q", path],
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                # Reap it when it ends; a forgotten Popen logs "subprocess is still running".
                threading.Thread(target=p.wait, daemon=True).start()
            except Exception:
                pass

# STT commonly mishears certain names — normalize known cases so voice
# enrollment doesn't silently save under the wrong spelling.
_NAME_ALIASES = {"ahmed": "Ahmad"}


def _normalize_name(name):
    return _NAME_ALIASES.get(name.lower(), name)


# ─── States ───────────────────────────────────────────────────────────────────
class S:
    IDLE     = "idle"
    LISTEN   = "listen"
    THINK    = "think"
    SPEAK    = "speak"
    WARMUP   = "warmup"
    ERROR    = "error"

# ─── Actions that require a recognized owner voice ───────────────────────────
# Anything that touches another machine, posts publicly, or writes/runs new
# code gets gated here once voice ID is enabled and someone is enrolled.
PRIVILEGED_ACTIONS = {
    "generate_skill",                                    # self-coder: writes + installs new code
    "shutdown_system",                                    # powers off the Pi BMO runs on
    "pc_turn_on", "pc_lock", "pc_sleep", "pc_shutdown", "pc_restart",
    "pc_mute", "pc_youtube", "pc_spotify", "pc_launch_app", "pc_close_app",
    "pc_set_volume", "pc_top_processes", "pc_screenshot", "pc_read_clipboard",
    "pc_playtime", "pc_gpu_temp",                         # remote PC control
    "mcp_call",                                           # MCP servers: the owner's accounts
    "ig_post", "ig_story", "post_reel", "post_photo_file", # Instagram posting
}

# ─── ARIA Agent ───────────────────────────────────────────────────────────────
class ARIAAgent:
    def __init__(self, headless=False):
        self.headless   = headless
        self.state      = S.WARMUP
        self.stop_tts    = threading.Event()
        self.ptt_ev      = threading.Event()
        self.recording   = threading.Event()
        # Gestures: a wave wakes BMO, a thumbs up/down answers "are you sure?".
        self._gesture_ev    = threading.Event()   # wakes _wait_for_trigger
        self._gesture_reply = None                # "yes" / "no", taken by the main loop
        self._stop_recording = threading.Event()
        self.gestures = None
        self.interrupted = threading.Event()
        self._exiting    = False
        self._tts_q      = []
        self._tts_lock   = threading.Lock()
        self._tts_busy   = threading.Event()
        self._tts_ready  = threading.Event()   # wakes worker instantly on enqueue
        self._name       = CFG.get("assistant_name", "BMO")
        self._root       = None


        # ── Hardware ──────────────────────────────────────────────────────
        self.led  = LEDController(CFG)
        self.sfx  = SoundFX(CFG.get("sound_effects", True))
        self.led.set(S.WARMUP)

        # ── AI stack (Groq ⚡ + Ollama 🔒 fallback) ───────────────────────
        print("[BMO] Initialising AI stack...", flush=True)
        self._language = CFG.get("language", "english").lower()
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
            print(f"[REMOTE] Phone remote: {self.remote.url()}", flush=True)
        self.skills.remote = self.remote
        # Reels: film, edit, preview, and post only after a yes.
        from bmo.reels import ReelMaker
        self.reels = ReelMaker(self, CFG)
        self.skills.reels = self.reels
        self._last_voice_name = None
        self.skills.set_brain(self.ai)   # expose brain for "brain status" command
        self.alarms = AlarmManager(speak_cb=self.enqueue)
        self.skills.set_alarms(self.alarms)
        # A risky action waiting for "yes" ({"act", "until", "text"}), and a
        # power-off to do once BMO has said goodbye.
        self._pending_confirm = None
        self._poweroff_after  = False

        # ── Speaker recognition ─────────────────────────────────────────────
        self.voiceid = VoiceIDManager(
            enabled=CFG.get("voice_id_enabled", True),
            threshold=CFG.get("voice_id_threshold", 0.75),
        )

        # ── Face recognition ────────────────────────────────────────────────
        self.faceid = FaceIDManager(
            enabled=CFG.get("face_id_enabled", True),
            threshold=CFG.get("face_id_threshold", 70.0),
        )

        # One-shot: after BMO asks something on its own, listen once without the wake word.
        self._listen_for_reply = False
        # Conversation mode: BMO answers speech without the wake word (bmo/conversation.py).
        from bmo.conversation import ConversationMode
        self.convo = ConversationMode(CFG)
        self.skills.convo = self.convo
        self.skills.six_seven = self._six_seven   # the 6-7 meme: face animation + line
        self._last_tts_end = 0.0                       # when BMO last stopped talking
        self._last_said = collections.deque(maxlen=3)  # ...and what it said
        self._voice = None             # a recording conversation mode caught: (audio, sr)
        self._voice_addressed = False  # the wake word was heard in it
        # From _record(): "strong" / "weak" / "none" per the VAD, None if it isn't available.
        self._last_rec_evidence = None

        # ── Nightly check-in / mood journal ────────────────────────────────
        self._checkin_pending  = False
        self._checkin_deadline = 0.0
        self.journal = JournalManager(
            on_fire=self._checkin_fire,
            checkin_time=CFG.get("checkin_time", "21:30"),
            enabled=CFG.get("checkin_enabled", True),
        )

        # ── Inner life (moods, acting on its own, diary) ───────────────────
        self.life = LifeEngine(
            CFG,
            say=self._life_say,
            can_speak=self._life_can_speak,
            look=self.faceid.look,
            set_face=self._life_face,
        )

        # ── Semantic memory (free-form conversational recall) ──────────────
        self.semantic_memory = SemanticMemory(
            embed_model=CFG.get("semantic_embed_model", "all-minilm"),
            enabled=CFG.get("semantic_memory_enabled", True),
            relevance_threshold=CFG.get("semantic_recall_threshold", 0.35),
        )

        # ── Instagram Scheduler ──────────────────────────────────────────────────
        self.instagram = None
        if HAS_INSTAGRAM:
            try:
                self.instagram = InstagramScheduler(CFG, speak_cb=self._say_result if CFG.get("instagram_announce", True) else None)
                self.skills.set_instagram(self.instagram)
                print("[BMO] Instagram scheduler active.", flush=True)
            except Exception as e:
                print(f"[BMO] Instagram init error: {e}", flush=True)

        if self._language == "arabic":
            self.voice = _build_arabic_voice()
            # Selfie countdown in Arabic, pre-rendered by BMO's own Piper voice (the
            # last voice in the chain) so the numbers land exactly with the screen.
            piper_ar = self.voice
            while getattr(piper_ar, "fallback", None) is not None:
                piper_ar = piper_ar.fallback
            intro, numbers = SELFIE_LINES.get(CFG.get("arabic_dialect", "saudi"), SELFIE_LINES["saudi"])
            self.skills.selfie.set_voice(piper_ar, intro=intro, numbers=numbers)
        else:
            english = ARIAVoice(
                voice_model=CFG.get("voice_model", "en_GB-alan-medium"),
                robotic_fx=CFG.get("robotic_fx", True),
                voices_dir=VOICES_DIR,
            )
            self.skills.selfie.set_voice(english)
            self.voice = (BilingualVoice(english, _build_arabic_voice())
                          if self._language == "auto" else english)
        # ── BMO faces (code-drawn fallback, set in GUI) ───────────────────────
        self._bmo_faces = BMOFaces(
            canvas=None,
            sat_boost=CFG.get("face_saturation_boost", 1.0),
            val_boost=CFG.get("face_brightness_boost", 1.0),
        ) if HAS_BMO_FACES else None
        self._hud       = None  # initialised in _start_gui
        self._ambient   = None  # initialised in _start_gui
        self._spotify_playing = False
        self._spotify_last_poll = 0

        # ── Wake word ─────────────────────────────────────────────────────
        self.oww  = None
        ww_name   = CFG.get("wake_word_model", "alexa")

        if not HAS_OWW:
            print("[OWW] openwakeword not installed — PTT mode (press Enter).", flush=True)
        else:
            try:
                import openwakeword
                model_path = os.path.join(WAKEWORD_DIR, f"{ww_name}.onnx")
                if not os.path.exists(model_path):
                    try:
                        model_path = openwakeword.get_pretrained_model_paths([ww_name])[0]
                    except Exception:
                        model_path = None
                if model_path:
                    print(f"[OWW] Loading: {model_path}", flush=True)
                    self.oww = OWWModel(wakeword_model_paths=[model_path])
                    print(f"[OWW] Wake word '{ww_name}' active.", flush=True)
                else:
                    print(f"[OWW] Model not found for '{ww_name}' — PTT mode.", flush=True)
            except Exception as e:
                print(f"[OWW] Wake word unavailable: {e} — PTT mode.", flush=True)

        # ── Worker threads ────────────────────────────────────────────────
        threading.Thread(target=self._tts_worker, daemon=True).start()
        threading.Thread(target=self._main_loop,  daemon=True).start()

        # ── Gestures: hand signs through the camera ──────────────────────
        if CFG.get("gestures_enabled", True):
            try:
                from bmo.camera import has_camera
                if has_camera():
                    from bmo.gestures import GestureWatcher
                    self.gestures = GestureWatcher(self._on_gesture, self._gesture_should_look,
                                                   min_score=CFG.get("gesture_min_score", 0.55),
                                                   min_hand=CFG.get("gesture_min_hand", 0.08))
            except Exception as e:
                print(f"[GESTURE] Off: {e}", flush=True)

        # ── BMO Web App API ───────────────────────────────────────────────
        try:
            from bmo.app import start_bmo_app
            start_bmo_app(self, CFG.get("web_port", 8080))
        except Exception as e:
            print(f"[API] Failed to start BMO Web App: {e}")

        # ── Optional GUI ──────────────────────────────────────────────────
        if not headless:
            self._start_gui()

        if self.headless:
            print(f"[ARIA] Running headless. Say '{ww_name}' to activate.",
                  flush=True)
            try:
                while not self._exiting:
                    time.sleep(1)
            except KeyboardInterrupt:
                self.quit()

    # ─── GUI (optional) ────────────────────────────────────────────────────
    def _start_gui(self):
        try:
            import tkinter as tk
            self._root = tk.Tk()
            self._root.title(f"{self._name} Assistant")

            # BMO Colors — match the brighter mint green face background.
            # Boosted via config for washed-out TFT panels (1.0 = unchanged).
            from bmo.faces import boost_color
            sat_boost = CFG.get("face_saturation_boost", 1.0)
            val_boost = CFG.get("face_brightness_boost", 1.0)
            self.BMO_BG = boost_color("#82D4A4", sat_boost, val_boost)
            self.BMO_FG = boost_color("#113333", sat_boost, val_boost)

            self._root.configure(bg=self.BMO_BG)
            self._root.attributes("-fullscreen", True)

            self._canvas = tk.Canvas(self._root, bg=self.BMO_BG, highlightthickness=0)
            self._canvas.pack(fill=tk.BOTH, expand=True)

            # ── Face System Setup ─────────────────────────────────────────────
            self._face_frames = {}
            self._face_idx    = {}
            
            # Code-drawn faces (BMOFaces) is now the primary system.
            # PNG loading is kept as a legacy fallback only.
            face_dir = FACES_DIR
            state_map = {
                S.IDLE:    "idle",
                S.LISTEN:  "listening",
                S.THINK:   "thinking",
                S.SPEAK:   "speaking",
                S.WARMUP:  "warmup",
                S.ERROR:   "error",
                "capturing": "capturing",
            }
            if os.path.exists(face_dir):
                for state, folder in state_map.items():
                    pattern = os.path.join(face_dir, folder, "*.png")
                    files   = sorted(glob.glob(pattern))
                    frames  = [tk.PhotoImage(file=f) for f in files]
                    self._face_frames[state] = frames
                    self._face_idx[state]    = 0
            
            # Initialize code-drawn face if not already done
            if not self._bmo_faces and HAS_BMO_FACES:
                from bmo.faces import BMOFaces
                self._bmo_faces = BMOFaces(
                    canvas=self._canvas,
                    sat_boost=CFG.get("face_saturation_boost", 1.0),
                    val_boost=CFG.get("face_brightness_boost", 1.0),
                )

            # ── HUD ────────────────────────────────────────────────────────────
            if HAS_BMO_HUD:
                from bmo.hud import BMOHud
                self._hud = BMOHud(
                    canvas=self._canvas,
                    spotify_skill=self.skills.spotify,
                    cfg=CFG,
                )

            # ── Media Display ─────────────────────────────────────────────────
            if HAS_MEDIA:
                try:
                    media = MediaDisplay(
                        canvas=self._canvas,
                        root=self._root,
                        base_dir=PROJECT_ROOT,
                    )
                    self.skills.set_media(media)
                    print("[BMO] Media display ready.", flush=True)
                except Exception as e:
                    print(f"[BMO] Media display error: {e}", flush=True)

            # ── Ambient Mode ──────────────────────────────────────────────────
            if HAS_AMBIENT:
                self._ambient = AmbientMode(
                    media_display=getattr(self.skills, "media", None),
                    face_system=self._bmo_faces
                )
                self.skills.set_ambient(self._ambient)
                print("[BMO] Ambient Mode ready.", flush=True)

            # ── Games Launcher ────────────────────────────────────────────────
            if HAS_GAMES:
                try:
                    self._root._bmo_bg = self.BMO_BG  # store so launcher can restore
                    games = GamesLauncher(
                        cfg=CFG,
                        root=self._root,
                        bmo_faces=self._bmo_faces,
                        canvas=self._canvas,
                    )
                    self.skills.set_games(games)
                    print("[GAMES] RetroArch launcher ready.", flush=True)
                except Exception as e:
                    print(f"[GAMES] Launcher init error: {e}", flush=True)

            import tkinter.font as tkfont
            self._status_font = tkfont.Font(root=self._root, family="monospace", size=18, weight="bold")
            self._status_var = tk.StringVar(value="Initialising...")
            tk.Label(self._root, textvariable=self._status_var,
                     bg=self.BMO_BG, fg=self.BMO_FG,
                     font=self._status_font, wraplength=700).place(
                         relx=0.5, rely=0.88, anchor=tk.CENTER)

            self._pulse = 0
            # Defer first draw until window is fully rendered so
            # winfo_width() / winfo_height() return real pixel values.
            self._root.update_idletasks()
            self._root.after(100, self._draw_ui)
            self._root.bind("<Return>", self._ptt_toggle)
            self._root.bind("<Escape>", lambda e: self.quit())
            self._root.bind("<space>",  self._do_interrupt)
            self._root.protocol("WM_DELETE_WINDOW", self.quit)
            self._root.mainloop()
        except Exception as e:
            print(f"[GUI] Tkinter unavailable: {e}. Running headless.", flush=True)
            self.headless = True

    def _draw_ui(self):
        if not self._root:
            return
        # The next frame is always scheduled, in `finally`: before, any error
        # in a frame skipped the reschedule and the face froze for good.
        delay = 100
        try:
            media = getattr(self.skills, "media", None)
            if media and media.is_active():
                self._pulse += 1
                return

            c = self._canvas
            w = c.winfo_width()  or 800
            h = c.winfo_height() or 480
            c.delete("all")

            # ── Full Screen Center ────────────────────────────────────────
            cx, cy = w // 2, h // 2
            s = self.state

            # Poll Spotify state every 10 seconds in a background thread to avoid API rate limits
            now = time.time()
            if getattr(self, "_spotify_poll_active", False) is False and (now - getattr(self, "_spotify_last_poll", 0) > 10.0):
                self._spotify_last_poll = now
                self._spotify_poll_active = True
                def poll_sp():
                    try:
                        if hasattr(self.skills, "spotify") and getattr(self.skills, "spotify", None):
                            info = self.skills.spotify.current_track_info()
                            self._spotify_playing = bool(info and info.get("is_playing"))
                        else:
                            self._spotify_playing = False
                    except Exception:
                        self._spotify_playing = False
                    finally:
                        self._spotify_poll_active = False
                threading.Thread(target=poll_sp, daemon=True).start()

            # ── Face Display ──────────────────────────────────────────────
            face_cx, face_cy = cx, cy
            
            # Prioritize code-drawn face ("just coding no pics")
            if self._bmo_faces:
                cur_em = self._bmo_faces._emotion
                # 'rude' and other explicit emotions always win over state-based emotion
                if cur_em == "rude":
                    emotion = "rude"
                elif s == S.SPEAK and cur_em != "idle":
                    # Use the specific emotion set by enqueue()
                    emotion = cur_em
                elif s == S.IDLE and getattr(self, "_spotify_playing", False):
                    # BMO is playing Spotify music in IDLE state — go DJ Mode!
                    emotion = "music"
                elif s == S.IDLE and cur_em in ("sleep", "sad"):
                    # Mood face from BMO's inner life (sleepy at night, lonely when ignored)
                    emotion = cur_em
                else:
                    emotion = self._bmo_faces.emotion_for_state(s)

                # Make the face take up the full screen
                self._bmo_faces.draw(c, face_cx, face_cy, self._pulse, emotion)
                
            elif self._face_frames.get(s) or self._face_frames.get(S.IDLE, []):
                # Fallback to PNGs only if code-drawn system is unavailable
                frames = self._face_frames.get(s) or self._face_frames.get(S.IDLE, [])
                fps_div = 6 if s in (S.SPEAK, S.THINK) else 12
                idx = (self._pulse // fps_div) % len(frames)
                img = frames[idx]
                c.create_image(face_cx, face_cy, image=img, anchor="center")

            # ── HUD overlay (always on top) ───────────────────────────────
            if self._hud:
                self._hud.draw(c)

            self._pulse += 1
            if self._bmo_faces:
                delay = 33 # ~30 FPS for fluid animation
            else:
                delay = 100 if s in (S.SPEAK, S.THINK) else 150
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            if err != getattr(self, "_last_draw_error", None):  # once per new error, not 30x a second
                self._last_draw_error = err
                print(f"[GUI] Face frame failed: {err}", flush=True)
                traceback.print_exc()
        finally:
            try:
                self._root.after(delay, self._draw_ui)
            except Exception:
                pass  # the window is gone (shutting down)

    def _set_state(self, state, msg=""):
        self.state = state
        self.led.set(state)
        if msg:
            print(f"[{state.upper()}] {msg}", flush=True)
        if self._root and not self.headless:
            try:
                self._status_var.set(rtl_for_tk(msg or state, self._status_font.measure, 680))
            except Exception:
                pass

    def _ptt_toggle(self, _=None):
        if self.recording.is_set():
            self.recording.clear()
        elif self.state == S.IDLE:
            self.recording.set()
            self.ptt_ev.set()

    def _stop_speaking(self):
        with self._tts_lock:
            self._tts_q.clear()
        self.stop_tts.set()
        self.voice.stop()

    def _tts_idle(self):
        # Queue first, then busy: the worker sets busy before it pops, so this
        # order can never see "empty queue, not busy" while a line is starting.
        return not self._tts_q and not self._tts_busy.is_set()

    def _do_interrupt(self, _=None):
        self.interrupted.set()
        self._stop_speaking()
        if HAS_MEDIA and getattr(self.skills, "media", None):
            self.skills.media.clear()
        self._set_state(S.IDLE, "Interrupted.")
        if self._bmo_faces:
            self._bmo_faces.set_emotion("confused")

    # ─── TTS queue ─────────────────────────────────────────────────────────
    def enqueue(self, text):
        with self._tts_lock:
            self._tts_q.append(text)
        self._tts_ready.set()   # wake TTS worker immediately — no polling delay

        # Detect emotion from the raw text (including [TAG]) for the face
        # Don't overwrite 'rude' — let it stay until speaking is done
        if self._bmo_faces and self._bmo_faces._emotion != "rude":
            from bmo.faces import emotion_from_reply
            emo = emotion_from_reply(text)
            if emo:
                self._bmo_faces.set_emotion(emo)
            else:
                self._bmo_faces.set_emotion("idle")

    # ─── Nightly check-in ────────────────────────────────────────────────────
    def _checkin_fire(self):
        """Called by JournalManager once/day. Only asks if BMO is idle —
        returns False (meaning: try again in 30s) otherwise."""
        if self.state != S.IDLE or not self._tts_idle() or self._listen_for_reply:
            return False
        import random
        self.enqueue(random.choice(CHECKIN_QUESTIONS))
        self._checkin_pending  = True
        self._checkin_deadline = time.time() + 240  # 4 min to reply
        self._listen_for_reply = True
        return True

    def _no_speech(self, src):
        """Nobody actually spoke: a false wake, or no answer to something BMO asked."""
        if src == "REPLY":
            if self._pending_confirm:
                self._pending_confirm = None  # no answer means no
            elif self._checkin_pending:
                self._checkin_pending = False
            else:
                self.life.on_no_reply()
        print("[REC] No speech heard — back to idle.", flush=True)
        self._set_state(S.IDLE, "No speech detected.")

    # ─── Gestures ────────────────────────────────────────────────────────────
    _LOVE_BACK = {"amman": ["وأنا كمان بحبك كتير!", "يا عمري! بحبك أكتر!"],
                  "saudi": ["وأنا بعد أحبك واجد!", "يا بعد قلبي! أحبك أكثر!"],
                  "english": ["I love you too!", "Aww, love you more!"]}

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
        print("[67] Six seven!", flush=True)
        return random.choice(self._SIX_SEVEN["arabic" if arabic else "english"])

    def _say_result(self, text):
        """Say an English result line, in Arabic when that's BMO's language."""
        if self._language == "arabic":
            text = arabic_result(text, CFG.get("arabic_dialect", "saudi"))
        self.enqueue(text)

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
        print(f"[GESTURE] Thumbs {'up' if word == 'yes' else 'down'} → {word}", flush=True)
        if word and pending:
            self._answer_confirm(word, pending["text"], pending.get("who"))
        interrupted = self._wait_tts()
        self._maybe_power_off()
        return interrupted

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
        for s in [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]:
            self.enqueue(s)
        if expect_reply:
            self._listen_for_reply = True
        return True

    def _life_face(self, emotion):
        f = self._bmo_faces
        if f and f._emotion in ("idle", "sleep", "sad") and f._emotion != emotion and self._life_can_speak():
            f.set_emotion(emotion)

    def _owner(self):
        return CFG.get("voice_id_owner") or CFG.get("user_name", "")

    def _owner_voice_enrolled(self):
        owner = self._owner().lower()
        return bool(self.voiceid.enabled and owner
                    and any(n.lower() == owner for n in self.voiceid._profiles))

    def _is_owner_voice(self, voice_name):
        return bool(voice_name) and voice_name.lower() == self._owner().lower()

    def _is_privileged_action_allowed(self, action_name, voice_name):
        """Gate PC control / self-coding / Instagram posting / power-off to the
        owner's voice. Only the voice counts: a face match is easy to fake with
        a photo. Until the owner's voice is enrolled this fails open, so a new
        setup isn't locked out."""
        if action_name not in PRIVILEGED_ACTIONS:
            return True
        if not self._owner_voice_enrolled():
            return True
        return self._is_owner_voice(voice_name)

    def _may_manage_ids(self, voice_name):
        """Adding or forgetting voices and faces: anyone during first setup,
        then only the owner's voice (so a guest can't blend their voice into
        the owner's profile or register their face under the owner's name)."""
        return not self._owner_voice_enrolled() or self._is_owner_voice(voice_name)

    def _do_action(self, act, user_text, voice_name, arabic=False, speak=True):
        """Owner lock, then "are you sure?" for risky actions, then run it.
        Returns (what happened, for the brain; whether BMO said something)."""
        name = act.get("action")
        if not self._is_privileged_action_allowed(name, voice_name):
            owner = self._owner()
            print(f"[VOICEID] Blocked privileged action '{name}' — "
                  f"voice={voice_name!r}, owner={owner!r}", flush=True)
            self.enqueue(f"هذا الأمر خاص بـ{owner}، وما عرفت صوتك. آسف!" if arabic else
                         f"That's a {owner}-only command and I don't recognize this voice, sorry.")
            return f"Refused: only {owner} can do that. BMO already told them.", True
        ask = CONFIRM.get(name)
        if name == "mcp_call" and act.get("confirm"):
            ask = (f"Use {act.get('label')}? Are you sure?", f"أستخدم {act.get('label')}؟ متأكد؟")
            if arabic:   # the answer after "yes" is worded in Arabic too
                act = dict(act, lang="ar", dialect=CFG.get("arabic_dialect", "saudi"))
        if ask:
            self._pending_confirm = {"act": act, "until": time.time() + 45, "text": user_text,
                                     "who": voice_name}
            self.enqueue(ask[1 if arabic else 0])
            self._listen_for_reply = True
            return ("BMO asked them to confirm and will do it if they say yes. "
                    "Don't call this tool again now."), True
        if arabic and speak:
            # Answers spoken straight to an Arabic speaker (no brain rewording) come in Arabic.
            act = dict(act, lang="ar", dialect=CFG.get("arabic_dialect", "saudi"))
        result = self._run_action(act, user_text, speak=speak)
        return result, speak

    def _run_action(self, act, user_text, speak=True):
        self._set_state(S.THINK, "Executing action...")
        result = self.skills.route(act, original_query=user_text)
        self.life.on_action(act.get("action"))
        if act.get("action") == "shutdown_system":
            self._poweroff_after = True
        if speak and act.get("action") == "mcp_call":
            # Raw tool output (often JSON) is for the brain to put into words.
            self.enqueue(self.ai.summarise(result or "Done.", user_text,
                                           arabic=act.get("lang") == "ar",
                                           dialect=act.get("dialect"),
                                           source=f"Output of the {act.get('label', 'tool')} tool"))
        elif speak:
            said = result or "Done!"
            if act.get("lang") == "ar":
                said = arabic_result(said, act.get("dialect"))
            self.enqueue(said)
        return result or "Done."

    def _answer_confirm(self, low, user_text, voice_name):
        """Handle the reply to "are you sure?". True if this turn is used up."""
        pending, self._pending_confirm = self._pending_confirm, None
        if not pending or time.time() > pending["until"]:
            return False
        if YES.match(low):
            act = pending["act"]
            if not self._is_privileged_action_allowed(act.get("action"), voice_name):
                self.enqueue(f"Only {self._owner()} can say yes to that one.")
                return True
            self._run_action(act, pending["text"])
            return True
        if NO.match(low):
            self.enqueue(random.choice(["تمام، ما رح أعملها.", "لغيتها!", "ماشي، انسى الموضوع."]
                                       if getattr(self, "_language", "") == "arabic" else
                                       ["Okay, I won't.", "Cancelled!", "Phew. Okay, never mind."]))
            return True
        return False  # they said something else: treat it as a new request

    def _tts_worker(self):
        while True:
            try:
                self._tts_worker_iteration()
            except Exception as e:
                print(f"[TTS] Worker error (recovered): {e}", flush=True)
                self._tts_busy.clear()
                if self._bmo_faces:
                    self._bmo_faces.set_speaking(False)
                    self._bmo_faces.set_volume(0.0)

    def _tts_worker_iteration(self):
            txt = None
            with self._tts_lock:
                if self._tts_q:
                    self._tts_busy.set()
                    txt = self._tts_q.pop(0)
                    if not txt:
                        self._tts_busy.clear()
            if txt:
                self.stop_tts.clear()

                # Strip [TAG] tokens before speaking — they're for the face, not TTS
                from bmo.faces import strip_emotion_tags
                clean_txt = strip_emotion_tags(txt)

                # ── Syllable-paced lip sync ──────────────────────────────────
                # Pre-compute syllable timing from text so the mouth driver
                # can start immediately the moment audio begins (on_start).
                import re as _re

                def _count_syllables(word):
                    w = word.lower().strip(".,!?;:'\"()-")
                    vowel_groups = _re.findall(r'[aeiouy]+', w)
                    return max(1, len(vowel_groups))

                words      = [w for w in clean_txt.split() if w]
                syl_counts = [_count_syllables(w) for w in words]
                # BMO voice speed ≈ 3.8 syllables/sec at length_scale 1.0
                SPY_PER_SEC = 3.8

                _audio_started = threading.Event()
                _lip_stop      = threading.Event()

                def _lip_driver():
                    # Wait until audio actually starts playing
                    _audio_started.wait(timeout=4.0)
                    if _lip_stop.is_set():
                        return
                    if self._bmo_faces is None:
                        return
                    for nsyl in syl_counts:
                        if _lip_stop.is_set():
                            break
                        syl_dur = nsyl / SPY_PER_SEC
                        # Open mouth for ~60% of syllable duration
                        self._bmo_faces.set_volume(0.75 + (nsyl > 1) * 0.15)
                        _lip_stop.wait(syl_dur * 0.60)
                        if _lip_stop.is_set():
                            break
                        # Briefly close between syllables
                        self._bmo_faces.set_volume(0.05)
                        _lip_stop.wait(syl_dur * 0.40)
                    # Ensure mouth closes cleanly
                    if self._bmo_faces:
                        self._bmo_faces.set_volume(0.0)

                threading.Thread(target=_lip_driver, daemon=True).start()

                def on_start():
                    self._set_state(S.SPEAK, strip_speech_tags(clean_txt))
                    if self._bmo_faces:
                        self._bmo_faces.set_speaking(True)
                    _audio_started.set()   # fire lip driver exactly when audio starts

                self.voice.say(clean_txt, self.stop_tts, on_start=on_start)
                # Before busy clears: conversation mode reads these the moment BMO is quiet.
                if time.time() - self._last_tts_end > 3:
                    self._last_said.clear()     # a new reply, not the rest of the last one
                self._last_said.append(strip_speech_tags(clean_txt))
                self._last_tts_end = time.time()
                self._tts_busy.clear()
                _lip_stop.set()  # stop lip driver

                # Stop mouth animation after each sentence
                if self._bmo_faces:
                    self._bmo_faces.set_speaking(False)
                    self._bmo_faces.set_volume(0.0)

                # When ALL sentences done, reset emotion and go idle
                if not self._tts_q:
                    if self._bmo_faces:
                        self._bmo_faces.set_emotion("idle")
                    self._set_state(S.IDLE, self._idle_status(CFG.get("wake_word_model", "alexa")))

            else:
                # Block here until enqueue() fires _tts_ready — zero CPU, zero delay
                self._tts_ready.wait(timeout=1.0)
                self._tts_ready.clear()


    def _wait_tts(self) -> bool:
        """Returns True if interrupted by wake word."""
        if not self.oww:
            while self._tts_q or self._tts_busy.is_set():
                if self.interrupted.is_set():
                    break
                time.sleep(0.1)
            return False

        CHUNK = 1280
        SR    = 16000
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
        thresh   = CFG.get("wake_threshold_during_tts", 0.6)

        try:
            with sd.InputStream(samplerate=in_sr, channels=1, dtype="int16",
                                 blocksize=in_chunk, device=in_dev) as stream:
                while self._tts_q or self._tts_busy.is_set():
                    if self.interrupted.is_set():
                        break

                    if stream.read_available < in_chunk:
                        sd.sleep(10)
                        continue

                    data, _ = stream.read(in_chunk)
                    audio   = np.frombuffer(data, dtype=np.int16)
                    if audio.ndim > 1:
                        audio = audio.flatten()
                    if in_sr != SR:
                        step  = len(audio) / CHUNK
                        idx   = np.arange(0, len(audio), step)[:CHUNK].astype(int)
                        audio = audio[idx]

                    if np.max(np.abs(audio)) > 20:
                        self.oww.predict(audio)
                        for m in self.oww.prediction_buffer:
                            score = list(self.oww.prediction_buffer[m])[-1]
                            if score > thresh:
                                print(f"\n[WAKE] '{m}' detected during TTS!", flush=True)
                                self.oww.reset()
                                self._do_interrupt()
                                return True
        except Exception as e:
            print(f"[WAKE] TTS listen error: {e}", flush=True)
            while self._tts_q or self._tts_busy.is_set():
                if self.interrupted.is_set():
                    break
                time.sleep(0.1)
                
        return False

    # ─── Wake word detection ────────────────────────────────────────────────
    def _wait_for_trigger(self):
        ww_name = CFG.get("wake_word_model", "alexa")
        self._set_state(S.IDLE, self._idle_status(ww_name))
        self.ptt_ev.clear()
        self._voice, self._voice_addressed = None, False
        if self.oww:
            self.oww.reset()

        if not self.oww and not self.convo.on:
            while True:
                if self._listen_for_reply and self._tts_idle():
                    self._listen_for_reply = False
                    return "REPLY"
                if self._gesture_ev.is_set():
                    return self._gesture_trigger()
                if self.convo.on:
                    break   # the mic loop below listens for speech
                if self.ptt_ev.wait(timeout=0.5):
                    self.ptt_ev.clear()
                    self._listen_for_reply = False
                    return "PTT"

        CHUNK = 1280
        SR    = 16000
        in_dev = get_in_dev()
        in_sr = best_sr(in_dev)
        in_chunk = int(CHUNK * (in_sr / SR))
        thresh     = CFG.get("wake_threshold", 0.5)
        thresh_tts = CFG.get("wake_threshold_during_tts", 0.6)
        last_tts   = 0.0  # BMO also talks while idle: alarms, check-ins, its inner life
        catcher    = None  # conversation mode's speech finder
        held       = None  # why conversation mode can't listen right now (logged once)

        try:
            with sd.InputStream(samplerate=in_sr, channels=1, dtype="int16",
                                 blocksize=in_chunk, device=in_dev) as stream:
                while True:
                    capturing = bool(catcher and catcher.capturing)
                    if self._listen_for_reply and self._tts_idle() and not capturing:
                        # BMO just asked something on its own — listen once for
                        # the answer, no wake word needed.
                        self._listen_for_reply = False
                        return "REPLY"
                    if self.ptt_ev.is_set():
                        self.ptt_ev.clear()
                        self._listen_for_reply = False
                        return "PTT"
                    if self._gesture_ev.is_set():
                        return self._gesture_trigger()
                    if self.convo.expired() and self._tts_idle() and not capturing:
                        self._say_result(self.convo.turn_off(timed_out=True))
                        self._set_state(S.IDLE, self._idle_status(ww_name))
                    data, _ = stream.read(in_chunk)
                    raw = np.frombuffer(data, dtype=np.int16)
                    if raw.ndim > 1:
                        raw = raw.flatten()
                    audio = raw
                    # Downsample to 16kHz if needed
                    if in_sr != SR:
                        step  = len(audio) / CHUNK
                        idx   = np.arange(0, len(audio), step)[:CHUNK].astype(int)
                        audio = audio[idx]

                    speaking = not self._tts_idle()
                    if speaking:
                        last_tts = time.time()
                    elif last_tts and time.time() - last_tts > 1.0 and self.oww:
                        # BMO's own voice lingers in the wake model's window right
                        # after it stops; flush it before going back to sensitive.
                        self.oww.reset()
                        last_tts = 0.0
                    cur_thresh = thresh_tts if last_tts else thresh

                    # ── Conversation mode: speech itself is the trigger ──
                    if self.convo.on:
                        if catcher is None:
                            from bmo.conversation import SpeechCatcher
                            catcher = SpeechCatcher(in_sr, silence_s=CFG.get("silence_duration", 1.0),
                                                    max_s=self.convo.max_seconds)
                        why = self._convo_hold(speaking)
                        if why:
                            if catcher.capturing:
                                self._set_state(S.IDLE, self._idle_status(ww_name))
                            catcher.reset()
                            if why != held and why != "talking":
                                print(f"[CONVO] Not listening: {why}.", flush=True)
                            held = why
                        else:
                            if held and held != "talking":
                                print("[CONVO] Listening again.", flush=True)
                            held = None
                            event = catcher.feed(raw, audio)
                            if event == "start":
                                self._set_state(S.LISTEN, "Listening...")
                            elif event == "done":
                                if catcher.full and self._spotify_playing:
                                    # 15 s of "speech" with no pause while music plays: the song.
                                    print("[CONVO] Sound without a pause while music plays: "
                                          "a song, not someone talking.", flush=True)
                                    catcher.reset()
                                    self._set_state(S.IDLE, self._idle_status(ww_name))
                                elif catcher.voiced_seconds >= catcher.MIN_VOICED_S:
                                    print(f"[CONVO] Heard {catcher.voiced_seconds:.1f}s of speech.", flush=True)
                                    self._voice = (catcher.take(), in_sr)
                                    self._listen_for_reply = False
                                    return "VOICE"
                                catcher.reset()   # a cough or a laugh
                                self._set_state(S.IDLE, self._idle_status(ww_name))
                    elif catcher is not None:
                        catcher = None
                        self._set_state(S.IDLE, self._idle_status(ww_name))

                    if self.oww and np.max(np.abs(audio)) > 20:
                        self.oww.predict(audio)
                        woke = None
                        for m in self.oww.prediction_buffer:
                            score = list(self.oww.prediction_buffer[m])[-1]
                            if score > cur_thresh:
                                woke = (m, score)
                                break
                        if woke:
                            print(f"\n[WAKE] '{woke[0]}' score={woke[1]:.2f}", flush=True)
                            self.oww.reset()
                            if catcher and catcher.capturing:
                                # Said inside speech conversation mode is already
                                # recording: keep recording, it's for BMO.
                                self._voice_addressed = True
                                continue
                            if speaking:
                                self._stop_speaking()
                            self._listen_for_reply = False
                            return "WAKE"
        except Exception as e:
            print(f"[WAKE] Stream error: {e}", flush=True)
            self.ptt_ev.wait()
            return "PTT"

    def _idle_status(self, ww_name):
        if self.convo.on:
            return self.convo.status(self._language)
        return f"Listening for '{ww_name}'..."

    def _convo_hold(self, speaking):
        """Why conversation mode can't take speech right now, or None."""
        now = time.time()
        if speaking or now - self._last_tts_end < 0.5 or now - self.sfx.last_play < 0.4:
            return "talking"         # BMO's own voice and chimes
        if self.recording.is_set():
            return "push-to-talk"
        # Not Spotify: BMO has no Spotify speaker of its own, so the music plays on
        # the PC, a phone or the TV, often too far away for the mic to hear. The mic
        # decides instead (a song caught in the room is dropped below).
        if self._ambient and self._ambient.is_active():
            return "relax mode is on"
        if getattr(self.reels, "busy", False):
            return "making a reel"
        games = getattr(self.skills, "games", None)
        if games and getattr(games, "running", False):
            return "a game is running"
        return None

    def _save_voice(self):
        """Write what conversation mode caught to the recording file."""
        audio, sr = self._voice
        self._voice = None
        if audio is None or not len(audio):
            return None
        pcm = (np.clip(np.nan_to_num(audio.flatten()), -1.0, 1.0) * 32767).astype(np.int16)
        with wave.open(TMP_WAV, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm.tobytes())
        self._last_rec_evidence = "strong"
        self._set_state(S.THINK, "Thinking...")
        return TMP_WAV

    def _overheard_for_me(self, user_text):
        """Conversation mode heard this without the wake word: was it said to BMO?"""
        from bmo.conversation import for_bmo
        since = time.time() - self._last_tts_end if self._last_tts_end else None
        groq = getattr(self.ai, "groq", None)

        def ask(messages):
            return groq.complete(messages, max_tokens=300, temperature=0.0, timeout=8) if groq else None

        t0 = time.time()
        yes = for_bmo(user_text, since, " ".join(self._last_said), ask)
        print(f"[CONVO] {'For BMO' if yes else 'Not for BMO'} ({time.time() - t0:.2f}s): {user_text}", flush=True)
        return yes

    # ─── Recording ──────────────────────────────────────────────────────────
    def _record(self, ptt=False):
        self._stop_recording.clear()
        self._set_state(S.LISTEN, "Listening...")
        self.sfx.play("wake")
        # No sleep — start recording immediately for faster response
        in_dev = get_in_dev()
        sr  = best_sr(in_dev)
        buf = []

        sil_thresh = CFG.get("silence_threshold", 0.006)
        sil_dur    = CFG.get("silence_duration",   1.5)
        max_t      = CFG.get("max_record_seconds", 25)
        self._last_rec_evidence = None

        if ptt:
            def cb(d, f, t, s): buf.append(d.copy())
            try:
                sd.stop(); time.sleep(0.1)
                with sd.InputStream(samplerate=sr, channels=1,
                                    callback=cb, device=in_dev):
                    while self.recording.is_set():
                        sd.sleep(50)
            except Exception as e:
                print(f"[REC] PTT error: {e}", flush=True)
        else:
            chunk_d  = 0.03          # 30ms chunks — also a valid webrtcvad frame length
            chunk_sz = int(sr * chunk_d)
            n_sil    = int(sil_dur / chunk_d)
            n_max    = int(max_t / chunk_d)
            sil_cnt  = 0
            rec_cnt  = 0
            done     = False
            ep = Endpointer(sr, silence_s=sil_dur,
                            no_speech_s=CFG.get("no_speech_timeout", 3.5))

            def cb(d, f, t, s):
                nonlocal sil_cnt, rec_cnt, done
                buf.append(d.copy())
                rec_cnt += 1
                if ep.available:
                    if ep.push(d[:, 0]):
                        done = True
                    return
                # Loudness fallback, only when webrtcvad can't run.
                vol = np.linalg.norm(d) / max(np.sqrt(len(d)), 1)
                # Ignore silence for the first ~450ms to give user time to start
                if rec_cnt < 15:
                    return
                sil_cnt = sil_cnt + 1 if vol < sil_thresh else 0
                if sil_cnt >= n_sil:
                    done = True

            try:
                print(f"[REC] Starting recording (SR={sr}, Dev={in_dev})", flush=True)
                sd.stop(); time.sleep(0.1)
                vols = []
                with sd.InputStream(samplerate=sr, channels=1, callback=cb,
                                    device=in_dev, blocksize=chunk_sz):
                    while not done and rec_cnt < n_max and not self._stop_recording.is_set():
                        # Calculate volume for logging (callback already does it but we want to see it)
                        if buf:
                            latest = buf[-1]
                            v = np.linalg.norm(latest) / max(np.sqrt(len(latest)), 1)
                            vols.append(v)
                        sd.sleep(int(chunk_d * 1000))
                
                duration = rec_cnt * chunk_d
                if ep.available:
                    self._last_rec_evidence = ep.evidence
                    print(f"[REC] Finished. Duration: {duration:.1f}s, speech: {ep.voiced_seconds:.1f}s "
                          f"({ep.evidence})", flush=True)
                else:
                    avg_vol = np.mean(vols) if vols else 0
                    print(f"[REC] Finished. Duration: {duration:.1f}s, Avg Vol: {avg_vol:.5f}", flush=True)
            except Exception as e:
                print(f"[REC] Adaptive error: {e}", flush=True)

        if not buf:
            return None
        audio = np.concatenate(buf, axis=0).flatten()
        audio = (np.nan_to_num(audio) * 32767).astype(np.int16)
        with wave.open(TMP_WAV, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(audio.tobytes())
        return TMP_WAV

    # JSON parser removed as part of intent routing update

    # ─── Main loop ──────────────────────────────────────────────────────────
    def _main_loop(self):
        # The local Whisper (used while Groq's speech models rest) loads in the background.
        self._set_state(S.WARMUP, "Warming up systems...")

        # Startup greeting
        ww   = CFG.get("wake_word_model", "alexa")
        name = CFG.get("assistant_name", "BMO")
        if self._language == "arabic":
            self.enqueue(
                f"هَلَا هَلَا! أَنَا بِيمُو، جَاهِزْ وَمَبْسُوطْ. احْكِي {ww} إِذَا بِدَّكْ تِحْكِي مَعِي!"
                if CFG.get("arabic_dialect", "saudi") == "amman" else
                f"هَلَا هَلَا! أَنَا بِيمُو، جَاهِزْ وَمِسْتَانِسْ. قُولْ {ww} إِذَا تَبِي تْكَلِّمْنِي!"
            )
        else:
            self.enqueue(
                f"Hey hey, it's BMO! I'm alive and I'm awesome — say {ww} if you wanna talk to me!"
            )

        # Warm up Ollama in background only if Groq is not active to prevent low-voltage/RAM spikes
        def warm_brain():
            try:
                if self.ai.ollama and not self.ai.groq:
                    print("[WARMUP] Warming up Ollama locally...", flush=True)
                    self.ai.ollama.ask("System warmup.")
                    self.ai.ollama.reset()
            except Exception:
                pass
        threading.Thread(target=warm_brain, daemon=True).start()
        self._wait_tts()
        self.life.start()

        skip_trigger = False
        while True:
            try:
                if skip_trigger:
                    src = "WAKE"
                    skip_trigger = False
                    self.interrupted.clear()
                else:
                    src = self._wait_for_trigger()
                    # (Overheard speech may not be for BMO: the QR code or photo
                    # on screen stays until BMO knows it is.)
                    if HAS_MEDIA and getattr(self.skills, "media", None) and src != "VOICE":
                        self.skills.media.clear()
                    if self.interrupted.is_set():
                        self.interrupted.clear()
                        continue

                if src == "GESTURE_REPLY" or self._gesture_reply:
                    skip_trigger = self._take_gesture_reply()
                    continue

                # Conversation mode already recorded it; otherwise listen now.
                wav = self._save_voice() if src == "VOICE" else self._record(ptt=(src == "PTT"))
                overheard = src == "VOICE" and not self._voice_addressed
                if self._gesture_reply:   # a thumbs up/down came while BMO listened
                    skip_trigger = self._take_gesture_reply()
                    continue
                if not wav:
                    self._set_state(S.IDLE, "No audio detected.")
                    continue

                # Always transcribe: on this mic a voice across the room sits barely
                # above the fan noise, where the VAD can't see it but Whisper can.
                evidence = self._last_rec_evidence
                faint = evidence in ("weak", "none")

                self._set_state(S.THINK, "Thinking...")

                # Speaker ID (voice) and face ID (camera) both run in parallel
                # with STT — adds zero serial latency either way.
                _speaker_box = {}
                def _id_worker(_wav=wav):
                    _speaker_box["name"] = self.voiceid.identify(_wav)
                _id_thread = threading.Thread(target=_id_worker, daemon=True)
                _id_thread.start()

                _face_box = {}
                def _face_worker():
                    # Not for every word overheard in the room: it takes the camera.
                    if not overheard:
                        _face_box["name"] = self.faceid.identify()
                _face_thread = threading.Thread(target=_face_worker, daemon=True)
                _face_thread.start()

                t_stt0 = time.time()
                user_text = self.stt.run(wav)
                print(f"[TIMING] STT: {time.time()-t_stt0:.2f}s", flush=True)
                _id_thread.join(timeout=2.0)
                _face_thread.join(timeout=2.0)
                # Voice ID wins when both fire — it's cheaper and already
                # proven out; face ID just fills in when the voice is unknown.
                voice_name   = _speaker_box.get("name")
                self._last_voice_name = voice_name   # who asked (a reel offers to post later)
                speaker_name = voice_name or _face_box.get("name")
                if user_text and not re.search(r"[^\W_]", user_text):
                    user_text = ""  # punctuation only, e.g. "." from noise
                if user_text and (faint or overheard) and is_whisper_phantom(user_text):
                    print(f"[STT] Ignoring '{user_text}': what Whisper hears in silence.", flush=True)
                    user_text = ""
                if not user_text:
                    if faint or overheard:
                        self._no_speech(src)
                    else:
                        self.enqueue("ما سمعت إشي، احكيها كمان مرة." if self._language == "arabic"
                                     else "I did not detect any speech. Please repeat.")
                        skip_trigger = self._wait_tts()
                    continue

                # ── Conversation mode: words overheard without the wake word ──
                # Someone in the room said "six seven": BMO joins in, no questions asked.
                joins_in = (match_fast(user_text) or {}).get("action") == "six_seven"
                if overheard and not joins_in and not self._overheard_for_me(user_text):
                    self._set_state(S.IDLE, self._idle_status(CFG.get("wake_word_model", "alexa")))
                    continue
                if src == "VOICE" and HAS_MEDIA and getattr(self.skills, "media", None):
                    self.skills.media.clear()   # it is for BMO after all
                if self.convo.on:
                    self.convo.touch()   # someone is talking to BMO: stay in conversation mode

                print(f"[USER] {user_text}" + (f" (speaker: {speaker_name})" if speaker_name else ""), flush=True)
                self.interrupted.clear()
                life_ctx, life_fu = self.life.context_for(speaker_name)
                self.life.on_user_interaction(speaker_name, user_text)

                low = user_text.lower()

                # ── The answer to "are you sure?" ──────────────────────────
                if self._pending_confirm and self._answer_confirm(low, user_text, voice_name):
                    skip_trigger = self._wait_tts()
                    self._maybe_power_off()
                    continue

                # ── Nightly check-in reply capture ─────────────────────────
                if self._checkin_pending:
                    self._checkin_pending = False
                    if (time.time() <= self._checkin_deadline
                            and not any(x in low for x in ["stop", "cancel", "be quiet", "shut up", "not now"])):
                        mood = self.journal.add_entry(user_text)
                        print(f"[JOURNAL] Logged check-in (mood: {mood}).", flush=True)
                        self.ai._refresh_system_prompt()  # so BMO can reference it this session

                # ── Rude gesture detection ────────────────────────────────────
                _RUDE_TRIGGERS = [
                    "fuck you", "fuck u", "screw you", "f you",
                    "go to hell", "kiss my ass", "suck my", "up yours",
                ]
                if any(t in low for t in _RUDE_TRIGGERS):
                    if self._bmo_faces:
                        self._bmo_faces.set_emotion("rude")

                # Just "stop" / "shut up": stop talking (and pause the music,
                # which is what "stop" usually means when nothing is being said).
                # Longer sentences with "stop" in them go to the brain.
                if STOP_TALKING.match(user_text):
                    self._do_interrupt()
                    self.interrupted.clear()  # left set, it would swallow the next wake word
                    if getattr(self, "_spotify_playing", False) and re.search(r"stop|وقف", low):
                        self._run_action({"action": "pause_spotify"}, user_text, speak=False)
                    self._set_state(S.IDLE, "Okay, quiet.")
                    continue

                # Memory commands
                if any(x in low for x in ["what do you remember", "what do you know about me", "what's my name", "do you remember me"]):
                    self.enqueue(self.ai.memory.summary())
                    skip_trigger = self._wait_tts()
                    continue

                # Journal recall
                if any(x in low for x in ["read my journal", "check my journal", "what's in my journal",
                                           "how have i been", "journal recap", "how have i been feeling"]):
                    self.enqueue(self.journal.summary())
                    skip_trigger = self._wait_tts()
                    continue

                # ── Inner life: quiet mode, BMO's own day and diary ─────────
                # ("chill" is taken — it starts lo-fi ambient mode.)
                if re.search(r"\b(?:you can talk again|quiet mode off|talk to me again)\b", low):
                    self.life.end_quiet()
                    self.enqueue("Yay! BMO is back!")
                    skip_trigger = self._wait_tts()
                    continue
                if re.search(r"\b(?:quiet mode|stop talking to yourself|leave me alone|"
                             r"give me some space|be quiet for a while)\b", low):
                    self.life.set_quiet(hours=3)
                    self.enqueue("Okay. BMO will be quiet for a while. Say you can talk again when you miss me.")
                    skip_trigger = self._wait_tts()
                    continue
                if re.search(r"\bhow (?:was|is|'s) your day\b|\bhow'?s your day\b|\bwhat did you do today\b", low):
                    self._set_state(S.THINK, "Remembering my day...")
                    self.enqueue(self.life.todays_story())
                    skip_trigger = self._wait_tts()
                    continue
                if re.search(r"\b(?:read|tell) me your diary\b|\bread your diary\b|\bwhat did you do yesterday\b", low):
                    self.enqueue(self.life.diary(days_ago=1))
                    skip_trigger = self._wait_tts()
                    continue

                # ── Speaker recognition (voice ID) ─────────────────────────
                _id_change = (re.search(r"remember (?:my voice|my face|what i look like) as ([a-zA-Z]+)", low)
                              or re.search(r"forget ([a-zA-Z]+)'?s (?:voice|face)", low))
                if _id_change and not self._may_manage_ids(voice_name):
                    print(f"[VOICEID] Blocked enrolment change — voice={voice_name!r}", flush=True)
                    self.enqueue(f"Only {self._owner()} can teach me new voices and faces. "
                                 f"Ask {self._owner()} to do it!")
                    skip_trigger = self._wait_tts()
                    continue

                _enroll_m = re.search(r"remember my voice as ([a-zA-Z]+)", low)
                if _enroll_m:
                    enroll_name = _normalize_name(_enroll_m.group(1).capitalize())
                    self.enqueue(self.voiceid.enroll(enroll_name, wav))
                    skip_trigger = self._wait_tts()
                    continue

                _forget_voice_m = re.search(r"forget ([a-zA-Z]+)'?s voice", low)
                if _forget_voice_m:
                    forget_name = _normalize_name(_forget_voice_m.group(1).capitalize())
                    self.enqueue(self.voiceid.forget(forget_name))
                    skip_trigger = self._wait_tts()
                    continue

                if any(x in low for x in ["whose voices do you know", "who do you recognize", "what voices do you know"]):
                    self.enqueue(self.voiceid.list_known())
                    skip_trigger = self._wait_tts()
                    continue

                if (re.search(r"recognize (me|my voice)", low)
                        or re.search(r"know (who i am|it'?s me|my voice)", low)
                        or any(x in low for x in ["who's talking", "who is talking",
                                                   "who's speaking", "who is speaking"])):
                    if speaker_name:
                        self.enqueue(f"You're {speaker_name} — I'd know that voice anywhere!")
                    else:
                        self.enqueue("I don't recognize your voice yet. Say 'remember my voice as' and your name!")
                    skip_trigger = self._wait_tts()
                    continue

                # ── Face recognition (face ID) ──────────────────────────────
                _enroll_face_m = re.search(r"remember (?:my face|what i look like) as ([a-zA-Z]+)", low)
                if _enroll_face_m:
                    enroll_face_name = _normalize_name(_enroll_face_m.group(1).capitalize())
                    self._set_state(S.THINK, "Learning your face...")
                    self.enqueue(self.faceid.enroll(enroll_face_name))
                    skip_trigger = self._wait_tts()
                    continue

                _forget_face_m = re.search(r"forget ([a-zA-Z]+)'?s face", low)
                if _forget_face_m:
                    forget_face_name = _normalize_name(_forget_face_m.group(1).capitalize())
                    self.enqueue(self.faceid.forget(forget_face_name))
                    skip_trigger = self._wait_tts()
                    continue

                if any(x in low for x in ["whose faces do you know", "who do you recognize by face",
                                           "what faces do you know"]):
                    self.enqueue(self.faceid.list_known())
                    skip_trigger = self._wait_tts()
                    continue

                # Full memory wipe (facts + session + semantic recall)
                if any(x in low for x in ["forget everything about me", "delete my memory", "wipe my memory"]):
                    self.ai.reset(forget_facts=True)
                    self.semantic_memory.forget_all()
                    self.enqueue("Done. I've forgotten everything about you. Nice to meet you!")
                    skip_trigger = self._wait_tts()
                    continue

                # ── Semantic recall ("what did I say about X") ─────────────
                _recall_m = (re.search(r"what did i (?:say|tell you|mention) about (.+)", low)
                             or re.search(r"do you remember (?:anything |me talking )?about (.+)", low)
                             or re.search(r"what do you know about (?!me\b)(.+)", low))
                if _recall_m:
                    topic = _recall_m.group(1).strip().rstrip("?.!")
                    memories = self.semantic_memory.recall(topic)
                    if memories:
                        context = "\n".join(f"- {m}" for m in memories)
                        self.enqueue(self.ai.summarise(context, f"What do you remember about {topic}?"))
                        skip_trigger = self._wait_tts()
                        continue
                    if not re.search(r"what do you know about", low):
                        self.enqueue(f"I don't remember you mentioning anything about {topic}.")
                        skip_trigger = self._wait_tts()
                        continue
                    # "what do you know about space?" with nothing remembered is
                    # a general question: let the brain answer it.

                # Session-only reset (keeps long-term facts)
                if any(x in low for x in ["forget everything", "reset memory", "clear memory"]):
                    self.ai.reset(forget_facts=False)
                    self.enqueue("Conversation cleared. But I still remember who you are!")
                    skip_trigger = self._wait_tts()
                    continue

                # ── Alarm/Reminder via skills (intercept before LLM) ──
                alarm_action = self._check_alarm_shortcut(low)
                if alarm_action:
                    self.enqueue(alarm_action)
                    skip_trigger = self._wait_tts()
                    continue

                # ── Reply in Arabic: always in Arabic mode, or when spoken to in Arabic ──
                # Whisper's label first: a Saudi speaker mixing in English words can be
                # mostly Latin letters yet still Arabic (seen in testing).
                reply_arabic = self._language == "arabic" or (
                    self._language == "auto"
                    and ((self.stt.last_language or "").lower() in ("arabic", "ar") or is_arabic_text(user_text)))

                # ── Instant commands: a few exact phrases skip the brain ────
                fast_action = match_fast(user_text)
                if (fast_action and fast_action.get("action") == "mcp_call"
                        and not (self.skills.mcp and self.skills.mcp.owns(fast_action.get("tool")))):
                    fast_action = None   # e.g. an email phrase with no Gmail server: the brain answers
                if fast_action:
                    self._do_action(fast_action, user_text, voice_name, arabic=reply_arabic)
                    skip_trigger = self._wait_tts()
                    self.sfx.play("done")
                    self._maybe_power_off()
                    continue

                # Facts ("my name is ...") only from the owner, so a guest
                # saying their name doesn't replace the owner's.
                if self._may_learn(speaker_name):
                    self.ai.learn(user_text)

                t_llm0 = time.time()
                prompt_with_emotion = turn_prompt(user_text, reply_arabic, speaker_name,
                                                  # the brain vowels its own replies only when
                                                  # there is no separate vowel-marking model
                                                  tashkeel=(CFG.get("arabic_brain_tashkeel", True)
                                                            and not self.diacritizer
                                                            and not self._fish_arabic),
                                                  expressive=self._fish_arabic,
                                                  dialect=CFG.get("arabic_dialect", "saudi"))
                if life_ctx:
                    prompt_with_emotion = life_ctx + prompt_with_emotion
                    self.life.followup_asked(life_fu)

                # ── The brain decides: just chat, or call a skill ───────────
                # In English an action's result is spoken the moment it's done,
                # while the brain checks whether there is a second step. In
                # Arabic the brain words the result itself, in Arabic.
                spoke, results, used_mcp = [False], [], [False]

                def on_tool(tool, args):
                    act = to_action(tool, args, self.skills)
                    if isinstance(act, str):
                        print(f"[TOOLS] {act}", flush=True)
                        return act
                    # MCP output goes back to the brain to be put into words.
                    used_mcp[0] = used_mcp[0] or act.get("action") == "mcp_call"
                    result, said = self._do_action(act, user_text, voice_name, arabic=reply_arabic,
                                                   speak=not reply_arabic and not used_mcp[0])
                    spoke[0] = spoke[0] or said
                    results.append(result)
                    return result

                # Ask the brain again after an action only when there may be a
                # second step ("... and ..."), the action failed, or the answer
                # must be worded in Arabic. Saves a round trip and tokens.
                multi_step = bool(re.search(r"\b(?:and|then|also|plus|after that)\b", low))

                def more():
                    return reply_arabic or multi_step or used_mcp[0] or not spoke[0]

                reply = None
                if CFG.get("brain_tools", True):
                    reply = self.ai.ask_with_tools(prompt_with_emotion, build_tools(CFG, self.skills),
                                                   on_tool, keep=user_text, more=more)
                if reply is None:
                    # Offline, or Groq failed: the phrase table, then plain chat.
                    legacy_action = self.skills.match_intent(user_text)
                    if legacy_action:
                        self._do_action(legacy_action, user_text, voice_name, arabic=reply_arabic)
                        skip_trigger = self._wait_tts()
                        self.sfx.play("done")
                        self._maybe_power_off()
                        continue
                    reply = self.ai.ask(prompt_with_emotion, keep=user_text)
                print(f"[TIMING] LLM: {time.time()-t_llm0:.2f}s | Reply: {reply}", flush=True)
                self.semantic_memory.remember_async(user_text)  # background — never blocks the reply
                if spoke[0] or not reply:
                    # The action already answered out loud.
                    if not spoke[0]:
                        self.enqueue(results[-1] if results else "Done!")
                    skip_trigger = self._wait_tts()
                    self.sfx.play("done")
                    self._maybe_power_off()
                    continue

                self.speak_reply(reply, reply_arabic)

                skip_trigger = self._wait_tts()
                self.sfx.play("done")
                self._maybe_power_off()

            except Exception as e:
                traceback.print_exc()
                self._set_state(S.ERROR, f"Error: {str(e)[:40]}")
                self.sfx.play("error")
                time.sleep(2)

    _BARE_EMOTION_WORDS = {
        "laugh", "lol", "haha", "happy", "sad", "angry", "excited",
        "confused", "in_love", "love", "meme", "sleep", "music",
        "calm", "sarcasm", "sarcastic", "shocked", "surprise",
    }

    def speak_reply(self, reply, arabic):
        """Say a brain reply: emotion tag to the face, the rest to the voice.
        Used for spoken turns and for questions from the phone remote."""
        # Clean the reply so the voice can speak the whole thought without breaking
        safe_reply = reply.replace("'", "").replace("<think>", "").replace("</think>", "")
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

    def _may_learn(self, speaker_name):
        """Learn facts from this speaker? Yes for the owner (by voice or face),
        or for anyone until the owner's voice is enrolled."""
        return (not self._owner_voice_enrolled()
                or (bool(speaker_name) and speaker_name.lower() == self._owner().lower()))

    def _maybe_power_off(self):
        if self._poweroff_after:
            self._poweroff_after = False
            self._wait_tts()
            self.quit(poweroff=True)

    def _check_alarm_shortcut(self, text):
        """Intercept simple alarm/reminder patterns before the LLM."""
        from bmo.alarms import AlarmManager as _AM
        # list alarms
        if "list alarm" in text or "my alarms" in text:
            return self.alarms.list_alarms()
        # cancel alarm
        m = re.search(r"cancel (?:the )?(.+?) alarm", text)
        if m:
            return self.alarms.cancel_alarm(m.group(1).strip())
        # list reminders
        if "list reminder" in text or "my reminders" in text:
            return self.alarms.list_reminders()
        return None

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
        except Exception:
            pass
        import sounddevice as _sd
        try:
            _sd.stop()
        except Exception:
            pass
        print("[ARIA] Shutting down.", flush=True)
        if self._root:
            try:
                self._root.quit()
            except Exception:
                pass
        
        if poweroff:
            import os
            os.system("sudo shutdown -h now")
            
        sys.exit(0)

# ─── Self-test ────────────────────────────────────────────────────────────────
def run_self_test():
    print("=== ARIA Self-Test ===", flush=True)
    import shutil

    checks = {
        "piper":     shutil.which("piper"),
        "sox":       shutil.which("sox"),
        "aplay":     shutil.which("aplay"),
        "espeak":    shutil.which("espeak"),
        "ffmpeg":    shutil.which("ffmpeg"),
        "ollama":    shutil.which("ollama"),
    }
    for name, path in checks.items():
        status = f"OK  ({path})" if path else "MISSING"
        print(f"  {name:12} {status}", flush=True)

    # Python deps
    for mod in ["whisper", "ollama", "sounddevice", "openwakeword",
                "spotipy", "requests", "duckduckgo_search"]:
        try:
            __import__(mod)
            print(f"  {mod:20} OK", flush=True)
        except ImportError:
            print(f"  {mod:20} MISSING — run: pip install {mod}", flush=True)

    # Ollama model
    try:
        import ollama as _ol
        models = [m.model for m in _ol.list().models]
        target = CFG.get("ollama_model", "llama3.2:3b")
        ok = any(target in m for m in models)
        print(f"  ollama model {target}: {'OK' if ok else 'NOT PULLED — run: ollama pull ' + target}",
              flush=True)
    except Exception as e:
        print(f"  ollama check failed: {e}", flush=True)

    # Voice model
    voices_dir = VOICES_DIR
    model_name = CFG.get("voice_model", "en_GB-alan-medium")
    voice_path = os.path.join(voices_dir, f"{model_name}.onnx")
    print(f"  voice model:         {'OK' if os.path.exists(voice_path) else 'MISSING — run setup.sh'}",
          flush=True)

    print("=== Test complete ===", flush=True)
