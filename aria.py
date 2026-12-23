#!/usr/bin/env python3
"""
BMO, a voice assistant for the Raspberry Pi.
Entry point. All real logic lives in the bmo/ package — this file stays at
the project root (not `python -m bmo`) so that bmo/self_coder.py's dynamic
`import dynamic_skills.X` keeps resolving via sys.path[0] the same way it
always has.

Usage:
  python aria.py              # normal mode
  python aria.py --headless   # no GUI (Raspberry Pi without screen)
  python aria.py --test       # check that everything BMO needs is here, and exit
"""
import sys
import os
import fcntl
import argparse

_lock = None


def only_one_bmo():
    """Two BMOs fight over the microphone, camera and port 8080, and both break.
    The lock goes away by itself when BMO exits, however it exits."""
    global _lock
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "bmo.lock")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _lock = open(path, "a+")
    try:
        fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        _lock.seek(0)
        pid = _lock.read().strip() or "?"
        print(f"BMO is already running (process {pid}). Stop it first: kill {pid}", flush=True)
        sys.exit(1)
    _lock.seek(0)
    _lock.truncate()
    _lock.write(str(os.getpid()))
    _lock.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="BMO, a voice assistant for the Raspberry Pi")
    parser.add_argument("--headless", action="store_true",
                        help="Run without GUI (for Pi without display)")
    parser.add_argument("--test", action="store_true",
                        help="Run self-test and exit")
    args = parser.parse_args()

    if args.test:
        from bmo.self_test import run_self_test
        sys.exit(0 if run_self_test() else 1)

    only_one_bmo()
    from bmo import log
    log.start()
    log.get_log("BMO").info("=== BMO STARTING ===")
    from bmo.agent import ARIAAgent
    ARIAAgent(headless=args.headless)
