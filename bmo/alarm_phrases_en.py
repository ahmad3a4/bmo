"""
The English half of alarm_phrases.py: alarms, reminders and timers from plain speech.

    "wake me up at seven thirty tomorrow"      one-time alarm, tomorrow 07:30
    "remind me to drink water in 20 minutes"   reminder
    "set a five minute timer"                  timer
    "five more minutes"                        snooze, when an alarm has just rung

Like the Arabic half, it only answers when it understood every word.
"""
import re

# ── Numbers and "an hour and a half" ─────────────────────────────────────────
_ONES = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())}
_TENS = {w: n * 10 for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_UNIT = {}
for _s, _words in {1: "second seconds sec secs", 60: "minute minutes min mins", 3600: "hour hours hr hrs"}.items():
    for _w in _words.split():
        _UNIT[_w] = _s


def _at(tok, i):
    return tok[i] if 0 <= i < len(tok) else ""


def _number(tok, i):
    """(number, next index) or None: '25', 'five', 'twenty five'."""
    w = _at(tok, i)
    if w.isdigit() and len(w) <= 4:
        return int(w), i + 1
    if w in _ONES:
        return _ONES[w], i + 1
    if w in _TENS:
        one = _ONES.get(_at(tok, i + 1), 0)
        return (_TENS[w] + one, i + 2) if 0 < one < 10 else (_TENS[w], i + 1)
    return None


def _piece(tok, i):
    """One part of a duration as (seconds, its unit, next index), or None."""
    for words, share in ((("half", "an"), 1 / 2), (("half", "a"), 1 / 2), (("a", "half"), 1 / 2), (("half",), 1 / 2),
                         (("a", "quarter", "of", "an"), 1 / 4), (("quarter", "of", "an"), 1 / 4),
                         (("three", "quarters", "of", "an"), 3 / 4)):
        j = i + len(words)
        if tuple(tok[i:j]) == words and _at(tok, j) in _UNIT:
            return share * _UNIT[tok[j]], _UNIT[tok[j]], j + 1
    if tok[i:i + 3] == ["a", "couple", "of"]:
        n, j = 2, i + 3
    elif _at(tok, i) in ("a", "an"):
        n, j = 1, i + 1
    else:
        n, j = _number(tok, i) or (0, i)
        if n and tok[j:j + 3] == ["and", "a", "half"]:                 # "two and a half minutes"
            n, j = n + 0.5, j + 3
    return (n * _UNIT[tok[j]], _UNIT[tok[j]], j + 1) if n and _at(tok, j) in _UNIT else None


def _duration(tok, i):
    """(seconds, next index) or None."""
    total, unit = 0, 0
    while True:
        j = i + 1 if total and _at(tok, i) == "and" else i
        part = _piece(tok, j)
        if part and (not total or part[1] < unit):                     # "1 hour 30 minutes", not "5 minutes 1 hour"
            total, unit, i = total + part[0], part[1], part[2]
        elif total and j > i and tok[j:j + 2] in (["a", "half"], ["a", "quarter"]):    # "an hour and a half"
            total, i = total + unit * (0.5 if tok[j + 1] == "half" else 0.25), j + 2
            break
        else:
            break
    return (int(round(total)), i) if total >= 1 else None


# ── "half past seven", "7:30 pm", "tomorrow morning" ─────────────────────────
_DAYS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
_PARTS = {"morning": "am", "afternoon": "pm", "evening": "pm", "night": "night"}


def _hour(tok, i):
    n = _number(tok[:i + 1], i)
    return n if n and 0 <= n[0] <= 24 else None


def _clock(tok, i, bare):
    """((hour, minute), next index) or None. `bare`: "seven" alone is a time too."""
    if _at(tok, i) == "at":
        i, bare = i + 1, True
    w = _at(tok, i)
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", w)
    if m:
        h, mins, i = int(m.group(1)), int(m.group(2)), i + 1
        return ((h, mins), i) if h <= 24 and mins < 60 else None
    if bare and w in ("noon", "midday", "midnight"):
        return ((0 if w == "midnight" else 12, 0), i + 1)
    # "half past seven", "quarter to eight", "ten past six"
    j = i + 1 if w == "a" and _at(tok, i + 1) == "quarter" else i
    n = {"half": 30, "quarter": 15}.get(_at(tok, j))
    n, j = (n, j + 1) if n else (_number(tok, j) or (None, j))
    if n and _at(tok, j) in ("minutes", "minute"):
        j += 1
    elif n and n % 5:
        n = None                                                       # "seven to eight" isn't 7:53
    if n and n < 60 and _at(tok, j) in ("past", "after", "to") and _hour(tok, j + 1):
        h, end = _hour(tok, j + 1)
        if tok[j] == "to":
            return (((h - 1) % 24 if h > 12 else (h - 1) or 12, 60 - n), end)
        return ((h, n), end)
    n = _hour(tok, i)
    if not n:
        return None
    h, j = n
    if _at(tok, j) == "oclock":
        return ((h, 0), j + 1)
    if not bare and _at(tok, j) not in ("am", "pm"):
        return None
    if _at(tok, j) in ("oh", "o") and 0 < _ONES.get(_at(tok, j + 1), 0) < 10:           # "seven oh five"
        return ((h, _ONES[tok[j + 1]]), j + 2)
    mins = _number(tok, j)
    if mins and 10 <= mins[0] < 60:                                    # "seven thirty"
        return ((h, mins[0]), mins[1])
    return ((h, 0), j)


def hours24(clock, part, wake):
    """The 24-hour times this can mean: one, or two when morning or evening wasn't said.
    The Arabic half uses it too."""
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


def _when(tok, i, bare):
    """Read time words from i on. Returns ({"clock", "part", "day", "daily", "in"}, next index)."""
    w = {"clock": None, "part": None, "day": None, "daily": False, "in": None}
    while i < len(tok):
        j = i + 1 if (tok[i] == "on" and _at(tok, i + 1) in _DAYS) or (bare and tok[i] == "for") else i
        t, nxt = _at(tok, j), _at(tok, j + 1)
        ahead = _duration(tok, j + 1) if t == "in" else _duration(tok, j) if bare else None
        if ahead and not w["in"] and (t == "in" or j > i or tok[ahead[1]:ahead[1] + 2] == ["from", "now"]):
            w["in"], i = ahead
            i += 2 if tok[i:i + 2] == ["from", "now"] else 0
        elif t in ("tomorrow", "today") and not w["day"]:
            w["day"], i = "tomorrow" if t == "tomorrow" else None, j + 1
        elif t in _DAYS and not w["day"]:
            w["day"], i = t, j + 1
        elif t == "daily" or (t in ("every", "each") and nxt == "day"):
            w["daily"], i = True, j + (1 if t == "daily" else 2)
        elif t in ("every", "each") and nxt == "morning" and not w["part"]:
            w["daily"], w["part"], i = True, "am", j + 2
        elif w["part"] is None and t in ("am", "pm") and w["clock"]:
            w["part"], i = t, j + 1
        elif w["part"] is None and t == "tonight":
            w["part"], i = "night", j + 1
        elif w["part"] is None and tok[j:j + 2] in (["in", "the"], ["this", nxt]) and _at(tok, j + 2 - (t == "this")) in _PARTS:
            k = j + 2 - (t == "this")
            w["part"], i = _PARTS[tok[k]], k + 1
        elif w["part"] is None and t == "at" and nxt == "night":
            w["part"], i = "night", j + 2
        elif w["part"] is None and t in _PARTS and _at(tok, j - 1) in _DAYS | {"tomorrow"}:
            w["part"], i = _PARTS[t], j + 1
        elif not w["clock"] and _clock(tok, j, bare):
            w["clock"], i = _clock(tok, j, bare)
            if tok[i - 1] in ("noon", "midday"):
                w["part"] = "noon"
        else:
            break
    return w, i


# ── Whole sentences ──────────────────────────────────────────────────────────
_POLITE = re.compile(r"^(?:(?:hey|hi|ok|okay|so|um|uh|and|bmo|beemo|please|just|now|(?:can|could|would|will)\s+(?:you|u))\s+)+|"
                     r"(?:\s+(?:please|bmo|beemo|thanks|thank\s+you|okay|ok))+$", re.I)
_MAKE = {"set", "create", "make", "add", "put", "start", "begin", "give", "schedule", "need", "want"}
_NAMED = {"called", "named", "labeled", "labelled"}
# A name for an alarm or timer with one of these in it is more than a name: the brain's job.
_NOT_A_NAME = _DAYS | set(_UNIT) | set(_ONES) | set(_TENS) | set(
    "and or then but if when until till before after every each except only weekdays weekday weekends weekend week month "
    "day days tomorrow today tonight not no alarm timer reminder it that this me".split())
_AND_DO = re.compile(r"\b(?:and|then)\s+(?:then\s+)?(?:also\s+)?(?:set|turn|play|remind|wake|tell|open|close|cancel|stop|start|"
                     r"pause|send|show|put|add)\b")


def _name(orig, tok, before=False):
    """The words of a name, without "the" or "my"; None when they are more than that.
    `before`: a name before the word, like "gym alarm", which has no "about" or "for" in it."""
    while tok and tok[0] in ("the", "my", "a", "an"):
        orig, tok = orig[1:], tok[1:]
    if not tok or len(tok) > (3 if before else 6) or any(t in _NOT_A_NAME or t[0].isdigit() for t in tok) or \
            (before and set(tok) & set("a an the my about of with in on at by from like to for".split())):
        return None
    return " ".join(orig)


def _set(w, wake, rang, label):
    """The action for an alarm, from its time words."""
    if not w["clock"] and w["in"] and not (w["day"] or w["daily"] or w["part"]):
        if rang and wake:
            return {"action": "alarm_snooze", "minutes": max(1, round(w["in"] / 60))}
        return {"action": "alarm_set", "in_seconds": w["in"], "label": label or "alarm"}
    if not w["clock"] or w["in"]:
        return None
    act = {"action": "alarm_set", "label": label or "alarm", "times": hours24(w["clock"], w["part"], wake)}
    if w["daily"]:
        act["repeat"] = "daily"
    if w["day"]:
        act["day"] = w["day"]
    return act


def _merge(a, b):
    """Two sets of time words from one sentence, or None if they say two things."""
    if any(a[k] and b[k] for k in a):
        return None
    return {k: a[k] or b[k] for k in a}


def _tail(tok, start):
    """Where the time at the end of a sentence begins: ({...}, index), or None."""
    for i in range(start, len(tok)):
        if tok[i] in {"at", "in", "on", "tomorrow", "today", "tonight", "every", "each", "daily", "this"} | _DAYS:
            w, end = _when(tok, i, bare=False)
            if end == len(tok) and not (w["clock"] and w["in"]):
                return w, i
    return None


def _alarm(orig, tok, wake, rang, label=""):
    """The words after "wake me up" or "set an alarm"."""
    w, i = _when(tok, 0, bare=True)
    if i < len(tok):
        if label or wake or tok[i] not in _NAMED | {"for", "to"}:
            return None
        tail = _tail(tok, i + 1)
        end = tail[1] if tail else len(tok)
        label = _name(orig[i + 1:end], tok[i + 1:end])
        w = _merge(w, tail[0]) if tail else w
        if not label or not w:
            return None
    return _set(w, wake, rang, label)


def _timer(orig, tok, start, at):
    """A sentence with "timer" at index `at`; `start` is after "set a"."""
    label, d = "", _duration(tok, max(0, start - 1)) or _duration(tok, start)          # "set an hour timer"
    if d and d[1] <= at:
        label, i = orig[d[1]:at], at + 1                               # "five minute pasta timer"
        if label:
            label = _name(label, tok[d[1]:at], before=True)
            if not label:
                return None
    else:
        if at > start:                                                 # "a pasta timer for 8 minutes"
            label = _name(orig[start:at], tok[start:at], before=True)
            if not label or tok[0] not in _MAKE:
                return None
        i = at + 1
        d = _duration(tok, i + 1 if _at(tok, i) in ("for", "of") else i)
        if not d:
            return None
        i = d[1]
    if i < len(tok):                                                   # "… for the pasta"
        if label or tok[i] not in _NAMED | {"for"}:
            return None
        label = _name(orig[i + 1:], tok[i + 1:])
        if not label:
            return None
    return {"action": "set_timer", "seconds": d[0], "label": label or "timer"}


def _reminder(orig, tok):
    """The words after "remind me": the time first or last, the rest is what to say."""
    w, i = _when(tok, 0, bare=False)
    if _at(tok, i) not in ("to", "that", "about"):
        return None
    end = len(tok)
    if not (w["clock"] or w["in"]):
        tail = _tail(tok, i + 2)
        w = _merge(w, tail[0]) if tail else None
        end = tail[1] if tail else end
    if not w or end <= i + 1 or not (w["clock"] or w["in"]) or (w["clock"] and w["in"]):
        return None
    text = " ".join(orig[i + 1:end])
    if _AND_DO.search(text.lower()):
        return None
    if w["in"]:
        if w["day"] or w["daily"] or w["part"]:
            return None
        return {"action": "reminder_add", "text": text, "minutes": max(1, round(w["in"] / 60))}
    times = hours24(w["clock"], w["part"], False)
    if w["daily"]:
        return {"action": "alarm_set", "label": text, "repeat": "daily", "times": times}
    act = {"action": "reminder_add", "text": text, "times": times}
    if w["day"]:
        act["day"] = w["day"]
    return act


def _set_something(orig, tok, rang):
    if tok[:2] == ["wake", "me"]:
        i = 3 if _at(tok, 2) == "up" else 2
        return _alarm(orig[i:], tok[i:], True, rang)
    if tok[:2] == ["remind", "me"]:
        return _reminder(orig[2:], tok[2:])
    i = 1 if tok[0] == "i" and _at(tok, 1) in ("need", "want") else 0
    orig, tok, i = orig[i:], tok[i:], 0
    if _at(tok, 0) in _MAKE:
        i = 1
        while _at(tok, i) in ("up", "on", "me", "us"):
            i += 1
    if _at(tok, i) in ("a", "an", "the", "my", "another"):
        i += 1
    i += _at(tok, i) == "new"
    for what in ("timer", "alarm"):
        if what in tok[i:]:
            at = tok.index(what, i)
            if what == "timer":
                return _timer(orig, tok, i, at)
            before, label = tok[i:at], ""
            w, end = _when(before, 0, bare=True)                       # "a 7 am alarm", "a daily alarm"
            if end < len(before):
                label = _name(orig[i + end:at], before[end:], before=True)
                if not label or tok[0] not in _MAKE:
                    return None
            if at + 1 == len(tok):
                return _set(w, False, rang, label)
            act_tok, act_orig = tok[at + 1:], orig[at + 1:]
            if w["daily"] and not w["clock"]:
                act_tok, act_orig = ["daily"] + act_tok, ["daily"] + act_orig
            elif any(w.values()):
                more = act_tok[0] in _NAMED | {"for"} and _name(act_orig[1:], act_tok[1:])
                return _set(w, False, rang, more) if more and not label else None
            return _alarm(act_orig, act_tok, False, rang, label)
    return None


def _count(word):
    n = _number([word], 0) if word else None
    return n[0] if n else 1 if word in ("a", "an") else None


def parse(whole, rang=False):
    """An action for the router, or None. `whole`: the sentence after alarm_phrases.clean()."""
    whole = re.sub(r"(\d)(?=(?:[ap]m|mins?|secs?|hrs?)\b)", r"\1 ", whole, flags=re.I)        # "7am", "5min"
    whole = re.sub(r"\b([ap]) m\b", r"\1m", re.sub(r"\bo clock\b", "oclock", whole, flags=re.I), flags=re.I)
    s = _POLITE.sub("", _POLITE.sub("", whole)).lower()
    if not s:
        return None
    m = re.fullmatch(r"(?:hit\s+)?snooze(?:\s+(?:it|the\s+alarm))?(?:\s+for)?(?:\s+(\w+)\s+(?:more\s+)?min(?:ute)?s?)?", s) or \
        (re.fullmatch(r"(?:give\s+me\s+)?(\w+)\s+more\s+min(?:ute)?s?", s) if rang else None)
    if m:
        n = _count(m.group(1))
        if n or not m.group(1):
            return {"action": "alarm_snooze", "minutes": n}
    if rang and re.fullmatch(r"(?:stop|turn\s+off|shut\s+off)\s+(?:the|my)\s+alarm|i\s?m\s+(?:up|awake)|i\s+am\s+(?:up|awake)", s):
        return {"action": "alarm_stop"}
    if re.fullmatch(r"how\s+(?:much\s+time|long)\s+(?:is\s+)?left(?:\s+on\s+(?:the|my)\s+timers?)?|"
                    r"(?:list\s+|what\s+are\s+)?(?:the\s+|my\s+)?timers", s):
        return {"action": "timer_list"}
    m = re.fullmatch(r"(?:cancel|stop|delete|remove)\s+(all\s+)?(?:the\s+|my\s+)?(.*?)\s*(timer|alarm|reminder)(s?)", s)
    if m:
        what = {"timer": "timer_cancel", "alarm": "alarm_cancel", "reminder": "reminder_cancel"}[m.group(3)]
        w, i = _when(m.group(2).split(), 0, bare=True)
        if w["clock"] and what == "alarm_cancel" and i == len(m.group(2).split()):       # "the 7 am alarm"
            return {"action": what, "label": "", "times": hours24(w["clock"], w["part"], False)}
        return {"action": what, "label": "all" if m.group(1) or (m.group(4) and not m.group(2)) else m.group(2)}
    if "list alarm" in s or "my alarms" in s:
        return {"action": "alarm_list"}
    if "list reminder" in s or "my reminders" in s:
        return {"action": "reminder_list"}
    orig = _POLITE.sub("", _POLITE.sub("", whole)).split()
    return _set_something(orig, [w.lower() for w in orig], rang)
