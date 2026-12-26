"""Remembers what was found inside each file, so rescanning doesn't read every file again."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from . import config

VERSION = "1"
_db = None
_lock = threading.Lock()
_pending = 0


def _open():
    global _db
    if _db is None:
        try:
            config.cache_dir().mkdir(parents=True, exist_ok=True)
            _db = sqlite3.connect(str(config.cache_dir() / "scan.sqlite"), timeout=5, check_same_thread=False)
            _db.execute("PRAGMA synchronous=OFF")
            _db.execute("CREATE TABLE IF NOT EXISTS scan (path TEXT PRIMARY KEY, size INTEGER, "
                        "mtime INTEGER, sig TEXT, result TEXT, seen REAL)")
            _db.execute("DELETE FROM scan WHERE seen < ?", (time.time() - 90 * 86400,))
            _db.commit()
        except sqlite3.Error:
            _db = False
    return _db


def get(path: Path, sig: str):
    """A stored result, or None. Results are ["ok", fields, template, source] or ["skip", reason, need]."""
    with _lock:
        db = _open()
        if not db:
            return None
        try:
            st = path.stat()
            row = db.execute("SELECT result FROM scan WHERE path=? AND size=? AND mtime=? AND sig=?",
                             (str(path), st.st_size, st.st_mtime_ns, VERSION + sig)).fetchone()
            return json.loads(row[0]) if row else None
        except (OSError, sqlite3.Error, ValueError):
            return None


def put(path: Path, sig: str, result: list) -> None:
    global _pending
    with _lock:
        db = _open()
        if not db:
            return
        try:
            st = path.stat()
            db.execute("INSERT OR REPLACE INTO scan VALUES (?,?,?,?,?,?)",
                       (str(path), st.st_size, st.st_mtime_ns, VERSION + sig, json.dumps(result), time.time()))
            _pending += 1
            if _pending >= 50:
                db.commit()
                _pending = 0
        except (OSError, sqlite3.Error, TypeError):
            pass


def reset() -> None:
    """Forget the open database (used by the tests, which change the cache folder)."""
    global _db, _pending
    with _lock:
        if _db:
            _db.close()
        _db, _pending = None, 0


def flush() -> None:
    global _pending
    with _lock:
        if _db:
            try:
                _db.commit()
            except sqlite3.Error:
                pass
            _pending = 0
