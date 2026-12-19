#!/usr/bin/env python3
"""
Send every sentence in tests/commands.json to BMO's real brain (Groq, with the
real persona and tools) and check which action it picks. Nothing is executed:
each tool call is recorded and answered with "Done."

    myenv/bin/python tests/run_brain_corpus.py            # the model in config.json
    myenv/bin/python tests/run_brain_corpus.py --model fast
    myenv/bin/python tests/run_brain_corpus.py --only "tv"

Uses about 1,500 tokens per sentence from the Groq free tier (8,000 a minute,
about 200,000 a day per model), so it paces itself and takes a few minutes.
Re-run it after changing tools.py, the persona or the model.
"""
import argparse
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from bmo.config import load_config                                     # noqa: E402
from bmo.brain import GroqAI, BMOMemory, turn_prompt, is_arabic_text   # noqa: E402
from bmo.skills.tools import build_tools, to_action                    # noqa: E402


class _Router:
    """Enough of SkillsRouter for build_tools()."""
    class ha:
        enabled = False
    self_coder = None


def run_case(ai, tools, case):
    said = case["say"]
    arabic = is_arabic_text(said)
    actions, errors = [], []
    want_all = case.get("expect_all")

    def on_tool(name, args):
        act = to_action(name, args, _Router)
        if isinstance(act, str):
            errors.append(act)
            return act
        actions.append(act["action"])
        return "Done."

    for attempt in range(4):
        ai.reset()
        actions.clear()
        errors.clear()
        reply = ai.ask(turn_prompt(said, arabic), tools=tools, on_tool=on_tool, keep=said,
                       more=(lambda: True) if want_all else (lambda: False))
        if reply is not None:
            return actions, errors, reply
        time.sleep(20)  # rate limited: wait for the token bucket
    return None, errors, None


def judge(case, actions):
    if actions is None:
        return False
    if case.get("expect_all"):
        return sorted(set(actions)) == sorted(set(case["expect_all"]))
    first = actions[0] if actions else None
    return first in case["expect"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", help="groq_model override, e.g. fast or smart")
    ap.add_argument("--only", help="regex: run only matching sentences")
    ap.add_argument("--pause", type=float, default=11.0, help="seconds between sentences")
    opt = ap.parse_args()

    cfg = load_config()
    model = opt.model or cfg.get("groq_model", "turbo")
    memory = BMOMemory(language=cfg.get("language", "english").lower())
    ai = GroqAI(cfg["groq_api_key"], model=model, memory_turns=4, memory=memory)
    tools = build_tools(cfg, _Router)

    with open(os.path.join(ROOT, "tests", "commands.json")) as f:
        cases = json.load(f)["cases"]
    if opt.only:
        cases = [c for c in cases if re.search(opt.only, c["say"], re.I)]

    passed, fails, t_all = 0, [], []
    for i, case in enumerate(cases):
        t0 = time.time()
        actions, errors, reply = run_case(ai, tools, case)
        dt = time.time() - t0
        t_all.append(dt)
        ok = judge(case, actions)
        passed += ok
        want = case.get("expect_all") or case["expect"]
        got = actions if actions else "chat"
        mark = "PASS" if ok else "FAIL"
        print(f"{mark} {dt:4.1f}s  {case['say']!r:48} -> {got}"
              + ("" if ok else f"   (want {want})")
              + (f"   errors: {errors}" if errors else ""), flush=True)
        if not ok:
            fails.append((case["say"], got, want, reply))
        if i < len(cases) - 1:
            time.sleep(opt.pause)

    print(f"\n{passed}/{len(cases)} passed with {ai.model_id}; "
          f"median {sorted(t_all)[len(t_all)//2]:.2f}s per sentence")
    for said, got, want, reply in fails:
        print(f"  FAIL {said!r}: got {got}, want {want}; reply: {(reply or '')[:80]!r}")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
