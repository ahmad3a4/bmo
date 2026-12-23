#!/usr/bin/env python3
"""
How well does BMO tell your voice from other people's? Stop BMO first, then:

    myenv/bin/python bmo/tools/voice_check.py

You say six short sentences, someone else can say six too, and it works out the
voice_id_threshold that lets you in and keeps them out. It saves that only if you
say yes. The recordings are deleted right away.
"""
import os
import sys
import tempfile
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

SENTENCES = ["بيمو سكر الكمبيوتر لو سمحت", "شو الأخبار اليوم يا بيمو؟", "طفي التلفزيون وشغل أغنية لفيروز",
             "Hey BMO, turn off my PC please.", "Read me my latest emails.", "What's the weather like tomorrow?"]
SECONDS = 4


def record(path, sd, dev, sr):
    audio = sd.rec(int(SECONDS * sr), samplerate=sr, channels=1, dtype="int16", device=dev)
    sd.wait()
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(audio.tobytes())


def session(who, owner, voiceid, sd, dev, sr):
    """Record every sentence; returns the scores against the owner's voice."""
    found = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, line in enumerate(SENTENCES, 1):
            input(f"\n  {i}/{len(SENTENCES)}  Press Enter, then {who} says:  {line}")
            path = os.path.join(tmp, "say.wav")
            record(path, sd, dev, sr)
            scores = voiceid.scores(path)
            if not scores:
                print("       I heard no voice in that one, skipping it.")
                continue
            mine, best = scores[owner], max(scores, key=scores.get)
            print(f"       score {mine:.2f}" + (f"  (sounds more like the profile '{best}')" if best != owner else ""))
            found.append(mine)
    return found


def main():
    from aria import only_one_bmo
    only_one_bmo()   # BMO and this would fight over the microphone
    from bmo.core.devices import best_sr, get_in_dev, sd
    from bmo.core.shared import CFG
    from bmo.config import update_config
    from bmo.voiceprint import VoiceIDManager, suggest_threshold

    now = CFG.get("voice_id_threshold", 0.65)
    voiceid = VoiceIDManager(threshold=now)
    wanted = (CFG.get("voice_id_owner") or CFG.get("user_name", "")).lower()
    owner = next((n for n in voiceid._profiles if n.lower() == wanted), None)
    if not voiceid.enabled or not owner:
        sys.exit("BMO doesn't know the owner's voice yet. Say 'remember my voice as <your name>' to it first.")
    dev = get_in_dev()
    sr = best_sr(dev)

    print(f"\nSpeak from where you normally talk to BMO, {owner}. The threshold is {now} now.")
    mine = session(owner, owner, voiceid, sd, dev, sr)
    if len(mine) < 3:
        sys.exit("\nThat's too few recordings with a voice in them. Check the microphone and try again.")
    others = []
    if input("\nIs someone else there to try to fool BMO? [y/N] ").strip().lower().startswith("y"):
        others = session("the other person", owner, voiceid, sd, dev, sr)

    best, safe = suggest_threshold(mine, others)
    print(f"\n{owner}: {min(mine):.2f} to {max(mine):.2f}"
          + (f"   Other person: {min(others):.2f} to {max(others):.2f}" if others else ""))
    let_in = sum(s >= best for s in mine)
    print(f"Suggested voice_id_threshold: {best}  (accepts {let_in} of your {len(mine)} sentences"
          + (f", and {sum(s >= best for s in others)} of {len(others)} of theirs)" if others else ")"))
    if not safe:
        print(f"Your voice and other voices are too close for BMO to be sure, so it will sometimes refuse you.\n"
              f"Teaching it again helps: tell BMO 'forget {owner}'s voice', then right away 'remember my voice as "
              f"{owner}' four or five times, and run this again.")
    if best != now and input(f"Save {best} in config.json? [y/N] ").strip().lower().startswith("y"):
        print("Saved. It counts from BMO's next start." if update_config(voice_id_threshold=best) else "Not saved.")


if __name__ == "__main__":
    main()
