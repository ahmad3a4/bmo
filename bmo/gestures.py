"""
Gesture control: BMO watches its camera for hand signs.

  open palm, held       while BMO talks         -> it stops talking
  wave                  while BMO is idle       -> it listens, like "hey BMO"
  thumbs up / down      after "are you sure?"   -> yes / no
                        otherwise               -> a happy / sad face
  peace sign, held      while BMO is idle       -> selfie
  love-you sign         while BMO is idle       -> BMO says it loves you back

MediaPipe's gesture model runs on the Pi (about 45 ms a frame on a Pi 5) on a
640x480 stream; frames are never saved or sent anywhere. It looks a few times a
second, and faster once it sees a hand. The camera is shared: when a selfie, a look
or face ID needs it, the watcher lets go within a frame and starts again a few
seconds later.
"""
import atexit
import collections
import os
import subprocess
import threading
import time
import urllib.request

from bmo import camera
from bmo.paths import DATA_DIR

MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/gesture_recognizer/"
             "gesture_recognizer/float16/latest/gesture_recognizer.task")
MODEL_PATH = os.path.join(DATA_DIR, "models", "gesture_recognizer.task")

W, H, FPS = 640, 480, 10      # 640 rows have no padding; 320x240 does
SLOW, FAST = 0.25, 0.0        # seconds between looks: no hand lately / a hand in view
HAND_SEEN_S = 4               # how long "a hand in view" lasts

NAMES = {"Open_Palm": "palm", "Thumb_Up": "thumb_up", "Thumb_Down": "thumb_down",
         "Victory": "victory", "ILoveYou": "love", "Closed_Fist": "fist", "Pointing_Up": "point"}

# Seconds a sign is held before it counts, and before the same one counts again.
HOLD = {"palm": 0.5, "thumb_up": 0.6, "thumb_down": 0.6, "victory": 0.8, "love": 0.8}
COOLDOWN = {"palm": 2, "wave": 4, "thumb_up": 3, "thumb_down": 3, "victory": 20, "love": 10}


class Detector:
    """Turns per-frame guesses into gestures: a sign held long enough, or a wave."""

    def __init__(self, min_score=0.55, min_hand=0.08):
        self.min_score = min_score
        self.min_hand = min_hand     # smallest hand (fraction of the frame's height)
        self.frames = collections.deque()    # (t, sign or None, hand x or None)
        self.last_fired = {}

    def feed(self, t, sign=None, score=0.0, x=None, size=1.0):
        """One frame: the model's sign name ("Open_Palm"…, or None for no hand), its
        score, the hand's x (0..1) and height. Returns a gesture name or None."""
        name = NAMES.get(sign) if score >= self.min_score and size >= self.min_hand else None
        hand = x is not None and size >= self.min_hand
        self.frames.append((t, name, x if hand else None))
        while self.frames and t - self.frames[0][0] > 2.0:
            self.frames.popleft()
        gesture = self._wave(t) or self._held(t)
        if gesture:
            self.last_fired[gesture] = t
            self.frames.clear()      # the same hold doesn't fire twice
        return gesture

    def _ready(self, gesture, t):
        return t - self.last_fired.get(gesture, -1e9) >= COOLDOWN.get(gesture, 3)

    def _held(self, t):
        for name, secs in HOLD.items():
            recent = [f for f in self.frames if t - f[0] <= secs]
            if len(recent) < 3 or t - recent[0][0] < secs * 0.7:
                continue
            same = [f for f in recent if f[1] == name]
            if len(same) / len(recent) < 0.75 or not self._ready(name, t):
                continue
            xs = [f[2] for f in same if f[2] is not None]
            if name == "palm" and xs and max(xs) - min(xs) > 0.08:
                continue             # a moving palm is a wave, not "stop"
            return name
        return None

    def _wave(self, t):
        """An open hand going side to side: two turns, across a tenth of the frame."""
        xs = [f[2] for f in self.frames if t - f[0] <= 1.8 and f[2] is not None
              and f[1] in ("palm", None)]
        palms = sum(1 for f in self.frames if t - f[0] <= 1.8 and f[1] == "palm")
        if len(xs) < 5 or palms < 2 or max(xs) - min(xs) < 0.10 or not self._ready("wave", t):
            return None
        turns, direction, anchor = 0, 0, xs[0]
        for x in xs[1:]:
            if abs(x - anchor) < 0.025:
                continue
            d = 1 if x > anchor else -1
            if direction and d != direction:
                turns += 1
            direction, anchor = d, x
        return "wave" if turns >= 2 else None


def ensure_model(path=MODEL_PATH):
    """The model file (8 MB), downloaded once."""
    if os.path.exists(path) and os.path.getsize(path) > 1_000_000:
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    print("[GESTURE] Downloading the gesture model (8 MB)...", flush=True)
    tmp = path + ".part"
    urllib.request.urlretrieve(MODEL_URL, tmp)
    os.replace(tmp, path)
    return path


class GestureWatcher:
    def __init__(self, on_gesture, should_look=None, min_score=0.55, min_hand=0.08):
        """on_gesture(name) is called on its own thread; should_look() says whether
        anything would come of a gesture right now (no point looking otherwise)."""
        self.on_gesture = on_gesture
        self.should_look = should_look or (lambda: True)
        self.detector = Detector(min_score, min_hand)
        self.running = True
        self._hand_at = 0.0
        self._frame = None
        self._frame_n = 0
        self._cond = threading.Condition()
        self.frames_seen = 0
        self._proc = None
        atexit.register(self.stop)
        threading.Thread(target=self._loop, daemon=True, name="gestures").start()

    def stop(self):
        """Stop watching and free the camera now (also run at exit)."""
        self.running = False
        proc = self._proc
        if proc and proc.poll() is None:
            proc.terminate()

    # ── The camera ──────────────────────────────────────────────────────
    def _loop(self):
        try:
            recognizer = self._recognizer()
        except Exception as e:
            print(f"[GESTURE] Off: {type(e).__name__}: {e}", flush=True)
            return
        print("[GESTURE] Watching for hand signs.", flush=True)
        while self.running:
            if camera.wanted() or not self.should_look():
                time.sleep(0.5)
                continue
            try:
                with camera.exclusive(timeout=0.5, background=True):
                    self._watch(recognizer)
            except camera.CameraBusy:
                time.sleep(1)
                continue
            except Exception as e:
                print(f"[GESTURE] Camera trouble: {e}", flush=True)
                time.sleep(10)
            time.sleep(3)    # someone else wanted the camera: let them have it

    def _recognizer(self):
        from mediapipe.tasks.python import BaseOptions, vision
        opts = vision.GestureRecognizerOptions(
            base_options=BaseOptions(model_asset_path=ensure_model()),
            running_mode=vision.RunningMode.VIDEO, num_hands=1)
        return vision.GestureRecognizer.create_from_options(opts)

    def _read(self, proc):
        """Keep only the newest frame, so a slow look never falls behind."""
        size = W * H * 3 // 2
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            with self._cond:
                self._frame, self._frame_n = buf, self._frame_n + 1
                self._cond.notify_all()
        with self._cond:
            self._frame = None
            self._cond.notify_all()

    def _watch(self, recognizer):
        import cv2
        import mediapipe as mp
        import numpy as np
        proc = subprocess.Popen(
            ["rpicam-vid", "-t", "0", "-n", "--codec", "yuv420", "--width", str(W), "--height", str(H),
             "--framerate", str(FPS), "-o", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)   # buffered: read() waits for a whole frame
        self._proc = proc
        reader = threading.Thread(target=self._read, args=(proc,), daemon=True)
        reader.start()
        seen = 0
        try:
            while self.running and not camera.wanted() and self.should_look():
                with self._cond:
                    self._cond.wait_for(lambda: self._frame_n != seen or not reader.is_alive(), timeout=2)
                    buf, n = self._frame, self._frame_n
                if buf is None or n == seen:
                    if not reader.is_alive():
                        break
                    continue
                seen = n
                yuv = np.frombuffer(buf, np.uint8).reshape(H * 3 // 2, W)
                rgb = cv2.cvtColor(yuv, cv2.COLOR_YUV2RGB_I420)
                now = time.monotonic()
                result = recognizer.recognize_for_video(
                    mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), int(now * 1000))
                self.frames_seen += 1
                self._look(now, result)
                time.sleep(FAST if now - self._hand_at < HAND_SEEN_S else SLOW)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()

    def _look(self, now, result):
        sign, score, x, size = None, 0.0, None, 0.0
        if result.hand_landmarks:
            pts = result.hand_landmarks[0]
            x = pts[9].x      # the middle knuckle: steadier than the fingertips
            ys = [p.y for p in pts]
            size = max(ys) - min(ys)
            self._hand_at = now
            if result.gestures and result.gestures[0]:
                top = result.gestures[0][0]
                sign, score = top.category_name, top.score
        gesture = self.detector.feed(now, sign, score, x, size)
        if gesture:
            print(f"[GESTURE] {gesture}", flush=True)
            # Its own thread: a selfie needs the camera this thread is holding.
            threading.Thread(target=self.on_gesture, args=(gesture,), daemon=True).start()
