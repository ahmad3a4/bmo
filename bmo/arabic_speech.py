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
    (r"^Your photo is up on Instagram", "الصورة نزلت ع الإنستغرام!", "الصورة نزلت في الإنستقرام!"),
    (r"^Instagram logged me out, so the photo isn't up", "الإنستغرام طلّعني من الحساب، فالصورة ما نزلت. حط جلسة جديدة أول.",
     "الإنستقرام طلّعني من الحساب، فالصورة ما نزلت. حط جلسة جديدة أول."),
    (r"photo might still be uploading", "الصورة لسا عم تنرفع، شيّك ع التطبيق بعد دقيقة.",
     "الصورة للحين تنرفع، شيّك على التطبيق بعد دقيقة."),
    (r"^Posting the photo failed", "ما زبط تنزيل الصورة. شوف اللوج.", "ما ضبط تنزيل الصورة. شوف اللوج."),
    (r"^Posting the reel failed", "ما زبط تنزيل الريل. شوف اللوج.", "ما ضبط تنزيل الريل. شوف اللوج."),
    (r"Instagram isn't (?:set up|connected), so I kept the reel", "الإنستغرام مش متصل، فخليت الريل عندي بالملف.",
     "الإنستقرام مو متصل، فخليت الريل عندي في الملف."),
    (r"^Instagram (?:post|story) published", "نزل ع الإنستغرام!", "نزل في الإنستقرام!"),
    (r"^Scan the QR code on my screen to send me messages", "امسحوا الكود اللي على شاشتي وابعتولي رسايل من جوالاتكم!",
     "امسحوا الكود اللي على شاشتي وأرسلوا لي رسايل من جوالاتكم!"),
    (r"phone remote is turned off", "الريموت تبع الجوال مطفي.", "ريموت الجوال مطفي."),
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
                line = line.replace("{%d}" % i, g.strip())
            return line
    return text
