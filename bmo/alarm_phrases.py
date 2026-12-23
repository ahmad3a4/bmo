"""
Alarms, reminders and timers from plain speech, without the brain: quick, and they still
work while it rests. Mostly spoken Arabic, plus the short English ones.

    "صحيني بكرا الساعة سبعة ونص"        one-time alarm, tomorrow 07:30
    "ذكرني أشرب مي بعد نص ساعة"          reminder in 30 minutes
    "حط تايمر عشر دقايق"                 timer
    "كمان خمس دقايق"                     snooze, when an alarm has just rung

parse() gives an action for the router, or None. It only answers when it understood every
word: a half-understood alarm is worse than letting the brain work it out.
"""
import datetime
import re

_HARAKAT = re.compile(r"[\u064B-\u0652\u0640]")
_SPELL = str.maketrans("أإآٱىةؤئ٠١٢٣٤٥٦٧٨٩", "اااايهوي0123456789")


def clean(text):
    """The words without vowel marks or punctuation (7:30 keeps its colon)."""
    t = _HARAKAT.sub("", text or "")
    t = re.sub(r"(?<=[\d٠-٩])[.:](?=[\d٠-٩]{2}(?![\d٠-٩]))", "\u0001", t)
    return " ".join(re.sub(r"[^\w\s\u0001]", " ", t).replace("\u0001", ":").split())


def fold(text):
    """clean(), with one spelling for each letter; as long as clean(), so words line up."""
    return clean(text).lower().translate(_SPELL)


# ── Numbers ──────────────────────────────────────────────────────────────────
_NUM = {}
for _n, _words in {
    1: "واحد وحده واحده", 2: "اثنين اتنين تنين ثنين ثنتين تنتين اثنتين", 3: "ثلاث ثلاثه تلات تلاته ثلث تلت",
    4: "اربع اربعه", 5: "خمس خمسه", 6: "ست سته", 7: "سبع سبعه", 8: "ثمان ثمانيه ثماني تمن تمان تمانيه تمنيه ثمنيه ثمن",
    9: "تسع تسعه", 10: "عشر عشره", 11: "حدعش احدعش احداعش حداعش ادعش", 12: "طنعش اطنعش ثنعش اثنعش اتنعش اثناعش اطناعش تنعش",
    13: "تلطعش ثلطعش تلتعش ثلاثطعش تلاتعش", 14: "اربعطعش اربعتعش", 15: "خمسطعش خمستعش", 16: "سطعش ستعش",
    17: "سبعطعش سبعتعش", 18: "تمنطعش ثمنطعش تمنتعش", 19: "تسعطعش تسعتعش", 20: "عشرين", 30: "ثلاثين تلاتين",
    40: "اربعين", 50: "خمسين", 60: "ستين",
}.items():
    for _w in _words.split():
        _NUM[_w] = _n
_HOUR_NAMES = dict(zip("الواحده الثانيه الثالثه الرابعه الخامسه السادسه السابعه الثامنه التاسعه العاشره".split(), range(1, 11)))
_EN_NUM = {w: n for n, w in enumerate("one two three four five six seven eight nine ten".split(), 1)}
_EN_NUM.update({"a": 1, "an": 1, "fifteen": 15, "twenty": 20, "thirty": 30})


def _number(tok, i):
    """(number, next index) or None: '25', 'خمسة', 'خمسة وعشرين'."""
    if i >= len(tok):
        return None
    w = tok[i]
    if w.isdigit():
        return int(w), i + 1
    n = _NUM.get(w) or (_NUM.get(w[:-1]) if w.endswith("شر") else None)     # "خمسطعشر"
    if not n:
        return None
    if n < 10 and i + 1 < len(tok) and tok[i + 1].startswith("و") and _NUM.get(tok[i + 1][1:], 0) in (20, 30, 40, 50):
        return n + _NUM[tok[i + 1][1:]], i + 2
    return n, i + 1


# ── "عشر دقايق", "ساعة ونص", "ربع ساعة" ──────────────────────────────────────
_UNIT = {"ساعه": 3600, "ساعات": 3600, "دقيقه": 60, "دقايق": 60, "دقيقة": 60, "ثانيه": 1, "ثواني": 1, "ثوان": 1}
_TWO = {"ساعتين": 7200, "دقيقتين": 120, "ثانيتين": 2}
_PART = {"نص": 1 / 2, "نصف": 1 / 2, "ربع": 1 / 4, "ثلث": 1 / 3, "تلت": 1 / 3}


def _duration(tok, i):
    """(seconds, next index) or None."""
    total, unit, start = 0.0, None, i
    while i < len(tok):
        w = tok[i]
        if total and w == "الا" and i + 1 < len(tok) and tok[i + 1] in _PART:     # "ساعة إلا ربع"
            total -= unit * _PART[tok[i + 1]]
            i += 2
            break
        if total:                                                      # what follows must be "و…"
            if w == "و":
                i, w = i + 1, tok[i + 1] if i + 1 < len(tok) else ""
            elif w.startswith("و") and len(w) > 2:
                w = w[1:]
            else:
                break
        nxt = tok[i + 1] if i + 1 < len(tok) else ""
        if w in _PART and nxt in ("ساعه", "دقيقه"):
            unit, i = _UNIT[nxt], i + 2
            total += unit * _PART[w]
        elif w in _PART and total:                                     # "ساعة ونص"
            total += unit * _PART[w]
            i += 1
        elif w in _TWO:
            total += _TWO[w]
            unit, i = _TWO[w] // 2, i + 1
        elif w in _UNIT:
            unit, i = _UNIT[w], i + 1
            total += unit
        else:
            n = _number([w] + tok[i + 1:], 0)
            if not n or n[1] + i >= len(tok) or tok[i + n[1]] not in _UNIT:
                if not total:
                    return None
                return (int(round(total)), i) if i == start else None  # "ساعة و…" and something else
            unit = _UNIT[tok[i + n[1]]]
            total += n[0] * unit
            i += n[1] + 1
    return (int(round(total)), i) if total > 0 else None


# ── "الساعة سبعة ونص الصبح" ──────────────────────────────────────────────────
_AT = {"الساعه", "ساعه", "عالساعه", "للساعه", "علساعه", "لساعه"}
_DAYPART = {}
for _p, _words in {
    "am": "الصبح صبح صباحا الصباح الفجر فجرا ص بدري", "noon": "الظهر الضهر ظهرا ضهر ظهر",
    "pm": "العصر عصرا المغرب مغرب المسا المساء مساء بالمسا العشا العشاء م",
    "night": "بالليل الليل ليلا بليل الليله",
}.items():
    for _w in _words.split():
        _DAYPART[_w] = _p


def _clock(tok, i, bare):
    """((hour, minute), next index) or None. `bare`: accept a number without "الساعة"."""
    if i < len(tok) and tok[i] in _AT:
        i, bare = i + 1, True
    if i >= len(tok):
        return None
    for article in ("عال", "بال", "لل", "ال"):                         # "ع الستة", "عالستة ونص"
        if tok[i].startswith(article) and tok[i][len(article):] in _NUM:
            tok, bare = tok[:i] + [tok[i][len(article):]] + tok[i + 1:], True
            break
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", tok[i])
    if m:
        h, mins, i = int(m.group(1)), int(m.group(2)), i + 1
    else:
        if not bare:
            return None
        if tok[i] in ("الحاديه", "الثانيه") and i + 1 < len(tok) and tok[i + 1].startswith("عشر"):
            h, i = 11 if tok[i] == "الحاديه" else 12, i + 2
        elif tok[i] in _HOUR_NAMES:
            h, i = _HOUR_NAMES[tok[i]], i + 1
        elif tok[i].isdigit() or tok[i] in _NUM or tok[i].endswith("شر"):
            n = _number(tok[i:i + 1], 0)                               # not "سبعة وعشرين"
            if not n:
                return None
            h, i = n[0], i + 1
        else:
            return None
        mins = 0
        while i < len(tok):
            w, sign, step = tok[i], 1, 1
            if w == "الا" and i + 1 < len(tok):
                w, sign, step = tok[i + 1], -1, 2
            elif w == "و" and i + 1 < len(tok):
                w, step = tok[i + 1], 2
            elif w.startswith("و") and len(w) > 2:
                w = w[1:]
            else:
                break
            add = {"نص": 30, "نصف": 30, "ربع": 15, "ثلث": 20, "تلت": 20, "الثلث": 20}.get(w)
            if add is None:
                n = _number([w] + tok[i + step:], 0)
                if not n or n[0] > 59:
                    break
                add, step = n[0], step + n[1] - 1
                if i + step < len(tok) and tok[i + step] in ("دقيقه", "دقايق"):
                    step += 1
            mins += sign * add
            i += step
        if mins < 0:
            h, mins = (h - 1) or 12, mins + 60
    return ((h, mins), i) if 0 <= h <= 24 and 0 <= mins < 60 else None


def _hours24(clock, part, wake):
    """The 24-hour times this can mean: one, or two when morning or evening wasn't said."""
    h, m = clock
    if h > 12 or h == 0:
        return [f"{h % 24:02d}:{m:02d}"]
    if part == "am":
        out = [h % 12]
    elif part == "noon":
        out = [h if h in (10, 11, 12) else h + 12]
    elif part == "pm":
        out = [h % 12 + 12]
    elif part == "night":
        out = [0 if h == 12 else h if h <= 4 else h + 12]
    elif wake and 4 <= h <= 11:
        out = [h]                                                      # "wake me at 7" is the morning
    else:
        out = [h % 12, h % 12 + 12]
    return [f"{x:02d}:{m:02d}" for x in out]


_TOMORROW = {"بكرا", "بكره", "باكر", "غدا", "لبكرا", "لبكره"}
_WEEKDAYS = {}
for _d, _words in {"monday": "الاثنين الاتنين التنين الاثنين", "tuesday": "الثلاثاء الثلاثا التلاتا التلاتاء",
                   "wednesday": "الاربعاء الاربعا", "thursday": "الخميس", "friday": "الجمعه", "saturday": "السبت",
                   "sunday": "الاحد"}.items():
    for _w in _words.split():
        _WEEKDAYS[_w] = _d
_SMALL_WORDS = {"على", "علي", "ع", "في", "لي", "من", "يوم", "عن", "ال"}


def _when(tok, i, bare):
    """Read time words from i on: day, "every day", o'clock, part of the day, "in …".
    Returns ({"clock", "part", "day", "daily", "in"}, next index)."""
    w = {"clock": None, "part": None, "day": None, "daily": False, "in": None}
    while i < len(tok):
        t = tok[i]
        nxt = tok[i + 1] if i + 1 < len(tok) else ""
        if (t == "كل" and nxt == "يوم") or t == "يوميا":
            w["daily"], i = True, i + (2 if t == "كل" else 1)
            if i < len(tok) and tok[i] in _WEEKDAYS:
                return None, i                                         # "every Friday": BMO can't do that
        elif t == "بعد" and nxt in _TOMORROW:
            w["day"], i = 2, i + 2
        elif t in _TOMORROW:
            w["day"], i = "tomorrow", i + 1
        elif t == "اليوم":
            i += 1
        elif t in _WEEKDAYS:
            w["day"], i = _WEEKDAYS[t], i + 1
        elif t in ("بعد", "كمان") and _duration(tok, i + 1):
            w["in"], i = _duration(tok, i + 1)
        elif t in _DAYPART and not w["part"]:
            w["part"], i = _DAYPART[t], i + 1
        elif not w["clock"] and _clock(tok, i, bare):
            w["clock"], i = _clock(tok, i, bare)
        elif t in _SMALL_WORDS and nxt:
            i += 1
        else:
            break
    return w, i


# ── Whole sentences ──────────────────────────────────────────────────────────
_WAKE = {"صحيني", "فيقني", "فيقيني", "فوقني", "قومني", "صحني", "صحينا"}
_MAKE = {"حط", "حطلي", "حطيلي", "اعمل", "اعملي", "اعمللي", "سوي", "سوي", "سويلي", "سولي", "ضبط", "اضبط", "اظبط", "زبط",
         "زبطلي", "ضبطلي", "شغل", "شغلي", "شغللي", "بدي", "ابغي", "ابي", "ابغا", "عير", "عيرلي"}
_ALARM = {"منبه", "المنبه"}
_TIMER = {"تايمر", "التايمر", "موقت", "الموقت", "تايمير", "تيمر", "عداد"}
_REMIND = {"ذكرني", "فكرني", "ذكريني", "ذكرنا"}
_FOR = {"عشان", "مشان", "علشان", "منشان", "باسم", "تبع", "تاع", "حق", "بخصوص"}
_POLITE = re.compile(r"^(?:(?:هاي|هي|يا|بيمو|لو|سمحت|ممكن|بتقدر|من|فضلك|بليز|طيب|تمام|اوكي)\s+)+|"
                     r"(?:\s+(?:يا|بيمو|لو|سمحت|من|فضلك|بليز|هسا|هلا|هلق|الحين|زلمه|حبيبي))+$")


def _label(words):
    """'للدوام' -> 'الدوام', 'عشان الدوام' -> 'الدوام'."""
    words = [w for w in words if w]
    while words and fold(words[0]) in _FOR | {"ل"}:
        words = words[1:]
    if words and words[0].startswith("لل") and len(words[0]) > 4:
        words[0] = "ال" + words[0][2:]
    elif words and words[0].startswith("ل") and len(words[0]) > 3 and not words[0].startswith("لا"):
        words[0] = words[0][1:]
    return " ".join(words)


def _starts_label(w):
    return w in _FOR or (w.startswith("ل") and len(w) > 3 and w not in _AT and w not in _TOMORROW)


def _alarm(orig, tok, wake, rang):
    """The words after "صحيني" or "حط منبه"."""
    w, i = _when(tok, 0, bare=True)
    label = ""
    if w and i < len(tok) and _starts_label(tok[i]):
        end = i + 1                                                    # the name, up to the next time word
        while end < len(tok) and not (tok[end] in _AT | _TOMORROW | {"بعد", "كل", "علي", "ع"}
                                      or re.fullmatch(r"\d{1,2}:\d\d", tok[end])):
            end += 1
        label = _label(orig[i:end])
        if end < len(tok):
            more, j = _when(tok, end, bare=True)
            if not more:
                return None
            w = {k: more[k] or w[k] for k in w}
            i = j
        else:
            i = end
    if not w or i < len(tok) or not (w["clock"] or w["in"]) or (w["clock"] and w["in"]):
        return None
    if w["in"]:
        if rang and wake:
            return {"action": "alarm_snooze", "minutes": max(1, round(w["in"] / 60))}
        return {"action": "alarm_set", "in_seconds": w["in"], "label": label or "alarm"}
    act = {"action": "alarm_set", "label": label or "alarm", "times": _hours24(w["clock"], w["part"], wake)}
    if w["daily"]:
        act["repeat"] = "daily"
    if w["day"]:
        act["day"] = w["day"]
    return act


def _reminder(orig, tok):
    """The words after "ذكرني": the time first or last, the rest is what to say."""
    for i in range(len(tok) + 1):
        w, j = _when(tok, i, bare=False)
        if not w or not (w["clock"] or w["in"]) or (i > 0 and j < len(tok)):
            continue
        words = orig[j:] if i == 0 else orig[:i]
        while words and fold(words[0]) in {"اني", "انو", "انه", "ان", "بانو", "باني", "عشان", "مشان", "و"}:
            words = words[1:]
        text = " ".join(words)
        if not text:
            return None
        if w["daily"] and w["clock"]:
            return {"action": "alarm_set", "label": text, "repeat": "daily", "times": _hours24(w["clock"], w["part"], False)}
        if w["in"]:
            return {"action": "reminder_add", "text": text, "minutes": max(1, round(w["in"] / 60))}
        act = {"action": "reminder_add", "text": text, "times": _hours24(w["clock"], w["part"], False)}
        if w["day"]:
            act["day"] = w["day"]
        return act
    return None


def _timer(orig, tok):
    """The words after "حط تايمر"."""
    tok = list(tok)
    while tok and tok[0] in {"ل", "لمده", "مدته", "مده", "علي", "ع", "بعد", "لي"}:
        orig, tok = orig[1:], tok[1:]
    if tok and tok[0].startswith("ل") and _duration([tok[0][1:]] + tok[1:], 0):
        tok[0] = tok[0][1:]
    d = _duration(tok, 0)
    if not d or (d[1] < len(tok) and not _starts_label(tok[d[1]])):
        return None
    return {"action": "set_timer", "seconds": d[0], "label": _label(orig[d[1]:]) or "timer"}


_ASK = r"(?:(?:شو|ايش|وش|متي|ايمتي|امتي|اعرض|احكيلي|قلي|قولي|كم|في|فيه|عندي|هي|هم|ورجيني)\s+)*"
_HAVE = r"(?:\s+(?:عندي|اللي|يلي|موجوده|موجودات|شغاله|شغال|حاطط|حاططها|حاطها))*"
_LISTS = [
    (re.compile(_ASK + r"(?:ال)?منبه(?:ات|اتي)?" + _HAVE), "alarm_list"),
    (re.compile(_ASK + r"(?:ال)?تذكير(?:ات|اتي)?" + _HAVE), "reminder_list"),
    (re.compile(r"(?:(?:شو|كم|قديش|اديش|اديه)\s+)?(?:باقي|بقي|ضايل|ضل|ظل)\s*(?:وقت\s+)?(?:للتايمر|للموقت|"
                r"(?:(?:علي|ع|ل|في)\s*)?(?:ال)?(?:تايمر|موقت)|عالتايمر|عالموقت)"), "timer_list"),
    (re.compile(_ASK + r"(?:ال)?(?:تايمرات|موقتات)" + _HAVE), "timer_list"),
]
_CANCEL = re.compile(r"(?P<verb>الغي|الغيلي|لغي|كنسل|احذف|امسح|شيل|طفي|اطفي|وقف|سكر|بطل)\s+(?:لي\s+)?(?P<all>كل\s+)?"
                     r"(?:ال)?(?P<what>منبه|تايمر|موقت|تذكير)(?P<many>ات)?(?:\s+(?P<rest>.+))?")
_SNOOZE = re.compile(r"(?:غفوه|اغفي|سنوز|سنووز)(?:\s+(?P<a>.+))?")
_SNOOZE_NOW = re.compile(r"(?:(?:خليني|بدي)\s+(?:انام|نايم)(?:\s+شوي)?|اجل(?:ها|ه|و)?(?:\s+المنبه)?|(?:كمان|بعد|لسا)\s+شوي|"
                         r"شوي\s+كمان|لسا(?:\s+بدري)?)(?:\s+(?P<a>.+))?")
_AWAKE = re.compile(r"(?:خلص\s+|خلاص\s+|طيب\s+)?(?:صحيت|قمت|فقت|انا\s+صاحي|صاحي|صاحيه|اني\s+صاحي)")


def _arabic(orig, tok, rang):
    s = " ".join(tok)
    for pattern, action in _LISTS:
        if pattern.fullmatch(s):
            return {"action": action}

    m = _SNOOZE.fullmatch(s) or (_SNOOZE_NOW.fullmatch(s) if rang else None)
    if m:
        more = [w for w in (m.group("a") or "").split() if w not in {"كمان", "بعد", "بس"}]
        d = _duration(more, 0) if more else None
        if not more or (d and d[1] == len(more)):
            return {"action": "alarm_snooze", "minutes": round(d[0] / 60) if d else None}
    if rang:
        rest = [w for w in tok if w not in {"كمان", "بس", "بعد", "اعطيني", "عطيني", "خليني", "لسا"}]
        d = _duration(rest, 0)
        if d and d[1] == len(rest):                                    # "كمان خمس دقايق"
            return {"action": "alarm_snooze", "minutes": max(1, round(d[0] / 60))}
        if _AWAKE.fullmatch(s):
            return {"action": "alarm_stop"}

    m = _CANCEL.fullmatch(s)
    if m:
        what = {"منبه": "alarm_cancel", "تذكير": "reminder_cancel"}.get(m.group("what"), "timer_cancel")
        rest = (m.group("rest") or "").split()
        if what == "alarm_cancel" and rang and not rest and not m.group("all") and \
                m.group("verb") in {"طفي", "اطفي", "وقف", "سكر"}:
            return {"action": "alarm_stop"}                            # it's ringing: hush, don't delete it
        if m.group("all") or m.group("many") or rest in (["كلها"], ["كلهم"], ["كله"]):
            return {"action": what, "label": "all"}
        act = {"action": what, "label": ""}
        if rest and what == "alarm_cancel":
            w, i = _when(rest, 0, bare=True)
            if w and w["clock"] and i == len(rest):
                act["times"] = _hours24(w["clock"], w["part"], False)
                return act
        if rest:
            act["label"] = _label(orig[-len(rest):])
        return act

    if tok[0] in _WAKE:
        return _alarm(orig[1:], tok[1:], True, rang)
    if tok[0] in _REMIND:
        return _reminder(orig[1:], tok[1:])
    i = 0
    while i < len(tok) and tok[i] in _MAKE | {"لي", "لنا"}:
        i += 1
    if i < len(tok) and tok[i] in _ALARM:
        return _alarm(orig[i + 1:], tok[i + 1:], False, rang)
    if i < len(tok) and tok[i] in _TIMER:
        return _timer(orig[i + 1:], tok[i + 1:])
    if tok[0] == "نبهني":                                              # "نبهني بعد ربع ساعة"
        return _reminder(orig[1:], tok[1:]) or (_timer(orig[2:], tok[2:]) if tok[1:2] == ["بعد"] else
                                               _alarm(orig[1:], tok[1:], False, rang))
    return None


_EN_POLITE = re.compile(r"^(?:(?:hey|ok|okay)\s+)?(?:bmo\s+)?(?:please\s+)?|\s+(?:please|bmo)$")


def _english(s, rang):
    s = _EN_POLITE.sub("", s)
    m = re.fullmatch(r"(?:hit\s+)?snooze(?:\s+(?:it|the\s+alarm))?(?:\s+for)?(?:\s+(\w+)\s+(?:more\s+)?min(?:ute)?s?)?", s) or \
        (re.fullmatch(r"(?:just\s+|give\s+me\s+)?(\w+)\s+more\s+min(?:ute)?s?", s) if rang else None)
    if m:
        n = m.group(1)
        n = int(n) if n and n.isdigit() else _EN_NUM.get(n) if n else None
        if n or not m.group(1):
            return {"action": "alarm_snooze", "minutes": n}
    if rang and re.fullmatch(r"(?:stop|turn\s+off|shut\s+off)\s+(?:the|my)\s+alarm|(?:okay\s+)?i\s?m\s+(?:up|awake)|i\s+am\s+(?:up|awake)", s):
        return {"action": "alarm_stop"}
    if re.fullmatch(r"how\s+(?:much\s+time|long)\s+(?:is\s+)?left(?:\s+on\s+(?:the|my)\s+timers?)?|"
                    r"(?:list\s+|what\s+are\s+)?(?:the\s+|my\s+)?timers", s):
        return {"action": "timer_list"}
    m = re.fullmatch(r"(?:cancel|stop|delete|remove)\s+(all\s+)?(?:the\s+|my\s+)?(.*?)\s*(timer|alarm|reminder)(s?)", s)
    if m:
        what = {"timer": "timer_cancel", "alarm": "alarm_cancel", "reminder": "reminder_cancel"}[m.group(3)]
        t = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(?:\s*([ap])\s?m)?(?:\s+oclock)?", m.group(2))
        if t and what == "alarm_cancel" and int(t.group(1)) < 24 and int(t.group(2) or 0) < 60:   # "the 7 am alarm"
            part = {"a": "am", "p": "pm"}.get(t.group(3))
            return {"action": what, "label": "", "times": _hours24((int(t.group(1)), int(t.group(2) or 0)), part, False)}
        return {"action": what, "label": "all" if m.group(1) or (m.group(4) and not m.group(2)) else m.group(2)}
    if "list alarm" in s or "my alarms" in s:
        return {"action": "alarm_list"}
    if "list reminder" in s or "my reminders" in s:
        return {"action": "reminder_list"}
    return None


def parse(text, rang=False):
    """An action for the router, or None. `rang`: an alarm went off a moment ago."""
    whole = clean(text)
    if not whole or len(whole) > 120:
        return None
    if not re.search("[\u0621-\u064A]", whole):
        return _english(whole.lower(), rang)
    folded = fold(whole)
    m = _POLITE.match(folded)                                          # cut the same words from both
    lead = len(m.group(0).split()) if m else 0
    orig, tok = whole.split()[lead:], folded.split()[lead:]
    m = _POLITE.search(" " + " ".join(tok)) if tok else None
    if m and m.group(0).strip() and " ".join(tok).endswith(m.group(0).strip()) and len(m.group(0).split()) < len(tok):
        tail = len(m.group(0).split())
        orig, tok = orig[:-tail], tok[:-tail]
    return _arabic(orig, tok, rang) if tok else None


def pick_time(times, day=None, now=None):
    """The next of the times this could mean: 'الساعة خمسة' said at 3 PM is 17:00."""
    now = now or datetime.datetime.now()
    if day or len(times) == 1:
        return times[0] if len(times) == 1 else min(times, key=lambda t: (int(t[:2]) < 6, t))   # tomorrow at 7: morning
    return min(times, key=lambda t: ((int(t[:2]) * 60 + int(t[3:])) - (now.hour * 60 + now.minute) - 1) % 1440)
