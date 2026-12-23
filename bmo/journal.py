#!/usr/bin/env python3
"""
BMO Journal — nightly check-in scheduler + persistent day/mood journal.

A background thread fires `on_fire()` once a day at `checkin_time`. The
caller (aria.py) is responsible for actually speaking the question and
routing the next spoken reply into add_entry() — this module only owns
scheduling and storage, since mic/TTS access is the agent's job.
"""
import re
import threading
import time
import datetime

from bmo.alarm_phrases import fold
from bmo.arabic_speech import spoken_past_day
from bmo.paths import JOURNAL_FILE
from bmo.storage import load_json, save_json
from bmo.log import get_log

log = get_log("JOURNAL")

_MOOD_WORDS = {
    "happy":    ["great", "good", "awesome", "amazing", "happy", "fun", "excited",
                 "productive", "relaxing", "nice", "wonderful"],
    "stressed": ["stressed", "tired", "exhausted", "busy", "overwhelmed", "hard",
                 "rough", "hectic", "annoying", "frustrating", "stressful", "tiring"],
    "sad":      ["sad", "bad", "terrible", "awful", "down", "depressed", "lonely",
                 "upset", "horrible"],
}

# Amman and Saudi words side by side; people use both.
_MOOD_WORDS_AR = {
    "happy":    "منيح منيحة مليح مليحة كويس كويسة حلو حلوة زين زينة طيب ممتاز ممتازة رائع رائعة روعة مبسوط مبسوطة فرحان "
                "فرحانة سعيد سعيدة مستانس مستانسة وناسة جميل جميلة رهيب خرافي ممتع ممتعة بجنن بيجنن يجنن متحمس متحمسة "
                "مرتاح مرتاحة انبسطت استانست فرحت",
    "stressed": "تعبان تعبانة تعبت تعب متعب متعبة مضغوط مضغوطة ضغط مرهق مرهقة هلكان هلكانة هلكت مشغول مشغولة زحمة صعب صعبة "
                "معصب معصبة متوتر متوترة توتر قلقان قلقانة قلق زهقان زهقانة طفشان طفشانة مطحون",
    "sad":      "زعلان زعلانة زعلت حزين حزينة سيء سيئة سيئ زفت مكتئب مكتئبة وحيد وحيدة مخنوق مخنوقة مضايق مضايقة متضايق "
                "متضايقة مقهور مقهورة خايف خايفة بشع بشعة خايس بكيت",
}
_AR_MOOD = {fold(w): mood for mood, words in _MOOD_WORDS_AR.items() for w in words.split()}
_NOT = {"not", "isnt", "wasnt", "dont", "didnt", "never", "مش", "مو", "مب", "ما", "مهو", "مانو", "ماني"}

CHECKIN_QUESTIONS_AR = {
    "amman": ["قبل ما تنام، كيف كان يومك؟", "سؤال صغير من بيمو: كيف حاسس اليوم؟", "احكيلي، كيف مشي معك اليوم؟"],
    "saudi": ["قبل ما تنام، كيف كان يومك؟", "سؤال صغير من بيمو: كيف شعورك اليوم؟", "علّمني، كيف مشى يومك؟"],
}
_MOOD_AR = {"happy": ("مبسوط", "مستانس"), "stressed": ("مضغوط", "مضغوط"), "sad": ("زعلان", "زعلان"),
            "neutral": ("عادي", "عادي")}

CHECKIN_QUESTIONS = [
    "Hey, before you go — how was your day?",
    "Quick check-in — how are you feeling tonight?",
    "How'd today treat you?",
]


def checkin_questions(language, dialect="saudi"):
    if language == "arabic":
        return CHECKIN_QUESTIONS_AR.get(dialect, CHECKIN_QUESTIONS_AR["saudi"])
    return CHECKIN_QUESTIONS


def _word_mood(word):
    """The mood of one fold()ed word; Arabic ones also with "و", "ال" or "ب" stuck on."""
    for mood, words in _MOOD_WORDS.items():
        if word in words:
            return mood
    return _AR_MOOD.get(word) or _AR_MOOD.get(re.sub(r"^و?(?:ال|ب)?", "", word))


def _detect_mood(text):
    words = fold((text or "").replace("'", "").replace("’", "")).split()
    score = {"happy": 0, "stressed": 0, "sad": 0}
    for i, word in enumerate(words):
        mood = _word_mood(word)
        if not mood:
            continue
        if _NOT & set(words[max(0, i - 2):i]):      # "مش منيح" is a bad day; "مش زعلان" says little
            if mood != "happy":
                continue
            mood = "sad"
        score[mood] += 1
    best = max(score, key=score.get)
    return best if score[best] else "neutral"


def _load():
    return load_json(JOURNAL_FILE, {"last_checkin_date": None, "entries": []})


def _save(data):
    save_json(JOURNAL_FILE, data)


class JournalManager:
    def __init__(self, on_fire, checkin_time="21:30", enabled=True, dialect="saudi"):
        self.on_fire      = on_fire
        self.dialect      = dialect
        self.checkin_time = checkin_time
        self.enabled      = enabled
        self._data        = _load()
        self._running     = True
        self._thread      = None
        if self.enabled:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()
            log.info(f"Nightly check-in scheduled for {checkin_time}.")

    def add_entry(self, text):
        mood  = _detect_mood(text)
        today = datetime.date.today().isoformat()
        entry = {
            "date": today,
            "time": datetime.datetime.now().strftime("%H:%M"),
            "text": text,
            "mood": mood,
        }
        self._data.setdefault("entries", []).append(entry)
        self._data["entries"] = self._data["entries"][-60:]  # cap history
        self._data["last_checkin_date"] = today
        _save(self._data)
        return mood

    def clear(self):
        """Forget every check-in (tonight's still won't be asked twice)."""
        self._data["entries"] = []
        _save(self._data)

    def recent(self, n=5):
        return self._data.get("entries", [])[-n:]

    def summary(self, arabic=False):
        entries = self.recent(3)
        if arabic:
            amman = self.dialect == "amman"
            if not entries:
                return ("لسا ما حكيتلي كيف كانت أيامك. اسألني كيف حالي، وبسألك أنا كمان!" if amman else
                        "للحين ما قلت لي كيف كانت أيامك. اسألني كيف حالي، وأسألك أنا بعد!")
            today = datetime.date.today()
            return "آخر أيامك: " + "، و".join(
                f"{spoken_past_day(datetime.date.fromisoformat(e['date']), today, self.dialect)} كنت "
                f"{_MOOD_AR.get(e['mood'], _MOOD_AR['neutral'])[0 if amman else 1]}" for e in entries) + "."
        if not entries:
            return "You haven't checked in with me yet — ask me how I'm doing sometime and I'll ask you back!"
        parts = [f"on {e['date']} you felt {e['mood']}" for e in entries]
        return "Here's your recent check-ins: " + ", and ".join(parts) + "."

    def build_prompt_snippet(self):
        entries = self.recent(3)
        if not entries:
            return ""
        lines = [f"- {e['date']}: felt {e['mood']} — \"{e['text'][:120]}\"" for e in entries]
        return "Recent journal check-ins with your creator:\n" + "\n".join(lines)

    def _loop(self):
        while self._running:
            try:
                now   = datetime.datetime.now()
                today = now.date().isoformat()
                if (self._data.get("last_checkin_date") != today
                        and now.strftime("%H:%M") >= self.checkin_time):
                    fired = False
                    try:
                        fired = bool(self.on_fire())
                    except Exception as e:
                        log.warning(f"on_fire error: {e}")
                    if fired:
                        self._data["last_checkin_date"] = today
                        _save(self._data)
                    # If not fired (e.g. agent busy), retry on the next tick
                    # instead of waiting until tomorrow.
            except Exception as e:
                log.warning(f"Loop error: {e}")
            time.sleep(30)

    def stop(self):
        self._running = False
