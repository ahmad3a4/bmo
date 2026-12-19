#!/usr/bin/env python3
"""
Step 1 of training BMO's own Arabic Piper voice: write the sentences.

Asks the Groq brain for varied Arabic sentences (mostly everyday Saudi
dialect, some formal Arabic, questions, exclamations, short and long) and
saves them, one per line, to data/arabic_voice_dataset/sentences.txt.
Re-running adds more until --target is reached.

    myenv/bin/python voice_training/arabic/make_sentences.py --target 1500
"""
import argparse
import json
import os
import random
import re
import sys
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from bmo.config import load_config  # noqa: E402

OUT_DIR = os.path.join(ROOT, "data", "arabic_voice_dataset")
OUT = os.path.join(OUT_DIR, "sentences.txt")
URL = "https://api.groq.com/openai/v1/chat/completions"

TOPICS = [
    "greetings and small talk with a friend", "games and video games", "food and cooking",
    "weather and seasons", "school, exams and studying", "family and home", "football and sports",
    "travel and cities in Saudi Arabia", "feelings: happy, sad, bored, excited", "jokes and teasing",
    "a little robot talking about itself", "music and singing", "technology, phones and computers",
    "animals and pets", "shopping and money", "time, days and dates", "numbers and counting (written as words)",
    "giving advice", "asking questions", "telling a short story", "health and sleep",
    "cars and driving", "movies and cartoons", "the morning routine", "night time and dreams",
    "celebrations, Eid and Ramadan", "work and jobs", "the beach and the desert", "friendship",
    "apologising and thanking", "surprise and amazement", "instructions and directions",
]
STYLES = [
    "everyday spoken Saudi dialect (وش، ليش، مرة، يعني، كذا، الحين)",
    "everyday spoken Saudi dialect, very short replies (2 to 6 words)",
    "everyday spoken Saudi dialect, longer sentences (12 to 22 words)",
    "simple Modern Standard Arabic (فصحى بسيطة)",
    "questions and exclamations in spoken Saudi dialect",
]


def ask(key, topic, style, n):
    prompt = (
        f"Write {n} different Arabic sentences about: {topic}. Style: {style}. "
        "Rules: Arabic script only, no English letters, no digits (write numbers as Arabic words), "
        "no emojis, no diacritics, no numbering or bullets. Vary length and wording; use common words. "
        "One sentence per line, nothing else."
    )
    r = requests.post(URL, headers={"Authorization": f"Bearer {key}"}, timeout=60, json={
        "model": "openai/gpt-oss-120b", "temperature": 1.0, "reasoning_effort": "low",
        "max_completion_tokens": 3000, "messages": [{"role": "user", "content": prompt}]})
    if r.status_code == 429:
        time.sleep(30)
        return []
    r.raise_for_status()
    return (r.json()["choices"][0]["message"].get("content") or "").splitlines()


def clean(line):
    line = re.sub(r"^\s*[\d\-\*•\.\)\(]+\s*", "", line).strip()
    line = re.sub(r"[ً-ْٰ]", "", line)  # drop any diacritics the model added
    line = re.sub(r"\s+", " ", line)
    if not line or re.search(r"[A-Za-z0-9٠-٩]", line):
        return None
    words = line.split()
    if not 2 <= len(words) <= 25:
        return None
    letters = re.findall(r"[^\W\d_]", line)
    if not letters or sum("؀" <= c <= "ۿ" for c in letters) / len(letters) < 0.98:
        return None
    if not re.search(r"[.!?؟،]$", line):
        line += "."
    return line


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", type=int, default=1500)
    opt = ap.parse_args()
    key = load_config()["groq_api_key"]
    os.makedirs(OUT_DIR, exist_ok=True)
    have = []
    if os.path.exists(OUT):
        have = [l.strip() for l in open(OUT, encoding="utf-8") if l.strip()]
    seen = set(have)
    while len(have) < opt.target:
        topic, style = random.choice(TOPICS), random.choice(STYLES)
        try:
            lines = ask(key, topic, style, 40)
        except Exception as e:
            print(f"error: {e}; retrying", flush=True)
            time.sleep(10)
            continue
        new = [c for c in map(clean, lines) if c and c not in seen]
        seen.update(new)
        have.extend(new)
        with open(OUT, "w", encoding="utf-8") as f:
            f.write("\n".join(have[:opt.target]) + "\n")
        print(f"{min(len(have), opt.target)}/{opt.target}  (+{len(new)} {topic})", flush=True)
        time.sleep(4)  # stay inside the free tier's tokens per minute


if __name__ == "__main__":
    main()
