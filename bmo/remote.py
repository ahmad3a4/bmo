"""
The phone remote: people scan a QR code on BMO's screen and send it messages from
their phones. "Ask" questions are read out and answered aloud; "say" messages are
read out; quick buttons tell a joke, take a selfie or change BMO's face.

Phones only chat: no tools, so a phone can't touch the TV, PC, email or power.
Swear words are refused, each phone may send one message every few seconds, and
the link's key changes every time BMO starts.
"""
import collections
import io
import os
import re
import secrets
import socket
import threading
import time

from bmo.paths import DATA_DIR
from bmo.log import PRIVATE, get_log

log = get_log("REMOTE")

MAX_TEXT = 200
MAX_NAME = 20
EVERY = 8              # seconds between messages from one phone
QUEUE_MAX = 10

EMOTIONS = {
    "happy":     ("happy",    "Yay! I'm so happy!",       "يا سلام! أنا مبسوط كتير!"),
    "sad":       ("sad",      "Aww… now I'm sad.",        "أوف… زعلت هلأ."),
    "love":      ("in_love",  "I love you all!",          "بحبكم كلكم!"),
    "angry":     ("angry",    "Grr! Who did that?",       "شو هاد؟! مين عملها؟"),
    "surprised": ("confused", "Whoa! I did not expect that!", "واو! ما توقعتها أبداً!"),
}

# Typed text is spoken out loud: refuse these. Whole words only, with the
# endings and prefixes people add, so "push it", كسر or ميكانيكي are fine.
_RUDE_WORD = re.compile(
    # English
    r"(?:mother|bull|dumb|dip)?(?:fuck|shit(?!ake))\w*|(?:mother)?(?:fck|fuk|phuck|fuq)(?:s|u|er|ed|in|ing|off)?|"
    r"wtf|stfu|bi(?:a|y)?tch\w*|cunts?|dick(?:s|heads?)?|puss(?:y|ies)|"
    r"assholes?|whores?|sluts?|slutty|nigg(?!ard|l)\w*|fag(?:s|gots?)?|porn\w*|sex(?:y|ual)?|"
    # Arabic, after _fold(): (و/يا/ال…) + the word + (ك/ه/ها/امك/اختك…)
    r"(?:و|يا|ال)*كس(?:ي|ك|ه|ها|م|مك|مه|مها|ام|امك|امه|امها|اخت|اختك|اخته|اختها)?|"
    r"(?:و|يا|ال)*(?:[ايتنب])?نيك(?:ك|ه|ها|هم|وا|ني)?|(?:و|يا|ال)*منيك(?:ه|ين|ات)?|"
    r"(?:و|يا|ال)*م?عرص(?:ه|ات|ين)?|(?:و|يا|ال|ب|ل)*زب(?:ي|ك|ه|ها|ر)?|"
    r"(?:و|يا|ال|ب|ل|ع)*طيز(?:ي|ك|ه|ها|ين)?|(?:و|يا|ال)*خول(?:ات)?|"
    r"\w*(?:شرموط|شراميط|قحب|منيوك|متناك)\w*|(?:و|الله)*يلعن(?:ك|ه|ها|كم|هم)?")
_RUDE_PHRASE = re.compile(r"ابن\s*الكلب")
# Long enough to be safe to look for across spaces too ("fu ck").
_RUDE_ANYWHERE = re.compile(r"fuck|شرموط")
# "sh1t", "@sshole", "f*ck": the letter that was meant, or a hole to fill in.
_LOOKS_LIKE = str.maketrans("013457@$!|", "oieastasii")
_HOLES = re.compile(r"[*#•×]")
_WITH_HOLES = ("fuck fucks fucker fucked fucking motherfucker motherfucking shit shits shitty bullshit bitch bitches cunt cunts "
               "dick dicks dickhead pussy asshole assholes whore whores slut sluts nigga nigger porn").split()


def _fold(text):
    """One spelling for each word: no vowel marks, أ→ا, ة→ه, "fuuuck"→"fuck"."""
    t = re.sub(r"[\u064B-\u0652\u0640]", "", (text or "").lower()).translate(str.maketrans("أإآىة", "ااايه"))
    return re.sub(r"(.)\1{2,}", r"\1", t)


def _disguised(text):
    """A rude word with other signs in it: "sh1t", "b!tch", "f**k"."""
    for w in (text or "").lower().split():
        w = w.strip(".,?\"'()[]:;~")
        plain = w.rstrip("!")
        if re.search(r"[a-z]", plain) and re.search(r"[0-9@$!|]", plain) and any(
                _RUDE_WORD.fullmatch(plain.translate(_LOOKS_LIKE).replace("i", i) if i == "l" else plain.translate(_LOOKS_LIKE))
                for i in "il"):
            return True
        if len(plain) > 3 and re.match(r"[a-z]", plain) and _HOLES.search(plain):
            guess = re.compile("".join("." if _HOLES.match(c) else re.escape(c) for c in plain))
            if any(guess.fullmatch(rude) for rude in _WITH_HOLES):
                return True
    return False


def is_rude(text):
    if _disguised(text):
        return True
    t = _fold(text)
    if _RUDE_PHRASE.search(t) or _RUDE_ANYWHERE.search(re.sub(r"[\W_]+", "", t)):
        return True
    words = re.findall(r"[^\W_]+", t)
    spelled = "".join(w if len(w) == 1 else " " for w in words)      # "ك س", "s h i t": letter by letter
    words += [re.sub(r"[\W_]+", "", w) for w in t.split()]           # "f.u.c.k", "bull-shit"
    return (any(_RUDE_WORD.fullmatch(w) for w in words)
            or any(len(run) > 1 and _RUDE_WORD.search(run) for run in spelled.split()))


def is_arabic(text):
    return bool(re.search(r"[\u0600-\u06FF]", text or ""))


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))   # nothing is sent; this picks the LAN interface
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


class PhoneRemote:
    def __init__(self, agent, port=8080, cfg=None):
        self.agent = agent
        self.port = port
        self.cfg = cfg if cfg is not None else {}
        self.key = secrets.token_urlsafe(6)
        self.feed = collections.deque(maxlen=40)   # what phones see
        self._next_id = 1
        self._last = {}                             # phone ip -> time of its last message
        self._queue = collections.deque()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        threading.Thread(target=self._worker, daemon=True, name="remote").start()

    # ── For the web server ──────────────────────────────────────────────
    def url(self):
        lang = "&l=ar" if getattr(self.agent, "_language", "") == "arabic" else ""
        return f"http://{lan_ip()}:{self.port}/remote?k={self.key}{lang}"

    def check(self, key):
        return bool(key) and secrets.compare_digest(str(key), self.key)

    _SAY = {
        "unknown": ("Unknown button.", "زر مش معروف."),
        "empty":   ("Type something first.", "اكتب إشي أول."),
        "rude":    ("BMO won't say that 🙈", "بيمو ما بيحكي هيك 🙈"),
        "slow":    ("Slow down! Try again in {} s.", "على مهلك! جرّب بعد {} ثواني."),
        "full":    ("BMO has a queue of questions already. Try in a minute.",
                    "في عند بيمو أسئلة كتير بالدور. جرّب بعد دقيقة."),
        "sent":    ("Sent!", "انبعتت!"),
    }

    def _say(self, what, lang, *args):
        en, ar = self._SAY[what]
        return (ar if lang == "ar" else en).format(*args)

    def submit(self, ip, name, text, kind, lang="en"):
        """A phone's message. Returns (ok, message for that phone)."""
        name = re.sub(r"\s+", " ", (name or "").strip())[:MAX_NAME]
        text = re.sub(r"\s+", " ", (text or "").strip())[:MAX_TEXT]
        if kind not in ("ask", "say", "joke", "selfie", "hi") and kind not in EMOTIONS:
            return False, self._say("unknown", lang)
        if kind in ("ask", "say") and not text:
            return False, self._say("empty", lang)
        if is_rude(text) or is_rude(name):
            return False, self._say("rude", lang)
        now = time.time()
        with self._lock:
            wait = EVERY - (now - self._last.get(ip, 0))
            if wait > 0:
                return False, self._say("slow", lang, int(wait) + 1)
            if len(self._queue) >= QUEUE_MAX:
                return False, self._say("full", lang)
            self._last[ip] = now
            entry = {"id": self._next_id, "t": now, "name": name or "", "kind": kind,
                     "text": text if kind in ("ask", "say") else "", "reply": None, "status": "waiting",
                     "lang": lang}
            self._next_id += 1
            self.feed.append(entry)
            self._queue.append(entry)
        self._wake.set()
        log.info(f"{name or '?'} ({ip}) {kind}: {text}", extra=PRIVATE)
        return True, self._say("sent", lang)

    def items(self, since=0):
        with self._lock:
            return [dict(e) for e in self.feed if e["id"] > since or e["status"] != "done"]

    # ── Doing it ────────────────────────────────────────────────────────
    def _worker(self):
        while True:
            self._wake.wait(timeout=1)
            self._wake.clear()
            while True:
                with self._lock:
                    entry = self._queue.popleft() if self._queue else None
                if entry is None:
                    break
                self._wait_for_quiet()
                entry["status"] = "speaking"
                try:
                    entry["reply"] = self._handle(entry)
                except Exception as e:
                    entry["reply"] = f"(BMO tripped: {type(e).__name__})"
                    log.warning(f"Failed: {e}")
                entry["status"] = "done"

    def _wait_for_quiet(self, limit=60):
        """Don't talk over BMO or someone speaking to it."""
        end = time.time() + limit
        while time.time() < end:
            if self.agent._tts_idle() and getattr(self.agent, "state", "") not in ("listen", "think"):
                return
            time.sleep(0.3)

    def _wait_spoken(self, limit=60):
        """Until BMO has said everything queued (the agent's own wait opens the mic)."""
        end = time.time() + limit
        time.sleep(0.2)
        while time.time() < end and not self.agent._tts_idle():
            time.sleep(0.1)

    def _dialect(self):
        return self.cfg.get("arabic_dialect", "saudi")

    def _arabic_for(self, text):
        lang = getattr(self.agent, "_language", "english")
        return is_arabic(text) or (lang == "arabic" and not re.search(r"[A-Za-z]{3}", text or ""))

    def _handle(self, e):
        a = self.agent
        name, text, kind = e["name"], e["text"], e["kind"]
        # Typed words decide the language; for a button, the phone's page language does.
        arabic = self._arabic_for(text) if text else e.get("lang") == "ar"
        if kind in EMOTIONS:
            face, en, ar = EMOTIONS[kind]
            if a._bmo_faces:
                a._bmo_faces.set_emotion(face)
            line = ar if arabic else en
            a.enqueue(line)
            return line
        if kind == "hi":
            if a._bmo_faces:
                a._bmo_faces.set_emotion("happy")
            line = ((f"{name} بسلّم عليكم كلكم! أهلين!" if name else "في حدا بسلّم عليكم! أهلين!") if arabic else
                    (f"{name} says hi to everyone! Hello!" if name else "Someone says hi to everyone! Hello!"))
            a.enqueue(line)
            return line
        if kind == "selfie":
            a.enqueue((f"{name} طلب سيلفي! تجمعوا!" if arabic else f"{name} wants a selfie! Get together!")
                      if name else ("سيلفي! تجمعوا!" if arabic else "Selfie time! Get together!"))
            self._wait_spoken()
            act = {"action": "take_selfie"}
            if arabic:
                act.update(lang="ar", dialect=self._dialect())
            before = a.state
            a._run_action(act, "selfie", speak=True)
            if a.state == "think" and before != "think":
                a._set_state(before)
            return "📸"
        if kind == "say":
            who = name or ("حدا" if arabic else "Someone")
            line = f"رسالة من {who}: {text}" if arabic else f"Message from {who}: {text}"
            a.enqueue(line)
            return line
        # ask / joke: the brain answers, without tools
        if kind == "joke":
            text = "احكيلنا نكتة قصيرة ومضحكة" if arabic else "Tell us a short, funny joke"
        else:
            who = name or ("حدا" if arabic else "Someone")
            a.enqueue(f"سؤال من {who}: {text}" if arabic else f"{who} asks: {text}")
        reply = self._answer(text, name, arabic)
        self._wait_spoken()
        a.speak_reply(reply, arabic)
        from bmo.brain import strip_speech_tags
        return re.sub(r"\[[A-Z_]+\]", "", strip_speech_tags(reply)).strip()

    def _answer(self, text, name, arabic):
        from bmo.brain import turn_prompt
        a = self.agent
        prompt = turn_prompt(text, arabic, name or None, tashkeel=False, dialect=self._dialect(),
                             expressive=a._fish_arabic) + (
            "\n(OOC: This came from a phone in the room, typed by a guest, not the owner, "
            "so keep it friendly and clean: no swearing, nothing rude. Keep it short.)")
        # Guests get the persona only: nothing about the owner, no journal, no past chat.
        messages = [{"role": "system", "content": a.ai.memory.build_system_prompt(guest=True)},
                    {"role": "user", "content": prompt}]
        reply = a.ai.groq.complete(messages, temperature=0.8) if a.ai.groq else None
        if not reply and a.ai.ollama:
            reply = a.ai.ollama.complete(messages)
        return reply or ("آسف، مخي مش شغال هلأ." if arabic else "Sorry, my brain is offline right now.")

    # ── The QR code on BMO's screen ─────────────────────────────────────
    def qr_image(self):
        """A PNG of the QR code with the address under it; returns its path."""
        import qrcode
        from PIL import Image, ImageDraw, ImageFont
        url = self.url()
        qr = qrcode.QRCode(border=2, box_size=10)
        qr.add_data(url)
        qr.make(fit=True)
        code = qr.make_image(fill_color="black", back_color="white").convert("RGB")
        w = max(code.width, 520)
        img = Image.new("RGB", (w, code.height + 110), "white")
        img.paste(code, ((w - code.width) // 2, 0))
        d = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 26)
            small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 16)
        except OSError:
            font = small = ImageFont.load_default()
        title = "Scan to talk to BMO!"
        d.text(((w - d.textlength(title, font=font)) / 2, code.height + 12), title, fill="black", font=font)
        d.text(((w - d.textlength(url, font=small)) / 2, code.height + 60), url, fill="#555", font=small)
        os.makedirs(DATA_DIR, exist_ok=True)
        path = os.path.join(DATA_DIR, "remote_qr.png")
        img.save(path)
        return path
