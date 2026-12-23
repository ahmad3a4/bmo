"""
`python aria.py --test`: is everything BMO needs on this Pi?

Says what is missing, what stops working without it, and how to fix it. It starts nothing:
no wake word loop, no network, and keys are only checked for being there.
"""
import importlib
import os
import shutil

from bmo.paths import CONFIG_PATH, VOICES_DIR, WAKEWORD_DIR

FIX_PIP = "bash setup.sh"

# (program, or this|that; apt package; what it is for; must have?)
PROGRAMS = [
    ("aplay",        "alsa-utils",  "speaking and sounds", True),
    ("ffmpeg",       "ffmpeg",      "the Arabic voice, reels", True),
    ("sox",          "sox",         "BMO's robot voice effect", False),
    ("espeak",       "espeak",      "a spare voice if Piper fails", False),
    ("rpicam-still", "rpicam-apps", "the camera", False),
    ("adb",          "adb",         "Android TV control", False),
    ("mpv|cvlc",     "mpv",         "lo-fi mode", False),
    ("chromium",     "chromium",    "posting to Instagram", False),
]
# (module, what it is for, must have?)
MODULES = [
    ("numpy", "sound", True), ("scipy", "sound", True), ("sounddevice", "the microphone", True),
    ("requests", "the brain", True), ("ollama", "the offline brain", True), ("openwakeword", "the wake word", True),
    ("webrtcvad", "knowing when you stop talking", True), ("piper", "the voice", True),
    ("PIL", "the screen", True), ("tkinter", "the face on screen (apt: python3-tk)", False),
    ("faster_whisper", "hearing you without internet", False),
    ("resemblyzer", "voice ID", False), ("cv2", "face ID", False), ("mediapipe", "gestures", False),
    ("mcp", "MCP tools (Gmail, smart home)", False), ("spotipy", "Spotify", False), ("ddgs", "web search", False),
    ("feedparser", "news", False), ("psutil", "system status", False), ("qrcode", "the phone remote", False),
    ("arabic_reshaper", "Arabic on screen", False), ("bidi", "Arabic on screen", False),
    ("playwright", "posting to Instagram", False), ("zeroconf", "finding smart devices", False),
]


class _Report:
    def __init__(self):
        self.broken, self.missing = [], []

    def line(self, ok, name, detail="", must=False, fix=""):
        mark = "OK     " if ok else "MISSING" if must else "without"
        print(f"  {mark}  {name:<22}{detail}{f'  →  {fix}' if not ok and fix else ''}", flush=True)
        if not ok:
            (self.broken if must else self.missing).append(name)


def _wake_word(cfg):
    """Really loads the model: a wrong openwakeword version imports fine and then never hears anything."""
    from openwakeword.model import Model
    name = cfg.get("wake_word_model", "alexa")
    path = os.path.join(WAKEWORD_DIR, f"{name}.onnx")
    if not os.path.exists(path):
        import openwakeword
        path = openwakeword.get_pretrained_model_paths([name])[0]
    Model(wakeword_model_paths=[path])


def _microphone(cfg):
    import sounddevice as sd
    found = [d["name"] for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]
    if not found:
        return False, "no microphone found"
    want = str(cfg.get("input_device") or "").lower()
    if want and want != "default" and not want.isdigit():
        match = next((n for n in found if want in n.lower()), None)
        return True, match or f"\"{want}\" isn't plugged in, so the default one ({found[0]})"
    return True, found[0]


def run_self_test():
    """Print the report; True when nothing BMO must have is missing."""
    from bmo.config import load_config
    cfg, r = load_config(), _Report()
    print("=== Is everything here? ===\n\nPrograms", flush=True)
    for program, package, use, must in PROGRAMS:
        r.line(any(shutil.which(p) for p in program.split("|")), package, use, must, f"sudo apt install {package}")

    print("\nPython packages", flush=True)
    for module, use, must in MODULES:
        try:
            importlib.import_module(module)
            r.line(True, module, use)
        except Exception as e:                      # also an installed package that can't load
            r.line(False, module, f"{use} ({type(e).__name__}: {str(e)[:60]})", must, FIX_PIP)

    print("\nBMO itself", flush=True)
    try:
        _wake_word(cfg)
        r.line(True, "wake word", f"\"{cfg.get('wake_word_model')}\"")
    except Exception as e:
        r.line(False, "wake word", f"{type(e).__name__}: {str(e)[:80]}", True, FIX_PIP)
    voice = cfg.get("voice_model", "en_GB-alan-medium")
    r.line(os.path.exists(os.path.join(VOICES_DIR, voice + ".onnx")), "voice", voice, True, FIX_PIP)
    if cfg.get("language") in ("arabic", "auto"):
        voices = [cfg.get("arabic_voice_model"), cfg.get("arabic_fallback_voice_model", "ar_JO-kareem-low")]
        here = [v for v in voices if v and os.path.exists(os.path.join(VOICES_DIR, v + ".onnx"))]
        r.line(bool(here), "offline Arabic voice", ", ".join(here), False, "bash download_arabic_voice.sh")
    try:
        ok, detail = _microphone(cfg)
    except Exception as e:
        ok, detail = False, f"{type(e).__name__}: {str(e)[:60]}"
    r.line(ok, "microphone", detail, True, "plug one in, then: arecord -l")
    r.line(os.path.exists(CONFIG_PATH), "config.json", "your settings", True, "python bmo/tools/first_setup.py")
    r.line(bool(cfg.get("groq_api_key")), "Groq key", "the brain and hearing", True,
           "free at console.groq.com; put it in config.json as groq_api_key")
    if cfg.get("language") in ("arabic", "auto"):
        r.line(bool(cfg.get("fish_audio_api_key") or cfg.get("pc_tts_url")), "Fish Audio key", "BMO's Arabic voice", False,
               "fish.audio; put it in config.json as fish_audio_api_key")

    print(flush=True)
    if r.missing:
        print(f"BMO runs without: {', '.join(r.missing)}.", flush=True)
    print(f"Fix these first: {', '.join(r.broken)}." if r.broken else "BMO is ready. Start it: python aria.py", flush=True)
    return not r.broken
