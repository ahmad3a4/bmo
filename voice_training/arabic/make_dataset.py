#!/usr/bin/env python3
"""
Step 2 of training BMO's own Arabic Piper voice: record the dataset.

The "بيمو" voice reads every line of sentences.txt, through Fish cloud or
your PC's s2.cpp server. Each clip is saved as 22,050 Hz mono WAV, checked
(length must fit the text), trimmed, and listed in metadata.csv as
`file.wav|text`. The text gets Arabic vowel marks (tashkeel) from the same
model Piper uses when it speaks, so training and speaking read text alike.

Safe to stop and re-run: finished clips are skipped.

    myenv/bin/python voice_training/arabic/make_dataset.py                # Fish cloud
    myenv/bin/python voice_training/arabic/make_dataset.py --backend pc   # your PC
    myenv/bin/python voice_training/arabic/make_dataset.py --limit 20     # a quick trial
"""
import argparse
import io
import json
import os
import sys
import time
import wave

import numpy as np
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from bmo.config import load_config  # noqa: E402

DATA = os.path.join(ROOT, "data", "arabic_voice_dataset")
WAVS = os.path.join(DATA, "wavs")
SR = 22050
VOICE = "33c6142c55624bd2a60957e7cef89286"


def fish(cfg, text):
    r = requests.post("https://api.fish.audio/v1/tts", timeout=(5, 90), headers={
        "Authorization": f"Bearer {cfg['fish_audio_api_key']}",
        "model": cfg.get("fish_audio_model", "s2.1-pro-free")}, json={
        "text": text, "reference_id": cfg.get("fish_audio_voice", VOICE), "language": "ar",
        "format": "pcm", "sample_rate": 44100, "latency": "normal",  # Fish has no 22,050
        "temperature": 0.5, "top_p": 0.6})
    if r.status_code != 200:
        raise RuntimeError(f"Fish HTTP {r.status_code}: {r.text[:200]}")
    return np.frombuffer(r.content[: len(r.content) // 2 * 2], dtype=np.int16), 44100


def pc(cfg, text, _ref={}):
    if not _ref:
        path = os.path.join(ROOT, cfg.get("pc_tts_reference", "data/fish_voice_ref/bemo_sample_0.mp3"))
        _ref["file"] = (os.path.basename(path), open(path, "rb").read())
        _ref["text"] = open(os.path.splitext(path)[0] + ".txt", encoding="utf-8").read().strip()
    r = requests.post(cfg["pc_tts_url"].rstrip("/") + "/generate", timeout=(5, 120),
                      data={"text": text, "reference_text": _ref["text"],
                            "params": json.dumps({"temperature": 0.5, "top_p": 0.6})},
                      files={"reference": _ref["file"]})
    if r.status_code != 200:
        raise RuntimeError(f"PC HTTP {r.status_code}: {r.text[:200]}")
    with wave.open(io.BytesIO(r.content)) as w:
        rate = w.getframerate()
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        if w.getnchannels() > 1:
            pcm = pcm.reshape(-1, w.getnchannels())[:, 0]
    return pcm, rate


def resample(pcm, rate):
    if rate == SR:
        return pcm
    from scipy.signal import resample_poly
    from math import gcd
    g = gcd(rate, SR)
    return np.clip(resample_poly(pcm.astype(np.float32), SR // g, rate // g), -32768, 32767).astype(np.int16)


def trim(pcm, pad_s=0.12):
    """Cut leading/trailing silence, keeping a short pad."""
    x = np.abs(pcm.astype(np.int32))
    frame = int(SR * 0.02)
    n = len(x) // frame
    if n == 0:
        return pcm
    energy = x[: n * frame].reshape(n, frame).mean(axis=1)
    loud = np.where(energy > max(300, energy.max() * 0.03))[0]
    if not len(loud):
        return pcm
    pad = int(SR * pad_s)
    return pcm[max(0, loud[0] * frame - pad): min(len(pcm), (loud[-1] + 1) * frame + pad)]


def plausible(seconds, text):
    letters = sum(c.isalpha() for c in text)
    # Spoken Arabic runs about 10-20 letters a second; allow a wide margin.
    return 0.4 <= seconds <= 16 and letters / 28 <= seconds <= letters / 5 + 1.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["fish", "pc"], default="fish")
    ap.add_argument("--limit", type=int, default=0, help="stop after this many new clips")
    ap.add_argument("--pause", type=float, default=0.5)
    opt = ap.parse_args()

    cfg = load_config()
    speak = fish if opt.backend == "fish" else pc
    from piper.tashkeel import TashkeelDiacritizer
    tashkeel = TashkeelDiacritizer()

    os.makedirs(WAVS, exist_ok=True)
    sentences = [l.strip() for l in open(os.path.join(DATA, "sentences.txt"), encoding="utf-8") if l.strip()]
    meta_path = os.path.join(DATA, "metadata.csv")
    done = {}
    if os.path.exists(meta_path):
        for line in open(meta_path, encoding="utf-8"):
            name, _, txt = line.rstrip("\n").partition("|")
            done[name] = txt
    rejected_path = os.path.join(DATA, "rejected.txt")

    made = failures = 0
    total_s = sum(os.path.getsize(os.path.join(WAVS, n)) - 44 for n in done if
                  os.path.exists(os.path.join(WAVS, n))) / 2 / SR
    for i, text in enumerate(sentences):
        name = f"bmo_ar_{i:05d}.wav"
        if name in done:
            continue
        if opt.limit and made >= opt.limit:
            break
        try:
            pcm, rate = speak(cfg, text)
        except Exception as e:
            failures += 1
            print(f"{name}: {e}", flush=True)
            if failures >= 5:
                print("Five failures in a row; stopping. Re-run later to continue.", flush=True)
                break
            time.sleep(15 * failures)
            continue
        failures = 0
        pcm = trim(resample(pcm, rate))
        secs = len(pcm) / SR
        if not plausible(secs, text):
            with open(rejected_path, "a", encoding="utf-8") as f:
                f.write(f"{name}\t{secs:.2f}s\t{text}\n")
            print(f"{name}: rejected ({secs:.1f}s for {len(text)} chars)", flush=True)
            continue
        with wave.open(os.path.join(WAVS, name), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(pcm.tobytes())
        with open(meta_path, "a", encoding="utf-8") as f:
            f.write(f"{name}|{tashkeel(text, taskeen_threshold=0.8)}\n")
        made += 1
        total_s += secs
        print(f"{name}: {secs:.1f}s  total {total_s/60:.1f} min  ({len(done) + made}/{len(sentences)})",
              flush=True)
        time.sleep(opt.pause)
    print(f"\nDone for now: {len(done) + made} clips, {total_s/60:.1f} minutes of audio.", flush=True)


if __name__ == "__main__":
    main()
