"""Which voice BMO speaks with, and what takes over when that one can't."""
import os

from bmo.arabic_speech import SELFIE_LINES
from bmo.brain import ARIAVoice, BilingualVoice, FishVoice, GroqVoice, LocalS2Voice
from bmo.core.shared import CFG
from bmo.paths import PROJECT_ROOT, VOICES_DIR
from bmo.log import get_log

log = get_log("TTS")


def build_voice(language, selfie):
    """BMO's voice for `language`. The selfie countdown gets one too."""
    if language == "arabic":
        voice = build_arabic_voice()
        # Selfie countdown in Arabic, pre-rendered by BMO's own Piper voice (the
        # last voice in the chain) so the numbers land exactly with the screen.
        piper_ar = voice
        while getattr(piper_ar, "fallback", None) is not None:
            piper_ar = piper_ar.fallback
        intro, numbers = SELFIE_LINES.get(CFG.get("arabic_dialect", "saudi"), SELFIE_LINES["saudi"])
        selfie.set_voice(piper_ar, intro=intro, numbers=numbers)
        return voice
    english = ARIAVoice(
        voice_model=CFG.get("voice_model", "en_GB-alan-medium"),
        robotic_fx=CFG.get("robotic_fx", True),
        voices_dir=VOICES_DIR,
    )
    selfie.set_voice(english)
    return BilingualVoice(english, build_arabic_voice()) if language == "auto" else english


def build_arabic_voice():
    """Your PC (s2.cpp) -> Fish Audio -> [Groq Orpheus Saudi] -> local Piper, each falling back to the next."""
    # BMO's own trained Arabic Piper voice (voice_training/arabic/) is the offline
    # backup: same character as the Fish voice, just less clear. With it, Orpheus
    # (a different speaker) is skipped.
    own = CFG.get("arabic_voice_model", "")
    has_own = bool(own) and os.path.isfile(os.path.join(VOICES_DIR, f"{own}.onnx"))
    if own and not has_own:
        log.warning(f"arabic_voice_model {own!r} not in voices/ yet — using kareem as the offline voice.")
    voice = piper = ARIAVoice(
        voice_model=own if has_own else CFG.get("arabic_fallback_voice_model", "ar_JO-kareem-low"),
        robotic_fx=False,           # Robotic FX garbles Arabic phonemes
        voices_dir=VOICES_DIR,
    )
    if has_own:
        log.info(f"Offline Arabic voice: BMO's own Piper voice ({own}).")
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
        log.warning(f"pc_tts_url is set but the reference clip {ref} is missing.")
    if not (groq_key or fish_key or pc_url):
        log.info("No Fish Audio or Groq key — using local Arabic Piper voice only.")
    return voice
