"""How BMO hears: the wake word, conversation mode, push-to-talk and recording."""
import time
import wave

import numpy as np

from bmo.conversation import SpeechCatcher, for_bmo
from bmo.core.devices import best_sr, get_in_dev, sd
from bmo.core.shared import CFG, S
from bmo.core.speaking import CHUNK, SR, to_16k
from bmo.vad import Endpointer
from bmo.log import PRIVATE, get_log

wake_log = get_log("WAKE")
convo_log = get_log("CONVO")
rec_log = get_log("REC")

TMP_WAV = "/tmp/aria_in.wav"
MIC_RETRY_S = 3   # how often to look for a microphone that dropped out


def write_wav(samples, rate):
    """Save one recording (-1.0 to 1.0) where speech-to-text and voice ID read it."""
    pcm = (np.clip(np.nan_to_num(samples.flatten()), -1.0, 1.0) * 32767).astype(np.int16)
    with wave.open(TMP_WAV, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())
    return TMP_WAV


class Listening:
    """The part of the agent that listens."""

    def _wait_for_trigger(self):
        """Wait until somebody wants something. Returns how: WAKE (word), PTT (the Enter key),
        WAVE, VOICE (conversation mode), REPLY (BMO asked something), GESTURE_REPLY, or
        RETRY when the microphone is gone."""
        ww_name = CFG.get("wake_word_model", "alexa")
        if not self._mic_down:
            self._set_state(S.IDLE, self._idle_status(ww_name))
        self.ptt_ev.clear()
        self._voice, self._voice_addressed = None, False
        if self.oww:
            self.oww.reset()

        if not self.oww and not self.convo.on:
            while True:
                if self._listen_for_reply and self._tts_idle():
                    self._listen_for_reply = False
                    return "REPLY"
                if self._gesture_ev.is_set():
                    return self._gesture_trigger()
                if self.convo.on:
                    break   # the mic loop below listens for speech
                if self.ptt_ev.wait(timeout=0.5):
                    self.ptt_ev.clear()
                    self._listen_for_reply = False
                    return "PTT"

        in_dev = get_in_dev()
        if in_dev is not None:
            self._mic_named = True
        elif self._mic_down and self._mic_named:
            # Don't settle for the default input: it may be one that hears nothing.
            return self._mic_lost("still unplugged")
        in_sr = best_sr(in_dev)
        in_chunk = int(CHUNK * (in_sr / SR))
        thresh     = CFG.get("wake_threshold", 0.5)
        thresh_tts = CFG.get("wake_threshold_during_tts", 0.6)
        last_tts   = 0.0  # BMO also talks while idle: alarms, check-ins, its inner life
        self._catcher = None    # conversation mode's speech finder
        self._held    = None    # why conversation mode can't listen right now (logged once)

        try:
            with sd.InputStream(samplerate=in_sr, channels=1, dtype="int16",
                                 blocksize=in_chunk, device=in_dev) as stream:
                if self._mic_down:
                    stream.read(in_chunk)   # it really delivers sound again
                    self._mic_down = False
                    wake_log.info("The microphone is back.")
                    self._set_state(S.IDLE, self._idle_status(ww_name))
                while True:
                    capturing = bool(self._catcher and self._catcher.capturing)
                    if self._listen_for_reply and self._tts_idle() and not capturing:
                        # BMO just asked something on its own — listen once for
                        # the answer, no wake word needed.
                        self._listen_for_reply = False
                        return "REPLY"
                    if self.ptt_ev.is_set():
                        self.ptt_ev.clear()
                        self._listen_for_reply = False
                        return "PTT"
                    if self._gesture_ev.is_set():
                        return self._gesture_trigger()
                    if self.convo.expired() and self._tts_idle() and not capturing:
                        self._say_result(self.convo.turn_off(timed_out=True))
                        self._set_state(S.IDLE, self._idle_status(ww_name))
                    data, _ = stream.read(in_chunk)
                    raw = np.frombuffer(data, dtype=np.int16).flatten()
                    audio = to_16k(raw, in_sr)

                    speaking = not self._tts_idle()
                    if speaking:
                        last_tts = time.time()
                    elif last_tts and time.time() - last_tts > 1.0 and self.oww:
                        # BMO's own voice lingers in the wake model's window right
                        # after it stops; flush it before going back to sensitive.
                        self.oww.reset()
                        last_tts = 0.0

                    # ── Conversation mode: speech itself is the trigger ──
                    if self.convo.on:
                        if self._convo_listen(raw, audio, in_sr, speaking):
                            return "VOICE"
                    elif self._catcher is not None:
                        self._catcher = None
                        self._set_state(S.IDLE, self._idle_status(ww_name))

                    woke = self._wake_word_in(audio, thresh_tts if last_tts else thresh)
                    if woke:
                        wake_log.info(f"'{woke[0]}' score={woke[1]:.2f}")
                        self.oww.reset()
                        if self._catcher and self._catcher.capturing:
                            # Said inside speech conversation mode is already
                            # recording: keep recording, it's for BMO.
                            self._voice_addressed = True
                            continue
                        if speaking:
                            self._stop_speaking()
                        self._listen_for_reply = False
                        return "WAKE"
        except Exception as e:
            return self._mic_lost(e)

    def _convo_listen(self, raw, audio, rate, speaking):
        """Conversation mode takes one chunk of sound. True when it caught something said,
        which is then in self._voice."""
        if self._catcher is None:
            self._catcher = SpeechCatcher(rate, silence_s=CFG.get("silence_duration", 1.0),
                                          max_s=self.convo.max_seconds)
        catcher, idle = self._catcher, self._idle_status(CFG.get("wake_word_model", "alexa"))
        why = self._convo_hold(speaking)
        if why:
            if catcher.capturing:
                self._set_state(S.IDLE, idle)
            catcher.reset()
            if why != self._held and why != "talking":
                convo_log.info(f"Not listening: {why}.")
            self._held = why
            return False
        if self._held and self._held != "talking":
            convo_log.info("Listening again.")
        self._held = None
        event = catcher.feed(raw, audio)
        if event == "start":
            self._set_state(S.LISTEN, "Listening...")
        elif event == "done":
            if catcher.full and self._spotify_playing:
                # 15 s of "speech" with no pause while music plays: the song.
                convo_log.info("Sound without a pause while music plays: a song, not someone talking.")
            elif catcher.voiced_seconds >= catcher.MIN_VOICED_S:
                convo_log.info(f"Heard {catcher.voiced_seconds:.1f}s of speech.")
                self._voice = (catcher.take(), rate)
                self._listen_for_reply = False
                return True
            catcher.reset()   # a song, a cough or a laugh
            self._set_state(S.IDLE, idle)
        return False

    def _mic_lost(self, why):
        """The microphone dropped out (unplugged, a USB hiccup): look for it again every
        few seconds. BMO used to wait for Enter here, deaf until someone found a keyboard."""
        if not self._mic_down:
            self._mic_down = True
            wake_log.warning(f"Lost the microphone ({why}). Looking for it every {MIC_RETRY_S} seconds.")
            self._set_state(S.ERROR, "I can't hear! Is my microphone plugged in?")
        if self.ptt_ev.wait(timeout=MIC_RETRY_S):
            self.ptt_ev.clear()
            self._listen_for_reply = False
            return "PTT"
        try:   # the audio library only sees a re-plugged microphone after a restart of its own
            sd._terminate()
            sd._initialize()
        except Exception as e:
            wake_log.warning(f"Audio restart failed: {e}")
        return "RETRY"

    def _idle_status(self, ww_name):
        if self.convo.on:
            return self.convo.status(self._language)
        return f"Listening for '{ww_name}'..."

    def _convo_hold(self, speaking):
        """Why conversation mode can't take speech right now, or None."""
        now = time.time()
        if speaking or now - self._last_tts_end < 0.5 or now - self.sfx.last_play < 0.4:
            return "talking"         # BMO's own voice and chimes
        if self.recording.is_set():
            return "push-to-talk"
        # Not Spotify: BMO has no Spotify speaker of its own, so the music plays on
        # the PC, a phone or the TV, often too far away for the mic to hear. The mic
        # decides instead (a song caught in the room is dropped below).
        if self._ambient and self._ambient.is_active():
            return "relax mode is on"
        if getattr(self.reels, "busy", False):
            return "making a reel"
        games = getattr(self.skills, "games", None)
        if games and getattr(games, "running", False):
            return "a game is running"
        return None

    def _save_voice(self):
        """Write what conversation mode caught to the recording file."""
        audio, sr = self._voice
        self._voice = None
        if audio is None or not len(audio):
            return None
        self._last_rec_evidence = "strong"
        self._set_state(S.THINK, "Thinking...")
        return write_wav(audio, sr)

    def _overheard_for_me(self, user_text):
        """Conversation mode heard this without the wake word: was it said to BMO?"""
        since = time.time() - self._last_tts_end if self._last_tts_end else None
        groq = getattr(self.ai, "groq", None)

        def ask(messages):
            return groq.complete(messages, max_tokens=300, temperature=0.0, timeout=8) if groq else None

        t0 = time.time()
        yes = for_bmo(user_text, since, " ".join(self._last_said), ask)
        convo_log.info(f"{'For BMO' if yes else 'Not for BMO'} ({time.time() - t0:.2f}s): {user_text}", extra=PRIVATE)
        return yes

    def _record(self, ptt=False):
        """Record until they stop talking (or let go of Enter). The file's path, or None."""
        self._stop_recording.clear()
        self._set_state(S.LISTEN, "Listening...")
        self.sfx.play("wake")
        # No sleep — start recording immediately for faster response
        in_dev = get_in_dev()
        sr  = best_sr(in_dev)
        buf = []

        sil_thresh = CFG.get("silence_threshold", 0.006)
        sil_dur    = CFG.get("silence_duration",   1.5)
        max_t      = CFG.get("max_record_seconds", 25)
        self._last_rec_evidence = None

        if ptt:
            def cb(d, f, t, s): buf.append(d.copy())
            try:
                sd.stop(); time.sleep(0.1)
                with sd.InputStream(samplerate=sr, channels=1,
                                    callback=cb, device=in_dev):
                    while self.recording.is_set():
                        sd.sleep(50)
            except Exception as e:
                rec_log.warning(f"PTT error: {e}")
        else:
            chunk_d  = 0.03          # 30ms chunks — also a valid webrtcvad frame length
            chunk_sz = int(sr * chunk_d)
            n_sil    = int(sil_dur / chunk_d)
            n_max    = int(max_t / chunk_d)
            sil_cnt  = 0
            rec_cnt  = 0
            done     = False
            ep = Endpointer(sr, silence_s=sil_dur,
                            no_speech_s=CFG.get("no_speech_timeout", 3.5))

            def cb(d, f, t, s):
                nonlocal sil_cnt, rec_cnt, done
                buf.append(d.copy())
                rec_cnt += 1
                if ep.available:
                    if ep.push(d[:, 0]):
                        done = True
                    return
                # Loudness fallback, only when webrtcvad can't run.
                vol = np.linalg.norm(d) / max(np.sqrt(len(d)), 1)
                # Ignore silence for the first ~450ms to give user time to start
                if rec_cnt < 15:
                    return
                sil_cnt = sil_cnt + 1 if vol < sil_thresh else 0
                if sil_cnt >= n_sil:
                    done = True

            try:
                rec_log.info(f"Starting recording (SR={sr}, Dev={in_dev})")
                sd.stop(); time.sleep(0.1)
                vols = []
                with sd.InputStream(samplerate=sr, channels=1, callback=cb,
                                    device=in_dev, blocksize=chunk_sz):
                    while not done and rec_cnt < n_max and not self._stop_recording.is_set():
                        # Calculate volume for logging (callback already does it but we want to see it)
                        if buf:
                            latest = buf[-1]
                            v = np.linalg.norm(latest) / max(np.sqrt(len(latest)), 1)
                            vols.append(v)
                        sd.sleep(int(chunk_d * 1000))

                duration = rec_cnt * chunk_d
                if ep.available:
                    self._last_rec_evidence = ep.evidence
                    rec_log.info(f"Finished. Duration: {duration:.1f}s, speech: {ep.voiced_seconds:.1f}s "
                                 f"({ep.evidence})")
                else:
                    avg_vol = np.mean(vols) if vols else 0
                    rec_log.info(f"Finished. Duration: {duration:.1f}s, Avg Vol: {avg_vol:.5f}")
            except Exception as e:
                rec_log.warning(f"Adaptive error: {e}")

        if not buf:
            return None
        return write_wav(np.concatenate(buf, axis=0), sr)

    def _no_speech(self, src):
        """Nobody actually spoke: a false wake, or no answer to something BMO asked."""
        if src == "REPLY":
            if self._pending_confirm:
                self._pending_confirm = None  # no answer means no
            elif self._checkin_pending:
                self._checkin_pending = False
            else:
                self.life.on_no_reply()
        rec_log.info("No speech heard — back to idle.")
        self._set_state(S.IDLE, "No speech detected.")

    def _ptt_toggle(self, _=None):
        if self.recording.is_set():
            self.recording.clear()
        elif self.state == S.IDLE:
            self.recording.set()
            self.ptt_ev.set()
