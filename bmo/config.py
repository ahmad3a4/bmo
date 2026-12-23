"""
Single source of truth for config defaults, merged with config.json.

Before this module existed, default values for the same keys were defined
in multiple places with different values (found during the restructure:
voice_id_threshold 0.65 vs 0.75, ollama_model "llama3.2:1b" vs "llama3.2:3b",
chat_memory_turns 15 vs 12). None of that ever caused a live bug only
because config.json happens to set all three explicitly today — but it was
one deleted key away from silently changing behavior. Canonical values below
were chosen to match what's already live in config.json.

Kept as a plain dict, not a dataclass: every consumer already does
cfg.get(key, default), and a typed object would mean touching every one of
those call sites for no functional gain.
"""
import json
import os

from bmo.paths import CONFIG_PATH
from bmo.storage import save_json
from bmo.log import get_log

log = get_log("CFG")

_DEFAULTS = {
    "assistant_name":     "BMO",
    "wake_word_model":    "hey bmo",
    "voice_model":        "en_GB-alan-medium",
    "ollama_model":       "llama3.2:3b",
    "whisper_model":      "tiny.en",
    "local_whisper_model": "",        # Pi-side Whisper when Groq rests; "" = tiny.en for English, small for Arabic
    "stt_local_preload":   True,      # load it at startup (about 30 s, 500 MB) so it's ready
    "input_device":       None,
    "instagram_username":    "",
    "instagram_password":    "",
    "instagram_post_enabled":  True,
    "instagram_announce":      True,   # say "I replied to … on Instagram!" etc. out loud, unprompted
    "instagram_story_enabled": True,
    "instagram_replies_enabled": True,
    "instagram_reply_interval_minutes": 30,
    "instagram_post_time":   "10:00",
    "instagram_story_time":  "18:00",
    "instagram_theme":       "BMO adventures, cute robot moments, Adventure Time vibes",
    "output_device":      None,
    "input_sample_rate":  None,
    "robotic_fx":         True,
    "led_enabled":        False,
    "led_idle_pin":       17,
    "led_listen_pin":     27,
    "led_think_pin":      22,
    "led_speak_pin":      23,
    "sound_effects":      True,
    "spotify_client_id":  "",
    "spotify_client_secret": "",
    "spotify_redirect_uri": "http://127.0.0.1:8888/callback",
    "home_assistant_url": "",
    "home_assistant_token": "",
    "news_count":         5,
    "chat_memory_turns":  12,
    "wake_threshold":     0.5,
    "wake_threshold_during_tts": 0.6,
    "silence_threshold":  0.006,
    "silence_duration":   1.5,
    "max_record_seconds": 25,
    "checkin_enabled":    True,
    "checkin_time":       "21:30",
    "voice_id_enabled":   True,
    "voice_id_threshold": 0.65,
    "voice_id_owner":     "",
    "face_id_enabled":    True,
    "face_id_threshold":  70.0,
    "face_saturation_boost": 1.0,
    "face_brightness_boost": 1.0,
    "semantic_memory_enabled":   True,
    "semantic_embed_model":      "all-minilm",
    "semantic_recall_threshold": 0.35,
    "vision_model":              "qwen/qwen3.8-27b",
    "llm_fallbacks":             [],     # brains to try after the main Groq model (see README)
    "provider_keys":             {},     # API keys per provider: gemini, mistral, openrouter, …
    "backup_enabled":            True,   # a daily copy of data/ and config.json
    "backup_dir":                "~/bmo-backups",   # a USB stick is safer: it survives a dead SD card
    "backup_keep":               14,
    "phone_remote":              True,   # QR code on the screen; phones send BMO questions
    "gestures_enabled":          True,   # hand signs through the camera (wave, palm, thumbs…)
    "gesture_min_score":         0.55,   # how sure the gesture model must be
    "gesture_min_hand":          0.08,   # smallest hand, as a share of the picture's height
    "conversation_mode":         False,  # start in conversation mode (answer without the wake word)
    "conversation_timeout_minutes": 10,  # back to the wake word after this long unused (0 = never)
    "conversation_max_seconds":  15,     # longest stretch of speech it records in one go
    "web_port":                  8080,   # the web app and phone remote
    "mcp_servers":               {},     # MCP servers whose tools BMO can use (see README)
    "mcp_max_result_chars":      3000,   # longest tool output passed to the brain
    "brain_tools":               True,   # the brain picks skills itself; False = old phrase table only
    "no_speech_timeout":         3.5,
    "fish_audio_api_key":        "",
    "fish_audio_voice":          "33c6142c55624bd2a60957e7cef89286",  # "بيمو" on fish.audio
    "fish_audio_model":          "s2.1-pro",
    "fish_audio_enabled":        True,  # false = skip Fish (key kept); Arabic uses the voices after it
    "arabic_brain_tashkeel":     True,  # dialect vowel marks for spoken Arabic; false = Piper guesses them (formal)
    "arabic_tashkeel_model":     "",    # "" = the chat brain marks its own replies (sounded best); or e.g. "qwen/qwen3.8-27b" adds them in a second step
    "arabic_dialect":            "saudi",  # "saudi" or "amman" (Jordanian, urban Ammani)
    # Words speech recognition should expect: names and terms it otherwise mishears.
    "stt_prompt":                "بيمو، BMO، سبوتيفاي، فيروز، أم كلثوم، عمرو دياب، يوتيوب، نتفلكس، انستقرام، جوجل، جي تي اي 6",
    "arabic_voice_model":        "",   # offline Arabic backup voice, e.g. "ar_SA-bmo-medium" (voice_training/arabic/)
    "pc_tts_url":                "",   # e.g. http://192.168.100.148:3030 (s2.cpp server on your PC)
    "pc_tts_reference":          "data/fish_voice_ref/bemo_sample_0.mp3",  # + .txt with its words
    "life_enabled":              True,
    "life_quiet_start":          "23:00",
    "life_quiet_end":            "08:00",
    "life_glance_seconds":       90,
    "life_away_minutes":         60,
    "life_idle_minutes":         45,
    "life_min_gap_minutes":      20,
    "life_talk_to_self":         True,
    "log_level":                 "info",   # debug, info, warning or error
    "log_to_file":               True,     # data/logs/bmo.log, without what people say
}


def load_config() -> dict:
    cfg = dict(_DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                cfg.update(json.load(f))
        except Exception as e:
            log.error(f"config.json has a mistake, so BMO is running WITHOUT your settings and keys.\n"
                      f"  {e}\n"
                      f"  Your file is untouched: fix that line (often a missing comma) and restart.")
    return cfg


def update_config(**changes) -> bool:
    """Change a few settings in config.json and keep all the others. A file that
    can't be read is left exactly as it is: writing it back would lose every key."""
    cfg = {}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                cfg = json.load(f)
        except Exception as e:
            log.warning(f"Not saving {', '.join(changes)}: config.json has a mistake ({e}).")
            return False
    cfg.update(changes)
    try:
        save_json(CONFIG_PATH, cfg, indent=4)
        return True
    except Exception as e:
        log.warning(f"Couldn't save {', '.join(changes)}: {e}")
        return False
