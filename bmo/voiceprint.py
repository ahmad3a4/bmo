#!/usr/bin/env python3
"""
BMO Voice ID — lightweight speaker recognition using voice embeddings.

Enrolls short voice samples per person ("remember my voice as Ahmad") and
identifies who's speaking on each turn, purely from the wav file already
captured by the normal recording pipeline. No extra mic time needed.

Requires `resemblyzer` (pip install resemblyzer). If it's not installed,
this module degrades to a no-op — identify() always returns None — instead
of crashing the rest of BMO.
"""
import numpy as np

from bmo.paths import VOICEPRINTS_FILE as VOICEPRINT_FILE
from bmo.storage import load_json, save_json
from bmo.log import PRIVATE, get_log

log = get_log("VOICEID")

try:
    from resemblyzer import VoiceEncoder, preprocess_wav
    HAS_RESEMBLYZER = True
except ImportError:
    HAS_RESEMBLYZER = False


def _load():
    return load_json(VOICEPRINT_FILE, {})


def _save(data):
    save_json(VOICEPRINT_FILE, data)


def _cosine(a, b):
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    denom = np.linalg.norm(a) * np.linalg.norm(b)
    if denom == 0:
        return 0.0
    return float(np.dot(a, b) / denom)


# Below this, other people pass as the owner: strangers' voices scored up to 0.58
# against the owner's (bmo/tools/voice_check.py measures it for your voice).
SAFE_THRESHOLD = 0.60


def suggest_threshold(owner, others=()):
    """(threshold, is it safe?) from how high the owner's and other people's
    recordings scored against the owner's voice. Keeping others out comes first."""
    lowest = min(owner)
    if not others:
        return round(max(SAFE_THRESHOLD, min(0.65, lowest)), 2), lowest >= SAFE_THRESHOLD
    highest = max(others)
    if lowest - highest >= 0.04:
        return round((lowest + highest) / 2, 2), True
    return round(highest + 0.02, 2), False


class VoiceIDManager:
    def __init__(self, enabled=True, threshold=0.75):
        self.enabled   = enabled and HAS_RESEMBLYZER
        self.threshold = threshold
        self._encoder  = None
        self._profiles = _load()  # {name: {"embedding": [...], "samples": n}}

        if enabled and not HAS_RESEMBLYZER:
            log.warning("resemblyzer not installed — speaker recognition disabled. "
                        "Install with: pip install resemblyzer")
        elif self.enabled:
            try:
                self._encoder = VoiceEncoder()
                log.info(f"Ready. {len(self._profiles)} enrolled voice(s): "
                         f"{', '.join(self._profiles) or '(none)'}", extra=PRIVATE)
                if self._profiles and threshold < SAFE_THRESHOLD:
                    log.warning(f"voice_id_threshold is {threshold}: other people can pass as you. "
                                f"Measure a safe value with: python bmo/tools/voice_check.py")
            except Exception as e:
                log.warning(f"Failed to load encoder: {e}")
                self.enabled = False

    def _embed(self, wav_path):
        wav = preprocess_wav(wav_path)
        if wav is None or len(wav) == 0:
            return None
        return self._encoder.embed_utterance(wav)

    def enroll(self, name, wav_path):
        """Add (or refine, via running average) a voice sample for `name`."""
        if not self.enabled:
            return "Voice recognition isn't set up on this BMO — resemblyzer isn't installed."
        try:
            emb = self._embed(wav_path)
        except Exception as e:
            log.warning(f"Enroll error: {e}")
            return "Couldn't process that recording, sorry."
        if emb is None:
            return "That was too short or quiet for me to learn your voice — try again with a full sentence."

        existing = self._profiles.get(name)
        if existing:
            n   = existing.get("samples", 1)
            old = np.array(existing["embedding"])
            avg = (old * n + emb) / (n + 1)
            self._profiles[name] = {"embedding": avg.tolist(), "samples": n + 1}
            _save(self._profiles)
            return f"Got it, refined your voice profile, {name}!"

        self._profiles[name] = {"embedding": emb.tolist(), "samples": 1}
        _save(self._profiles)
        return f"Nice to meet you, {name}! I'll remember your voice."

    def scores(self, wav_path):
        """{name: how much this recording sounds like them}, {} if there's no voice in it."""
        emb = self._embed(wav_path)
        return {} if emb is None else {n: _cosine(emb, p["embedding"]) for n, p in self._profiles.items()}

    def identify(self, wav_path):
        """Returns the best-matching enrolled name, or None if unknown/disabled."""
        if not self.enabled or not self._profiles:
            return None
        try:
            emb = self._embed(wav_path)
        except Exception:
            return None
        if emb is None:
            return None

        best_name, best_score = None, 0.0
        for name, profile in self._profiles.items():
            score = _cosine(emb, profile["embedding"])
            if score > best_score:
                best_name, best_score = name, score

        matched = best_name if (best_name and best_score >= self.threshold) else None
        log.info(f"Best match: {best_name} score={best_score:.2f} "
                 f"(threshold {self.threshold}) → {'MATCH' if matched else 'no match'}", extra=PRIVATE)
        return matched

    def forget(self, name):
        key = next((k for k in self._profiles if k.lower() == name.lower()), None)
        if key:
            del self._profiles[key]
            _save(self._profiles)
            return f"I've forgotten {key}'s voice."
        return f"I don't have a voice profile for {name}."

    def list_known(self):
        if not self._profiles:
            return "I don't recognize anyone's voice yet. Say 'remember my voice as' and your name!"
        return "I know these voices: " + ", ".join(self._profiles.keys()) + "."
