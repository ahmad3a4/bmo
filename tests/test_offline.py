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
    t = brain.turn_prompt("what time is it in tokyo")
    assert "12-hour" in t and ("AM" in t or "PM" in t)
    assert "12-hour" in brain.turn_prompt("ذكرني بعد ساعة أشرب موية")
    for chat in ("شو اكل؟ ماكرونة ولا فصولية؟", "يلعن أبوك", "hi"):   # no clock: it kept saying the time
        t = brain.turn_prompt(chat)
        assert "12-hour" not in t and "AM" not in t and "PM" not in t and "never mention it" in t, chat
    assert brain._part_of_day(20) == "evening" and brain._part_of_day(9) == "morning"
    chat = ["شو أخبارك اليوم؟", "ما عندي وقت هسا", "صباح الخير يا بيمو", "تعبان كتير الليلة", "شو بتعمل الحين؟",
            "how was your day today", "good morning bmo", "I'm late for work", "ظهري بوجعني", "بكرا عندي امتحان"]
    asks = ["كم الساعة؟", "قديش باقي للمغرب؟", "صحيني الساعة 7", "شو الوقت هلأ؟", "remind me in 10 minutes",
            "set an alarm for 7 am", "when is sunset", "إيمتى أذان العصر؟", "ذكرني بكرا الساعة 5"]
    assert not [t for t in chat if brain._TIME_TALK.search(t)]
    assert all(brain._TIME_TALK.search(t) for t in asks)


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


def test_phone_remote():
    import time as _t
    import bmo.remote as R
    from bmo.skills.tools import match_fast

    class Faces:
        _emotion = None
        def set_emotion(self, e): self._emotion = e

    class Agent:
        state, _language, _fish_arabic, _bmo_faces = "idle", "arabic", True, Faces()
        def __init__(self): self.said = []
        def _tts_idle(self): return True
        def enqueue(self, t): self.said.append(t)
        def speak_reply(self, reply, arabic): self.said.append(reply)

    assert R.is_rude("ك س") and R.is_rude("F.U.C.K") and R.is_rude("يلعن")
    assert not R.is_rude("مرحبا يا بيمو") and not R.is_rude("what's the capital of Jordan?")
    a = Agent()
    r = R.PhoneRemote(a, port=1, cfg={"arabic_dialect": "amman"})
    k = r.key
    assert r.check(k) and not r.check("") and not r.check(k + "x") and "&l=ar" in r.url()
    assert r.submit("1.1.1.1", "x", "hi", "tv_off") == (False, "Unknown button.")
    assert r.submit("1.1.1.1", "x", "  ", "ask")[0] is False
    assert r.submit("1.1.1.1", "x", "f u c k", "say", lang="ar") == (False, "بيمو ما بيحكي هيك 🙈")
    assert r.submit("1.1.1.1", "عمر", "مرحبا يا بيمو", "say") == (True, "Sent!")
    ok, msg = r.submit("1.1.1.1", "عمر", "again", "say")
    assert not ok and msg.startswith("Slow down")           # one phone can't flood BMO
    assert r.submit("2.2.2.2", "Sara", "", "love", lang="ar")[0]   # a button: the page's language
    for _ in range(50):
        if all(e["status"] == "done" for e in r.items()):
            break
        _t.sleep(0.05)
    items = r.items()
    assert [e["status"] for e in items] == ["done", "done"]
    assert items[0]["reply"] == "رسالة من عمر: مرحبا يا بيمو" and a.said[0] == items[0]["reply"]
    assert a._bmo_faces._emotion == "in_love" and items[1]["text"] == ""
    assert items[1]["reply"] == "بحبكم كلكم!"
    assert r.items(since=2) == []
    full, R.QUEUE_MAX = R.QUEUE_MAX, 0                       # a full queue says so
    try:
        assert r.submit("3.3.3.3", "", "hi", "ask")[1].startswith("BMO has a queue")
    finally:
        R.QUEUE_MAX = full
    for t in ("اعرض الريموت", "كود الريموت", "show the remote", "phone remote"):
        assert match_fast(t) == {"action": "show_remote_qr"}, t
    assert match_fast("show the qr code") is None           # still Instagram's, in the registry


def test_gestures():
    from bmo.gestures import Detector
    d = Detector()
    assert all(d.feed(i * 0.1) is None for i in range(30))          # nobody there
    out = [d.feed(10 + i * 0.1, "Thumb_Up", 0.8, 0.5, 0.3) for i in range(8)]
    assert out.count("thumb_up") == 1                              # held: once, not every frame
    d = Detector()                                                 # a still palm says "stop"
    out = [d.feed(20 + i * 0.1, "Open_Palm", 0.9, 0.5 + 0.005 * (i % 2), 0.3) for i in range(8)]
    assert "palm" in out
    d = Detector()                                                 # a moving one is a wave
    xs = [0.40, 0.48, 0.56, 0.48, 0.40, 0.48, 0.56, 0.48, 0.40]
    out = [d.feed(30 + i * 0.12, "Open_Palm", 0.9, x, 0.3) for i, x in enumerate(xs)]
    assert "wave" in out and "palm" not in out
    d = Detector()                                                 # unsure, or far away: ignored
    assert not any(d.feed(40 + i * 0.1, "Victory", 0.3, 0.5, 0.3) for i in range(12))
    assert not any(d.feed(50 + i * 0.1, "Victory", 0.9, 0.5, 0.03) for i in range(12))
    d = Detector()
    out = [d.feed(60 + i * 0.1, "Victory", 0.9, 0.5, 0.3) for i in range(40)]
    assert out.count("victory") == 1                               # one selfie per 20 s

    import threading as th
    import bmo.agent as agent_mod
    A = agent_mod.ARIAAgent

    class Fake:
        _LOVE_BACK = A._LOVE_BACK
        def __init__(self, state="idle", talking=False, pending=None):
            self.state, self._talking, self._pending_confirm = state, talking, pending
            self._language, self._bmo_faces, self._listen_for_reply = "arabic", None, True
            self._gesture_ev, self._stop_recording = th.Event(), th.Event()
            self.recording, self._gesture_reply, self.log = th.Event(), None, []
        def _tts_idle(self): return not self._talking
        def _do_interrupt(self): self.log.append("interrupt")
        def enqueue(self, t): self.log.append(t)
        def _run_action(self, act, text): self.log.append(act["action"]); self.state = "think"
        def _set_state(self, s, m=""): self.state = s

    f = Fake(talking=True); A._on_gesture(f, "palm"); assert f.log == ["interrupt"]
    f = Fake(); A._on_gesture(f, "palm"); assert f.log == []        # nothing to stop
    f = Fake(pending={"until": 9e18, "act": {}, "text": "x"})
    A._on_gesture(f, "thumb_up")
    assert f._gesture_reply == "yes" and f._gesture_ev.is_set() and f._stop_recording.is_set()
    assert A._gesture_trigger(f) == "GESTURE_REPLY" and not f._listen_for_reply
    f = Fake(); A._on_gesture(f, "wave"); assert A._gesture_trigger(f) == "WAVE"
    f = Fake(state="think"); A._on_gesture(f, "wave"); assert not f._gesture_ev.is_set()
    f = Fake(); A._on_gesture(f, "victory"); assert f.log == ["take_selfie"] and f.state == "idle"
    f = Fake(); A._on_gesture(f, "love"); assert f.log and "بحبك" in f.log[0] or "أحبك" in f.log[0]


def test_reels():
    import os as _os, subprocess as _sp, tempfile
    from bmo import reels
    from bmo.skills.tools import match_fast
    for t in ("make a reel", "let's make a reel", "record an instagram reel", "اعمل ريل", "يلا نعمل ريل",
              "صورلي ريل", "سوي ريل للانستغرام"):
        assert match_fast(t) == {"action": "make_reel"}, t
    assert match_fast("real madrid") is None
    assert match_fast("اعمل ري للانستقرام") == {"action": "make_reel"}     # Whisper dropped the ل
    for t in ("انشر آخر ريل", "نزل الريل ع الانستغرام", "post the last reel"):
        assert match_fast(t) == {"action": "offer_last_reel"}, t

    class _Agent:                                   # "post the last reel" asks again
        _language, _last_voice_name, _pending_confirm, _listen_for_reply = "arabic", "Ahmad", None, False
        enqueue = staticmethod(lambda t: None)
        skills = type("R", (), {"instagram": object(), "media": None})()
    rm = reels.ReelMaker(_Agent(), {"arabic_dialect": "amman"})
    rm.last = {"video": "/x/reel_1.mp4", "caption": "c", "title": "بيمو"}
    q = rm.offer_last()
    assert q == "أنزل آخر ريل، بيمو، ع الإنستغرام؟" and rm.agent._listen_for_reply
    assert rm.agent._pending_confirm["act"] == {"action": "post_reel", "video": "/x/reel_1.mp4", "caption": "c",
                                                "lang": "ar", "dialect": "amman"}
    assert rm.agent._pending_confirm["who"] == "Ahmad"
    s = reels.parse_script('Sure! {"title": "[بحماس] بيمو بالمكتب", "voiceover": "شوفوا!", '
                           '"caption": "يوم حلو ✨ #بيمو"} hope you like it', arabic=True)
    assert s == {"title": "بيمو بالمكتب", "voiceover": "شوفوا!", "caption": "يوم حلو ✨ #بيمو"}
    s = reels.parse_script("no json here", arabic=False)                # the brain failed: still a reel
    assert s["title"] and s["voiceover"] and "#BMO" in s["caption"]
    chunks = reels.subtitle_chunks("[بحماس] واحد اتنين تلاتة اربعة خمسة ستة سبعة تمانية تسعة", 6.0)
    assert [c[0] for c in chunks] == ["واحد اتنين تلاتة اربعة", "خمسة ستة سبعة تمانية تسعة"]  # no lonely word
    assert chunks[0][1] == reels.VOICE_DELAY and abs(chunks[-1][2] - (6.0 + reels.VOICE_DELAY)) < 0.05
    with tempfile.TemporaryDirectory() as d:                           # a real (short) edit
        clip, out = _os.path.join(d, "c.mjpeg"), _os.path.join(d, "r.mp4")
        _sp.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10",
                 "-t", "1", "-f", "mjpeg", clip], check=True)
        reels.build_reel(clip, 10, out, title="Hi", voiceover="", work_dir=d)
        probe = _sp.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height",
                         "-of", "csv=p=0", out], capture_output=True, text=True).stdout.split()
        assert probe == ["h264,1080,1920", "aac"], probe


def test_selfie_posting():
    import os as _os, tempfile, time as _t
    from PIL import Image
    from bmo import reels
    from bmo.skills.tools import match_fast, to_action
    # What Ahmad said (Whisper wrote "بتتنزل" for "بدك تنزّل"), and friends
    assert match_fast("بتتنزل السيلفي رقم 15 على الانستقرام") == {"action": "offer_selfie_post", "number": 15}
    assert match_fast("انشر السيلفي رقم ١٤") == {"action": "offer_selfie_post", "number": 14}
    assert match_fast("post my last selfie") == {"action": "offer_selfie_post", "number": None}
    assert match_fast("صورني سيلفي") == {"action": "take_selfie"}          # taking one is still taking one
    assert to_action("instagram", {"action": "post_selfie", "number": 3}) == {"action": "offer_selfie_post",
                                                                              "number": 3}
    assert reels.strip_emoji("سيلفي حلوة 📸✨ #بيمو #BMO") == "سيلفي حلوة"

    with tempfile.TemporaryDirectory() as d:
        old = reels.SELFIES_DIR
        reels.SELFIES_DIR = d
        try:
            for i, stamp in enumerate(("2026-01-01_10-00-00", "2026-01-02_10-00-00")):
                Image.new("RGB", (400, 300), (40 * i, 90, 120)).save(_os.path.join(d, f"selfie_{stamp}.jpg"))
            assert reels.ReelMaker.selfie_path(1)[0].endswith("01_10-00-00.jpg")
            assert reels.ReelMaker.selfie_path()[1:] == (2, 2)                  # the last one
            assert reels.ReelMaker.selfie_path(5)[0] is None
            sq = reels.square_photo(reels.ReelMaker.selfie_path(2)[0], _os.path.join(d, "sq.jpg"))
            assert Image.open(sq).size == (1080, 1080)

            class _Agent:
                _language, _last_voice_name, _pending_confirm, _listen_for_reply = "arabic", "Ahmad", None, False
                said = []
                enqueue = staticmethod(lambda t: _Agent.said.append(t))
                _tts_idle = staticmethod(lambda: True)
                skills = type("R", (), {"instagram": object(), "media": None})()
            rm = reels.ReelMaker(_Agent(), {"arabic_dialect": "amman"})
            rm.describe = lambda path: "a man doing a peace sign"
            rm.write_caption = lambda seen, arabic, dialect: "سيلفي مع أحمد ✌️ #بيمو"
            old_square, reels.square_photo = reels.square_photo, lambda src, out: src
            try:
                assert rm.offer_selfie(9) == "عندي بس 2 سيلفي."
                assert rm.offer_selfie(2) == "لحظة، بكتب كابشن للسيلفي رقم 2…"
                for _ in range(50):
                    if rm.agent._pending_confirm:
                        break
                    _t.sleep(0.05)
            finally:
                reels.square_photo = old_square
            act = rm.agent._pending_confirm["act"]
            assert act["action"] == "post_photo_file" and act["caption"] == "سيلفي مع أحمد ✌️ #بيمو"
            assert rm.agent._pending_confirm["who"] == "Ahmad" and rm.agent._listen_for_reply
            assert _Agent.said[-1] == "أنزل السيلفي رقم 2 ع الإنستغرام؟ الكابشن: سيلفي مع أحمد"
        finally:
            reels.SELFIES_DIR = old


def test_conversation_mode():
    import time as _t
    import numpy as np
    from bmo import conversation as cv
    from bmo.arabic_speech import arabic_result
    from bmo.skills.tools import match_fast, to_action, STOP_TALKING
    # Turning it on and off, by phrase and by the brain's tool
    for t in ("وضع المحادثة", "شغل وضع المحادثة", "تضوي وضع المحادثة", "خليك سامعني", "بدون كلمة التنبيه",
              "conversation mode", "turn on conversation mode", "keep listening"):
        assert match_fast(t) == {"action": "conversation_on"}, t
    for t in ("طفي وضع المحادثة", "ارجع لكلمة التنبيه", "خلص المحادثة", "stop conversation mode",
              "conversation mode off", "go back to the wake word"):
        assert match_fast(t) == {"action": "conversation_off"}, t
    for t in ("بس", "خلاص", "stop"):                       # still just "stop talking"
        assert STOP_TALKING.match(t) and not match_fast(t), t
    assert match_fast("كيف المحادثة مع صاحبك") is None
    assert to_action("bmo", {"action": "conversation_on"}) == {"action": "conversation_on"}

    mode = cv.ConversationMode({"conversation_timeout_minutes": 1})
    assert not mode.on and mode.turn_off() == cv.ALREADY_OFF
    assert mode.turn_on() == cv.ON and mode.on and mode.turn_on() == cv.ALREADY_ON
    assert not mode.expired() and mode.expired(_t.time() + 61)
    assert mode.turn_off(timed_out=True) == cv.TIMED_OUT and not mode.on
    assert not cv.ConversationMode({"conversation_timeout_minutes": 0, "conversation_mode": True}).expired(_t.time() + 1e6)
    for line in (cv.ON, cv.ALREADY_ON, cv.OFF, cv.ALREADY_OFF, cv.TIMED_OUT):
        ar = arabic_result(line, "amman")
        assert ar != line and "وضع المحادثة" in ar, line
    assert "طفّيت" in arabic_result(cv.OFF, "amman") and "ما حدا" in arabic_result(cv.TIMED_OUT, "amman")

    # Is it for BMO? Its name settles it; otherwise one short yes/no request.
    asked = []
    def ask(answer):
        return lambda m: asked.append(m[0]["content"]) or answer
    assert cv.for_bmo("يا بيمو شو الجو اليوم", 400, "", ask("no")) and not asked
    assert cv.for_bmo("what's the weather tomorrow?", 5, "It's sunny today!", ask("Yes."))
    assert "5 seconds ago" in asked[-1] and "sunny" in asked[-1]
    assert not cv.for_bmo("did you send the report to Sami?", 300, "", ask("no"))
    assert cv.for_bmo("طيب وبكرا؟", 4, "", ask(None))            # brain down, BMO just spoke
    assert not cv.for_bmo("طيب وبكرا؟", 400, "", ask(None))      # brain down, long quiet
    def boom(m):
        raise RuntimeError("offline")
    assert not cv.for_bmo("hello there", None, "", boom)

    # Finding speech in the wake-word loop's audio: silence stays silent, a voice
    # (a harmonic, syllable-paced test signal) is caught with what came before it.
    sr = 48000
    def feed(sig):
        pcm = (np.clip(sig, -1, 1) * 32767).astype(np.int16)
        c, chunk, events = cv.SpeechCatcher(sr), int(1280 * sr / 16000), []
        for i in range(0, len(pcm) - chunk, chunk):
            raw = pcm[i:i + chunk]
            ev = c.feed(raw, raw[np.arange(0, len(raw), len(raw) / 1280)[:1280].astype(int)])
            if ev:
                events.append((ev, i / sr))
            if ev == "done":
                return events, c
        return events, c
    assert feed(np.zeros(sr * 3))[0] == []
    t = np.arange(int(2.0 * sr)) / sr
    voice = sum(np.sin(2 * np.pi * 140 * k * t) / k for k in range(1, 25)) * (0.55 + 0.45 * np.sin(2 * np.pi * 4 * t))
    voice *= 0.3 / np.max(np.abs(voice))
    events, c = feed(np.concatenate([np.zeros(int(1.5 * sr)), voice, np.zeros(sr * 3)]))
    assert [e for e, _ in events] == ["start", "done"], events
    assert 1.5 <= events[0][1] < 2.2 and 3.5 < events[1][1] < 5.0, events
    rec = c.take()
    assert rec.shape[1] == 1 and len(rec) / sr >= 2.0 + 0.5      # the whole voice, and the lead-in
    assert c.voiced_seconds >= cv.SpeechCatcher.MIN_VOICED_S
    long_talk, _ = feed(np.concatenate([np.zeros(sr), np.tile(voice, 10)]))
    assert long_talk[-1][0] == "done" and long_talk[-1][1] < 1 + 15 + 1   # capped at max_s
    assert _.full and not c.full                 # (a song while music plays is dropped by the agent)


def test_six_seven():
    import time as _t
    from bmo.faces import BMOFaces
    from bmo.skills.tools import match_fast, to_action
    for t in ("67", "6-7", "Six seven!", "do the 67", "hey bmo, 67", "٦٧", "ستة سبعة", "سبعة وستين",
              "سكس سفن", "اعمل 67", "قول سكس سفن", "يا بيمو 67"):
        assert match_fast(t) == {"action": "six_seven"}, t
    for t in ("خمسة ستة سبعة ثمانية", "set a timer for 67 minutes", "السيلفي رقم 67", "what is 6 times 7"):
        assert (match_fast(t) or {}).get("action") != "six_seven", t
    assert match_fast("خلي الصوت على 67") == {"action": "set_volume", "level": 67}
    assert to_action("fun", {"action": "six_seven"}) == {"action": "six_seven"}

    class _Canvas:      # records what the face draws
        def __init__(self):
            self.texts = []
        def winfo_width(self): return 800
        def winfo_height(self): return 480
        def create_text(self, *a, **k): self.texts.append((a, k.get("text")))
        def __getattr__(self, name): return lambda *a, **k: None
    f = BMOFaces(_Canvas())
    c = _Canvas()
    f.draw(c, 400, 240, 0, "idle")
    assert not f.doing_six_seven() and not [t for _, t in c.texts if t in ("6", "7")]
    f.six_seven(0.5)
    ys = {}
    for pulse in (3, 10):              # left hand up, then right hand up: they take turns
        c = _Canvas()
        f.draw(c, 400, 240, pulse, "speaking")
        ys[pulse] = {t: a[1] for a, t in c.texts if t in ("6", "7")}
        assert set(ys[pulse]) == {"6", "7"}
    assert (ys[3]["6"] - ys[3]["7"]) * (ys[10]["6"] - ys[10]["7"]) < 0
    _t.sleep(0.6)
    assert not f.doing_six_seven()     # and it stops by itself

    # BMO's line, in its language, while the face does the move
    from bmo.agent import ARIAAgent
    class _A:
        _bmo_faces, _language, _SIX_SEVEN = f, "arabic", ARIAAgent._SIX_SEVEN
    line = ARIAAgent._six_seven(_A(), {"action": "six_seven"})
    assert line in ARIAAgent._SIX_SEVEN["arabic"] and f.doing_six_seven()
    _A._language = "english"
    assert ARIAAgent._six_seven(_A(), {}) in ARIAAgent._SIX_SEVEN["english"]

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
