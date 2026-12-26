"""Small helpers shared by every part of smartrename."""
from __future__ import annotations

import errno
import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Callable, Optional


def lower_priority(level: int = 10) -> None:
    """Be nice to the rest of the desktop.

    Called from a worker thread it lowers only that thread (Linux gives every
    thread its own nice value); called from the main thread it lowers the process.
    """
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), level)
    except (AttributeError, OSError):
        pass


def niced(cmd: list) -> list:
    """Run an external helper (ffprobe, fpcalc...) at low priority when `nice` exists."""
    exe = shutil.which("nice")
    return [exe, "-n", "10"] + list(cmd) if exe else list(cmd)


def reason(err: OSError) -> str:
    """A short plain-words version of an OSError."""
    return getattr(err, "strerror", None) or str(err)


# ------------------------------------------------------------ folders to avoid

SYSTEM_DIRS = ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib32", "/lib64", "/opt", "/proc",
               "/root", "/run", "/sbin", "/snap", "/srv", "/sys", "/usr", "/var")
JUNK_DIRS = {"node_modules", "site-packages", "dist-packages", "__pycache__", "venv", "lost+found",
             "$RECYCLE.BIN", "System Volume Information"}


def is_system_folder(path) -> bool:
    """True for / and the folders the operating system lives in. Removable drives are fine."""
    p = os.path.realpath(path)
    if p.startswith("/run/media"):
        return False
    return p == "/" or any(p == d or p.startswith(d + "/") for d in SYSTEM_DIRS)


# --------------------------------------------------------------- safe writing

def atomic_write(path: Path, text: str, mode: int = 0o644, sync: bool = False) -> None:
    """Write a file so a crash or a second process never sees half of it.

    The temporary file is created with `mode` from the start, so a file that
    holds secrets is never readable by others, not even for a moment.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, mode)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            if sync:
                fh.flush()
                os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def safe_rename(src, dst) -> None:
    """Rename without ever replacing a file that is already there.

    Path.rename silently overwrites on Linux, so a file that appears between
    "is the name free?" and "rename" would be destroyed. A hard link fails
    instead of overwriting; disks without hard links (FAT, exFAT) fall back to
    a plain rename after the existence check.
    """
    src, dst = os.fspath(src), os.fspath(dst)
    if os.path.lexists(dst):
        same_name_ignoring_case = os.path.basename(src).lower() == os.path.basename(dst).lower()
        if same_name_ignoring_case and src != dst and os.path.samefile(src, dst):
            os.rename(src, dst)  # a case-only change on a case-insensitive disk
            return
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), dst)
    try:
        os.link(src, dst, follow_symlinks=False)
    except (OSError, NotImplementedError):
        os.rename(src, dst)
        return
    try:
        os.unlink(src)
    except OSError:
        try:
            os.unlink(dst)  # don't leave a duplicate behind
        except OSError:
            pass
        raise


# ---------------------------------------------------------------- small cache

MISS = object()


class DiskCache:
    """A tiny key -> value cache kept in one JSON file. Oldest entries go first.

    Values live for `ttl` seconds (`miss_ttl` when the value is None, because a
    "nothing found" answer may become a real one later).
    """

    def __init__(self, path_fn: Callable[[], Path], max_entries: int = 1500,
                 ttl: float = 30 * 86400, miss_ttl: float = 3 * 86400):
        self.path_fn, self.max, self.ttl, self.miss_ttl = path_fn, max_entries, ttl, miss_ttl
        self.lock = threading.Lock()
        self.data: Optional[dict] = None
        self.dirty = False
        self.last_flush = 0.0

    def _load(self) -> dict:
        if self.data is None:
            try:
                raw = json.loads(self.path_fn().read_text(encoding="utf-8"))
                self.data = raw if isinstance(raw, dict) else {}
            except (OSError, ValueError):
                self.data = {}
        return self.data

    def get(self, key: str):
        with self.lock:
            item = self._load().get(key)
            if not (isinstance(item, list) and len(item) == 2):
                return MISS
            stamp, value = item
            limit = self.miss_ttl if value is None else self.ttl
            if time.time() - float(stamp) > limit:
                return MISS
            return value

    def put(self, key: str, value) -> None:
        with self.lock:
            data = self._load()
            data.pop(key, None)
            data[key] = [time.time(), value]
            while len(data) > self.max:
                data.pop(next(iter(data)))
            self.dirty = True
            if time.time() - self.last_flush > 5:
                self._flush()

    def flush(self) -> None:
        with self.lock:
            if self.dirty:
                self._flush()

    def _flush(self) -> None:
        try:
            atomic_write(self.path_fn(), json.dumps(self.data, separators=(",", ":"), ensure_ascii=False))
            self.dirty = False
        except OSError:
            pass
        self.last_flush = time.time()

    def reset(self) -> None:  # for tests
        with self.lock:
            self.data, self.dirty, self.last_flush = None, False, 0.0
