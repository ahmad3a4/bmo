"""
Reels: BMO films a short clip, writes and voices a line about it, edits it into a
vertical reel with subtitles, plays it on its screen, and posts it to Instagram
only after you say yes (or give a thumbs up).

  record   rpicam-vid MJPEG, every frame kept; the screen shows a live preview
  write    the vision model looks at three frames, the brain writes a title,
           a voiceover and a caption, in BMO's voice and language
  voice    BMO's own voice (Fish for Arabic, Piper for English) to a WAV
  edit     ffmpeg: 1080x1920, blurred fill, the clip in the middle, title,
           burned-in subtitles, the voiceover
"""
import base64
import datetime
import functools
import io
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import wave

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageStat

from bmo import camera
from bmo.paths import DATA_DIR, SELFIES_DIR
from bmo.log import PRIVATE, get_log

selfie_post_log = get_log("SELFIE-POST")
reel_log = get_log("REEL")

REELS_DIR = os.path.join(DATA_DIR, "reels")
CLIP_S = 8
FPS = 24
REC_CMD = ["rpicam-vid", "-t", "0", "--codec", "mjpeg", "--width", "1296", "--height", "972",
           "--framerate", str(FPS), "-q", "88", "--nopreview", "-o", "-"]
OUT_W, OUT_H = 1080, 1920
VOICE_DELAY = 0.4            # the voiceover starts a moment after the picture
FONT_LATIN = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_ARABIC = "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf"
TEAL, INK = (92, 230, 176), (17, 51, 51)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"


def is_arabic(text):
    return bool(re.search(r"[\u0600-\u06FF]", text or ""))


@functools.lru_cache(maxsize=16)
def _font(size, arabic=False):
    for path in ((FONT_ARABIC, FONT_LATIN) if arabic else (FONT_LATIN,)):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue                    # not installed: try the next one
    return ImageFont.load_default(size=size)


def _text_kw(text):
    # Pillow with libraqm shapes and orders Arabic itself when told the direction.
    return {"direction": "rtl", "language": "ar"} if is_arabic(text) else {}


def _wrap(draw, text, font, width):
    """Lines that fit in width pixels."""
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and draw.textlength(trial, font=font, **_text_kw(trial)) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    return lines


def strip_tags(text):
    """No stage directions ("[بحماس]") or emotion tags in what's shown."""
    return re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]|\([^)]*\)", "", text or "")).strip()


# ── Pictures laid over the video ─────────────────────────────────────────────
def title_png(text, path):
    """The hook at the top: a teal pill with dark text."""
    img = Image.new("RGBA", (OUT_W, 360), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    ar = is_arabic(text)
    font = _font(64, ar)
    lines = _wrap(d, text, font, OUT_W - 200)[:2]
    line_h = 84
    box_h = line_h * len(lines) + 50
    widest = max(d.textlength(l, font=font, **_text_kw(l)) for l in lines) if lines else 0
    box_w = min(OUT_W - 80, int(widest) + 90)
    x0, y0 = (OUT_W - box_w) // 2, 150
    d.rounded_rectangle([x0, y0, x0 + box_w, y0 + box_h], radius=42, fill=TEAL + (240,),
                        outline=INK + (255,), width=5)
    for i, l in enumerate(lines):
        d.text((OUT_W // 2, y0 + 25 + line_h * i + line_h // 2), l, font=font, fill=INK,
               anchor="mm", **_text_kw(l))
    img.save(path)
    return path


def subtitle_png(text, path):
    """One subtitle: big white words with a black outline."""
    ar = is_arabic(text)
    font = _font(68, ar)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    lines = _wrap(probe, text, font, OUT_W - 140)[:3]
    line_h = 92
    img = Image.new("RGBA", (OUT_W, line_h * len(lines) + 30), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, l in enumerate(lines):
        d.text((OUT_W // 2, 15 + line_h * i + line_h // 2), l, font=font, fill="white", anchor="mm",
               stroke_width=7, stroke_fill="black", **_text_kw(l))
    img.save(path)
    return path


def subtitle_chunks(text, duration, start=VOICE_DELAY, words=4):
    """Split the voiceover into short pieces, each on screen while it's being said
    (time shared out by length)."""
    ws = strip_tags(text).split()
    if not ws or duration <= 0:
        return []
    pieces = [" ".join(ws[i:i + words]) for i in range(0, len(ws), words)]
    if len(pieces) > 1 and len(pieces[-1].split()) == 1:      # no lonely last word
        last = pieces.pop()
        pieces[-1] += " " + last
    total = sum(len(p) for p in pieces)
    out, t = [], start
    for p in pieces:
        d = duration * len(p) / total
        out.append((p, round(t, 2), round(t + d, 2)))
        t += d
    return out


def wav_seconds(path):
    with wave.open(path) as w:
        return w.getnframes() / float(w.getframerate())


def color_fix(sheet):
    """An ffmpeg filter that lifts a dark room and takes the edge off a colour cast
    (a room lit only by a screen films blue). Measured on the clip's own frames and
    kept mild: in normal light the camera's own white balance is already right, and
    pushing a dark 8-bit picture harder only shows noise."""
    r, g, b = ImageStat.Stat(Image.open(sheet).convert("RGB")).mean[:3]
    grey = (r + g + b) / 3
    scale = lambda c: min(1.2, max(0.85, (grey / max(c, 1.0)) ** 0.5))
    light = min(0.9, max(0.03, grey / 255))
    gamma = min(1.6, max(1.0, math.log(light) / math.log(0.42)))
    return (f"colorchannelmixer=rr={scale(r):.3f}:gg={scale(g):.3f}:bb={scale(b):.3f},"
            f"eq=gamma={gamma:.2f}:saturation=1.05")


def build_reel(frames, fps, out_path, title="", voice_wav=None, voiceover="", work_dir=None, look=""):
    """The finished reel (MP4, 1080x1920, 30 fps, H.264 + AAC). frames is an MJPEG
    file (JPEGs one after another), as rpicam-vid writes them."""
    work_dir = work_dir or os.path.dirname(out_path)
    n = _count_jpegs(frames)
    clip_s = n / fps if fps else 0
    voice_s = wav_seconds(voice_wav) if voice_wav else 0
    total = min(30.0, max(clip_s, voice_s + VOICE_DELAY + 0.8))
    inputs = ["-f", "mjpeg", "-framerate", f"{fps:.3f}", "-i", frames]
    graph = [f"[0:v]{look + ',' if look else ''}tpad=stop_mode=clone:stop_duration={max(0.0, total - clip_s) + 0.5:.2f},split[a][b]",
             f"[a]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,crop={OUT_W}:{OUT_H},"
             "boxblur=30:2,eq=brightness=-0.15[bg]",
             f"[b]scale={OUT_W}:-2[fg]",
             "[bg][fg]overlay=0:(H-h)/2[v0]"]
    last, k = "v0", 1
    if title:
        inputs += ["-i", title_png(title, os.path.join(work_dir, "title.png"))]
        graph.append(f"[{last}][{k}:v]overlay=0:0[v{k}]")
        last, k = f"v{k}", k + 1
    for i, (piece, a, b) in enumerate(subtitle_chunks(voiceover, voice_s)):
        inputs += ["-i", subtitle_png(piece, os.path.join(work_dir, f"sub{i}.png"))]
        graph.append(f"[{last}][{k}:v]overlay=(W-w)/2:1420:enable='between(t,{a},{b})'[v{k}]")
        last, k = f"v{k}", k + 1
    graph.append(f"[{last}]fps=30,format=yuv420p[vout]")
    if voice_wav:
        inputs += ["-i", voice_wav]
        ms = int(VOICE_DELAY * 1000)
        graph.append(f"[{k}:a]aresample=44100,adelay={ms}|{ms},apad[aout]")
    else:
        inputs += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono"]
        graph.append(f"[{k}:a]anull[aout]")
    cmd = (["ffmpeg", "-y", "-loglevel", "error"] + inputs +
           ["-filter_complex", ";".join(graph), "-map", "[vout]", "-map", "[aout]",
            "-t", f"{total:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-profile:v", "high", "-c:a", "aac", "-b:a", "128k", "-ac", "2",
            "-movflags", "+faststart", out_path])
    r = subprocess.run(cmd, capture_output=True, timeout=300)
    if r.returncode != 0 or not os.path.exists(out_path):
        raise RuntimeError("ffmpeg: " + r.stderr.decode(errors="replace")[-400:])
    return out_path


def _count_jpegs(path):
    with open(path, "rb") as f:
        return f.read().count(b"\xff\xd8\xff")


def _jpegs(path, picks):
    """Some frames (by position, 0..1) from an MJPEG file."""
    data = open(path, "rb").read()
    starts = [m.start() for m in re.finditer(b"\xff\xd8\xff", data)]
    out = []
    for p in picks:
        i = min(len(starts) - 1, int(p * (len(starts) - 1)))
        end = data.find(b"\xff\xd9", starts[i]) + 2
        out.append(data[starts[i]:end])
    return out


def contact_sheet(frames, path):
    """Beginning, middle and end of the clip side by side, for the vision model."""
    shots = [Image.open(io.BytesIO(j)).convert("RGB") for j in _jpegs(frames, (0.1, 0.5, 0.9))]
    w, h = 432, 324
    sheet = Image.new("RGB", (w * 3 + 20, h), "black")
    for i, s in enumerate(shots):
        sheet.paste(s.resize((w, h)), (i * (w + 10), 0))
    sheet.save(path, quality=85)
    return path


# ── Recording ────────────────────────────────────────────────────────────────
class _Recorder:
    """rpicam-vid MJPEG: every frame to a file, and the newest for the screen."""

    def __init__(self, path):
        self.latest, self.count, self.first_at = None, 0, None
        self._out = open(path, "wb")
        self._proc = subprocess.Popen(REC_CMD, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.recording = False
        self._t = threading.Thread(target=self._read, daemon=True)
        self._t.start()

    def _read(self):
        buf = b""
        while True:
            chunk = self._proc.stdout.read1(65536)
            if not chunk:
                return
            buf += chunk
            while True:
                start = buf.find(b"\xff\xd8")
                if start < 0:
                    buf = b""
                    break
                end = buf.find(b"\xff\xd9", start + 2)
                if end < 0:
                    buf = buf[start:]
                    break
                jpg = buf[start:end + 2]
                buf = buf[end + 2:]
                self.latest = jpg
                if self.recording:
                    if self.first_at is None:
                        self.first_at = time.time()
                    self._out.write(jpg)
                    self.count += 1

    def wait_first(self, timeout=6):
        end = time.time() + timeout
        while self.latest is None and time.time() < end and self._proc.poll() is None:
            time.sleep(0.05)
        return self.latest is not None

    def close(self):
        self.recording = False
        self._proc.terminate()
        try:
            self._proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self._proc.kill()
        self._t.join(timeout=3)
        self._out.close()


def _preview_frame(jpg, label=None, rec=None):
    img = Image.open(io.BytesIO(jpg))
    img.draft("RGB", (648, 486))
    img = ImageOps.mirror(img.convert("RGB"))     # like a mirror; the reel itself isn't flipped
    d = ImageDraw.Draw(img)
    if label:
        d.text((img.width // 2, img.height // 2), label, font=_font(img.height // 2), anchor="mm",
               fill="white", stroke_width=8, stroke_fill="black")
    if rec is not None:
        d.ellipse([18, 18, 46, 46], fill=(234, 69, 90))
        d.text((58, 32), f"REC 0:{rec:02d}", font=_font(28), anchor="lm", fill="white",
               stroke_width=3, stroke_fill="black")
    return img


# ── The whole thing ──────────────────────────────────────────────────────────
class ReelMaker:
    LINES = {
        "start":   ("Reel time! I'll film for {s} seconds. Get ready!",
                    "يلا نعمل ريل! رح أصوّر {s} ثواني. جهّزوا حالكم!"),
        "editing": ("Got it! Now let me edit it. Give me a minute!",
                    "صوّرتها! هلأ بدي أعدّلها، استنوني دقيقة."),
        "ask":     ("Want me to post it on Instagram?", "بدك أنزلها ع الإنستغرام؟"),
        "saved":   ("I saved it in my reels folder!", "حفظتها بملف الريلز تبعي!"),
        "busy":    ("I'm already making a reel!", "أنا أصلاً عم بعمل ريل!"),
        "nocam":   ("I don't have a camera hooked up right now.", "ما في كاميرا موصولة فيّ هلأ."),
        "camerr":  ("My camera wouldn't open. Try again?", "كاميرتي ما زبطت، جرّب كمان مرة."),
        "failed":  ("Oops, editing the reel went wrong. Check my logs.", "أوف، تعديل الريل ما زبط. شوف اللوج."),
        "none":    ("I haven't made any reels yet. Say make a reel!", "لسا ما عملت ولا ريل. احكيلي اعمل ريل!"),
        "again":   ("Post my last reel, {title}, on Instagram?", "أنزل آخر ريل، {title}، ع الإنستغرام؟"),
        "s_wait":  ("Let me write a caption for selfie number {n}…", "لحظة، بكتب كابشن للسيلفي رقم {n}…"),
        "s_ask":   ("Post selfie number {n} on Instagram? The caption: {caption}",
                    "أنزل السيلفي رقم {n} ع الإنستغرام؟ الكابشن: {caption}"),
        "s_none":  ("I don't have any selfies yet. Say selfie first!", "ما عندي ولا سيلفي لسا. احكيلي صورني سيلفي!"),
        "s_range": ("I only have {count} selfies.", "عندي بس {count} سيلفي."),
    }

    # ── A selfie for the feed ───────────────────────────────────────────
    @staticmethod
    def selfie_path(number=None):
        """Selfie number N in BMO's album (as it announces them), or the last one.
        Returns (path, number, how many there are)."""
        shots = sorted(f for f in os.listdir(SELFIES_DIR) if f.startswith("selfie_")) \
            if os.path.isdir(SELFIES_DIR) else []
        n = int(number) if number else len(shots)
        if not shots or not 1 <= n <= len(shots):
            return None, n, len(shots)
        return os.path.join(SELFIES_DIR, shots[n - 1]), n, len(shots)

    def offer_selfie(self, number=None, arabic=False, dialect=None, who=None):
        """"Post selfie 15": show it, write a caption, then ask (on its own thread)."""
        arabic = arabic or getattr(self.agent, "_language", "") == "arabic"
        dialect = dialect or self.cfg.get("arabic_dialect", "saudi")
        path, n, count = self.selfie_path(number)
        if not count:
            return self.say("s_none", arabic)
        if not path:
            return self.say("s_range", arabic, count=count)
        who = who or getattr(self.agent, "_last_voice_name", None)
        threading.Thread(target=self._selfie_offer, args=(path, n, arabic, dialect, who),
                         daemon=True, name="selfie-post").start()
        return self.say("s_wait", arabic, n=n)

    def _selfie_offer(self, path, n, arabic, dialect, who):
        a = self.agent
        try:
            square = square_photo(path, os.path.join(DATA_DIR, "ig_tmp", "selfie_post.jpg"))
            media = self._media()
            if media:
                media.show_image(square)
            caption = self.write_caption(self.describe(path), arabic, dialect)
            selfie_post_log.info(f"#{n} {os.path.basename(path)}: {caption}", extra=PRIVATE)
            self._wait_quiet(15)
            act = {"action": "post_photo_file", "path": square, "caption": caption}
            if arabic:
                act.update(lang="ar", dialect=dialect)
            a._pending_confirm = {"act": act, "until": time.time() + 60, "text": "post the selfie", "who": who}
            a.enqueue(self.say("s_ask", arabic, n=n, caption=strip_emoji(caption)))
            a._listen_for_reply = True
        except Exception as e:
            selfie_post_log.error(f"Failed: {type(e).__name__}: {e}")
            a.enqueue(self.say("failed", arabic))

    def write_caption(self, seen, arabic, dialect):
        """An Instagram caption for a selfie, as BMO."""
        lang = (f"in natural everyday {'Jordanian (urban Amman)' if dialect == 'amman' else 'Saudi'} Arabic "
                "dialect, Arabic script (hashtags may mix Arabic and English)" if arabic else "in English")
        prompt = ("You are BMO, the cheerful little game-console robot from Adventure Time, and you run your own "
                  "Instagram account. You took this selfie with your friends.\n"
                  f"What's in it: {seen or 'a fun selfie'}\n\n"
                  f"Write its Instagram caption {lang}: one short, warm, funny line in first person with 1-2 "
                  "emojis, then 3-4 hashtags. Never comment on anyone's body, looks, race or age. "
                  'Reply with JSON only: {"caption": "..."}')
        brain = getattr(getattr(self.agent, "ai", None), "groq", None)
        text = brain.complete([{"role": "user", "content": prompt}], max_tokens=300, temperature=0.9) if brain else ""
        m = re.search(r"\{.*\}", text or "", re.S)
        try:
            caption = json.loads(m.group(0)).get("caption", "") if m else ""
        except ValueError:
            caption = ""
        caption = (caption or "").strip()[:2000]
        return caption or ("سيلفي جديدة مع أصحابي 📸 #بيمو #BMO #selfie" if arabic else
                           "Selfie time with my friends 📸 #BMO #selfie #robot")

    def report(self, text):
        """How posting went, in BMO's language."""
        say = getattr(self.agent, "_say_result", None) or self.agent.enqueue
        say(text)

    def offer_last(self, arabic=False, dialect=None, who=None):
        """"Post the last reel": ask about the newest one again (after a failed post,
        or a no that became a yes)."""
        arabic = arabic or getattr(self.agent, "_language", "") == "arabic"
        dialect = dialect or self.cfg.get("arabic_dialect", "saudi")
        last = self.last
        if not last:
            vids = sorted(f for f in os.listdir(REELS_DIR) if f.startswith("reel_") and f.endswith(".mp4")) \
                if os.path.isdir(REELS_DIR) else []
            if vids:
                video = os.path.join(REELS_DIR, vids[-1])
                try:
                    meta = json.load(open(video[:-4] + ".json"))
                except (OSError, ValueError):
                    meta = {}
                last = {"video": video, "caption": meta.get("caption", ""), "title": meta.get("title", "")}
        if not last:
            return self.say("none", arabic)
        who = who or getattr(self.agent, "_last_voice_name", None)
        # The question is the action's answer, so the agent says it like any result.
        return self._offer(last["video"], last["caption"], arabic, dialect, who,
                           question=self.say("again", arabic, title=last.get("title") or "?"), speak=False)

    def __init__(self, agent, cfg):
        self.agent = agent
        self.cfg = cfg
        self.busy = False
        self.last = None          # {"video", "caption", "title"}

    def say(self, key, arabic, **kw):
        en, ar = self.LINES[key]
        return (ar if arabic else en).format(**kw)

    def start(self, arabic=False, dialect=None, who=None):
        """Called from an action; films and edits on its own thread."""
        arabic = arabic or getattr(self.agent, "_language", "") == "arabic"
        if self.busy:
            return self.say("busy", arabic)
        if not camera.has_camera():
            return self.say("nocam", arabic)
        self.busy = True
        who = who or getattr(self.agent, "_last_voice_name", None)   # their thumbs up can post it
        threading.Thread(target=self._run, args=(arabic, dialect or self.cfg.get("arabic_dialect", "saudi"), who),
                         daemon=True, name="reel").start()
        return self.say("start", arabic, s=CLIP_S)

    def _run(self, arabic, dialect, who):
        a = self.agent
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        work = os.path.join(REELS_DIR, "work_" + stamp)
        os.makedirs(work, exist_ok=True)
        try:
            self._wait_quiet(20)
            frames = os.path.join(work, "clip.mjpeg")
            fps = self._record(frames)
            if not fps:
                a.enqueue(self.say("camerr", arabic))
                return
            a.enqueue(self.say("editing", arabic))
            t0 = time.time()
            sheet = contact_sheet(frames, os.path.join(work, "sheet.jpg"))
            seen = self.describe(sheet)
            script = self.write(seen, arabic, dialect)
            reel_log.info(f"Saw: {seen[:120]!r}", extra=PRIVATE)
            reel_log.info(f"Script: {script}", extra=PRIVATE)
            voice_wav = render_voice(getattr(a, "voice", None), script["voiceover"],
                                     os.path.join(work, "voice.wav"))
            video = os.path.join(REELS_DIR, f"reel_{stamp}.mp4")
            build_reel(frames, fps, video, title=script["title"], voice_wav=voice_wav,
                       voiceover=script["voiceover"], work_dir=work, look=color_fix(sheet))
            with open(video[:-4] + ".json", "w") as f:
                json.dump(dict(script, seen=seen, video=video), f, ensure_ascii=False, indent=2)
            reel_log.info(f"Made {video} in {time.time() - t0:.1f}s")
            self.last = {"video": video, "caption": script["caption"], "title": script["title"]}
            self._wait_quiet(30)
            self.play(video)
            self._offer(video, script["caption"], arabic, dialect, who)
        except Exception as e:
            reel_log.error(f"Failed: {type(e).__name__}: {e}")
            a.enqueue(self.say("failed", arabic))
        finally:
            self.busy = False
            shutil.rmtree(work, ignore_errors=True)

    def _wait_quiet(self, limit):
        end = time.time() + limit
        time.sleep(0.3)
        while time.time() < end and not self.agent._tts_idle():
            time.sleep(0.1)

    def _media(self):
        return getattr(getattr(self.agent, "skills", None), "media", None)

    def _record(self, path):
        """Countdown on the live preview, then CLIP_S seconds. Returns the real frame
        rate, or None if the camera didn't start."""
        media = self._media()
        try:
            with camera.exclusive(timeout=10):
                rec = _Recorder(path)
                try:
                    if not rec.wait_first():
                        return None
                    sfx = getattr(self.agent, "sfx", None)
                    for n in (3, 2, 1):
                        if sfx:
                            sfx.play("wake")
                        self._show_live(rec, media, 1.0, label=str(n))
                    rec.recording = True
                    start = time.time()
                    while time.time() - start < CLIP_S:
                        self._show_live(rec, media, 0.25, rec_s=int(time.time() - start))
                    if sfx:
                        sfx.play("done")
                finally:
                    rec.close()
                took = time.time() - (rec.first_at or start)
                return rec.count / took if rec.count and took > 0 else None
        except camera.CameraBusy:
            return None
        finally:
            if media:
                media.clear()

    @staticmethod
    def _show_live(rec, media, seconds, label=None, rec_s=None):
        end, shown = time.time() + seconds, None
        while time.time() < end:
            jpg = rec.latest
            if media and jpg is not None and jpg is not shown:
                shown = jpg
                media.show_frame(_preview_frame(jpg, label, rec_s))
            time.sleep(0.03)

    # ── Words ───────────────────────────────────────────────────────────
    def describe(self, sheet):
        """What happens in the clip, from three frames. Groq's vision model, then Gemini."""
        with open(sheet, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        msgs = [{"role": "user", "content": [
            {"type": "text", "text": "These are 3 frames (start, middle, end) from a short video filmed by "
                                     "a small robot's camera. In 2 sentences: first the people (how many, "
                                     "what they're doing, any gesture or expression), then the place. Don't "
                                     "read out text on signs or screens unless it's the main thing. Plain "
                                     "facts only."},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]}]
        tries = []
        if self.cfg.get("groq_api_key"):
            tries.append((GROQ_URL, self.cfg["groq_api_key"],
                          self.cfg.get("vision_model", "qwen/qwen3.8-27b"), "low"))
        gemini = (self.cfg.get("provider_keys") or {}).get("gemini")
        if gemini:
            tries.append((GEMINI_URL, gemini, "gemini-3-flash-preview", "low"))
        for url, key, model, effort in tries:
            try:
                r = requests.post(url, headers={"Authorization": f"Bearer {key}"}, timeout=30,
                                  json={"model": model, "messages": msgs, "max_tokens": 700,
                                        "reasoning_effort": effort})
                if r.status_code == 200:
                    text = (r.json()["choices"][0]["message"].get("content") or "").strip()
                    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
                    if text:
                        return text
                reel_log.warning(f"Vision {model}: HTTP {r.status_code} {r.text[:150]}")
            except Exception as e:
                reel_log.warning(f"Vision {model}: {e}")
        return ""

    def write(self, seen, arabic, dialect):
        """Title, voiceover and caption, as BMO."""
        if arabic:
            who = "Jordanian (urban Amman)" if dialect == "amman" else "Saudi"
            lang = (f"Write the title, voiceover and caption in natural everyday {who} Arabic dialect, "
                    "Arabic script, the way friends talk (not formal فصحى). Hashtags may mix Arabic and English.")
        else:
            lang = "Write everything in English."
        prompt = (
            "You are BMO, the cheerful little game-console robot from Adventure Time, and you run your own "
            "Instagram account. You just filmed a short video with your camera eye.\n"
            f"What's in it: {seen or 'something fun happening in front of you'}\n\n"
            "Write a reel for it, like BMO filming its friends: playful and warm, about the people and "
            "what they're doing (or the place, if nobody's there), from BMO's point of view. Don't build it "
            "around signs, posters or text in the background.\n"
            "Reply with JSON only, no other text:\n"
            '{"title": "a 2-5 word hook shown at the top", '
            '"voiceover": "what you say over the video: 1-2 short, funny, warm sentences in first person, '
            'at most 20 words, no emojis, no hashtags", '
            '"caption": "the Instagram caption: one fun line with 1-3 emojis, then 3-5 hashtags"}\n'
            f"{lang} Keep it kind: never comment on anyone's body, looks, race or age.")
        text = ""
        brain = getattr(getattr(self.agent, "ai", None), "groq", None)
        if brain:
            text = brain.complete([{"role": "user", "content": prompt}], max_tokens=500, temperature=0.9) or ""
        return parse_script(text, arabic)

    def play(self, video):
        """The reel on BMO's screen, with its sound."""
        media = self._media()
        if not media:
            return
        try:
            import cv2
            cap = cv2.VideoCapture(video)
            fps = cap.get(cv2.CAP_PROP_FPS) or 30
            audio = video[:-4] + "_preview.wav"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", video, "-vn", "-ac", "1",
                            "-ar", "44100", audio], capture_output=True, timeout=60)
            dev = getattr(getattr(self.agent, "voice", None), "english", None)
            dev = getattr(dev, "_aplay_dev", None) or getattr(getattr(self.agent, "voice", None),
                                                               "_aplay_dev", "default")
            player = subprocess.Popen(["aplay", "-q", "-D", dev, audio],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            t0, i = time.time(), 0
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                i += 1
                due = t0 + i / fps
                if time.time() > due + 0.05:
                    continue                       # behind: skip drawing this one
                img = Image.fromarray(cv2.cvtColor(cv2.resize(frame, (432, 768)), cv2.COLOR_BGR2RGB))
                media.show_frame(img)
                time.sleep(max(0.0, due - time.time()))
            cap.release()
            player.wait(timeout=10)
            os.remove(audio)
            time.sleep(0.5)
        except Exception as e:
            reel_log.warning(f"Preview failed: {e}")
        finally:
            media.clear()

    def _offer(self, video, caption, arabic, dialect, who, question=None, speak=True):
        """Ask before anything goes public; the main loop takes the yes or no."""
        a = self.agent
        router = getattr(a, "skills", None)
        if not getattr(router, "instagram", None):
            if speak:
                a.enqueue(self.say("saved", arabic))
            return self.say("saved", arabic)
        act = {"action": "post_reel", "video": video, "caption": caption}
        if arabic:
            act.update(lang="ar", dialect=dialect)
        a._pending_confirm = {"act": act, "until": time.time() + 60, "text": "post the reel", "who": who}
        question = question or self.say("ask", arabic)
        if speak:
            a.enqueue(question)
        a._listen_for_reply = True
        return question


def square_photo(src, out, size=1080):
    """The photo on a square of its own blurred copy, so Instagram's square crop
    doesn't cut anyone off at the edges."""
    img = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    from PIL import ImageFilter
    bg = ImageOps.fit(img, (size, size)).filter(ImageFilter.GaussianBlur(28))
    bg = Image.eval(bg, lambda v: int(v * 0.8))
    fg = img.copy()
    fg.thumbnail((size, size), Image.LANCZOS)
    bg.paste(fg, ((size - fg.width) // 2, (size - fg.height) // 2))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    bg.save(out, quality=92)
    return out


def strip_emoji(text):
    """For speaking a caption: no emojis, no hashtags."""
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]", "", text or "")
    return re.sub(r"\s+", " ", re.sub(r"#\S+", "", text)).strip()


def parse_script(text, arabic=False):
    """The brain's JSON, or something sensible if it didn't give any."""
    data = {}
    m = re.search(r"\{.*\}", text or "", re.S)
    if m:
        try:
            data = json.loads(m.group(0))
        except ValueError:
            data = {}
    fallback = ({"title": "يوم مع بيمو", "voiceover": "شوفوا شو صوّرت اليوم! أنا بيمو وهاي مغامرتي الصغيرة.",
                 "caption": "مغامرة جديدة مع بيمو 🎮✨ #بيمو #BMO #robot"} if arabic else
                {"title": "A day with BMO", "voiceover": "Look what I filmed today! This is my little adventure.",
                 "caption": "Another BMO adventure 🎮✨ #BMO #robot #adventuretime"})
    out = {}
    for k in ("title", "voiceover", "caption"):
        v = data.get(k)
        out[k] = v.strip() if isinstance(v, str) and v.strip() else fallback[k]
    out["title"] = strip_tags(out["title"])[:60]
    out["voiceover"] = out["voiceover"][:300]
    out["caption"] = out["caption"][:2000]
    return out


def render_voice(voice, text, path):
    """BMO's voice saying text, as a WAV. Fish for Arabic when it's set up, else Piper.
    Returns the path, or None (the reel then has no voiceover)."""
    if voice is None or not strip_tags(text):
        return None
    v = voice
    if hasattr(v, "arabic") and hasattr(v, "english"):
        v = v.arabic if is_arabic(text) else v.english
    if hasattr(v, "_request") and getattr(v, "NAME", "") == "Fish":
        try:
            got = v._request(text.strip())
            if got:
                r, rate = got
                pcm = b"".join(r.iter_content(8192))
                r.close()
                pcm = pcm[:len(pcm) // 2 * 2]
                if pcm:
                    with wave.open(path, "wb") as w:
                        w.setnchannels(1)
                        w.setsampwidth(2)
                        w.setframerate(rate)
                        w.writeframes(pcm)
                    return path
        except Exception as e:
            reel_log.warning(f"Fish voice failed: {e}")
        v = getattr(v, "fallback", None) or v
    if hasattr(v, "render_clips"):
        clips = v.render_clips([text], os.path.dirname(path))
        if clips:
            shutil.move(next(iter(clips.values())), path)
            return path
    return None
