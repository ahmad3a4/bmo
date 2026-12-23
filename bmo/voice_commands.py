"""
Commands about BMO's memory, journal, day and voice/face ID, in English and Arabic.

match(text) says which one it is: (name, what it is about), or None. The agent answers it
(ARIAAgent._voice_command); this file only knows the words. English commands may sit
anywhere in a sentence; Arabic ones must be the whole sentence, as their words
("احكي", "صوت") are far too common in ordinary talk.
"""
import re

from bmo.alarm_phrases import clean, fold

# Misheard "remember my voice as …": it once enrolled somebody called "Face".
_NOT_NAMES = {"face", "voice", "my", "me", "mine", "a", "the", "an", "name", "you", "it", "i", "well", "is"}


def _any(*phrases):
    return re.compile("|".join(re.escape(p) for p in phrases))


# In order: the first that fits wins.
_ENGLISH = [
    ("memory",       _any("what do you remember", "what do you know about me", "what's my name", "do you remember me")),
    ("journal",      _any("read my journal", "check my journal", "what's in my journal", "how have i been",
                          "journal recap")),
    ("quiet_off",    re.compile(r"\b(?:you can talk again|quiet mode off|talk to me again)\b")),
    ("quiet_on",     re.compile(r"\b(?:quiet mode|stop talking to yourself|leave me alone|"
                                r"give me some space|be quiet for a while)\b")),
    ("my_day",       re.compile(r"\bhow (?:was|is|'s) your day\b|\bhow'?s your day\b|\bwhat did you do today\b")),
    ("diary",        re.compile(r"\b(?:read|tell) me your diary\b|\bread your diary\b|\bwhat did you do yesterday\b")),
    ("learn_voice",  re.compile(r"remember my voice as(?: ([a-z]+))?")),
    ("learn_face",   re.compile(r"remember (?:my face|what i look like) as(?: ([a-z]+))?")),
    ("forget_voice", re.compile(r"forget ([a-z]+)'?s voice")),
    ("forget_face",  re.compile(r"forget ([a-z]+)'?s face")),
    ("faces",        _any("whose faces do you know", "who do you recognize by face", "what faces do you know")),
    ("voices",       _any("whose voices do you know", "who do you recognize", "what voices do you know")),
    ("who_am_i",     re.compile(r"recognize (?:me|my voice)|know (?:who i am|it'?s me|my voice)|"
                                r"who(?:'s| is) (?:talking|speaking)")),
    ("wipe",         _any("forget everything about me", "delete my memory", "wipe my memory")),
    ("recall",       re.compile(r"what did i (?:say|tell you|mention) about (.+)")),
    ("recall",       re.compile(r"do you remember (?:anything |me talking )?about (.+)")),
    ("about",        re.compile(r"what do you know about (?!me\b)(.+)")),
    ("reset",        _any("forget everything", "reset memory", "clear memory")),
]

# Matched on fold()ed text: no vowel marks, أ إ آ → ا, ة → ه, ى → ي.
_WHAT = r"(?:شو|ايش|وش|اش)"
_KNOW = r"(?:بتعرف|تعرف|بتتذكر|تتذكر|متذكر|تذكر|بتذكر|فاكر)"
_LEARN = r"(?:تذكر|اتذكر|احفظ|احفظلي|سجل|خزن|تعلم|اعرف)"
_AS = r"(?:\s+(?:(?:باسم|علي\s+اسم|ع\s+اسم|اسمي|انا|اني|علي\s+انه|انه)\s*)?(\S+))?"
_FORGET = r"(?:انسي|انس|امسح|احذف|شيل)"
_ARABIC = [(name, re.compile(pattern)) for name, pattern in [
    ("memory",       rf"{_WHAT}\s+(?:اللي\s+)?{_KNOW}\s+(?:عني|عن\s+حالي)|(?:{_WHAT}|بتعرف|تعرف|بتتذكر|متذكر)\s+اسمي|"
                     r"(?:بتتذكرني|متذكرني|تتذكرني|فاكرني)"),
    ("journal",      rf"(?:اقرا|اقرالي|شيك\s+علي|افتح)\s+(?:دفتر\s+)?يومياتي|{_WHAT}\s+(?:في\s+)?(?:مكتوب\s+)?(?:في|ب)\s*يومياتي|"
                     r"كيف\s+(?:كان|كانت)\s+(?:مزاجي|نفسيتي)(?:\s+.+)?"),
    ("quiet_off",    r"(?:خلص\s+)?(?:فيك|بتقدر|تقدر|ارجع|رجاع)\s+(?:ترجع\s+)?(?:تحكي|احكي|تتكلم|اتكلم|تكلم)(?:\s+معي)?(?:\s+كمان\s+مره)?|"
                     r"(?:طفي|اطفي|وقف|سكر|الغي)\s+(?:وضع|مود)\s+(?:ال)?(?:هدوء|هدوي|سكوت|صمت)"),
    ("quiet_on",     r"(?:شغل\s+)?(?:وضع|مود)\s+(?:ال)?(?:هدوء|هدوي|سكوت|صمت)|(?:خليك|ضلك|خلك)\s+(?:هادي|ساكت)(?:\s+شوي)?|"
                     r"(?:اتركني|خليني|سيبني|خلني)\s+(?:لحالي|لوحدي|بحالي)(?:\s+شوي)?|"
                     r"(?:بطل|وقف|خلص)\s+(?:تحكي|تتكلم|حكي)\s+(?:مع\s+)?(?:حالك|نفسك)|اسكت\s+شوي"),
    ("my_day",       rf"كيف\s+(?:كان\s+)?(?:يومك|نهارك)|{_WHAT}\s+(?:عملت|سويت)\s+اليوم|(?:احكيلي|قلي|قول\s+لي)\s+(?:عن\s+)?يومك"),
    ("diary",        rf"(?:اقرا|اقرالي|اقرا\s+لي|احكيلي|افتح)\s+(?:دفتر\s+)?(?:يومياتك|مذكراتك)|"
                     rf"{_WHAT}\s+(?:عملت|سويت)\s+(?:مبارح|امبارح|امس)"),
    ("learn_voice",  _LEARN + r"\s+صوتي" + _AS),
    ("learn_face",   _LEARN + r"\s+(?:وجهي|وشي|شكلي)" + _AS),
    ("forget_voice", _FORGET + r"\s+صوت\s+((?!ال)\S+)"),
    ("forget_face",  _FORGET + r"\s+(?:وجه|وش|شكل)\s+((?!ال)\S+)"),
    ("voices",       r"(?:اصوات\s+مين|صوت\s+مين|مين\s+(?:ال)?اصوات(?:\s+اللي)?|شو\s+(?:ال)?اصوات(?:\s+اللي)?|كم\s+صوت)\s+(?:بتعرفها|بتعرفهم|بتعرف|تعرفها|تعرف)|"
                     r"(?:مين|من)\s+(?:بتعرف|تعرف)(?:\s+من\s+صوته)?"),
    ("faces",        r"(?:وجوه\s+مين|وجه\s+مين|مين\s+(?:ال)?وجوه(?:\s+اللي)?|شو\s+(?:ال)?وجوه(?:\s+اللي)?|كم\s+وجه)\s+(?:بتعرفها|بتعرفهم|بتعرف|تعرفها|تعرف)"),
    ("who_am_i",     r"(?:بتعرف\s+|تعرف\s+|عرفت\s+)?(?:مين|من)\s+انا|(?:بتعرف|تعرف|عرفت|ميزت|بتميز)\s+صوتي|عرفتني|بتعرفني|"
                     r"(?:مين|من)\s+(?:عم\s+)?(?:بحكي|بيحكي|يحكي|يتكلم|بتكلم)(?:\s+معك)?"),
    ("wipe",         rf"{_FORGET}\s+كل\s+(?:شي|اشي)\s+(?:عني|بتعرفه\s+عني|تعرفه\s+عني)|{_FORGET}\s+كل\s+(?:اللي|يلي)\s+(?:بتعرفه|تعرفه)\s+عني|"
                     r"(?:امسح|احذف|افرغ)\s+ذاكرتك|انساني"),
    ("recall",       rf"(?:{_KNOW}\s+)?{_WHAT}\s+(?:حكيتلك|حكيت\s+لك|حكيت|قلتلك|قلت\s+لك|قلت|خبرتك|حكينا)\s+(?:معك\s+)?(عن\s+.+)"),
    ("recall",       rf"(?:{_KNOW}\s+)(?:(?:لما|يوم|اني|اشي|شي)\s+)?(?:(?:حكيتلك|حكيت|قلتلك|قلت|حكينا)\s+)?(عن\s+.+)"),
    ("about",        rf"{_WHAT}\s+{_KNOW}\s+(عن\s+.+)"),
    ("reset",        rf"{_FORGET}\s+(?:كل\s+(?:شي|اشي)|(?:هال|ال)?(?:محادثه|حكي))|(?:نبدا|ابدا|خلينا\s+نبدا)\s+من\s+(?:جديد|الاول)"),
]]
_LEAD = {"يا", "بيمو", "هاي", "طيب", "لو", "سمحت", "اوكي", "تمام", "ممكن", "و", "بليز"}
_TAIL = {"يا", "بيمو", "لو", "سمحت", "هسا", "هلا", "هلق", "الحين", "بليز", "من", "فضلك"}


def match(text):
    """(command, name or topic or None), or None."""
    if not re.search("[\u0621-\u064A]", text or ""):
        low = (text or "").lower().replace("’", "'")
        for name, pattern in _ENGLISH:
            m = pattern.search(low)
            if m:
                arg = (m.group(1) or "").strip(" ?.!,") if pattern.groups else ""
                if name in ("learn_voice", "learn_face") and arg in _NOT_NAMES:
                    arg = ""
                return name, arg or None
        return None

    words, folded = clean(text).split(), fold(text).split()
    if len(words) > 14:
        return None
    while len(folded) > 1 and folded[0] in _LEAD:
        words, folded = words[1:], folded[1:]
    while len(folded) > 1 and folded[-1] in _TAIL:
        words, folded = words[:-1], folded[:-1]
    line = " ".join(folded)
    for name, pattern in _ARABIC:
        m = pattern.fullmatch(line)
        if m:
            arg = None
            if pattern.groups and m.group(1):
                at = line[:m.start(1)].count(" ")          # the same words as they were written
                arg = " ".join(words[at:at + m.group(1).count(" ") + 1])
                arg = re.sub(r"^عن\s+", "", arg)
                if name in ("learn_voice", "learn_face") and fold(arg) in {"باسم", "اسمي", "انا", "اسم", "علي"}:
                    arg = None
            return name, arg
    return None


_LATER = re.compile(r"\b(?:stop|cancel|be quiet|shut up|not now|later|never ?mind|leave me alone)\b|"
                    r"^\W*(?:(?:مش|مو|ما بدي)\b.{0,8}(?:هلا|هسا|هلق|الحين|وقتها|وقته|احكي)|بعدين|اسكت|خلص|خلاص|بلاش|"
                    r"كنسل|الغي|اتركني|سيبني|خليني|انسي الموضوع)\b", re.I)


def declines(text):
    """"Not now" to BMO's evening question, rather than an answer to it."""
    return bool(_LATER.search(fold(text)) or _LATER.search((text or "").lower()))
