#!/usr/bin/env python3
"""
The first config.json: a few questions, then a private file made from config.example.json.
setup.sh runs it; by hand:  python bmo/tools/first_setup.py

An existing config.json is never touched. --defaults asks nothing.
"""
import getpass
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SPARE_VOICE = "en_GB-alan-medium"      # the one setup.sh downloads


def _ask(question, options=None, default=""):
    while True:
        answer = input(question).strip() or default
        if not options:
            return answer
        if answer.lower() in options:
            return options[answer.lower()]
        print(f"  Please type one of: {', '.join(options)}")


def ask_all(cfg):
    cfg["user_name"] = cfg["voice_id_owner"] = _ask("What's your name? ")
    cfg["language"] = _ask("Which language should BMO speak: 1 English, 2 Arabic, 3 both? [1] ",
                           {"1": "english", "2": "arabic", "3": "auto"}, "1")
    if cfg["language"] != "english":
        cfg["arabic_dialect"] = _ask("Which Arabic: 1 Jordanian (Amman), 2 Saudi? [1] ", {"1": "amman", "2": "saudi"}, "1")
    print("BMO thinks and hears with Groq. The key is free: https://console.groq.com/keys")
    cfg["groq_api_key"] = getpass.getpass("Paste your Groq key (it stays hidden; Enter to add it later): ").strip()
    if cfg["groq_api_key"] and not re.match(r"gsk_\w{20,}$", cfg["groq_api_key"]):
        print("  That doesn't look like a Groq key (they start with gsk_). Saved anyway; you can fix it in config.json.")


def main(root=ROOT, ask=True):
    path = os.path.join(root, "config.json")
    if os.path.exists(path):
        print("config.json is already there, so your settings stay as they are.")
        return False
    with open(os.path.join(root, "config.example.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    if not os.path.exists(os.path.join(root, "voices", f"{cfg['voice_model']}.onnx")):
        cfg["voice_model"] = SPARE_VOICE   # BMO's own voice isn't in git
    if ask:
        ask_all(cfg)
    # It holds keys and passwords: readable by nobody else, from the first byte on.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=4, ensure_ascii=False)
        f.write("\n")
    print(f"Saved your settings in {path}")
    return True


if __name__ == "__main__":
    try:
        main(ask="--defaults" not in sys.argv and sys.stdin.isatty())
    except (KeyboardInterrupt, EOFError):
        print("\nStopped; nothing was saved.")
        sys.exit(1)
