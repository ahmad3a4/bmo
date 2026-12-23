"""Shared Pi camera access (rpicam-*), one user at a time."""
import contextlib
import os
import shutil
import subprocess
import threading

from bmo.log import get_log

# Two rpicam processes at once fail with "camera in use".
_LOCK = threading.Lock()
# How many callers are waiting for the camera. The gesture watcher, which holds it
# for long stretches, checks this every frame and lets go.
_WANT = 0
_WANT_LOCK = threading.Lock()


class CameraBusy(Exception):
    pass


def has_camera() -> bool:
    return shutil.which("rpicam-still") is not None


def wanted() -> bool:
    """Someone is waiting for the camera."""
    return _WANT > 0


@contextlib.contextmanager
def exclusive(timeout=15, background=False):
    """Hold the camera for longer jobs, e.g. a live preview. A background holder
    (the gesture watcher) lets go when wanted() turns true; it doesn't count as
    waiting itself."""
    global _WANT
    got = _LOCK.acquire(blocking=False)
    if not got:
        if not background:
            with _WANT_LOCK:
                _WANT += 1
        try:
            got = _LOCK.acquire(timeout=timeout)
        finally:
            if not background:
                with _WANT_LOCK:
                    _WANT -= 1
    if not got:
        raise CameraBusy()
    try:
        yield
    finally:
        _LOCK.release()


def capture(out_path, width=1024, height=768, timeout_ms=1200, label="CAMERA"):
    try:
        with exclusive():
            result = subprocess.run(
                ["rpicam-still", "-o", out_path, "--timeout", str(timeout_ms),
                 "--nopreview", "--width", str(width), "--height", str(height)],
                capture_output=True, timeout=10,
            )
    except CameraBusy:
        get_log(label).warning("Camera busy — skipped.")
        return None
    except Exception as e:
        get_log(label).warning(f"Capture error: {e}")
        return None
    if result.returncode != 0 or not os.path.exists(out_path):
        err = (result.stderr or b"").decode(errors="replace")[-300:]
        get_log(label).warning(f"Capture failed: {err}")
        return None
    return out_path
