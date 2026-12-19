#!/usr/bin/env python3
"""
Fast checks that need no internet, mic or screen.

    myenv/bin/python tests/test_offline.py

(Plain asserts; also runs under pytest if you install it.)
"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import bmo.brain as brain                                              # noqa: E402
from bmo.skills.registry import INTENT_REGISTRY                        # noqa: E402
from bmo.skills.notes import NotesSkill                                # noqa: E402
from bmo.skills.tools import (match_fast, to_action, STOP_TALKING,     # noqa: E402
                              YES, NO, build_tools)


class _Router:
    class ha:
        enabled = False
    self_coder = None


def phrase_table(text):
    low = text.lower()
    for _name, builder in INTENT_REGISTRY:
        r = builder(_Router, low, text)
        if r is not None:
            return r["action"]
    return None


def _cases():
    with open(os.path.join(ROOT, "tests", "commands.json")) as f:
        return json.load(f)["cases"]


# ── The offline phrase table ─────────────────────────────────────────────────

def test_chat_sentences_trigger_nothing_offline():
    """Every 'just chat' sentence in the corpus stays chat without the brain too."""
    bad = {}
    for c in _cases():
        if c.get("expect") == [None]:
            hit = phrase_table(c["say"]) or (match_fast(c["say"]) or {}).get("action")
            if hit:
                bad[c["say"]] = hit
    assert not bad, bad


def test_phrase_table_still_handles_commands():
    expect = {
        "play bohemian rhapsody on spotify": "play_spotify",
        "next song": "next_track",
        "skip": "next_track",
        "previous song": "previous_track",
        "what's the date today": "get_date",
        "what day is it": "get_date",
        "turn on the tv": "tv_on",
        "shut down": "shutdown_system",
        "turn yourself off": "shutdown_system",
        "post a story about cats": "ig_story",
        "post on instagram": "ig_post",
        "remember to buy milk": "note_add",
        "add a note that the wifi password is on the fridge": "note_add",
        "show me a meme": "show_meme",
        "cat memes": "show_meme",
        "set volume to 40": "set_volume",
        "start relax mode": "start_ambient",
        "what's the news today": "get_news",
        "i'm so bored": "bored_activity",
        "let's play games": "launch_games",
        "what do you see": "vision_describe",
        "roast me": "vision_roast",
        "set a timer for 30 seconds": "set_timer",
    }
    wrong = {t: (phrase_table(t), a) for t, a in expect.items() if phrase_table(t) != a}
    assert not wrong, wrong


def test_turn_off_the_music_does_not_power_off():
    assert phrase_table("Turn off the music") != "shutdown_system"


# ── Instant phrases and "stop" ───────────────────────────────────────────────

def test_fast_phrases():
    yes = {"pause": "pause_spotify", "BMO, next song please": "next_track", "skip it": "next_track",
           "what time is it?": "get_time", "Roast me!": "vision_roast", "take a selfie": "take_selfie",
           "volume 30": "set_volume", "set the volume to 80 percent": "set_volume",
           "stop the music": "pause_spotify", "resume": "resume_spotify"}
    for text, act in yes.items():
        got = (match_fast(text) or {}).get("action")
        assert got == act, (text, got)
    for text in ["I have an exam next week", "stop", "what time is it in Tokyo",
                 "can you skip the small talk", "pause for a second and think about it"]:
        assert match_fast(text) is None, text


def test_stop_talking_only_alone():
    for t in ["stop", "Stop.", "BMO stop", "shut up", "be quiet please", "that's enough", "اسكت"]:
        assert STOP_TALKING.match(t), t
    for t in ["How do I stop procrastinating?", "stop the music", "I can't stop laughing",
              "don't stop believing"]:
        assert not STOP_TALKING.match(t), t


def test_yes_no():
    for t in ["yes", "Yeah do it", "sure", "okay", "نعم", "ايه", "أكيد"]:
        assert YES.match(t), t
    for t in ["no", "nope", "never mind", "لا", "wait"]:
        assert NO.match(t), t
    assert not YES.match("no way")


# ── Tool calls become router actions ─────────────────────────────────────────

def test_to_action():
    assert to_action("music", {"action": "play", "query": "lofi"}) == {"action": "play_spotify", "query": "lofi"}
    assert to_action("music", {"action": "play"}) == {"action": "resume_spotify"}
    assert to_action("tv", {"action": "set_volume", "value": "20"}) == {"action": "tv_set_volume", "level": 20}
    assert isinstance(to_action("tv", {"action": "set_volume"}), str)
    assert to_action("timers", {"action": "alarm", "time": "7:00", "text": "wake up"}) == \
        {"action": "alarm_set", "time": "07:00", "label": "wake up"}
    assert isinstance(to_action("timers", {"action": "alarm", "time": "7am"}), str)
    assert to_action("timers", {"action": "reminder", "text": "call mom", "minutes": 20}) == \
        {"action": "reminder_add", "text": "call mom", "minutes": 20}
    assert to_action("bmo", {"action": "power_off"}) == {"action": "shutdown_system"}
    assert to_action("pc", {"action": "open_app", "value": "discord"}) == {"action": "pc_launch_app", "app": "discord"}
    assert isinstance(to_action("tv", {"action": "explode"}), str)


def test_tool_actions_all_exist_in_router():
    """Every action a tool can produce has a handler in SkillsRouter."""
    import re
    src = open(os.path.join(ROOT, "bmo", "skills", "router.py")).read()
    routes = set(re.findall(r'^\s+"([a-z_]+)":\s', src, re.M))
    cfg = {"instagram_username": "x"}
    for tool in build_tools(cfg, _Router):
        fn = tool["function"]
        for action in fn["parameters"]["properties"]["action"]["enum"]:
            args = {"action": action, "value": "5", "query": "x", "seconds": 5, "time": "07:00",
                    "minutes": 5, "text": "x", "number": 1, "level": 5, "topic": "x", "room": "x",
                    "theme": "x", "what": "x"}
            act = to_action(fn["name"], args)
            assert not isinstance(act, str), (fn["name"], action, act)
            assert act["action"] in routes, (fn["name"], action, act["action"])


# ── Memory ───────────────────────────────────────────────────────────────────

def _memory(tmp):
    brain.MEMORY_FILE = os.path.join(tmp, "memory.json")
    return brain.BMOMemory(language="english")


def test_names():
    with tempfile.TemporaryDirectory() as tmp:
        m = _memory(tmp)
        for not_a_name in ["I'm tired", "I'm Tired.", "I am going home", "call me later",
                           "Call me when you can", "I'm man"]:
            m.extract(not_a_name)
            assert "name" not in m._facts, (not_a_name, m._facts)
        m.extract("I'm Ahmad")
        assert m._facts["name"] == "Ahmad"
        m.extract("my name is sara")
        assert m._facts["name"] == "Sara"


def test_notes_survive_learning_a_fact():
    """memory.json is shared: a note added after BMO started must not be erased."""
    with tempfile.TemporaryDirectory() as tmp:
        m = _memory(tmp)
        notes = NotesSkill(brain.MEMORY_FILE)
        notes.add("buy milk")
        m.extract("I live in Riyadh.")
        m.clear()
        with open(brain.MEMORY_FILE) as f:
            data = json.load(f)
        assert [n["text"] for n in data["notes"]] == ["buy milk"], data
        assert "location" not in data


# ── Chat history ─────────────────────────────────────────────────────────────

def test_trim_never_orphans_a_tool_result():
    ai = object.__new__(brain.GroqAI)
    ai.memory_turns = 2
    ai.history = [{"role": "system", "content": "s"},
                  {"role": "user", "content": "u1"},
                  {"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]},
                  {"role": "tool", "tool_call_id": "1", "content": "done"},
                  {"role": "assistant", "content": "a1"},
                  {"role": "user", "content": "u2"},
                  {"role": "assistant", "content": "a2"}]
    ai._trim()
    assert ai.history[0]["role"] == "system"
    assert ai.history[1]["role"] == "user", ai.history


# ── The agent's action handling (owner lock, "are you sure?") ────────────────

def _fake_agent(owner_enrolled=True):
    import bmo.agent as agent_mod
    agent_mod.CFG["voice_id_owner"] = "Ahmad"
    a = object.__new__(agent_mod.ARIAAgent)
    a.said, a.ran = [], []

    class Skills:
        def route(self, act, original_query=""):
            a.ran.append(act["action"])
            return f"ran {act['action']}"

    class Life:
        def on_action(self, name):
            pass

    class Voices:
        enabled = True
        _profiles = {"Ahmad": {}} if owner_enrolled else {}

    a.skills, a.life, a.voiceid = Skills(), Life(), Voices()
    a.enqueue = a.said.append
    a._set_state = lambda *x, **k: None
    a._listen_for_reply = False
    a._pending_confirm = None
    a._poweroff_after = False
    return a


def test_owner_lock_uses_voice_only():
    a = _fake_agent()
    _, spoke = a._do_action({"action": "pc_lock"}, "lock my pc", voice_name=None)
    assert spoke and a.ran == [] and "Ahmad-only" in a.said[-1]
    a._do_action({"action": "pc_lock"}, "lock my pc", voice_name="Ahmad")
    assert a.ran == ["pc_lock"]
    a._do_action({"action": "get_joke"}, "joke", voice_name="Sara")  # not privileged
    assert a.ran[-1] == "get_joke"


def test_enrolment_locked_after_owner_enrolled():
    assert _fake_agent(owner_enrolled=False)._may_manage_ids(None)
    a = _fake_agent()
    assert not a._may_manage_ids("Sara") and not a._may_manage_ids(None)
    assert a._may_manage_ids("Ahmad")


def test_confirm_then_yes_runs_and_powers_off():
    a = _fake_agent()
    a._do_action({"action": "shutdown_system"}, "turn yourself off", voice_name="Ahmad")
    assert a.ran == [] and a._pending_confirm and a._listen_for_reply
    assert a._answer_confirm("yes", "yes", voice_name="Ahmad")
    assert a.ran == ["shutdown_system"] and a._poweroff_after


def test_confirm_then_no_or_other():
    a = _fake_agent()
    a._do_action({"action": "pc_shutdown"}, "shut down my pc", voice_name="Ahmad")
    assert a._answer_confirm("no", "no", voice_name="Ahmad") and a.ran == []
    a._do_action({"action": "pc_shutdown"}, "shut down my pc", voice_name="Ahmad")
    # Something unrelated: cancelled, and the sentence is handled as a new request.
    assert not a._answer_confirm("what's the weather", "what's the weather", voice_name="Ahmad")
    assert a.ran == [] and a._pending_confirm is None


def test_guest_cannot_say_yes_for_owner():
    a = _fake_agent()
    a._do_action({"action": "pc_shutdown"}, "shut down my pc", voice_name="Ahmad")
    assert a._answer_confirm("yes", "yes", voice_name="Sara") and a.ran == []


def test_arabic_speech_is_not_a_silence_phantom():
    p = brain.is_whisper_phantom
    assert not p("مرحبا شو الأخبار") and not p("thank you bmo")
    assert p("Thank you.") and p("Thanks for watching!") and p("اشتركوا في القناة.")


def test_brain_tashkeel_is_read_as_written():
    marked, bare = "وِشْ تَبِي نْسَوِّي الْحِينْ؟", "وش تبي نسوي الحين؟"
    assert brain.has_tashkeel(marked) and not brain.has_tashkeel(bare)
    assert not brain.has_tashkeel("play some music")
    assert brain.strip_tashkeel(marked) == bare
    assert brain.ARABIC_TASHKEEL_RULE in brain.turn_prompt("هلا", arabic=True)
    assert brain.ARABIC_TASHKEEL_RULE not in brain.turn_prompt("هلا", arabic=True, tashkeel=False)
    assert brain.ARABIC_TASHKEEL_RULE not in brain.turn_prompt("hi", arabic=False)


def test_amman_dialect():
    t = brain.turn_prompt("هلا", arabic=True, dialect="amman")
    assert "Amman" in t and "Saudi" not in t
    assert "Saudi" in brain.turn_prompt("هلا", arabic=True)          # default stays Saudi
    sysmsg = brain.tools_prompt(brain.BMOMemory(language="arabic", dialect="amman").build_system_prompt())
    assert "عمّان" in sysmsg and "عندك أدوات" in sysmsg and "مهم كتير: وصلك" not in sysmsg
    for yes in ("آه", "ماشي", "اعملها"):
        assert YES.match(yes), yes
    assert NO.match("لا تعمل") and not YES.match("اهلا")


def test_vowel_marker_word_guard():
    same = brain._letters_only
    assert same("بدي أشرب قهوة") == same("بِدِّي أَشْرَبْ أَهْوِة")      # marks + ق→ء allowed
    assert same("الجو برد") != same("الْجَوّ بَأْدْ")                    # another letter changed
    d = brain.Diacritizer.__new__(brain.Diacritizer)
    assert d("play some music") is None                                 # no Arabic: no call


def test_voice_directions():
    t = "[بنبرة مستغربة] يا زلمة! [ضحكة قصيرة] <emphasis>مستحيل!</emphasis> [HAPPY]"
    assert brain.strip_speech_tags(t) == "يا زلمة! مستحيل!"
    assert "VOICE:" in brain.turn_prompt("هلا", arabic=True, expressive=True)
    assert "VOICE:" not in brain.turn_prompt("هلا", arabic=True)
    assert "VOICE:" not in brain.turn_prompt("hi", expressive=True)          # English: no


def test_backup_model_when_rate_limited():
    class R:
        def __init__(self, code): self.status_code, self.headers = code, {"retry-after": "600"}
        def json(self): return {"choices": [{"message": {"content": "<think>x</think>هلا"}}]}
    class Session:
        def __init__(self): self.models = []
        def post(self, url, json, timeout):
            self.models.append(json["model"])
            return R(429 if json["model"] == "main" else 200)
    g = brain.GroqAI.__new__(brain.GroqAI)
    g.model_id, g.backups, g._resting, g._session = "main", ["qwen/q", "b2"], {}, Session()
    assert g._post([], 10)["message"]["content"] == "هلا"            # main 429 -> qwen, think removed
    assert g._session.models == ["main", "qwen/q"] and g.last_model == "qwen/q"
    g._session.models.clear()
    g._post([], 10)                                                   # main resting: skipped
    assert g._session.models == ["qwen/q"]
    try:                                                              # tools: main model only
        g._post([], 10, tools=[{}]); assert False
    except brain.GroqError as e:
        assert e.code == 429


def test_12_hour_times():
    from bmo.alarms import to_12h
    assert [to_12h(t) for t in ("19:05", "07:00", "00:30", "12:00")] == ["7:05 PM", "7:00 AM", "12:30 AM", "12:00 PM"]
    assert "12-hour" in brain.turn_prompt("hi") and ("AM" in brain.turn_prompt("hi") or "PM" in brain.turn_prompt("hi"))


def test_arabic_time_and_date():
    import datetime
    from bmo.arabic_speech import spoken_time, spoken_date
    D = datetime.datetime
    assert spoken_time(D(2026, 1, 1, 13, 40), "amman") == "الساعة تنتين إلا تلت الظهر"
    assert spoken_time(D(2026, 1, 1, 9, 15), "saudi") == "الساعة تسع وربع الصبح"
    assert spoken_time(D(2026, 1, 1, 23, 58), "amman") == "الساعة طنعش بالليل"
    assert "كانون الأول" in spoken_date(D(2026, 12, 19), "amman") and "ديسمبر" in spoken_date(D(2026, 12, 19))
    for q in ("كم الساعة؟", "قديش الساعة هسا", "بيمو أديش الساعة", "الساعة كم"):
        assert match_fast(q) == {"action": "get_time"}, q
    assert match_fast("شو التاريخ اليوم") == {"action": "get_date"}
    assert match_fast("كم الساعة بتفتح المدرسة بكرة") is None


def test_arabic_music_commands():
    from bmo.arabic_speech import arabic_result
    want = {"شغل على سبوتيفاي فيروز": ("play_spotify", "فيروز"), "شغل أغنية لفيروز": ("play_spotify", "فيروز"),
            "بدي اسمع أم كلثوم على سبوتيفاي": ("play_spotify", "أم كلثوم"), "وقف الأغنية": ("pause_spotify", None),
            "الأغنية الجاية": ("next_track", None), "خلي الصوت على 70": ("set_volume", None)}
    for q, (action, query) in want.items():
        a = match_fast(q)
        assert a and a["action"] == action and a.get("query") == query, (q, a)
    for q in ("شغل التلفزيون", "شغل لعبة", "شو رأيك بفيروز", "بدي أنام", "وقف"):
        assert not match_fast(q) or match_fast(q)["action"] not in ("play_spotify", "pause_spotify"), q
    assert arabic_result("Now playing Kifak Inta by Fairuz.", "amman") == "شغّلتلك Kifak Inta لـFairuz."
    assert arabic_result("The current time is 1:40 PM.") == "The current time is 1:40 PM."


def test_stt_hint_echo_guard():
    st = brain.STT.__new__(brain.STT)
    st.prompt = "بيمو، سبوتيفاي، فيروز"
    assert st._echoes_prompt("فيروز، سبوتيفاي.") and not st._echoes_prompt("شغل فيروز")


def test_arabic_camera_commands():
    from bmo.arabic_speech import arabic_result
    for q in ("صورني سيلفي", "سيلفي", "خود سيلفي"):
        assert match_fast(q) == {"action": "take_selfie"}, q
    assert match_fast("كيف شكلي؟") == {"action": "vision_describe", "question": "كيف شكلي؟"}
    assert match_fast("طقطق علي") == {"action": "vision_roast"}
    for q in ("شو رأيك بالسيلفي", "بدي صورة", "كيف شكل الجو"):
        assert match_fast(q) is None, q
    assert "7" in arabic_result("Click! Got it. That's selfie number 7 in my album!", "amman")


def test_arabic_name_learning():
    import bmo.brain as brain
    mem = brain.BMOMemory.__new__(brain.BMOMemory)
    mem._save = lambda: None
    for said, want in (("أنا اسمي أحمد ياسين", "أحمد ياسين"), ("اسمي أحمد", "أحمد"),
                       ("اسمي هو أحمد", "أحمد"), ("اسمي أحمد وبحب الكورة", "أحمد"),
                       ("ناديني أبو ياسين", "أبو ياسين")):
        mem._facts = {}
        mem.extract(said)
        assert mem._facts.get("name") == want, (said, mem._facts)
    for said in ("إنت ناسي اسمي يا زلمة", "شو اسمي؟"):
        mem._facts = {}
        mem.extract(said)
        assert "name" not in mem._facts, (said, mem._facts)


def test_arabic_web_search():
    cases = {
        "نريدك تبحث على جوجل على اسم أحمد ياسين": "أحمد ياسين",
        "ابحث عن جي تي اي ستة": "جي تي اي ستة",
        "دور لي على مطاعم في عمان": "مطاعم في عمان",
        "بيمو فتش في النت عن سعر الذهب": "سعر الذهب",
    }
    for q, want in cases.items():
        assert match_fast(q) == {"action": "search_web", "query": want}, (q, match_fast(q))
    for q in ("شو آخر أخبار جي تي اي ستة؟", "وآخر أخبار جي تي اي ستة", "اشاخر اخبار جي تي اي ستة"):
        assert match_fast(q) == {"action": "search_web", "query": "جي تي اي ستة", "news": True}, (q, match_fast(q))
    assert match_fast("آخر أخبار الأردن")["query"] == "الأردن"
    assert match_fast("شو الأخبار") is None


def test_mcp_servers_become_tools():
    from bmo.mcp_client import MCPHub
    from bmo.skills.router import SkillsRouter
    server = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_demo_server.py")
    hub = MCPHub({"demo": {"command": sys.executable, "args": [server]},
                  "off": {"command": "nothing", "disabled": True}})
    try:
        assert hub.wait_ready(60), hub.status()
        names = [t["function"]["name"] for t in hub.tools()]
        assert names == ["demo__add", "demo__latest_emails", "demo__send_email"], names
        router = SkillsRouter.__new__(SkillsRouter)
        router.mcp = hub
        act = to_action("demo__add", {"a": 2, "b": 40}, router)
        assert act["action"] == "mcp_call" and not act["confirm"], act
        assert to_action("demo__send_email", {"to": "x", "body": "y"}, router)["confirm"]
        assert hub.call("demo__add", {"a": 2, "b": 40}) == "42"
        assert "No MCP tool" in hub.call("demo__nope", {})
    finally:
        hub.close()
    picky = MCPHub({"demo": {"command": sys.executable, "args": [server], "tools": ["latest_*"],
                             "confirm": []}})
    try:
        assert picky.wait_ready(60)
        assert [t["function"]["name"] for t in picky.tools()] == ["demo__latest_emails"]
        assert not picky.needs_confirm("demo__latest_emails")
    finally:
        picky.close()


def test_gmail_reading():
    import base64
    from bmo.mcp_servers import gmail
    enc = lambda t: base64.urlsafe_b64encode(t.encode()).decode().rstrip("=")
    html_only = {"mimeType": "multipart/alternative", "parts": [
        {"mimeType": "text/html", "body": {"data": enc("<p>Dinner at <b>8</b> &amp; bring cake "
                                                         "https://x.y/z</p><style>p{}</style>")}}]}
    assert gmail._body(html_only) == "Dinner at 8 & bring cake [link]", gmail._body(html_only)
    plain = {"mimeType": "text/plain", "body": {"data": enc("Hi Ahmad")}}
    assert gmail._body(plain) == "Hi Ahmad"
    assert gmail._sender('"Sara K" <sara@example.com>') == "Sara K"
    fake = {"/messages": {"messages": [{"id": "a1"}]},
            "/messages/a1": {"labelIds": ["UNREAD"], "snippet": "See you &amp; bye",
                             "payload": {"headers": [{"name": "From", "value": "Sara <s@x.com>"},
                                                     {"name": "Subject", "value": "Dinner"}]}}}
    old = gmail._get
    gmail._get = lambda s, path, **kw: fake[path]
    try:
        out = gmail._summaries(None, gmail.INBOX, 5)
    finally:
        gmail._get = old
    assert out.startswith("1. From Sara") and "(unread)" in out and "Subject: Dinner. See you & bye" in out, out


def test_email_phrases():
    for q in ("شو آخر الإيميلات؟", "اشاخر الإيميلات اللي بصفتني", "بيمو شيك على الجيميل",
              "check my email", "what are my latest emails"):
        act = match_fast(q)
        assert act and act["tool"] == "gmail__latest_emails" and not act["args"]["unread_only"], q
    assert match_fast("شو آخر ايميل وصلني؟")["tool"] == "gmail__latest_emails"
    assert not match_fast("شو آخر ايميل وصلني؟")["args"]["unread_only"]
    for q in ("في إيميلات جديدة؟", "any new emails?"):
        assert match_fast(q)["args"]["unread_only"], q
    for q in ("ابعت إيميل لسارة", "شو يعني إيميل", "send an email to sara"):
        assert match_fast(q) is None, q


def test_smart_home_devices():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from fake_devices import serve
    from bmo.mcp_servers.smarthome import SmartHome, probe_http
    with tempfile.TemporaryDirectory() as tmp:
        home = SmartHome(state_file=os.path.join(tmp, "s.json"))
        assert "No smart devices" in home.control("الضو", "off")
        devs = {k: serve(k) for k in ("shelly2", "wled", "tasmota")}
        for host, _, _ in devs.values():
            home.add(probe_http(host))
        assert sorted(home.name_of(d) for d in home.devices.values()) == ["Desk Strip", "Fan", "Kettle"]
        assert probe_http("127.0.0.1:1") == []
        home.control("الغلاية", "on")
        assert devs["shelly2"][1]["on"]
        home.control("desk strip", "brightness", "30")
        home.control("الشريط", "color", "أحمر")
        assert devs["wled"][1]["bri"] == 30 and devs["wled"][1]["rgb"] == [255, 0, 0]
        assert "on, brightness 30%" in home.control("ضو", "status")
        assert "Renamed" in home.rename("fan", "مروحة الصالون")
        home.control("مروحة الصالون", "on")
        assert devs["tasmota"][1]["on"]
        home.control("كل الأجهزة", "off")
        assert not any(st["on"] for _, st, _ in devs.values())
        assert "Which one?" in home.control("المكيف", "on")
        again = SmartHome(state_file=os.path.join(tmp, "s.json"))   # names survive a restart
        assert "مروحة الصالون" in again.listing()
        for _, _, srv in devs.values():
            srv.shutdown()


class _FakeHub:
    def owns(self, name):
        return "__" in name

    def needs_confirm(self, name):
        return False

    def label(self, name):
        return name


def test_smart_home_phrases():
    want = {"طفي الضو": ("الضو", "off"), "شغل مروحة الصالون": ("مروحة الصالون", "on"),
            "سكر كل الضواو": ("كل الضواو", "off"), "turn off the kitchen light": ("the kitchen light", "off"),
            "turn the lamp on": ("the lamp", "on")}
    for q, (device, action) in want.items():
        act = match_fast(q)
        assert act and act["tool"] == "smarthome__control" and act["args"] == {"device": device, "action": action}, (q, act)
    for q in ("شو الأجهزة اللي عندي؟", "what devices do I have"):
        assert match_fast(q)["tool"] == "smarthome__list_devices", q
    for q in ("دور شوفي عندي اجهزة على الشبكة", "دور على أجهزة جديدة", "scan for devices"):
        assert match_fast(q)["tool"] == "smarthome__scan_for_devices", q
    assert match_fast("دور على مطاعم في عمان")["action"] == "search_web"
    assert to_action("smarthome__list_devices", {"": {}}, type("R", (), {"mcp": _FakeHub()})())["args"] == {}
    for q in ("شغل فيروز", "شغل التلفزيون", "طفي التلفزيون", "شغل نور الزين"):
        act = match_fast(q)
        assert not act or act.get("tool") != "smarthome__control", q


def test_tv_phrases():
    from bmo.arabic_speech import arabic_result
    want = {"رضوي للتلفزيون": "tv_on", "ضوي التلفزيون": "tv_on", "طفي التلفزيون": "tv_off",
            "اشبك على التلفزيون الموجود على الشبكة": "tv_connect", "علي صوت التلفزيون": "tv_volume_up",
            "وطي صوت التلفزيون": "tv_volume_down", "اكتم التلفزيون": "tv_mute", "turn off the tv": "tv_off",
            "turn the tv on": "tv_on"}
    for q, action in want.items():
        assert match_fast(q) == {"action": action}, (q, match_fast(q))
    for q in ("شغل التلفزيون على نتفلكس", "شغل فيروز على التلفزيون"):
        act = match_fast(q)
        assert not act or act.get("action") not in ("tv_on", "tv_off"), q
    assert arabic_result("TV turned on.", "amman") == "ضوّيت التلفزيون."
    assert "Allow" in arabic_result("The TV hasn't allowed BMO yet: press Allow on the TV screen", "amman")


def test_stt_falls_back_and_comes_back():
    import time as _t
    calls = []

    class Resp:
        def __init__(self, code, text=""):
            self.status_code, self._text, self.headers = code, text, {"retry-after": "120"}

        def json(self):
            return {"text": self._text, "language": "arabic"}

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(self.status_code)

    class Session:
        limited = {"whisper-large-v3"}

        def post(self, url, files=None, data=None, timeout=None):
            calls.append(data["model"])
            return Resp(429) if data["model"] in self.limited else Resp(200, "مرحبا")

    class Local:
        def transcribe(self, path, language, prompt=""):
            return "محلي", "ar"

    with tempfile.NamedTemporaryFile(suffix=".wav") as wav:
        stt = brain.STT(groq_api_key="", language="ar", groq_model="whisper-large-v3", preload=False)
        stt._session, stt._local = Session(), Local()
        assert stt.run(wav.name) == "مرحبا" and calls == ["whisper-large-v3", "whisper-large-v3-turbo"]
        calls.clear()
        assert stt.run(wav.name) == "مرحبا" and calls == ["whisper-large-v3-turbo"]   # the limited one rests
        Session.limited = set(stt.groq_models)
        stt._resting.clear()
        assert stt.run(wav.name) == "محلي"                                             # both rest: the Pi
        Session.limited = set()
        stt._resting = {m: _t.time() - 1 for m in stt.groq_models}                    # rest is over
        assert stt.run(wav.name) == "مرحبا"
    assert brain.STT(groq_api_key="", language="ar", model_name="tiny.en", preload=False)._local_name == "small"


def test_fallback_providers():
    class R:
        def __init__(self, code, body=None):
            self.status_code, self.headers, self._b, self.text = code, {}, body or {}, ""
        def json(self): return self._b
    sent = []

    class S:
        def __init__(self, prov): self.prov = prov
        def post(self, url, json, timeout):
            sent.append((self.prov, json["model"], json["messages"]))
            if self.prov == "kimi":
                return R(402, {"error": {"message": "insufficient balance"}})
            return R(200, {"choices": [{"message": {"content": "هلا"}}]})

    g = brain.GroqAI.__new__(brain.GroqAI)
    g.model_id, g.backups, g._resting, g.provider_keys = "main", [], {}, {"kimi": "k", "gemini": "k"}
    g.chain = brain.GroqAI._build_chain(g, [{"provider": "kimi", "model": "k3", "tools": True},
                                            {"provider": "gemini", "model": "g", "tools": True},
                                            {"provider": "mistral", "model": "m"}])   # no key: left out
    assert [c["provider"] for c in g.chain] == ["groq", "kimi", "gemini"]
    g._session, g._sessions = S("groq"), {"kimi": S("kimi"), "gemini": S("gemini")}
    g._resting["main"] = 9e18
    history = [{"role": "user", "content": "x"},
               {"role": "assistant", "content": "", "tool_calls": [
                   {"id": "call_1", "function": {"name": "tv", "arguments": "{}"}}]},
               {"role": "tool", "tool_call_id": "call_1", "content": "TV turned off."}]
    assert g._post(history, 10, tools=[{}])["message"]["content"] == "هلا"
    assert [p for p, _, _ in sent] == ["kimi", "gemini"] and g.last_model == "gemini:g"
    msgs = sent[-1][2]                        # Groq's tool call reached Gemini as plain text
    assert "tool_calls" not in msgs[1] and "[used: tv({})]" in msgs[1]["content"]
    assert msgs[2] == {"role": "user", "content": "(Result of that: TV turned off.)"}
    assert g._resting["kimi:k3"] - __import__("time").time() > 3600   # no credit: rests for hours
    sent.clear()
    g._post(history, 10)
    assert [p for p, _, _ in sent] == ["gemini"]


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL {name}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
