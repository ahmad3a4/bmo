#!/usr/bin/env python3
"""
BMO's ears, voice, TV, Instagram and web page, against pretend ones: a microphone that
plays a script, a TV that remembers what was pressed, and an Instagram page that changes
when it is clicked. No sound, no network and no waiting.

Runs together with test_offline.py, or alone:  myenv/bin/python tests/test_pretend.py
"""
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import wave

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


@contextlib.contextmanager
def swapped(*changes):
    """Put stand-ins in place, (owner, name, value) each, and the real things back after."""
    old = [(o, n, o.get(n) if isinstance(o, dict) else getattr(o, n)) for o, n, _ in changes]

    def put(o, n, v):
        o.__setitem__(n, v) if isinstance(o, dict) else setattr(o, n, v)
    try:
        for change in changes:
            put(*change)
        yield
    finally:
        for change in reversed(old):
            put(*change)


# ── Ears and voice ───────────────────────────────────────────────────────────

class Mic:
    """A sound library whose microphone plays `script`: numbers (how loud), or functions
    to call when their turn comes. After the script, `at_end` is called for every chunk."""

    def __init__(self, script, at_end=None):
        self.script, self.at_end, self.streams = list(script), at_end, 0
        mic = self

        class InputStream:
            read_available = 10 ** 6

            def __init__(self, callback=None, blocksize=0, dtype="float32", **k):
                self.callback, self.blocksize, self.dtype = callback, blocksize or 480, dtype
                mic.streams += 1

            def __enter__(self):
                mic.now = self
                return self

            def __exit__(self, *a):
                return False

            def read(self, n):
                return mic.chunk(n).astype(np.int16), False
        self.InputStream = InputStream

    def chunk(self, n):
        while self.script and callable(self.script[0]):
            self.script.pop(0)()
        if not self.script and self.at_end:
            self.at_end()
        loud = self.script.pop(0) if self.script else 0
        return np.full((n, 1), loud, dtype=np.float32)

    def sleep(self, ms):                    # a recording: the sound arrives while BMO sleeps
        if self.now.callback:
            self.now.callback(self.chunk(self.now.blocksize), self.now.blocksize, None, None)

    def query_devices(self):
        return [{"name": "USB Mic", "max_input_channels": 1}]

    def check_input_settings(self, **k):
        pass

    def stop(self):
        pass


class WakeWord:
    """Hears "hey bmo" in chunks as loud as 1000 x its certainty: 700 is 0.7."""
    def __init__(self):
        self.prediction_buffer, self.resets = {}, 0

    def predict(self, audio):
        self.prediction_buffer = {"hey bmo": [float(np.max(np.abs(audio))) / 1000]}

    def reset(self):
        self.prediction_buffer = {}
        self.resets += 1


class Notes:
    """Any method can be called; it only writes down which."""
    def __init__(self, **has):
        self.__dict__.update(has, did=[])

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: self.did.append((name, *a))


def _bmo(language="english", **has):
    """An agent with everything it needs to listen and talk, and nothing real behind it."""
    from bmo.agent import ARIAAgent
    a = object.__new__(ARIAAgent)
    for event in "ptt_ev recording _stop_recording interrupted _tts_busy _tts_ready _gesture_ev stop_tts".split():
        setattr(a, event, threading.Event())
    a.__dict__.update(
        _language=language, headless=True, state="idle", _root=None, _exiting=False, oww=WakeWord(), states=[],
        _mic_down=False, _mic_named=True, _listen_for_reply=False, _voice=None, _voice_addressed=False,
        _gesture_reply=None, _last_tts_end=0.0, _last_said=[], _spotify_playing=False, _ambient=None,
        _pending_confirm=None, _checkin_pending=False, _tts_q=[], _tts_lock=threading.Lock(), _last_rec_evidence=None,
        voice=Notes(), led=Notes(), sfx=Notes(last_play=0.0), life=Notes(), reels=Notes(busy=False),
        skills=Notes(media=None, games=None), _bmo_faces=Notes(_emotion="idle"),
        convo=types.SimpleNamespace(on=False, max_seconds=15, expired=lambda: False, status=lambda language: "talk to me"))
    a._set_state = lambda state, msg="": (setattr(a, "state", state), a.states.append((state, msg)))[0]
    a.__dict__.update(has)
    return a


@contextlib.contextmanager
def _sound(mic, **settings):
    from bmo.core import devices, listening, speaking
    from bmo.core.shared import CFG
    want = dict(wake_word_model="hey bmo", input_device="usb", input_sample_rate=16000, wake_threshold=0.3,
                wake_threshold_during_tts=0.6, silence_duration=0.3, no_speech_timeout=1.0, max_record_seconds=5, **settings)
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    quick = types.SimpleNamespace(time=time.time, sleep=lambda s: None)
    try:
        with swapped((devices, "sd", mic), (listening, "sd", mic), (speaking, "sd", mic), (listening, "TMP_WAV", path),
                     (listening, "time", quick), *[(CFG, k, v) for k, v in want.items()]):
            yield path
    finally:
        os.remove(path)


def test_hey_bmo_wakes_it():
    a = _bmo()
    with _sound(Mic([0, 5, 200, 250, 450])):                           # 0.2 and 0.25 aren't sure enough, 0.45 is
        assert a._wait_for_trigger() == "WAKE" and a.oww.resets == 2
        assert a.states[0] == ("idle", "Listening for 'hey bmo'...")


def test_hey_bmo_over_its_own_voice_must_be_clear():
    """While BMO talks the same 0.45 isn't enough: it says its own name all the time."""
    a = _bmo(_tts_q=["a long story"])
    a._tts_busy.set()
    with _sound(Mic([450, 500, 450, 700])) as _:
        assert a._wait_for_trigger() == "WAKE"
        assert a._tts_q == [] and a.stop_tts.is_set() and ("stop",) in a.voice.did     # and BMO hushes

    a = _bmo(_tts_q=["a long story"])
    a._tts_busy.set()
    with _sound(Mic([450, 500, 450, 700])):
        assert a._wait_tts() is True and a.interrupted.is_set() and a._tts_q == []
        assert a.states[-1] == ("idle", "Interrupted.") and ("set_emotion", "confused") in a._bmo_faces.did

    a = _bmo()                                                         # nobody interrupts: it waits for the end
    a._tts_busy.set()
    with _sound(Mic([0, 450, a._tts_busy.clear, 0])):
        assert a._wait_tts() is False and not a.interrupted.is_set()


def test_other_ways_to_get_its_attention():
    for wake_word in (WakeWord(), None):                               # with and without a wake word model
        a = _bmo(oww=wake_word, _listen_for_reply=True)                # BMO asked something
        with _sound(Mic([0, 0])):
            assert a._wait_for_trigger() == "REPLY" and not a._listen_for_reply
            a._gesture_trigger = lambda: "WAVE"
            a._gesture_ev.set()
            assert a._wait_for_trigger() == "WAVE"
            a._gesture_ev.clear()
            threading.Timer(0.05, a.ptt_ev.set).start()                # Enter
            assert a._wait_for_trigger() == "PTT" and not a.ptt_ev.is_set()


class Catcher:
    """Conversation mode's speech finder: loud is talking, quiet is the end of it."""
    MIN_VOICED_S = 0.4
    voiced, full_after = 1.2, None

    def __init__(self, rate, silence_s=0, max_s=0):
        self.reset()

    def reset(self):
        self.capturing, self.full, self.voiced_seconds, self.kept = False, False, 0, []

    def feed(self, raw, audio):
        loud = np.max(np.abs(raw)) > 100
        if loud:
            self.kept.append(raw)
            self.voiced_seconds = type(self).voiced
            if len(self.kept) == type(self).full_after:
                self.full = True
                return "done"
            started, self.capturing = not self.capturing, True
            return "start" if started else None
        return "done" if self.capturing else None

    def take(self):
        self.capturing = False
        return np.concatenate(self.kept).reshape(-1, 1) / 1000.0


def test_conversation_mode_records_what_was_said():
    from bmo.core import listening
    a = _bmo()
    a.convo.on = True
    with _sound(Mic([0, 200, 250, 0])) as path, swapped((listening, "SpeechCatcher", Catcher)):
        assert a._wait_for_trigger() == "VOICE" and a._voice[1] == 16000 and not a._voice_addressed
        assert ("listen", "Listening...") in a.states and a.states[0] == ("idle", "talk to me")
        assert a._save_voice() == path and a._voice is None and a._last_rec_evidence == "strong"
        with wave.open(path) as w:
            pcm = np.frombuffer(w.readframes(10 ** 6), dtype=np.int16)
        assert len(pcm) == 2 * 1280 and abs(pcm[0] - 0.2 * 32767) < 2 and abs(pcm[-1] - 0.25 * 32767) < 2

        # "hey bmo" in the middle of the sentence: it keeps recording, and knows it's meant.
        with _sound(Mic([200, 700, 200, 0])):
            assert a._wait_for_trigger() == "VOICE" and a._voice_addressed


def test_conversation_mode_ignores_coughs_songs_and_itself():
    from bmo.core import listening
    press_enter = None
    for why, change, script in (
            ("a cough", lambda a: setattr(Catcher, "voiced", 0.1), [200, 0]),
            ("a song", lambda a: (setattr(Catcher, "full_after", 2), setattr(a, "_spotify_playing", True)), [200, 200]),
            ("its own voice", lambda a: a._tts_busy.set(), [200, 250, 0]),
            ("a reel being made", lambda a: setattr(a.reels, "busy", True), [200, 250, 0]),
            ("a game", lambda a: setattr(a.skills, "games", types.SimpleNamespace(running=True)), [200, 250, 0]),
            ("relax mode", lambda a: setattr(a, "_ambient", types.SimpleNamespace(is_active=lambda: True)), [200, 250, 0])):
        a = _bmo()
        a.convo.on = True
        press_enter = a.ptt_ev.set
        change(a)
        try:
            with _sound(Mic(script, at_end=press_enter)), swapped((listening, "SpeechCatcher", Catcher)):
                assert a._wait_for_trigger() == "PTT" and a._voice is None, why
        finally:
            Catcher.voiced, Catcher.full_after = 1.2, None


def test_conversation_mode_turns_itself_off():
    a = _bmo()
    a.convo.on, a.convo.expired = True, lambda: a.convo.on

    def off(timed_out):
        a.convo.on = False
        return "Nobody talked to me."
    a.convo.turn_off = off
    with _sound(Mic([0], at_end=a.ptt_ev.set)):
        assert a._wait_for_trigger() == "PTT" and a._tts_q == ["Nobody talked to me."]


def test_recording_stops_when_they_stop_talking():
    from bmo.core import listening

    class Ears:
        """Stands in for the speech detector: quiet for 5 chunks after speech ends it."""
        def __init__(self, available):
            self.available, self.heard, self.quiet = available, 0, 0

        def push(self, frame):
            loud = np.max(np.abs(frame)) > 0.05
            self.heard, self.quiet = self.heard + loud, 0 if loud else self.quiet + 1
            return self.quiet >= (5 if self.heard else 30)
        voiced_seconds = property(lambda self: self.heard * 0.03)
        evidence = property(lambda self: "strong" if self.heard else "none")

    def record(script, available=True, **k):
        a = _bmo()
        mic = Mic(script)
        with _sound(mic, silence_threshold=0.006) as path, \
                swapped((listening, "Endpointer", lambda *x, **y: Ears(available))):
            if k.get("ptt"):
                a.recording.set()
                mic.script.append(a.recording.clear)                   # they let go of Enter
            out = a._record(**k)
            if not out:
                return a, None
            assert out == path
            with wave.open(path) as w:
                return a, w.getnframes() / w.getframerate()

    a, seconds = record([0] * 5 + [0.5] * 40 + [0] * 100)
    assert abs(seconds - 50 * 0.03) < 0.04 and a._last_rec_evidence == "strong", seconds
    assert ("play", "wake") in a.sfx.did and a.states == [("listen", "Listening...")]
    a, seconds = record([0] * 100)                                     # nobody says anything
    assert seconds < 1.0 and a._last_rec_evidence == "none"
    a, seconds = record([0.5] * 1000)                                  # somebody never stops
    assert abs(seconds - 5) < 0.04
    a, seconds = record([0] * 5 + [0.5] * 40 + [0] * 100, available=False)     # by loudness alone
    assert abs(seconds - (45 + 10) * 0.03) < 0.1 and a._last_rec_evidence is None, seconds
    a, seconds = record([0.5] * 20, ptt=True)
    assert 0.5 < seconds < 0.7


def test_no_answer_means_no():
    a = _bmo(_pending_confirm=("tv_off",), _checkin_pending=True)
    a._no_speech("REPLY")
    assert a._pending_confirm is None and a._checkin_pending and not a.life.did
    a._no_speech("REPLY")
    assert not a._checkin_pending and not a.life.did
    a._no_speech("REPLY")
    assert a.life.did == [("on_no_reply",)] and a.state == "idle"
    a._no_speech("WAKE")
    assert len(a.life.did) == 1


def test_talking_moves_the_mouth_and_remembers_the_line():
    from bmo.core import speaking
    a, spoken = _bmo(), []

    def say(line, stop, on_start):
        assert a._tts_busy.is_set() and (spoken or a.state == "idle")   # not "speaking" before there is sound
        on_start()
        assert a.state == "speak" and ("set_speaking", True) in a._bmo_faces.did
        spoken.append(line)
    a.voice.say = say
    with _sound(Mic([])), swapped((speaking.LipSync, "PER_SECOND", 5000)):
        a.speak_reply("[HAPPY] Hello Ahmed! LAUGH. Let's play.", False)
        assert ("set_emotion", "happy") in a._bmo_faces.did and a._tts_q == ["Hello Ahmad!", "Let's play."]
        a._tts_worker_iteration()
        assert a.state == "speak" and not a._tts_idle()                # one more to say
        a._tts_worker_iteration()
    assert spoken == a._last_said == ["Hello Ahmad!", "Let's play."]
    assert a._tts_idle() and a.state == "idle" and ("set_emotion", "idle") in a._bmo_faces.did
    assert time.time() - a._last_tts_end < 5
    a._last_tts_end -= 10
    a.enqueue("Something new.")
    with _sound(Mic([])):
        a._tts_worker_iteration()
    assert a._last_said == ["Something new."]                          # conversation mode wants the last reply only


def test_a_voice_that_breaks_does_not_end_the_talking():
    a, tries = _bmo(), []

    class Enough(BaseException):
        pass

    def say(line, stop, on_start):
        tries.append(line)
        if line == "one":
            raise RuntimeError("the speaker is gone")
        raise Enough
    a.voice.say = say
    a._tts_q = ["one", "two"]
    try:
        a._tts_worker()
    except Enough:
        pass
    assert tries == ["one", "two"] and ("set_speaking", False) in a._bmo_faces.did


def test_lip_sync_opens_and_closes():
    from bmo.core.speaking import LipSync
    faces = Notes()
    with swapped((LipSync, "PER_SECOND", 5000)):
        lips = LipSync(faces, "banana is good")
        lips.start()
        lips._thread.join(5)
    assert [v for _, v in faces.did] == [0.9, 0.05, 0.75, 0.05, 0.75, 0.05, 0.0]


# ── The TV ───────────────────────────────────────────────────────────────────

class AndroidTV:
    """An Android TV and the `adb` program that talks to it."""
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self, on=True, volume=5, allowed=True):
        self.on, self.volume, self.allowed, self.linked, self.asleep = on, volume, allowed, False, False
        self.pressed, self.ran, self.connects = [], [], 0

    def run(self, cmd, **k):
        out = lambda text="", err="", code=0: types.SimpleNamespace(stdout=text, stderr=err, returncode=code)
        if cmd[0] != "adb":
            return out(code=1)                                         # no cec-client here
        if cmd[1] == "version":
            return out("Android Debug Bridge")
        if cmd[1] == "connect":
            self.connects += 1
            self.linked = not self.asleep
            return out(f"connected to {cmd[2]}" if self.linked else "failed to connect")
        if cmd[1] == "pair":
            return out("Successfully paired" if cmd[3] == "123456" else "Failed: wrong code")
        if not self.linked or self.asleep:
            return out(err=f"adb: device '{cmd[2]}' not found", code=1)
        if cmd[3] == "get-state":
            return out("device") if self.allowed else out(err="error: device unauthorized.", code=1)
        return out(*self.shell(cmd[4]))

    def shell(self, cmd):
        self.ran.append(cmd)
        if cmd.startswith("input keyevent"):
            self.pressed.append(int(cmd.split()[-1]))
            self.on ^= self.pressed[-1] == 26
        elif "Display Power" in cmd:
            return (f"Display Power: state={'ON' if self.on else 'OFF'}",)
        elif "--get" in cmd:
            return (f"volume is {self.volume} in range 0..25",)
        elif cmd.startswith("media volume"):
            return "", "/system/bin/sh: media: not found", 127
        elif cmd.startswith("cmd audio"):
            self.volume = int(cmd.split()[-1])
        elif cmd == "pm list packages":
            return ("package:com.shahid.tv.player\npackage:com.shahid\npackage:com.other",)
        elif "mCurrentFocus" in cmd:
            return ("mCurrentFocus=Window{youtube}",)
        elif cmd.startswith("am start") and "nothing" in cmd:
            return "Starting: Intent", "Error: Activity not started, unable to resolve Intent", 1
        elif cmd.startswith("monkey") and "netflix" in cmd:
            return "** No activities found to run, monkey aborted.", "", 252
        return ("",)


@contextlib.contextmanager
def _android(tv):
    import bmo.tv as T
    quick = types.SimpleNamespace(sleep=lambda s: None, time=time.time)
    now = type("Now", (), {"__init__": lambda s, target, daemon=None: setattr(s, "start", target)})
    with swapped((T, "subprocess", tv), (T, "time", quick), (T.ADBController, "_is_reachable", lambda s, timeout=2: not tv.asleep),
                 (T.ADBController, "_rediscover", lambda s: False),
                 (T, "threading", types.SimpleNamespace(Lock=threading.Lock, Thread=now))):
        yield T.TVSkill({"tv_type": "adb", "adb_tv_ip": "192.0.2.5"})


def test_android_tv():
    tv = AndroidTV(on=False)
    with _android(tv) as skill:
        assert skill.turn_on() == "TV turned on." and tv.on and skill.turn_on() == "TV turned on." and tv.on
        assert skill.turn_off() == "TV turned off." and not tv.on
        assert skill.turn_off() == "TV is already off." and not tv.on
        tv.pressed.clear()
        assert (skill.volume_up(), skill.volume_down(), skill.mute()) == ("Volume up.", "Volume down.", "TV muted.")
        assert tv.pressed == [24] * 3 + [25] * 3 + [164]
        # This TV has no "media" command, only the newer one: 40% of its 25 steps is 10.
        assert skill.set_volume(40) == "TV volume set to 40 percent." and tv.volume == 10
        tv.pressed.clear()
        assert skill.adb.set_channel(105) == "TV channel 105." and tv.pressed == [8, 7, 12, 66]
        assert skill.adb.go_home() == "TV home screen." and skill.adb.go_back() == "TV back." and tv.pressed[-2:] == [3, 4]
        assert skill.adb.send_key("select") == "Pressed select on TV." and tv.pressed[-1] == 23
        assert skill.launch_app("YouTube") == "Launching YouTube on TV." and "com.google.android.youtube.tv" in tv.ran[-1]
        assert skill.launch_app("Shahid") == "Launching Shahid on TV." and "-p com.shahid " in tv.ran[-1]
        assert skill.launch_app("Netflix") == "Failed to launch Netflix."                  # it isn't installed
        assert "not found" in skill.launch_app("zzz")
        assert "Searching" in skill.search("cats; reboot") and "'vnd.youtube.tv://search?q=cats;+reboot'" in tv.ran[-1]
        # Android's own "Error: …" isn't adb losing the TV: no second try, no new connection.
        tries, links = len(tv.ran), tv.connects
        assert skill.search("nothing") == "Failed to launch YouTube." and (len(tv.ran), tv.connects) == (tries + 1, links)
        assert skill.adb.send_text("it's me") and tv.ran[-1] == "input text 'it'\"'\"'s%sme'"
        assert skill.adb.get_status() == "TV is standby. mCurrentFocus=Window{youtube}"
        from bmo.arabic_speech import arabic_result
        for said in ("Launching Shahid on TV.", "Failed to launch Netflix.", "TV volume set to 40 percent.", skill.adb._lost(),
                     "Instagram story failed. Check the logs."):
            assert any(w in arabic_result(said, "amman") for w in ("تلفزيون", "الإنستغرام")), said
        assert "paired" in skill.adb.pair(4000, "123456") and "wrong code" in skill.adb.pair(4000, "0")
        assert "not supported" in skill.set_channel(5) and "not supported" in skill.set_input("hdmi1")


def test_a_lost_tv_is_never_reported_as_done():
    """adb says "device not found" when the TV dropped off the Wi-Fi. BMO said "TV turned off." anyway."""
    tv = AndroidTV(on=True)
    with _android(tv) as skill:
        assert skill.adb.connected and tv.connects == 1
        tv.linked = False                                              # a short dropout: connect again, once
        assert skill.turn_off() == "TV turned off." and not tv.on and tv.connects == 2
        tv.asleep, tv.pressed = True, []
        for did in (skill.volume_up(), skill.mute(), skill.set_volume(20), skill.adb.go_home(), skill.launch_app("youtube"),
                    skill.adb.set_channel(5), skill.adb.send_key("up"), skill.search("cats"), skill.adb.send_text("hi")):
            assert "Cannot reach TV" in did, did
        assert "may already be off" in skill.turn_off() and "deep sleep" in skill.turn_on() and tv.pressed == []
        assert "Could not reach" in skill.adb.reconnect()
        tv.asleep = False
        assert "Reconnected" in skill.adb.reconnect() and skill.mute() == "TV muted."

    # Lost between asking whether it's on and pressing the button.
    tv = AndroidTV(on=True)
    with _android(tv) as skill:
        shell = tv.shell
        tv.shell = lambda cmd: (setattr(tv, "asleep", True), shell(cmd))[1]
        assert "Cannot reach TV" in skill.turn_off() and tv.on

    # It got the button and fell asleep before it answered: that is off, not lost.
    tv = AndroidTV(on=True)
    with _android(tv) as skill:
        shell = tv.shell

        def falls_asleep(cmd):
            answer = shell(cmd)
            if cmd == "input keyevent 26":
                raise subprocess.TimeoutExpired("adb", 8)
            return answer
        tv.shell = falls_asleep
        assert skill.turn_off() == "TV turned off." and not tv.on and tv.pressed == [26]

    tv = AndroidTV(allowed=False)                                      # the TV still asks "Allow this Pi?"
    with _android(tv) as skill:
        assert "press Allow on the TV" in skill.turn_off() and tv.on


def test_other_kinds_of_tv():
    import bmo.tv as T
    sent = []

    class Web:
        apps = '<app id="12" type="appl">Netflix</app>\n<app id="99">YouTube</app>'
        code, text = 200, "ok"

        def post(self, url, **k):
            sent.append((url.split("/", 3)[-1], k.get("json")))
            return types.SimpleNamespace(status_code=self.code)

        def get(self, url, **k):
            sent.append((url.split("/", 3)[-1], None))
            state = {"components": {"main": {"switch": {"switch": {"value": "on"}}, "audioVolume": {"volume": {"value": 7}}}}}
            return types.SimpleNamespace(text=self.apps if "apps" in url else self.text, json=lambda: state)
    web = Web()
    tv = AndroidTV()
    with swapped((T, "requests", web), (T, "subprocess", tv)):
        roku = T.TVSkill({"tv_type": "roku", "roku_ip": "192.0.2.6"})
        assert roku.mute() == "Roku: mute." and sent[-1][0] == "keypress/VolumeMute"
        assert roku.launch_app("you") == "Launching YouTube on Roku." and sent[-1][0] == "launch/99"
        assert "not found" in roku.launch_app("zzz") and roku.roku.get_apps() == "Roku apps: Netflix, YouTube."
        web.code = 500
        assert "failed" in roku.volume_up() and "failed" in roku.turn_on()
        assert "not configured" in T.TVSkill({"tv_type": "roku"}).turn_on()

        web.code = 200
        samsung = T.TVSkill({"tv_type": "samsung", "smartthings_token": "t", "smartthings_device_id": "d"})
        assert samsung.set_volume(300) == "TV volume set to 100."
        assert sent[-1][1]["commands"][0] == {"component": "main", "capability": "audioVolume", "command": "setVolume",
                                              "arguments": [100]}
        assert samsung.turn_off() == "TV turned off via SmartThings." and samsung.samsung.get_status() == "TV is on, volume 7."
        assert samsung.set_channel(4) == "TV channel set to 4." and samsung.set_input("hdmi1") == "TV input set to hdmi1."
        web.code = 401
        assert samsung.turn_on() == "Error 401" and samsung.mute() == "Error 401"
        assert "not configured" in T.TVSkill({"tv_type": "samsung"}).turn_on()

        http = T.TVSkill({"tv_type": "http", "http_device_base_url": "http://192.0.2.7/", "http_device_endpoints": {"on": "/go"}})
        assert http.turn_on() == "Device response: ok" and sent[-1][0] == "go"

        cec = T.TVSkill({"tv_type": "cec"})                            # not installed
        assert "not available" in cec.turn_on() and "not available" in cec.volume_up()
        cec.cec.available, sent[:] = True, []
        cec.cec._send = sent.append
        assert "turned on" in cec.turn_on() and cec.set_input("HDMI 2") == "TV switched to HDMI 2."
        assert sent == ["on 0", "tx 1F:82:02:00"]


# ── Instagram ────────────────────────────────────────────────────────────────

class Page:
    """A web page with some words and fields on it. Clicking one can change what is there:
    after={"Next": ({"Share"}, {"Next"})} shows Share and takes Next away."""

    def __init__(self, *has, after=None, url="https://www.instagram.com/"):
        self.has, self.after, self.url = set(has), after or {}, url
        self.did, self.typed, self.chooser, self.scripts = [], {}, None, {}
        self.keyboard = types.SimpleNamespace(press=lambda key: self.did.append(("key", key)))

    def find(self, what):
        return next((h for h in sorted(self.has, key=len, reverse=True) if h in what), None)

    def act(self, verb, what, *a):
        it = self.find(what)
        if it is None:
            raise RuntimeError(f"{what} is not on the page")
        self.did.append((verb, it, *a))
        shows, takes = self.after.get(it, ((), ()))
        if callable(shows):
            shows()
        else:
            self.has = (self.has | set(shows)) - set(takes)

    def locator(self, what):
        return Spot(self, what)

    def get_by_text(self, text, exact=False):
        return Spot(self, text)

    def get_by_role(self, role, name):
        return Spot(self, name)

    def goto(self, url, **k):
        self.did.append(("goto", url))

    def wait_for_load_state(self, *a, **k):
        pass

    def wait_for_selector(self, sel, timeout):
        if not self.find(sel):
            raise RuntimeError("timeout")

    def wait_for_url(self, ok, timeout):
        if not ok(self.url):
            raise RuntimeError("timeout")

    def click(self, sel):
        self.act("click", sel)

    def type(self, sel, text, delay=0):
        self.typed[self.find(sel)] = text

    def focus(self, sel):
        pass

    def press(self, sel, key):
        self.did.append(("key", key))

    def on(self, event, answer):
        self.chooser = answer

    def evaluate(self, script):
        from bmo.instagram import page_js
        name = next(n for n, v in vars(page_js).items() if v is script)
        self.did.append(("script", name))
        answer = self.scripts.get(name)
        return answer() if callable(answer) else answer

    def screenshot(self, path):
        self.did.append(("screenshot", os.path.basename(path)))

    def content(self):
        return "<html>the page</html>"


class Spot:
    """Something BMO looks for on the page; it may not be there."""
    def __init__(self, page, what):
        self.page, self.what = page, what
        self.first = self.last = self

    def nth(self, i):
        return self

    def locator(self, more):
        return self

    def is_visible(self, timeout=0):
        return self.page.find(self.what) is not None

    def count(self):
        return int(self.is_visible())

    def text_content(self):
        return "Sorry, your password was incorrect."

    def wait_for(self, **k):
        if not self.is_visible():
            raise RuntimeError("timeout")

    def click(self, **k):
        self.page.act("click", self.what)

    def fill(self, text):
        self.page.act("fill", self.what, text)

    def inner_text(self):
        return "x"

    def press(self, key):
        pass

    def type(self, text):
        pass

    def set_input_files(self, path):
        self.page.act("upload", self.what, os.path.basename(path))

    def get_attribute(self, name):
        self.wait_for()
        return "1,234 Followers, 5 Following"


FILE = "input[type='file']"


@contextlib.contextmanager
def _instagram(page, cookies=("sessionid",)):
    """A poster whose browser shows this page. Gives (poster, a picture, what was saved)."""
    from bmo.instagram import story, web
    quick = types.SimpleNamespace(sleep=lambda s: None, time=time.time)

    class Context:
        def cookies(self): return [{"name": c} for c in cookies]
        def add_cookies(self, c): saved.append("moved cookies")
        def new_page(self): return page
        def close(self): saved.append("closed")
    saved = []
    with tempfile.TemporaryDirectory() as tmp:
        picture = os.path.join(tmp, "card.jpg")
        open(picture, "w").close()
        with swapped((web, "time", quick), (story, "time", quick), (web, "_IG_TMP_DIR", tmp), (story, "IG_TMP_DIR", tmp),
                     (web, "COOKIES_FILE", os.path.join(tmp, "cookies.json"))):
            poster = web.InstagramWebPoster("me", "secret")
            poster.logged_in, poster._page, poster._context = True, page, Context()
            poster._browser = types.SimpleNamespace(new_context=lambda **k: Context(), close=lambda: saved.append("browser closed"))
            yield poster, picture, saved


def test_instagram_story():
    inputs = [{"index": 0, "type": "post", "top": 900}, {"index": 1, "type": "story", "top": 900}]
    page = Page("Not now", FILE, "Next", "Your story", after={"Not now": ((), ("Not now",)), "Next": ((), ("Next",))})
    page.scripts = {"FILE_INPUTS": inputs, "COMPOSER_IS_OPEN": True}
    with _instagram(page) as (poster, picture, _):
        assert poster._post_story_impl(picture) == "Instagram story posted! ✓"
        did = [d for d in page.did if d[0] != "script"]
        assert did == [("goto", poster.IG_URL), ("click", "Not now"), ("upload", FILE, "card.jpg"), ("click", "Next"),
                       ("click", "Your story")], did
        with open(os.path.join(os.path.dirname(picture), "cookies.json")) as f:
            assert json.load(f) == [{"name": "sessionid"}]
        assert "Image not found" in poster._post_story_impl("/nope.jpg")
        poster.logged_in = False
        assert "not connected" in poster._post_story_impl(picture)


def test_instagram_story_through_the_menu():
    """No file input that works: '+', then "Story", then answer the "choose a file" window."""
    chosen = []
    page = Page("New post", "text='Story'", after={
        "text='Story'": (lambda: page.chooser(types.SimpleNamespace(set_files=chosen.append)), ())})
    page.scripts = {"FILE_INPUTS": [], "CLICK_SHARE": "BUTTON"}
    with _instagram(page) as (poster, picture, _):
        assert poster._post_story_impl(picture) == "Instagram story posted! ✓" and chosen == [picture]
        assert ("click", "New post") in page.did and page.did[-1] == ("script", "CLICK_SHARE")
        # An icon without a name: by script, then by its place in the bottom bar.
        page.has.discard("New post")
        page.did.clear()
        assert "posted" in poster._post_story_impl(picture)
        scripts = [d[1] for d in page.did if d[0] == "script"]
        assert scripts.index("CLICK_PLUS") < scripts.index("CLICK_MIDDLE_OF_BOTTOM_BAR")


def test_instagram_story_is_honest_when_it_fails():
    page = Page(FILE)                                                  # the picture goes up, but nothing to share it with
    with _instagram(page) as (poster, picture, _):
        said = poster._post_story_impl(picture)
        assert "couldn't find the share button" in said and page.did[-1] == ("key", "Enter")
        assert not any(w in said.lower() for w in ("✓", "posted", "published"))    # what the scheduler takes for a yes
        assert os.path.exists(os.path.join(os.path.dirname(picture), "ig_share_debug.html"))
        page.has.clear()                                               # nowhere to put the picture at all
        assert poster._post_story_impl(picture) == "Instagram story failed: Could not upload file."
        assert page.did[-1] == ("screenshot", "ig_create_debug.png")


def _desktop_page(shared):
    return Page("Create", after={"Create": ((FILE,), ()), FILE: (("Next",), ()), "Next": (("caption",), ()),
                                 "caption": (("Share",), ()), "Share": ((shared,), ())})


def test_instagram_photo_and_reel():
    from bmo.instagram import web
    for kind, shared, yes in (("photo", "Your post has been shared", "Instagram post published! ✓"),
                              ("reel", "Your reel has been shared", "Instagram reel published! ✓")):
        page = _desktop_page(shared)
        with _instagram(page) as (poster, picture, saved):
            post = getattr(poster, f"_post_{kind}_impl")
            assert post(picture, "Hi #bmo") == yes, (kind, page.did)
            clicks = [d[1] for d in page.did if d[0] == "click"]
            assert clicks == ["Create", "Next", "Next", "caption", "Share"], clicks
            assert ("upload", FILE, "card.jpg") in page.did and ("fill", "caption", "Hi #bmo") in page.did
            assert saved == ["moved cookies", "moved cookies", "closed"]          # logged in as before, and tidied up

            page = _desktop_page("Something went wrong")                          # no "shared" message: don't claim it
            poster._context.new_page = lambda: page
            with swapped((web.InstagramWebPoster, "_wait_until_shared", lambda *a, **k: False)):
                poster._browser.new_context = lambda **k: poster._context
                assert "may still be uploading" in post(picture, "Hi")
            page = _desktop_page(shared)                                          # looking only: nothing is shared
            assert "Share button visible: True" in post(picture, "Hi", True) and ("click", "Share") not in page.did
            for missing, says in (("Create", "Create"), (FILE, "file" if kind == "photo" else "choose the video"),
                                  ("Share", "could not click Share")):
                page = _desktop_page(shared)
                page.has.discard(missing)
                page.after = {k: (tuple(s for s in v[0] if s != missing), v[1]) for k, v in page.after.items()}
                said = post(picture, "Hi")
                assert "failed" in said and says.lower() in said.lower(), (missing, said)


def test_instagram_login():
    page = Page("input[name='username']", "input[type='password']", "Log in", "Allow all cookies",
                url="https://www.instagram.com/accounts/login/")
    page.after = {"Log in": (lambda: (setattr(page, "url", "https://www.instagram.com/"), page.has.clear()), ()),
                  "Allow all cookies": ((), ("Allow all cookies",))}
    with _instagram(page) as (poster, picture, _):
        poster.logged_in = False
        assert poster.login() and poster.logged_in
        assert page.typed == {"input[name='username']": "me", "input[type='password']": "secret"}
        assert ("click", "Allow all cookies") in page.did
        assert poster._is_logged_in() is True
        page.has.add("Use another profile")                            # what Instagram shows when it logged BMO out
        assert poster._is_logged_in() is False
    # A wrong password: still on the login page, after a click, a script and Enter.
    page = Page("input[name='username']", "input[type='password']", "Log in", "[role='alert']",
                url="https://www.instagram.com/accounts/login/")
    with _instagram(page) as (poster, picture, _):
        poster.logged_in = False
        assert not poster.login() and not poster.logged_in
        assert ("script", "CLICK_LOG_IN") in page.did and ("key", "Enter") in page.did
        page.has.clear()
        assert not poster.login()                                      # no form at all


def test_instagram_opens_its_browser_only_when_needed():
    from bmo.instagram import web
    for checked, relogin, asked, says in ((True, None, 0, "did it"), (None, None, 0, "login failed"),
                                          (False, True, 1, "did it"), (False, False, 1, "login failed")):
        with _instagram(Page()) as (poster, picture, saved):
            logins = []
            poster.start = lambda: True
            poster._load_cookies = lambda: True
            poster._is_logged_in = lambda force_goto=True: checked
            poster.login = lambda: logins.append(1) or relogin
            open(web.COOKIES_FILE, "w").close()
            assert says in poster._execute_with_browser(lambda: "did it"), checked
            assert len(logins) == asked and saved == ["browser closed"]
            assert os.path.exists(web.COOKIES_FILE) == (checked is not False)     # a hiccup doesn't cost the login
            if relogin is False:
                poster._execute_with_browser(lambda: "did it")
                assert len(logins) == 1                                # not again for some hours

            def broken():
                raise RuntimeError("the page crashed")
            if checked:
                assert "the page crashed" in poster._execute_with_browser(broken) and saved[-1] == "browser closed"
                assert poster._get_followers_impl() == "N/A"
                poster._page.has.add("meta[name='description']")
                assert poster._get_followers_impl() == "1,234"


def test_instagram_daily_jobs():
    """What BMO says and writes down about a post, by what Instagram answered."""
    from bmo.instagram.scheduler import InstagramScheduler
    s, said, kept = object.__new__(InstagramScheduler), [], []
    s.speak_cb, s.poster = said.append, types.SimpleNamespace()
    s.stats = types.SimpleNamespace(increment_day=lambda: 3, get_day_count=lambda: 3, log=kept.append)
    s.caption_ai = types.SimpleNamespace(generate_caption=lambda theme, post_type, day_count: f"day {day_count}")
    s.card_gen = types.SimpleNamespace(make_post=lambda c, day_count: "post.jpg", make_story=lambda c, day_count: "story.jpg")
    for answer, says in (("Instagram story posted! ✓", "published"),
                         ("Instagram story: I couldn't find the share button, so it's probably not up. Check the app.", "failed")):
        s.poster.post_story = lambda path: answer if path == "story.jpg" else "wrong file"
        assert s._do_story() == answer and says in said[-1], said
    for answer, says in (("Instagram post published! ✓", "published"), ("Instagram post failed: x", "failed")):
        s.poster.post_photo = lambda path, caption: answer if (path, caption) == ("post.jpg", "day 3") else "wrong"
        assert s._do_post() == answer and says in said[-1], said
    assert [k["type"] for k in kept] == ["story", "story", "post", "post"] and kept[-1]["day"] == 3


def test_instagram_login_without_a_browser():
    """The other way in, instagrapi: a saved session, or the password with a 2FA code."""
    from bmo.instagram import scheduler as I
    did = []

    class Client:
        fails = {}

        def __getattr__(self, name):
            def call(*a, **k):
                did.append((name, *a, *k.values()))
                if name in self.fails:
                    raise self.fails[name]
                return "123456" if name == "totp_generate_code" else None
            return call
    with tempfile.TemporaryDirectory() as tmp:
        session = os.path.join(tmp, "s.json")

        def connect(saved=None, fails=None, seed=""):
            did.clear()
            Client.fails = fails or {}
            p = object.__new__(I.InstagramPoster)
            p.username, p.password, p.two_factor_seed, p.logged_in, p.cl = "me", "pw", seed, False, Client()
            if saved is not None:
                with open(session, "w") as f:
                    json.dump(saved, f)
            p._connect()
            return p.logged_in, [d[0] for d in did]
        with swapped((I, "SESSION_FILE", session), (I, "Client", Client)):
            assert connect(seed="ab cd") == (True, ["totp_generate_code", "login", "dump_settings"])
            assert did[0] == ("totp_generate_code", "ABCD") and did[1] == ("login", "me", "pw", "123456")
            assert connect({"sessionid": "a%3Ab"}) == (True, ["login_by_sessionid", "account_info"]) and did[0][1] == "a:b"
            assert connect({"uuids": {}, "device_settings": {"x": 1}})[1] == ["load_settings", "login", "account_info", "dump_settings"]
            # Only a dead session is thrown away, not one that a bad connection kept BMO from checking.
            assert connect({"sessionid": "x"}, {"account_info": OSError("timeout")})[0] is False and os.path.exists(session)
            ok, calls = connect({"sessionid": "x"}, {"account_info": I.LoginRequired("dead")})
            assert ok and calls[-2:] == ["login", "dump_settings"] and not os.path.exists(session)
            assert connect(fails={"login": I.BadPassword("no")})[0] is False


# ── The web page ─────────────────────────────────────────────────────────────

def test_web_page():
    import http.client
    from http.server import ThreadingHTTPServer
    import bmo.app as W
    done = threading.Event()
    did = []
    agent = types.SimpleNamespace(
        state="idle", _spotify_playing=True, enqueue=lambda t: did.append(("say", t)), _bmo_faces=Notes(_emotion="idle"),
        _do_interrupt=lambda: did.append(("hush",)), _run_action=lambda act, text: did.append(("do", act["action"], act.get("lang"))),
        _set_state=lambda *a: None, sfx=types.SimpleNamespace(play=lambda name: done.set()),
        _check_alarm_shortcut=lambda t: "Timer set." if t == "Set a timer for five minutes" else None,
        skills=types.SimpleNamespace(match_intent=lambda t: {"action": "x"} if t == "old phrase" else None,
                                     route=lambda act, original_query: "Did it."),
        ai=types.SimpleNamespace(learn=lambda t: None, ask=lambda t: "<think></think>[HAPPY] Hi! How are you?"),
        remote=types.SimpleNamespace(check=lambda k: k == "key", items=lambda since: [since],
                                     submit=lambda ip, name, text, kind, lang: (text == "hello", f"{name} {lang}")))
    with swapped((W.BMOAPIHandler, "agent", agent), (W, "API_TOKEN", "tok")):
        server = ThreadingHTTPServer(("127.0.0.1", 0), W.BMOAPIHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def ask(method, path, body=None, token="tok"):
            c = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            c.request(method, path, body if isinstance(body, (str, type(None))) else json.dumps(body), {"X-BMO-Token": token})
            r = c.getresponse()
            data = r.read().decode()
            c.close()
            return r.status, data
        try:
            assert ask("GET", "/")[0] == 200 and "<html" in ask("GET", "/")[1].lower()
            assert json.loads(ask("GET", "/api/status")[1]) == {"state": "idle", "spotify_playing": True}
            for path in ("/api/command", "/api/speak"):                # only with the token, and only real requests
                assert ask("POST", path, {"command": "stop", "text": "x"}, token="nope")[0] == 401 and not did
                assert ask("POST", path, "{broken")[0] == 400 and not did
            assert ask("POST", "/api/speak", {"text": "Hello"})[0] == 200 and did.pop() == ("say", "Hello")
            for say, want in (("stop", ("hush",)), ("turn off the tv", ("do", "tv_off", None)), ("طفي التلفزيون", ("do", "tv_off", "ar")),
                              ("Set a timer for five minutes", ("say", "Timer set.")), ("old phrase", ("say", "Did it."))):
                assert ask("POST", "/api/command", {"command": say})[0] == 200 and did == [want], (say, did)
                did.clear()
            done.clear()
            ask("POST", "/api/command", {"command": "how are you today"})
            assert done.wait(5) and did == [("say", "Hi!"), ("say", "How are you?")]
            assert agent._bmo_faces.did == [("set_emotion", "happy")]
            # The phone remote needs the key from the QR code.
            assert ask("GET", "/remote")[0] == 403 and ask("GET", "/remote?k=key")[0] == 200 and ask("GET", "/remote.html")[0] == 404
            assert ask("GET", "/api/remote/feed?k=no")[0] == 403
            assert json.loads(ask("GET", "/api/remote/feed?k=key&since=7")[1])["items"] == [7]
            assert ask("POST", "/api/remote/send", {"k": "no", "text": "hello"})[0] == 403
            assert ask("POST", "/api/remote/send", {"k": "key", "text": "hello", "name": "Sam", "lang": "ar"}) == \
                (200, '{"ok": true, "message": "Sam ar"}')
            assert ask("POST", "/api/remote/send", {"k": "key", "text": "x" * 5000})[0] == 403      # too long to even read
            assert ask("POST", "/nothing")[0] == 404
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    import test_offline
    test_offline.run(globals())
