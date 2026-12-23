"""
BMO's log. Every part has its own logger, named after the [TAG] in front of its lines:

    log = get_log("WAKE")
    log.info("The microphone is back.")          11:42:07 [WAKE] The microphone is back.
    log.warning("Lost the microphone.")          11:42:07 [WAKE] ⚠ Lost the microphone.

  info       what BMO is doing
  warning    something went wrong and BMO found another way
  error      BMO couldn't do what it was asked; log.exception(...) adds where it happened

What people say, BMO's answers and who was recognized only go to the screen:
    log.info(f"Heard: {text}", extra=PRIVATE)
Everything else is also kept in data/logs/bmo.log. Keys and passwords from config.json
are blacked out in both.

An error BMO can live with still leaves a line: log.debug(...) (shown with log_level "debug"),
or once(log, ...) for something that is tried again every few seconds.

Without start() (tests, bmo/tools, the MCP servers) only warnings show, on stderr.
"""
import logging
import logging.handlers
import os
import re
import sys
import threading
from urllib.parse import quote

from bmo.paths import LOG_FILE

PRIVATE = {"private": True}
_SECRET = re.compile(r"(?:^|_)(?:keys?|tokens?|secrets?|passwords?|pass|pin|sessionid|totp|seed|authorization)(?:_|$)", re.I)


def get_log(tag):
    return logging.getLogger(f"bmo.{tag}")


_said = set()


def once(log, message):
    """A warning the first time, then only for log_level "debug": for things tried every few seconds."""
    if len(_said) > 500:
        _said.clear()
    new = (log.name, message) not in _said
    _said.add((log.name, message))
    log.log(logging.WARNING if new else logging.DEBUG, message)


def secrets_in(settings, all_of_it=False):
    """Every key, token and password in the settings, also inside mcp_servers, and
    everything in a group of them (`all_of_it`), like provider_keys."""
    found = set()
    for name, value in settings.items() if isinstance(settings, dict) else enumerate(settings):
        secret = all_of_it or bool(_SECRET.search(str(name)))
        if isinstance(value, (dict, list)):
            found |= secrets_in(value, secret)
        elif isinstance(value, str) and len(value) >= 6 and secret:
            found |= {value, quote(value, safe="")}     # as it is, and as it looks in a web address
    return found


class _Line(logging.Formatter):
    """11:42:07 [TAG] ⚠ message"""
    MARKS = {logging.WARNING: "⚠ ", logging.ERROR: "✗ ", logging.CRITICAL: "✗ "}

    def __init__(self, when, secrets=()):
        super().__init__(datefmt=when)
        self.secrets = sorted(secrets, key=len, reverse=True)

    def formatMessage(self, record):
        tag = record.name.partition(".")[2]
        return f"{self.formatTime(record, self.datefmt)} [{tag}] {self.MARKS.get(record.levelno, '')}{record.message}"

    def format(self, record):
        line = super().format(record)
        for s in self.secrets:
            line = line.replace(s, "•••")
        return line


class _File(logging.handlers.RotatingFileHandler):
    """Readable by nobody else, from the first line on."""
    def _open(self):
        return open(self.baseFilename, self.mode, encoding=self.encoding,
                    opener=lambda path, flags: os.open(path, flags, 0o600))


def _crashed(args):
    """An error nobody caught, in one of BMO's threads."""
    if args.exc_type is not SystemExit:
        get_log("BMO").error(f"{args.thread.name if args.thread else 'A thread'} crashed",
                             exc_info=(args.exc_type, args.exc_value, args.exc_traceback))


def start(path=LOG_FILE):
    """Show the log on the screen and keep it in a file. aria.py calls this once, first."""
    top = logging.getLogger("bmo")
    top.setLevel(logging.INFO)
    top.propagate = False
    for h in top.handlers[:]:
        top.removeHandler(h)
        h.close()
    screen = logging.StreamHandler(sys.stdout)
    screen.setFormatter(_Line("%H:%M:%S"))
    top.addHandler(screen)          # before the settings load: they may have something to say
    threading.excepthook = _crashed

    from bmo.core.shared import CFG
    secrets = secrets_in(CFG)
    screen.setFormatter(_Line("%H:%M:%S", secrets))
    if CFG.get("log_to_file", True):
        try:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            kept = _File(path, maxBytes=1_000_000, backupCount=4, encoding="utf-8")
            kept.setFormatter(_Line("%Y-%m-%d %H:%M:%S", secrets))
            kept.addFilter(lambda record: not getattr(record, "private", False))
            top.addHandler(kept)
        except OSError as e:
            get_log("BMO").warning(f"No log file: {e}")
    level = str(CFG.get("log_level", "info")).upper()
    if level in ("DEBUG", "INFO", "WARNING", "ERROR"):
        top.setLevel(level)
    else:
        get_log("CFG").warning(f"log_level can't be {level.lower()!r}: use debug, info, warning or error.")
