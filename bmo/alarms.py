#!/usr/bin/env python3
"""
BMO's alarms, reminders and timers, saved to JSON so they survive a restart.
A background thread says each one when it is due.

    alarms.json     {"time": "07:00", "label", "at": "2026-01-31T07:00:00"}   rings once
                    {"time": "07:00", "label", "last_fired": "2026-01-30"}    rings every day
    reminders.json  {"text", "fire_at", "done"}
    timers.json     {"label", "seconds", "ends"}

Every answer comes in English or in spoken Arabic (`lang="ar"`, or an Arabic label).
"""
import datetime
import os
import re
import threading
import time

from bmo.arabic_speech import spoken_clock, spoken_day, spoken_duration
from bmo.paths import (ALARMS_FILE as ALARM_FILE, REMINDERS_FILE as REMIND_FILE, TIMERS_FILE as TIMER_FILE)
from bmo.storage import load_json, save_json
from bmo.log import get_log, once

log = get_log("ALARMS")

# An alarm BMO missed (it was off, or busy starting) still rings this late. After that a daily
# one waits for tomorrow, and for a one-time one BMO says that it was missed.
RING_LATE = datetime.timedelta(minutes=10)
# "Snooze" and "five more minutes" mean the alarm that rang at most this long ago.
SNOOZE_WINDOW_S = 15 * 60
SNOOZE_MINUTES = 10
CHECK_S = 10

_AR = re.compile("[\u0621-\u064A]")
# Labels that say nothing: "alarm at 7" has no name of its own.
_PLAIN = {"", "alarm", "timer", "the", "my", "wake up", "منبه", "المنبه", "تايمر", "مؤقت", "صحيني"}
_ALL = {"all", "every", "everything", "كل", "الكل", "كلها", "كلهم"}


def _load(path):
    return load_json(path, [])


def _save(path, data):
    save_json(path, data)


def to_12h(hhmm):
    """'19:05' -> '7:05 PM' for speaking (alarms are stored as 24-hour 'HH:MM')."""
    try:
        return datetime.datetime.strptime(hhmm, "%H:%M").strftime("%I:%M %p").lstrip("0")
    except ValueError:
        return hhmm


def english_duration(seconds):
    seconds = max(1, int(round(seconds)))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return " and ".join(f"{n} {u}{'s' if n != 1 else ''}" for n, u in ((h, "hour"), (m, "minute"), (s, "second")) if n)


def _name(label):
    """The label if it means something, else ''."""
    label = str(label or "").strip()
    return "" if label.lower() in _PLAIN else label


def _fold(text):
    return re.sub(r"[\u064B-\u0652\u0640]", "", str(text or "").lower()).translate(str.maketrans("أإآىة", "ااايه")).strip()


class AlarmManager:
    def __init__(self, speak_cb, language="english", dialect="saudi", on_ring=None, start=True):
        """speak_cb(text) says a due alarm; on_ring(text) is then called, so the agent
        can listen for "snooze" without its wake word. start=False: no background loop."""
        self.speak_cb = speak_cb
        self.on_ring  = on_ring
        self.arabic   = language == "arabic"
        self.dialect  = dialect
        self._running = True
        self._rang    = None                 # (alarm, time.time()) of the last one that rang
        self._lock    = threading.RLock()    # the files are changed by voice and by the loop
        self._wake    = threading.Event()    # a new timer: don't sleep past its end
        self._announce_missed()              # before the loop, which would say them as if just due
        self._thread  = threading.Thread(target=self._loop, daemon=True)
        if start:
            self._thread.start()

    # ─── Wording ─────────────────────────────────────────────────────────

    def _ar(self, lang=None, *labels):
        """Say this one in Arabic?"""
        return lang == "ar" or self.arabic or any(_AR.search(str(x or "")) for x in labels)

    def _you(self, amman, saudi):
        return amman if self.dialect == "amman" else saudi

    def _when(self, alarm, ar, now=None):
        """'tomorrow at 7:00 AM', 'every day at 7:00 AM'."""
        clock = spoken_clock(alarm["time"], self.dialect) if ar else to_12h(alarm["time"])
        if not alarm.get("at"):
            return f"كل يوم {clock}" if ar else f"every day at {clock}"
        day = datetime.datetime.fromisoformat(alarm["at"]).date()
        today = (now or datetime.datetime.now()).date()
        if ar:
            return f"{spoken_day(day, today, self.dialect)} {clock}"
        ahead = (day - today).days
        return f"{'today' if ahead <= 0 else 'tomorrow' if ahead == 1 else 'on ' + day.strftime('%A')} at {clock}"

    def _describe(self, alarm, ar):
        name = _name(alarm.get("label"))
        when = self._when(alarm, ar)
        return (f"{name}، {when}" if ar else f"{name} {when}") if name else when

    # ─── Alarms ──────────────────────────────────────────────────────────

    def set_alarm(self, time_str="", label="alarm", repeat="once", day=None, at=None, lang=None):
        """time_str: 'HH:MM', 24-hour. repeat: 'once' (the next time it is that o'clock) or
        'daily'. day: 'tomorrow', a number of days ahead, or an English weekday. at: an
        exact datetime instead ("wake me in an hour")."""
        now = datetime.datetime.now()
        ar = self._ar(lang, label)
        if at is None:
            try:
                at = self.moment(time_str, day, now)
            except (TypeError, ValueError):
                return "ما فهمت الوقت. احكيلي الساعة." if ar else f"Invalid time format '{time_str}'. Use HH:MM."
        alarm = {"time": at.strftime("%H:%M"), "label": label or "alarm"}
        if repeat == "daily":
            if self._today_at(alarm["time"], now) <= now:
                alarm["last_fired"] = now.date().isoformat()   # that time has passed today: first ring tomorrow
        else:
            alarm["at"] = at.isoformat(timespec="seconds")
        if lang == "ar":
            alarm["lang"] = "ar"      # it rings in the language it was asked for in
        with self._lock:
            # A new "gym" alarm replaces the old one (a one-time one never the daily one);
            # unnamed ones only at the very same time.
            name = _fold(_name(label))
            alarms = [a for a in _load(ALARM_FILE)
                      if not (_fold(_name(a.get("label"))) == name and bool(a.get("at")) == bool(alarm.get("at"))
                              and (name or (a.get("time"), a.get("at")) == (alarm["time"], alarm.get("at"))))]
            alarms.append(alarm)
            _save(ALARM_FILE, alarms)
        self._wake.set()
        what, name = self._when(alarm, ar, now), _name(label)
        if ar:
            return self._you("حطّيتلك", "حطّيت لك") + f" منبه{' ' + name if name else ''} {what}."
        return f"Alarm set{' for ' + name if name else ''}: {what}."

    def moment(self, time_str, day=None, now=None):
        """The datetime of 'HH:MM' on `day`, or the next time it is that o'clock."""
        now = now or datetime.datetime.now()
        at, ahead = self._today_at(time_str, now), self._days_ahead(day, now)
        if ahead:
            return at + datetime.timedelta(days=ahead)
        if at <= now:
            return at + datetime.timedelta(days=7 if ahead == 0 else 1)
        return at

    @staticmethod
    def _days_ahead(day, now):
        """How many days ahead `day` is; None when no day was said."""
        if day in (None, "", "today"):
            return None
        if isinstance(day, int):
            return day
        day = str(day).strip().lower()
        if day == "tomorrow":
            return 1
        names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        return (names.index(day) - now.weekday()) % 7 if day in names else None

    def list_alarms(self, lang=None):
        alarms = _load(ALARM_FILE)
        ar = self._ar(lang)
        if not alarms:
            return "ما في عندك ولا منبه." if ar else "No alarms set."
        items = [self._describe(a, ar) for a in alarms]
        if ar:
            return ("عندك منبه " if len(items) == 1 else f"عندك {len(items)} منبهات: ") + "، و".join(items) + "."
        return "Alarms: " + ", ".join(items) + "."

    def cancel_alarm(self, label="", times=(), lang=None):
        """By name, by time ('07:00'; two of them when it isn't clear if morning or
        evening), all of them, or, when nothing is said and there is only one, that one."""
        label = str(label or "").strip()
        ar = self._ar(lang, label)
        with self._lock:
            alarms = _load(ALARM_FILE)
            if not alarms:
                return "ما في عندك ولا منبه." if ar else "No alarms set."
            name = _fold(_name(label))
            if times:
                gone = [a for a in alarms if a.get("time") in times]
            elif name in _ALL:
                gone = list(alarms)
            elif name:
                gone = [a for a in alarms if _fold(a.get("label")) == name] or \
                       [a for a in alarms if name in _fold(_name(a.get("label")))]
            else:
                gone = alarms if len(alarms) == 1 else \
                       [a for a in alarms if label and _fold(a.get("label")) == _fold(label)]
                if len(gone) != 1:
                    items = [self._describe(a, ar) for a in alarms]
                    return (f"عندك {len(alarms)} منبهات: {'، و'.join(items)}. أي واحد ألغي؟" if ar else
                            f"You have {len(alarms)} alarms: {', '.join(items)}. Which one should I cancel?")
            if not gone:
                return "ما لقيت هالمنبه." if ar else \
                       f"No alarm {'at that time' if times else 'labelled ' + label} found."
            _save(ALARM_FILE, [a for a in alarms if a not in gone])
        if len(gone) > 1:
            return f"لغيت {len(gone)} منبهات." if ar else f"Cancelled {len(gone)} alarms."
        return (f"لغيت منبه {self._describe(gone[0], ar)}." if ar else
                f"Alarm cancelled: {self._describe(gone[0], ar)}.")

    # ─── Snooze ──────────────────────────────────────────────────────────

    def rang_recently(self):
        return bool(self._rang) and time.time() - self._rang[1] < SNOOZE_WINDOW_S

    def snooze(self, minutes=None, lang=None):
        """Ring the last alarm again in a few minutes."""
        ar = self._ar(lang)
        if not self.rang_recently():
            return "ما في منبه رنّ لحتى أأجله." if ar else "No alarm just rang, so there's nothing to snooze."
        minutes = max(1, min(int(minutes or SNOOZE_MINUTES), 180))
        rang, self._rang = self._rang[0], None
        at = datetime.datetime.now() + datetime.timedelta(minutes=minutes)
        again = {"time": at.strftime("%H:%M"), "label": rang.get("label"), "at": at.isoformat(timespec="seconds")}
        if rang.get("lang"):
            again["lang"] = rang["lang"]
        with self._lock:
            alarms = _load(ALARM_FILE)
            alarms.append(again)
            _save(ALARM_FILE, alarms)
        self._wake.set()
        return (self._you("ماشي، بصحّيك كمان ", "أبشر، بصحّيك بعد ") + spoken_duration(minutes * 60, self.dialect) + "."
                if ar else f"Okay, {english_duration(minutes * 60)} more.")

    def stop_ringing(self, lang=None):
        """"I'm up": nothing to repeat."""
        self._rang = None
        morning = 4 <= datetime.datetime.now().hour < 12
        if self._ar(lang):
            return "صباح الخير!" if morning else "تمام!"
        return "Good morning!" if morning else "Okay!"

    # ─── Reminders ───────────────────────────────────────────────────────

    def add_reminder(self, text, minutes=None, at=None, lang=None):
        now = datetime.datetime.now()
        fire_at = at or now + datetime.timedelta(minutes=int(minutes or 10))
        with self._lock:
            reminders = [r for r in _load(REMIND_FILE) if not r.get("done")]
            reminders.append({"text": text, "fire_at": fire_at.isoformat(), "done": False})
            _save(REMIND_FILE, reminders)
        self._wake.set()
        if self._ar(lang, text):
            when = (f"{spoken_day(fire_at.date(), now.date(), self.dialect)} "
                    f"{spoken_clock(fire_at.strftime('%H:%M'), self.dialect)}" if at else
                    f"بعد {spoken_duration(int(minutes or 10) * 60, self.dialect)}")
            return f"تمام، بذكّرك {when}: {text}."
        when = f"at {to_12h(fire_at.strftime('%H:%M'))}" if at else f"in {english_duration(int(minutes or 10) * 60)}"
        return f"Reminder set: '{text}' {when}."

    def _pending_reminders(self):
        """[(reminder, when)], soonest first."""
        out = []
        for r in _load(REMIND_FILE):
            try:
                if not r.get("done"):
                    out.append((r, datetime.datetime.fromisoformat(r["fire_at"])))
            except (KeyError, TypeError, ValueError) as e:
                once(log, f"Skipping a damaged reminder in {os.path.basename(REMIND_FILE)}: {type(e).__name__}")
        return sorted(out, key=lambda x: x[1])

    def list_reminders(self, lang=None):
        reminders, now = self._pending_reminders(), datetime.datetime.now()
        ar = self._ar(lang)
        if not reminders:
            return "ما في عندك تذكيرات." if ar else "No pending reminders."
        left = [max(60, 60 * round((at - now).total_seconds() / 60)) for _, at in reminders]
        if ar:
            return "بذكّرك: " + "، و".join(f"{r['text']} بعد {spoken_duration(s, self.dialect)}"
                                           for (r, _), s in zip(reminders, left)) + "."
        return "Reminders: " + ", ".join(f"{r['text']} in {english_duration(s)}"
                                         for (r, _), s in zip(reminders, left)) + "."

    def cancel_reminder(self, text="", lang=None):
        ar, want = self._ar(lang, text), _fold(text)
        with self._lock:
            pending = [r for r, _ in self._pending_reminders()]
            if not pending:
                return "ما في عندك تذكيرات." if ar else "No pending reminders."
            if want in _ALL:
                gone = pending
            elif want:
                gone = [r for r in pending if want in _fold(r["text"])]
            else:
                gone = pending if len(pending) == 1 else []
            if not gone:
                return (self.list_reminders(lang) + (" أي واحد ألغي؟" if ar else " Which one should I cancel?"))
            _save(REMIND_FILE, [r for r in pending if r not in gone])
        what = "، و".join(r["text"] for r in gone) if ar else ", ".join(r["text"] for r in gone)
        return f"لغيت التذكير: {what}." if ar else f"Reminder cancelled: {what}."

    # ─── Timers ──────────────────────────────────────────────────────────

    def set_timer(self, seconds, label="timer", lang=None):
        seconds = max(1, int(seconds))
        ends = datetime.datetime.now() + datetime.timedelta(seconds=seconds)
        with self._lock:
            timers = _load(TIMER_FILE)
            timers.append({"label": label or "timer", "seconds": seconds, "ends": ends.isoformat(),
                           **({"lang": "ar"} if lang == "ar" else {})})
            _save(TIMER_FILE, timers)
        self._wake.set()
        name = _name(label)
        if self._ar(lang, label):
            return (self._you("شغّلتلك", "شغّلت لك") + f" تايمر {spoken_duration(seconds, self.dialect)}"
                    + (f" لـ{name}" if name else "") + ".")
        return f"Timer set for {english_duration(seconds)}{', for ' + name if name else ''}. I will notify you."

    def _running_timers(self):
        out = []
        for t in _load(TIMER_FILE):
            try:
                out.append((t, datetime.datetime.fromisoformat(t["ends"])))
            except (KeyError, TypeError, ValueError) as e:
                once(log, f"Skipping a damaged timer in {os.path.basename(TIMER_FILE)}: {type(e).__name__}")
        return sorted(out, key=lambda x: x[1])

    def list_timers(self, lang=None):
        timers, now, ar = self._running_timers(), datetime.datetime.now(), self._ar(lang)
        if not timers:
            return "ما في تايمر شغّال." if ar else "No timers are running."
        items = []
        for t, ends in timers:
            left, name = max(1, (ends - now).total_seconds()), _name(t.get("label"))
            left = 60 * round(left / 60) if left >= 600 else left        # nobody needs seconds here
            if ar:
                items.append(f"{spoken_duration(left, self.dialect)}" + (f" لـ{name}" if name else ""))
            else:
                items.append(english_duration(left) + (f" for {name}" if name else ""))
        return ("ضايل " if self._you(True, False) else "باقي ") + "، و".join(items) + "." if ar else \
               ", ".join(items) + " left."

    def cancel_timer(self, label="", lang=None):
        ar, name = self._ar(lang, label), _fold(_name(label))
        with self._lock:
            timers = [t for t, _ in self._running_timers()]
            if not timers:
                return "ما في تايمر شغّال." if ar else "No timers are running."
            if name in _ALL:
                gone = timers
            elif name:
                gone = [t for t in timers if name in _fold(_name(t.get("label")))]
            else:
                gone = timers if len(timers) == 1 else []
            if not gone:
                return (self.list_timers(lang) + (" أي واحد أوقف؟" if ar else " Which one should I stop?"))
            _save(TIMER_FILE, [t for t in timers if t not in gone])
        if len(gone) > 1:
            return f"وقّفت {len(gone)} تايمرات." if ar else f"Stopped {len(gone)} timers."
        return "وقّفت التايمر." if ar else "Timer stopped."

    # ─── Background loop ─────────────────────────────────────────────────

    @staticmethod
    def _today_at(hhmm, now):
        t = datetime.datetime.strptime(hhmm, "%H:%M")
        return now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)

    def _loop(self):
        while self._running:
            wait = CHECK_S
            try:
                self._wake.clear()
                self.check()
                # A timer should end on the second, not at the next round.
                now = datetime.datetime.now()
                wait = min([CHECK_S] + [max(0.05, (ends - now).total_seconds()) for _, ends in self._running_timers()])
            except Exception:
                # One bad turn must not end all alarms and reminders until a restart.
                log.exception(f"Check failed; trying again in {CHECK_S} seconds.")
            self._wake.wait(wait)

    def _alarm_line(self, alarm):
        name = _name(alarm.get("label"))
        ar = self._ar(alarm.get("lang"), name)
        morning = 4 <= int(alarm["time"][:2]) < 11
        if ar:
            hey = self._you("يلا اصحى!", "يلا قوم!") if morning else "المنبه!"
            return f"{hey} {spoken_clock(alarm['time'], self.dialect)}." + (f" {name}!" if name else "")
        return f"{'Wake up!' if morning else 'Alarm!'} It's {to_12h(alarm['time'])}." + (f" {name}!" if name else "")

    def _missed_line(self, alarm):
        name = _name(alarm.get("label"))
        if self._ar(alarm.get("lang"), name):
            return (f"آسف، كنت طافي وقت منبه{' ' + name if name else ''} {spoken_clock(alarm['time'], self.dialect)}، "
                    "فما رنّيت.")
        return f"Sorry, I was off at {to_12h(alarm['time'])}, so your{' ' + name if name else ''} alarm didn't ring."

    def _timer_line(self, timer):
        name, seconds = _name(timer.get("label")), timer.get("seconds") or 0
        if self._ar(timer.get("lang"), name):
            return "دينغ دينغ! خلص التايمر" + (f" تبع {name}!" if name else
                                              f"، {spoken_duration(seconds, self.dialect)}!" if seconds else "!")
        return f"Ding ding! Your {name + ' ' if name else ''}timer is done!"

    def check(self, now=None):
        """Say every alarm, reminder and timer that is due."""
        now   = now or datetime.datetime.now()
        today = now.date().isoformat()
        rings, due = [], []
        with self._lock:
            alarms, keep, changed = _load(ALARM_FILE), [], False
            for a in alarms:
                keep.append(a)
                try:
                    one_time = bool(a.get("at"))
                    alarm_time = datetime.datetime.fromisoformat(a["at"]) if one_time else self._today_at(a["time"], now)
                except Exception as e:
                    once(log, f"Skipping a damaged alarm in {os.path.basename(ALARM_FILE)}: {type(e).__name__}")
                    continue
                if now < alarm_time or (not one_time and a.get("last_fired") == today):
                    continue
                changed = True
                if one_time:
                    keep.pop()                # it has had its turn
                else:
                    a["last_fired"] = today   # saved, so a restart doesn't ring it again
                if now - alarm_time <= RING_LATE:
                    rings.append(a)
                elif one_time:
                    due.append(self._missed_line(a))
            if changed:
                _save(ALARM_FILE, keep)

            over = [r for r, at in self._pending_reminders() if now >= at]
            if over:
                _save(REMIND_FILE, [r for r in _load(REMIND_FILE) if r not in over and not r.get("done")])
                due += [f"بذكّرك: {r['text']}!" if self._ar(None, r["text"]) else f"Reminder. {r['text']}." for r in over]

            ended = [t for t, ends in self._running_timers() if now >= ends]
            if ended:
                _save(TIMER_FILE, [t for t in _load(TIMER_FILE) if t not in ended])
                due += [self._timer_line(t) for t in ended]
        for line in due:
            self.speak_cb(line)
        for a in rings:
            line = self._alarm_line(a)
            self._rang = (a, time.time())
            self.speak_cb(line)
            if self.on_ring:
                self.on_ring(line)

    def _announce_missed(self):
        """At start-up: reminders and timers that came due while BMO was off."""
        now = datetime.datetime.now()
        lines = []
        with self._lock:
            over = [r for r, at in self._pending_reminders() if now >= at]
            if over:
                _save(REMIND_FILE, [r for r in _load(REMIND_FILE) if r not in over and not r.get("done")])
                lines += [f"تذكير فاتك وأنا طافي: {r['text']}." if self._ar(None, r["text"]) else
                          f"Overdue reminder from before. {r['text']}." for r in over]
            ended = [(t, ends) for t, ends in self._running_timers() if now >= ends]
            if ended:
                gone = [t for t, _ in ended]
                _save(TIMER_FILE, [t for t in _load(TIMER_FILE) if t not in gone])
                for t, ends in ended:
                    late, name = (now - ends).total_seconds(), _name(t.get("label"))
                    if late > 3600:
                        log.info(f"A timer ended {english_duration(late)} ago while BMO was off.")
                        continue
                    late = 60 * max(1, round(late / 60))
                    lines.append(f"التايمر{' تبع ' + name if name else ''} خلص قبل {spoken_duration(late, self.dialect)} وأنا طافي."
                                 if self._ar(t.get("lang"), name) else
                                 f"Your {name + ' ' if name else ''}timer finished {english_duration(late)} ago, while I was off.")
        for line in lines:
            self.speak_cb(line)

    def stop(self):
        self._running = False
        self._wake.set()
