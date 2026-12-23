"""
A daily copy of what BMO can't get back if it's lost: config.json, the JSON files
in data/ (facts, journal, notes, alarms, voices, diary, logins), known faces, the
selfie album and the skills BMO wrote itself. Not the big things that can be made
or downloaded again (training clips, models, reels, caches).

    myenv/bin/python -m bmo.backup            make one now

To restore, stop BMO and unzip one over the project folder:

    unzip -o ~/bmo-backups/bmo-2026-01-31.zip -d ~/aria

The zips hold passwords, keys and personal data: only the owner can read them.
"""
import datetime
import glob
import os
import re
import threading
import time
import zipfile

from bmo.paths import (PROJECT_ROOT, CONFIG_PATH, DATA_DIR, KNOWN_FACES_DIR, SELFIES_DIR, DYNAMIC_SKILLS_DIR,
                       MEMORY_FILE, JOURNAL_FILE, SEMANTIC_MEMORY_FILE, LIFE_STATE_FILE)
from bmo.log import get_log

log = get_log("BACKUP")

_NAME = re.compile(r"^bmo-\d{4}-\d{2}-\d{2}\.zip$")   # only ever touch files we named
_MEMORY = (MEMORY_FILE, JOURNAL_FILE, SEMANTIC_MEMORY_FILE, LIFE_STATE_FILE)
_lock = threading.Lock()


def _rel(path):
    return os.path.relpath(path, PROJECT_ROOT).replace(os.sep, "/")


def _folder(cfg):
    """Where the backups go, or None when it isn't there (a USB stick that's out)."""
    folder = os.path.abspath(os.path.expanduser(cfg.get("backup_dir") or "~/bmo-backups"))
    if not os.path.isdir(folder):
        if not os.path.isdir(os.path.dirname(folder)):
            log.warning(f"{folder} isn't there (USB stick unplugged?): no backup made.")
            return None
        os.mkdir(folder, 0o700)
    return folder


def _backups(folder):
    """Our zips, oldest first."""
    return sorted(os.path.join(folder, n) for n in os.listdir(folder) if _NAME.match(n))


def files():
    """Every file worth keeping."""
    found = [CONFIG_PATH] + glob.glob(os.path.join(DATA_DIR, "*.json"))
    for top in (KNOWN_FACES_DIR, SELFIES_DIR, DYNAMIC_SKILLS_DIR):
        for folder, _, names in os.walk(top):
            found += [os.path.join(folder, n) for n in names if not n.endswith((".pyc", ".tmp"))]
    return sorted(p for p in found if os.path.isfile(p))


def _write_zip(path, add):
    """Fill a zip next to `path`, check it, then swap it in: never half a backup."""
    tmp = path + ".tmp"
    try:
        fd = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w+b") as raw:
            with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
                add(z)
            raw.flush()
            os.fsync(raw.fileno())
        with zipfile.ZipFile(tmp) as z:
            if z.testzip() is not None:
                raise OSError("the copy didn't read back correctly")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def make(cfg, today=None):
    """Make (or refresh) today's backup and drop the oldest ones. Returns its path or None."""
    with _lock:
        try:
            folder = _folder(cfg)
            if not folder:
                return None
            path = os.path.join(folder, f"bmo-{today or datetime.date.today().isoformat()}.zip")

            def add(z):
                for p in files():
                    try:
                        # photos are compressed already; doing it again only costs time
                        z.write(p, _rel(p), zipfile.ZIP_STORED if p.lower().endswith((".jpg", ".jpeg", ".png"))
                                else zipfile.ZIP_DEFLATED)
                    except FileNotFoundError:
                        pass                      # deleted since we listed it
            _write_zip(path, add)
            for old in _backups(folder)[:-max(1, int(cfg.get("backup_keep", 14)))]:
                os.remove(old)
            log.info(f"✓ {path} ({os.path.getsize(path) / 1e6:.1f} MB)")
            return path
        except Exception as e:
            log.warning(f"No backup made: {e}")
            return None


def forget_memory(cfg):
    """"Wipe my memory" means the copies too: take the facts, journal, past chats and
    follow-ups out of every backup, then refresh today's (notes and diary stay).
    Returns False when some copy couldn't be cleaned, e.g. on an unplugged stick."""
    clean = True
    for damaged in [d for p in _MEMORY for d in glob.glob(glob.escape(p) + ".broken-*")]:
        try:
            os.remove(damaged)
        except OSError as e:
            log.warning(f"Couldn't delete {damaged}: {e}")
            clean = False
    folder = os.path.abspath(os.path.expanduser(cfg.get("backup_dir") or "~/bmo-backups"))
    if not os.path.isdir(folder):
        return clean and os.path.isdir(os.path.dirname(folder))
    gone = {_rel(p) for p in _MEMORY}
    with _lock:
        for path in _backups(folder):
            try:
                with zipfile.ZipFile(path) as old:
                    if not gone & set(old.namelist()):
                        continue

                    def add(z):
                        for info in old.infolist():
                            if info.filename not in gone:
                                z.writestr(info, old.read(info))
                    _write_zip(path, add)
            except Exception as e:
                log.warning(f"Couldn't take your memory out of {path}: {e}")
                clean = False
    if cfg.get("backup_enabled", True):
        make(cfg)
    return clean


def start(cfg):
    """One backup a day, checked every hour, so a Pi that is off at night gets one too."""
    def loop():
        time.sleep(60)   # starting up is busy enough
        tried = None
        while True:
            today = datetime.date.today().isoformat()
            folder = os.path.abspath(os.path.expanduser(cfg.get("backup_dir") or "~/bmo-backups"))
            if not os.path.exists(os.path.join(folder, f"bmo-{today}.zip")):
                if make(cfg) is None and tried != today:
                    log.info("Trying again every hour.")
                tried = today
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="backup").start()


if __name__ == "__main__":
    from bmo.config import load_config
    raise SystemExit(0 if make(load_config()) else 1)
