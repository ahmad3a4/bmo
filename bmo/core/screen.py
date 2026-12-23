"""BMO's face on the screen, with the status line and everything drawn around it."""
import glob
import os
import re
import threading
import time

from bmo.core.shared import CFG, S
from bmo.faces import boost_color
from bmo.paths import FACES_DIR, PROJECT_ROOT
from bmo.log import PRIVATE, get_log, once

gui_log = get_log("GUI")
bmo_log = get_log("BMO")
games_log = get_log("GAMES")

# Each of these is optional: BMO runs without the ones that can't load.
try:
    from bmo.hud import BMOHud
except ImportError:
    BMOHud = None
try:
    from bmo.media import MediaDisplay
except ImportError:
    MediaDisplay = None
try:
    from bmo.games import GamesLauncher
except ImportError:
    GamesLauncher = None
try:
    from bmo.ambient import AmbientMode
except ImportError:
    AmbientMode = None
try:
    import arabic_reshaper
    from bidi import get_display
    HAS_RTL = True
except ImportError:
    HAS_RTL = False

_ARABIC_CHARS = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")


def rtl_for_tk(text, measure, width):
    """Tk draws text left to right with unjoined letters, so Arabic came out
    backwards. Join the letters (reshape) and put each line in display order
    (bidi). Lines are broken here, in reading order, so a long sentence starts
    on the top line instead of Tk wrapping the reversed text."""
    if not (HAS_RTL and _ARABIC_CHARS.search(text or "")):
        return text
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and measure(arabic_reshaper.reshape(trial)) > width:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return "\n".join(get_display(arabic_reshaper.reshape(line)) for line in lines)


class Screen:
    """The part of the agent that draws."""

    def _start_gui(self):
        try:
            import tkinter as tk
            self._root = tk.Tk()
            self._root.title(f"{self._name} Assistant")

            # BMO Colors — match the brighter mint green face background.
            # Boosted via config for washed-out TFT panels (1.0 = unchanged).
            sat_boost = CFG.get("face_saturation_boost", 1.0)
            val_boost = CFG.get("face_brightness_boost", 1.0)
            self.BMO_BG = boost_color("#82D4A4", sat_boost, val_boost)
            self.BMO_FG = boost_color("#113333", sat_boost, val_boost)

            self._root.configure(bg=self.BMO_BG)
            self._root.attributes("-fullscreen", True)

            self._canvas = tk.Canvas(self._root, bg=self.BMO_BG, highlightthickness=0)
            self._canvas.pack(fill=tk.BOTH, expand=True)

            # ── Face System Setup ─────────────────────────────────────────────
            self._face_frames = {}
            self._face_idx    = {}

            # Code-drawn faces (BMOFaces) is now the primary system.
            # PNG loading is kept as a legacy fallback only.
            face_dir = FACES_DIR
            state_map = {
                S.IDLE:    "idle",
                S.LISTEN:  "listening",
                S.THINK:   "thinking",
                S.SPEAK:   "speaking",
                S.WARMUP:  "warmup",
                S.ERROR:   "error",
                "capturing": "capturing",
            }
            if os.path.exists(face_dir):
                for state, folder in state_map.items():
                    pattern = os.path.join(face_dir, folder, "*.png")
                    files   = sorted(glob.glob(pattern))
                    frames  = [tk.PhotoImage(file=f) for f in files]
                    self._face_frames[state] = frames
                    self._face_idx[state]    = 0

            self._add_screen_extras()

            import tkinter.font as tkfont
            self._status_font = tkfont.Font(root=self._root, family="monospace", size=18, weight="bold")
            self._status_var = tk.StringVar(value="Initialising...")
            tk.Label(self._root, textvariable=self._status_var,
                     bg=self.BMO_BG, fg=self.BMO_FG,
                     font=self._status_font, wraplength=700).place(
                         relx=0.5, rely=0.88, anchor=tk.CENTER)

            self._pulse = 0
            # Defer first draw until window is fully rendered so
            # winfo_width() / winfo_height() return real pixel values.
            self._root.update_idletasks()
            self._root.after(100, self._draw_ui)
            # Asked only before the window opens, the desktop often misses it and BMO stays small.
            self._root.after(500, lambda: self._root.attributes("-fullscreen", True))
            self._root.bind("<Return>", self._ptt_toggle)
            self._root.bind("<Escape>", lambda e: self.quit())
            self._root.bind("<space>",  self._do_interrupt)
            self._root.protocol("WM_DELETE_WINDOW", self.quit)
            self._root.mainloop()
        except Exception as e:
            gui_log.warning(f"Tkinter unavailable: {e}. Running headless.")
            self.headless = True

    def _add_screen_extras(self):
        """Clock and song (HUD), photos and video, ambient mode, games."""
        # ── HUD ────────────────────────────────────────────────────────────
        if BMOHud:
            self._hud = BMOHud(
                canvas=self._canvas,
                spotify_skill=self.skills.spotify,
                cfg=CFG,
            )

        # ── Media Display ─────────────────────────────────────────────────
        if MediaDisplay:
            try:
                media = MediaDisplay(
                    canvas=self._canvas,
                    root=self._root,
                    base_dir=PROJECT_ROOT,
                )
                self.skills.set_media(media)
                bmo_log.info("Media display ready.")
            except Exception as e:
                bmo_log.warning(f"Media display error: {e}")

        # ── Ambient Mode ──────────────────────────────────────────────────
        if AmbientMode:
            self._ambient = AmbientMode(
                media_display=getattr(self.skills, "media", None),
                face_system=self._bmo_faces
            )
            self.skills.set_ambient(self._ambient)
            bmo_log.info("Ambient Mode ready.")

        # ── Games Launcher ────────────────────────────────────────────────
        if GamesLauncher:
            try:
                self._root._bmo_bg = self.BMO_BG  # store so launcher can restore
                games = GamesLauncher(
                    cfg=CFG,
                    root=self._root,
                    bmo_faces=self._bmo_faces,
                    canvas=self._canvas,
                )
                self.skills.set_games(games)
                games_log.info("RetroArch launcher ready.")
            except Exception as e:
                games_log.warning(f"Launcher init error: {e}")

    def _draw_ui(self):
        if not self._root:
            return
        # The next frame is always scheduled, in `finally`: before, any error
        # in a frame skipped the reschedule and the face froze for good.
        delay = 100
        try:
            media = getattr(self.skills, "media", None)
            if media and media.is_active():
                self._pulse += 1
                return

            c = self._canvas
            w = c.winfo_width()  or 800
            h = c.winfo_height() or 480
            c.delete("all")

            # ── Full Screen Center ────────────────────────────────────────
            cx, cy = w // 2, h // 2
            s = self.state

            # Poll Spotify state every 10 seconds in a background thread to avoid API rate limits
            now = time.time()
            if getattr(self, "_spotify_poll_active", False) is False and (now - getattr(self, "_spotify_last_poll", 0) > 10.0):
                self._spotify_last_poll = now
                self._spotify_poll_active = True
                def poll_sp():
                    try:
                        if hasattr(self.skills, "spotify") and getattr(self.skills, "spotify", None):
                            info = self.skills.spotify.current_track_info()
                            self._spotify_playing = bool(info and info.get("is_playing"))
                        else:
                            self._spotify_playing = False
                    except Exception:
                        self._spotify_playing = False
                    finally:
                        self._spotify_poll_active = False
                threading.Thread(target=poll_sp, daemon=True).start()

            # ── Face Display ──────────────────────────────────────────────
            face_cx, face_cy = cx, cy

            # Prioritize code-drawn face ("just coding no pics")
            if self._bmo_faces:
                cur_em = self._bmo_faces._emotion
                # 'rude' and other explicit emotions always win over state-based emotion
                if cur_em == "rude":
                    emotion = "rude"
                elif s == S.SPEAK and cur_em != "idle":
                    # Use the specific emotion set by enqueue()
                    emotion = cur_em
                elif s == S.IDLE and getattr(self, "_spotify_playing", False):
                    # BMO is playing Spotify music in IDLE state — go DJ Mode!
                    emotion = "music"
                elif s == S.IDLE and cur_em in ("sleep", "sad"):
                    # Mood face from BMO's inner life (sleepy at night, lonely when ignored)
                    emotion = cur_em
                else:
                    emotion = self._bmo_faces.emotion_for_state(s)

                # Make the face take up the full screen
                self._bmo_faces.draw(c, face_cx, face_cy, self._pulse, emotion)

            elif self._face_frames.get(s) or self._face_frames.get(S.IDLE, []):
                # Fallback to PNGs only if code-drawn system is unavailable
                frames = self._face_frames.get(s) or self._face_frames.get(S.IDLE, [])
                fps_div = 6 if s in (S.SPEAK, S.THINK) else 12
                idx = (self._pulse // fps_div) % len(frames)
                img = frames[idx]
                c.create_image(face_cx, face_cy, image=img, anchor="center")

            # ── HUD overlay (always on top) ───────────────────────────────
            if self._hud:
                self._hud.draw(c)

            self._pulse += 1
            if self._bmo_faces:
                delay = 33 # ~30 FPS for fluid animation
            else:
                delay = 100 if s in (S.SPEAK, S.THINK) else 150
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            if err != getattr(self, "_last_draw_error", None):  # once per new error, not 30x a second
                self._last_draw_error = err
                gui_log.exception(f"Face frame failed: {err}")
        finally:
            try:
                self._root.after(delay, self._draw_ui)
            except Exception:
                pass  # the window is gone (shutting down)

    def _set_state(self, state, msg=""):
        self.state = state
        self.led.set(state)
        if msg:
            get_log(state.upper()).info(msg, extra=PRIVATE if state == S.SPEAK else None)
        if self._root and not self.headless:
            try:
                self._status_var.set(rtl_for_tk(msg or state, self._status_font.measure, 680))
            except Exception as e:
                if not self._exiting:
                    once(gui_log, f"Couldn't show the status line: {e}")

    def _clear_media(self):
        """Take the photo, video or QR code off the screen."""
        media = getattr(self.skills, "media", None)
        if media:
            media.clear()
