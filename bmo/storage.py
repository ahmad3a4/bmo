"""Reading and saving JSON files so that a crash, a power cut or two threads at
once can't lose what was in them."""
import json
import os
import shutil
import threading
import time

from bmo.log import get_log

log = get_log("DATA")

_locks = {}
_locks_guard = threading.Lock()


def _lock_for(path):
    with _locks_guard:
        return _locks.setdefault(os.path.abspath(path), threading.RLock())


def load_json(path, default):
    """What is in the file, or `default` if there is none. A damaged file is moved
    aside, not dropped: the next save would write over whatever can still be rescued."""
    with _lock_for(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if default is None or isinstance(data, type(default)):
                return data
            why = f"holds a {type(data).__name__}, not a {type(default).__name__}"
        except FileNotFoundError:
            return default
        except ValueError as e:       # broken JSON or broken text
            why = str(e)
        except OSError as e:          # can't be read right now: leave it alone
            log.warning(f"Can't read {os.path.basename(path)}: {e}")
            return default
        aside = f"{path}.broken-{time.strftime('%Y%m%d-%H%M%S')}"
        try:
            os.replace(path, aside)
            log.error(f"{os.path.basename(path)} was damaged ({why}). Kept it as "
                      f"{os.path.basename(aside)} and started fresh; bmo/backup.py has older copies.")
        except OSError as e:
            log.error(f"{os.path.basename(path)} is damaged ({why}) and can't be moved: {e}")
        return default


def save_json(path, data, indent=2, private=False):
    """Write to a temporary file next to `path`, then swap it in (all or nothing).
    An existing file keeps its permissions; `private` ones are for the owner only."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with _lock_for(path):
        try:
            # 0600 from the start, so a login is never readable by others, even briefly.
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=indent, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            if private:
                os.chmod(tmp, 0o600)
            elif os.path.exists(path):
                shutil.copymode(path, tmp)
            else:
                os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)


def update_json(path, change, default):
    """Read, let change(data) edit it in place, save. Nothing else that uses this
    module can write to the file in between. Returns what change() returned."""
    with _lock_for(path):
        data = load_json(path, default)
        result = change(data)
        save_json(path, data)
        return result
