"""Remembers each rename batch so it can be undone.

One batch per line in history.jsonl. Adding a batch only appends a line, a
damaged line costs one batch (never the whole history), and a lock keeps the
window, the terminal and the background watcher from stepping on each other.
"""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from . import config, util

try:
    import fcntl
except ImportError:  # not Linux or macOS
    fcntl = None

MAX_BATCHES = 30
MAX_MOVES = 20000


def _file() -> Path:
    return config.data_dir() / "history.jsonl"


def _old_file() -> Path:
    return config.data_dir() / "history.json"  # written by versions before 0.5


@contextmanager
def _locked():
    folder = config.data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    fd = open(folder / "history.lock", "a+")
    try:
        if fcntl:
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            if fcntl:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            fd.close()


def _read() -> list:
    batches = []
    try:
        with open(_file(), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    batch = json.loads(line)
                except ValueError:
                    continue  # one damaged line must not take the rest with it
                if isinstance(batch, dict) and isinstance(batch.get("moves"), list):
                    batches.append(batch)
    except OSError:
        pass
    return batches


def _write_all(batches: list) -> None:
    batches = batches[-MAX_BATCHES:]
    while len(batches) > 1 and sum(len(b["moves"]) for b in batches) > MAX_MOVES:
        batches = batches[1:]
    text = "".join(json.dumps(b, ensure_ascii=False, separators=(",", ":")) + "\n" for b in batches)
    util.atomic_write(_file(), text)


def _ensure() -> None:
    """Bring a history.json from an older version over to the new format, once."""
    if _file().exists() or not _old_file().exists():
        return
    try:
        old = json.loads(_old_file().read_text(encoding="utf-8"))
        batches = [b for b in old if isinstance(b, dict) and isinstance(b.get("moves"), list)]
    except (OSError, ValueError):
        batches = []
    _write_all(batches)


def record(moves, made_dirs=(), source: str = "") -> bool:
    """moves is a list of (old_path, new_path); made_dirs are folders created for the batch.

    Returns False if it could not be saved.
    """
    moves = [[str(old), str(new)] for old, new in moves]
    if not moves:
        return True
    batch = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "source": source, "moves": moves,
             "dirs": [str(d) for d in made_dirs]}
    try:
        with _locked():
            _ensure()
            with open(_file(), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(batch, ensure_ascii=False, separators=(",", ":")) + "\n")
            try:
                if _file().stat().st_size > 64 * 1024:  # only now is it worth trimming the history
                    _write_all(_read())
            except OSError:
                pass
        return True
    except OSError:
        return False


def describe_last(examples: int = 4):
    """What 'undo' would reverse right now, or None when there is nothing."""
    with _locked():
        _ensure()
        batches = _read()
    if not batches:
        return None
    batch = batches[-1]
    return {
        "time": batch.get("time", ""),
        "source": batch.get("source") or "unknown",
        "count": len(batch["moves"]),
        "examples": [(Path(o).name, Path(n).name) for o, n in batch["moves"][:examples]],
    }


def undo_last():
    """Reverse the newest batch. Returns (restored, problems).

    Moves that fail for a reason that can pass (a name in the way, a disk error)
    stay in history so a second try is possible. Moves whose file is gone can
    never be restored and are dropped.
    """
    with _locked():
        _ensure()
        batches = _read()
        if not batches:
            return [], ["Nothing to undo."]
        batch = batches.pop()
        restored, problems, keep = [], [], []
        for old, new in reversed(batch["moves"]):
            old_p, new_p = Path(old), Path(new)
            if not os.path.lexists(new_p):
                problems.append(f"{new_p.name} is gone, can't restore it")
            elif os.path.lexists(old_p):
                problems.append(f"{old_p.name} already exists, left {new_p.name} alone")
                keep.append([old, new])
            else:
                try:
                    util.safe_rename(new_p, old_p)
                    restored.append((new_p, old_p))
                except OSError as err:
                    problems.append(f"{new_p.name}: {util.reason(err)}")
                    keep.append([old, new])
        for folder in reversed(batch.get("dirs", [])):
            try:
                Path(folder).rmdir()  # only works if it is empty again
            except OSError:
                pass
        if keep:
            keep.reverse()
            batch["moves"] = keep
            batches.append(batch)
        try:
            _write_all(batches)
        except OSError:
            problems.append("couldn't update the undo history")
    return restored, problems
