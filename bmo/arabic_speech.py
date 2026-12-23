"""BMO's fixed answers in spoken Arabic (Ammani or Saudi), for actions run
without the brain: the time and date the way people say them, and Spotify's
and the volume's English results.

"1:40 PM" -> "الساعة تنتين إلا تلت الظهر" (Amman) / "الساعة ثنتين إلا ثلث الظهر" (Saudi).
Minutes go to the nearest five, as people say it. Answered by code rather than
the brain: a backup model once said 11:20 at 1:35 when told the right time.
"""
import datetime
import re

_HOURS = {
    "amman": ["طنعش", "وحدة", "تنتين", "تلاتة", "أربعة", "خمسة", "ستة", "سبعة", "تمانية", "تسعة", "عشرة", "حدعش"],
    "saudi": ["ثنعش", "وحدة", "ثنتين", "ثلاث", "أربع", "خمس", "ست", "سبع", "ثمان", "تسع", "عشر", "إحدعش"],
}
# Minutes (nearest 5) -> (words, counts toward the next hour?)
_MINUTES = {
    "amman": {0: ("", False), 5: ("وخمسة", False), 10: ("وعشرة", False), 15: ("وربع", False),
              20: ("وتلت", False), 25: ("ونص إلا خمسة", False), 30: ("ونص", False),
              35: ("ونص وخمسة", False), 40: ("إلا تلت", True), 45: ("إلا ربع", True),
              50: ("إلا عشرة", True), 55: ("إلا خمسة", True)},
    "saudi": {0: ("", False), 5: ("وخمس", False), 10: ("وعشر", False), 15: ("وربع", False),
              20: ("وثلث", False), 25: ("ونص إلا خمس", False), 30: ("ونص", False),
              35: ("ونص وخمس", False), 40: ("إلا ثلث", True), 45: ("إلا ربع", True),
              50: ("إلا عشر", True), 55: ("إلا خمس", True)},
}
_DAYS = ["الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
_MONTHS = {  # Jordan uses the Levantine names, Saudi the international ones
    "amman": ["كانون الثاني", "شباط", "آذار", "نيسان", "أيار", "حزيران",
              "تموز", "آب", "أيلول", "تشرين الأول", "تشرين الثاني", "كانون الأول"],
    "saudi": ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
              "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"],
}


def _part_of_day(hour24):
    if 5 <= hour24 < 12:
        return "الصبح"
    if 12 <= hour24 < 15:
        return "الظهر"
    if 15 <= hour24 < 18:
        return "العصر"
    if 18 <= hour24 < 22:
        return "المسا"
    return "بالليل"


def spoken_time(now=None, dialect="saudi"):
    d = dialect if dialect in _HOURS else "saudi"
    now = now or datetime.datetime.now()
    total = now.hour * 60 + now.minute
    total = (total + 2) // 5 * 5          # nearest five minutes
    hour24, minute = divmod(total % (24 * 60), 60)
    words, next_hour = _MINUTES[d][minute]
    said_hour24 = (hour24 + 1) % 24 if next_hour else hour24
    hour = _HOURS[d][said_hour24 % 12]
    return " ".join(w for w in ("الساعة", hour, words, _part_of_day(hour24)) if w)


def spoken_clock(hhmm, dialect="saudi"):
    """'19:05' -> 'الساعة سبعة وخمسة المسا', to the minute (an alarm's time must be exact)."""
    d = dialect if dialect in _HOURS else "saudi"
    try:
        t = datetime.datetime.strptime(hhmm, "%H:%M")
    except (TypeError, ValueError):
        return str(hhmm)
    if t.minute % 5 == 0:
        return spoken_time(t, d)
    return f"الساعة {_HOURS[d][t.hour % 12]} و{_count(t.minute, 'minute', d)} {_part_of_day(t.hour)}"


# "3 دقايق": 1 and 2 have their own words, 3-10 take the plural, 11 and up the singular.
_UNITS = {"hour": ("ساعة", "ساعتين", "ساعات"), "minute": ("دقيقة", "دقيقتين", "دقايق"),
          "second": ("ثانية", "ثانيتين", "ثواني")}
_FEW = {"amman": ["تلات", "أربع", "خمس", "ست", "سبع", "تمن", "تسع", "عشر"],
        "saudi": ["ثلاث", "أربع", "خمس", "ست", "سبع", "ثمان", "تسع", "عشر"]}


def _count(n, unit, dialect="saudi"):
    one, two, few = _UNITS[unit]
    if n == 1:
        return one
    if n == 2:
        return two
    if 3 <= n <= 10:
        return f"{_FEW[dialect if dialect in _FEW else 'saudi'][n - 3]} {few}"
    return f"{n} {one}"


def spoken_duration(seconds, dialect="saudi"):
    """5400 -> 'ساعة ونص', 600 -> 'عشر دقايق', the way people say it."""
    third = "تلت" if dialect == "amman" else "ثلث"
    seconds = max(1, int(round(seconds)))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    part = {15: "ربع", 20: third, 30: "نص"}.get(m) if not s else None
    if part:
        return f"{_count(h, 'hour', dialect)} و{part}" if h else f"{part} ساعة"
    words = [_count(n, u, dialect) for n, u in ((h, "hour"), (m, "minute"), (s, "second")) if n]
    return " و".join(words)


def spoken_day(day, today, dialect="saudi"):
    """'اليوم', 'بكرا', or 'يوم الخميس' for a date in the coming week."""
    ahead = (day - today).days
    if ahead <= 0:
        return "اليوم"
    if ahead == 1:
        return "بكرا" if dialect == "amman" else "بكرة"
    return f"يوم {_DAYS[day.weekday()]}"


def spoken_past_day(day, today, dialect="saudi"):
    """'اليوم', 'مبارح', 'يوم الخميس', or 'قبل 9 يوم' for a date gone by."""
    ago = (today - day).days
    if ago <= 0:
        return "اليوم"
    if ago == 1:
        return "مبارح" if dialect == "amman" else "أمس"
    if ago < 7:
        return f"يوم {_DAYS[day.weekday()]}"
    return "قبل أسبوع" if ago == 7 else f"قبل {ago} {'أيام' if ago <= 10 else 'يوم'}"


def spoken_date(now=None, dialect="saudi"):
    d = dialect if dialect in _MONTHS else "saudi"
    now = now or datetime.datetime.now()
    return f"اليوم {_DAYS[now.weekday()]}، {now.day} {_MONTHS[d][now.month - 1]} {now.year}"


# Selfie countdown, vowelled for BMO's own Piper voice, which renders it ahead of time.
SELFIE_LINES = {
    "amman": ("وَقْتْ السِّيلْفِي! اطَّلَّعْ عَلَى كَامِيرَتِي!",
              ["خَمْسِة!", "أَرْبْعَة!", "تْلَاتِة!", "تِنْتِينْ!", "وَحْدِة!"]),
    "saudi": ("وَقْتْ السِّيلْفِي! شُوفْ كَامِيرَتِي!",
              ["خَمْسَة!", "أَرْبَعَة!", "ثَلَاثَة!", "ثِنْتِينْ!", "وَحْدَة!"]),
}

# English action results -> Arabic. Each: (pattern, amman, saudi); {1}, {2} are groups.
_RESULTS = [
    # Conversation mode (bmo/conversation.py)
    (r"^Conversation mode is on", "تمام! شغّلت وضع المحادثة. احكي معي عادي من غير ما تحكي هاي بيمو، "
     "ولما تخلص احكيلي طفّي وضع المحادثة.",
     "تمام! شغّلت وضع المحادثة. كلمني عادي بدون ما تقول هاي بيمو، وإذا خلصت قول لي طفّ وضع المحادثة."),
    (r"^Conversation mode is already on", "وضع المحادثة شغّال أصلاً، احكي معي!", "وضع المحادثة شغّال من قبل، كلمني!"),
    (r"^Conversation mode is off", "طفّيت وضع المحادثة. احكي هاي بيمو لما تحتاجني.",
     "طفّيت وضع المحادثة. قول هاي بيمو إذا احتجتني."),
    (r"^Conversation mode is already off", "وضع المحادثة مطفي أصلاً.", "وضع المحادثة مطفي من قبل."),
    (r"^Nobody talked to me for a while, so conversation mode is off",
     "ما حدا حكى معي من فترة، فطفّيت وضع المحادثة. احكي هاي بيمو لما تحتاجني.",
     "محد كلمني من فترة، فطفّيت وضع المحادثة. قول هاي بيمو إذا احتجتني."),
    (r"can't do conversation mode", "ما بقدر أشغّل وضع المحادثة: كاشف الصوت مش منزّل.",
     "ما أقدر أشغّل وضع المحادثة: كاشف الصوت مو منزّل."),
    # TV
    (r"^TV turned on", "ضوّيت التلفزيون.", "شغّلت التلفزيون."),
    (r"^TV is already off", "التلفزيون طافي أصلاً.", "التلفزيون طافي من قبل."),
    (r"^(?:TV turned off|TV standby)", "طفّيت التلفزيون.", "طفّيت التلفزيون."),
    (r"^TV unmuted", "رجّعت صوت التلفزيون.", "رجّعت صوت التلفزيون."),
    (r"^TV muted", "سكّرت صوت التلفزيون.", "كتمت صوت التلفزيون."),
    (r"^(?:TV )?volume up", "علّيت صوت التلفزيون.", "رفعت صوت التلفزيون."),
    (r"^(?:TV )?volume down", "وطّيت صوت التلفزيون.", "نزّلت صوت التلفزيون."),
    (r"press Allow on the TV", "التلفزيون بيسألك إذا بتسمحلي: اضغط Allow على الشاشة وعلّم على Always allow.",
     "التلفزيون يسألك إذا تسمح لي: اضغط Allow على الشاشة واختر Always allow."),
    (r"TV is unreachable — it may already be off", "التلفزيون مش راد، يمكن طافي أصلاً.",
     "التلفزيون ما يرد، يمكن طافي أصلاً."),
    (r"TV is unreachable — it may be in deep sleep", "التلفزيون مش راد، شكله نايم نومة عميقة. ضوّيه بالريموت أول مرة.",
     "التلفزيون ما يرد، شكله نايم نومة عميقة. شغّله بالريموت أول مرة."),
    (r"(?:Cannot|Could not) reach TV", "مش قادر أوصل للتلفزيون. تأكد إنه شغّال وعلى نفس الواي فاي.",
     "ما قدرت أوصل للتلفزيون. تأكد إنه شغّال وعلى نفس الواي فاي."),
    (r"^Launching (.+) on TV", "فتحت {1} ع التلفزيون.", "فتحت {1} على التلفزيون."),
    (r"^Failed to launch (.+?)\.?$", "ما زبط معي أفتح {1} ع التلفزيون.", "ما ضبط معي أفتح {1} على التلفزيون."),
    (r"^TV volume set to (\d+)", "حطيت صوت التلفزيون على {1}.", "حطيت صوت التلفزيون على {1}."),
    (r"^Reconnected to TV", "رجعت اتصلت بالتلفزيون.", "رجعت اتصلت بالتلفزيون."),
    (r"Now playing (.+) by (.+?)\.?$", "شغّلتلك {1} لـ{2}.", "شغّلت لك {1} لـ{2}."),
    (r"No track found for '(.+)' on Spotify\.?", "ما لقيت {1} على سبوتيفاي.", "ما لقيت {1} في سبوتيفاي."),
    (r"No active Spotify device", "سبوتيفاي مش مفتوح على ولا جهاز. افتحه على جوالك وارجع اطلب.",
     "سبوتيفاي مو مفتوح على أي جهاز. افتحه في جوالك وارجع اطلب."),
    (r"Spotify (?:is )?not (?:connected|configured)", "سبوتيفاي مش متصل.", "سبوتيفاي مو متصل."),
    (r"Playback paused", "وقّفتها.", "وقّفتها."),
    (r"Playback resumed", "رجّعتلك ياها.", "رجّعتها لك."),
    (r"Skipped to next track", "اللي بعدها.", "اللي بعدها."),
    (r"Going to previous track", "رجعت للي قبلها.", "رجعت للي قبلها."),
    (r"(?:System|Spotify) volume set to (\d+)", "حطّيت الصوت على {1}.", "خلّيت الصوت على {1}."),
    (r"That's selfie number (\d+)", "تِك! صوّرتك. هاي السيلفي رقم {1} بالألبوم!",
     "تِك! صوّرتك. هذي السيلفي رقم {1} في الألبوم!"),
    (r"don't have a camera", "ما في كاميرا موصولة فيّ هلأ.", "ما فيه كاميرا موصولة فيني الحين."),
    (r"camera is busy", "كاميرتي مشغولة، جرّب بعد ثانية.", "كاميرتي مشغولة، جرّب بعد ثانية."),
    (r"camera (?:eye )?(?:wouldn't open|hiccuped|didn't cooperate)", "كاميرتي ما زبطت، جرّب كمان مرة.",
     "كاميرتي ما ضبطت، جرّب مرة ثانية."),
    (r"^Posting your reel now", "عم بنزّل الريل هلأ! بحكيلك لما ينزل.", "جالس أنزّل الريل الحين! أقولك إذا نزل."),
    (r"^Your reel is up on Instagram", "الريل نزل ع الإنستغرام!", "الريل نزل في الإنستقرام!"),
    (r"reel might still be uploading", "الريل لسا عم ينرفع، شيّك ع التطبيق بعد دقيقة.",
     "الريل للحين ينرفع، شيّك على التطبيق بعد دقيقة."),
    (r"^Instagram logged me out, so the reel isn't up",
     "الإنستغرام طلّعني من الحساب، فالريل ما نزل. حط جلسة إنستغرام جديدة، وبعدين احكيلي انشر آخر ريل.",
     "الإنستقرام طلّعني من الحساب، فالريل ما نزل. حط جلسة إنستقرام جديدة، وبعدين قول لي انشر آخر ريل."),
    (r"^Posting it now! I'll tell you when it's up", "عم بنزّلها هلأ! بحكيلك لما تنزل.", "جالس أنزّلها الحين! أقولك إذا نزلت."),
    (r"^I'm still busy with another Instagram job", "لسا عم بخلّص شغلة ع الإنستغرام. إنت اللي بعدها!",
     "للحين أخلّص شغلة في الإنستقرام. دورك بعدها!"),
    (r"^I'm busy with Instagram right now", "مشغول بالإنستغرام هلأ. اسألني كمان دقيقة.",
     "مشغول بالإنستقرام الحين. اسألني بعد دقيقة."),
    (r"^Instagram didn't answer", "الإنستغرام ما رد. شوف اللوج.", "الإنستقرام ما رد. شوف اللوج."),
    (r"^The Instagram account has (.+?) followers", "حساب الإنستغرام عنده {1} متابع.", "حساب الإنستقرام عنده {1} متابع."),
    (r"^I can't read Instagram comments", "ما بأدر أقرا كومنتات الإنستغرام بطريقة الدخول هاي، آسف.",
     "ما أقدر أقرأ تعليقات الإنستقرام بطريقة الدخول هذي، آسف."),
    (r"^Your photo is up on Instagram", "الصورة نزلت ع الإنستغرام!", "الصورة نزلت في الإنستقرام!"),
    (r"^Instagram logged me out, so the photo isn't up", "الإنستغرام طلّعني من الحساب، فالصورة ما نزلت. حط جلسة جديدة أول.",
     "الإنستقرام طلّعني من الحساب، فالصورة ما نزلت. حط جلسة جديدة أول."),
    (r"photo might still be uploading", "الصورة لسا عم تنرفع، شيّك ع التطبيق بعد دقيقة.",
     "الصورة للحين تنرفع، شيّك على التطبيق بعد دقيقة."),
    (r"^Posting the photo failed", "ما زبط تنزيل الصورة. شوف اللوج.", "ما ضبط تنزيل الصورة. شوف اللوج."),
    (r"^Posting the reel failed", "ما زبط تنزيل الريل. شوف اللوج.", "ما ضبط تنزيل الريل. شوف اللوج."),
    (r"Instagram isn't (?:set up|connected), so I kept the reel", "الإنستغرام مش متصل، فخليت الريل عندي بالملف.",
     "الإنستقرام مو متصل، فخليت الريل عندي في الملف."),
    (r"^Instagram (?:post|story) failed", "ما زبط التنزيل ع الإنستغرام. شوف اللوج.",
     "ما ضبط التنزيل في الإنستقرام. شوف اللوج."),
    (r"^Instagram (?:post|story) published", "نزل ع الإنستغرام!", "نزل في الإنستقرام!"),
    (r"^Scan the QR code on my screen to send me messages", "امسحوا الكود اللي على شاشتي وابعتولي رسايل من جوالاتكم!",
     "امسحوا الكود اللي على شاشتي وأرسلوا لي رسايل من جوالاتكم!"),
    (r"phone remote is turned off", "الريموت تبع الجوال مطفي.", "ريموت الجوال مطفي."),
    # Voice and face ID ("{1+}" is a list of names)
    (r"^Got it, refined your voice profile, (.+?)!", "تمام يا {1}، صرت أعرف صوتك أحسن!", "تمام يا {1}، صرت أعرف صوتك أحسن!"),
    (r"^Nice to meet you, (.+?)! I'll remember your voice", "تشرفنا يا {1}! حفظت صوتك.", "تشرفنا يا {1}! حفظت صوتك."),
    (r"^Voice recognition isn't set up", "تمييز الأصوات مش مركّب عندي.", "تمييز الأصوات مو مركّب عندي."),
    (r"^Couldn't process that recording", "ما زبط معي التسجيل، احكيها كمان مرة.", "ما ضبط معي التسجيل، قولها مرة ثانية."),
    (r"^That was too short or quiet for me to learn your voice",
     "كان صوتك قصير أو واطي وما لحقت أتعلمه. احكيها كمان مرة بجملة أطول.",
     "كان صوتك قصير أو واطي وما لحقت أتعلمه. قولها مرة ثانية بجملة أطول."),
    (r"^I've forgotten (.+?)'s voice", "نسيت صوت {1}.", "نسيت صوت {1}."),
    (r"^I don't have a voice profile for (.+?)\.?$", "ما بعرف صوت {1} أصلاً.", "ما أعرف صوت {1} أصلاً."),
    (r"^I don't recognize anyone's voice yet", "لسا ما بعرف صوت حدا. احكي: احفظ صوتي باسم، وبعدها اسمك!",
     "للحين ما أعرف صوت أحد. قول: احفظ صوتي باسم، وبعدها اسمك!"),
    (r"^I know these voices: (.+?)\.?$", "بعرف صوت {1+}.", "أعرف صوت {1+}."),
    (r"^Face ID isn't set up", "تمييز الوجوه مش مركّب عندي.", "تمييز الوجوه مو مركّب عندي."),
    (r"^I couldn't get a clear look at your face, (.+?)\. ", "ما شفت وجهك منيح يا {1}. جرّب بضو أحسن؟",
     "ما شفت وجهك زين يا {1}. جرّب بإضاءة أحسن؟"),
    (r"^Got it! I'll remember what (.+?) looks like", "تمام! حفظت وجه {1}.", "تمام! حفظت وجه {1}."),
    (r"^I don't know anyone named (.+?) by face", "ما بعرف وجه {1} أصلاً.", "ما أعرف وجه {1} أصلاً."),
    (r"^Okay, I've forgotten what (.+?) looks like", "تمام، نسيت وجه {1}.", "تمام، نسيت وجه {1}."),
    (r"^I don't recognize anyone by face yet", "لسا ما بعرف وجه حدا.", "للحين ما أعرف وجه أحد."),
    (r"^I recognize these faces: (.+?)\.?$", "بعرف وجه {1+}.", "أعرف وجه {1+}."),
    (r"^Alarms are not available", "المنبهات مش شغّالة عندي هلأ.", "المنبهات مو شغّالة عندي الحين."),
    (r"brain couldn't process it|roast circuits", "عقلي علّق شوي، جرّب كمان مرة.", "مخي علّق شوي، جرّب مرة ثانية."),
    (r"^(?:Could not|Spotify error|Volume error|Error)", "ما زبطت معي، جرّب كمان مرة.", "ما ضبطت معي، جرّب مرة ثانية."),
]


def arabic_result(text, dialect="saudi"):
    """Arabic for a known English action result; other text comes back unchanged."""
    for pattern, amman, saudi in _RESULTS:
        m = re.search(pattern, text or "", re.I)
        if m:
            line = amman if dialect == "amman" else saudi
            for i, g in enumerate(m.groups(), 1):
                line = line.replace("{%d}" % i, g.strip()).replace("{%d+}" % i, " و".join(g.strip().split(", ")))
            return line
    return text
