"""Microphone lookup, the small sounds, and the optional LEDs."""
import os
import subprocess
import threading
import time

import sounddevice as sd

from bmo.core.shared import CFG
from bmo.paths import PROJECT_ROOT
from bmo.log import get_log, once

log = get_log("LED")


def resolve_device(key, inp=True):
    req = CFG.get(key)
    if req in (None, "", "default"):
        return None
    try:
        devs = sd.query_devices()
        ck   = "max_input_channels" if inp else "max_output_channels"
        if str(req).isdigit():
            idx = int(req)
            return idx if 0 <= idx < len(devs) else None
        low = str(req).lower()
        for i, d in enumerate(devs):
            if d.get(ck, 0) > 0 and low in d.get("name", "").lower():
                return i
    except Exception as e:
        once(get_log("SOUND"), f"Couldn't look for the {'microphone' if inp else 'speaker'}: {e}")
    return None


def get_in_dev():
    return resolve_device("input_device", inp=True)


def best_sr(dev):
    for r in [CFG.get("input_sample_rate"), 48000, 44100, 16000]:
        if not r:
            continue
        try:
            sd.check_input_settings(device=dev, samplerate=r,
                                     channels=1, dtype="int16")
            return r
        except Exception as e:
            get_log("SOUND").debug(f"The microphone can't do {r} Hz: {e}")
    return 44100


class SoundFX:
    SOUNDS = {
        "wake":    "sounds/wake.wav",
        "done":    "sounds/done.wav",
        "error":   "sounds/error.wav",
    }

    def __init__(self, enabled=True):
        self.enabled = enabled
        base = PROJECT_ROOT
        self._paths = {k: os.path.join(base, v) for k, v in self.SOUNDS.items()}

    last_play = 0.0   # conversation mode doesn't take BMO's own chimes for speech

    def play(self, name):
        if not self.enabled:
            return
        path = self._paths.get(name)
        if path and os.path.exists(path):
            self.last_play = time.time()
            try:
                p = subprocess.Popen(["aplay", "-q", path],
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                # Reap it when it ends; a forgotten Popen logs "subprocess is still running".
                threading.Thread(target=p.wait, daemon=True).start()
            except Exception as e:
                once(get_log("SOUND"), f"Couldn't play the {name} sound: {e}")


class LEDController:
    def __init__(self, cfg):
        self.enabled = cfg.get("led_enabled", False)
        self.leds    = {}
        if not self.enabled:
            return
        try:
            from gpiozero import LED
            pins = {
                "idle":  cfg.get("led_idle_pin",   17),
                "listen": cfg.get("led_listen_pin", 27),
                "think": cfg.get("led_think_pin",   22),
                "speak": cfg.get("led_speak_pin",   23),
            }
            self.leds = {name: LED(pin) for name, pin in pins.items()}
            log.info("GPIO LEDs ready.")
        except Exception as e:
            log.warning(f"GPIO unavailable: {e}")
            self.enabled = False

    def set(self, state):
        if not self.enabled:
            return
        for name, led in self.leds.items():
            if name == state:
                led.on()
            else:
                led.off()

    def off(self):
        for led in self.leds.values():
            try:
                led.off()
            except Exception as e:
                log.debug(f"Turning a light off: {e}")
