"""Folder watcher: renames new files in the folders you chose once they finish downloading.

Only files that arrive after you switch a folder on are touched. Files already
in the folder are left alone. It sleeps until Linux reports a change in a
watched folder, and runs at low CPU and disk priority, so it stays out of the way.
"""
from __future__ import annotations

import argparse
import copy
import ctypes
import os
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from . import config, core, handlers, history, log, util

try:
    import fcntl
except ImportError:  # not Linux or macOS
    fcntl = None


def lock_path() -> Path:
    return config.data_dir() / "watch.lock"


def log_path() -> Path:
    return config.data_dir() / "watch.log"


# ----------------------------------------------------------------- lock + pid

class Lock:
    """Only one watcher may run at a time: the window's or the background one."""

    def __init__(self):
        self.fd = None

    def acquire(self) -> bool:
        if fcntl is None:
            return True
        lock_path().parent.mkdir(parents=True, exist_ok=True)
        fd = open(lock_path(), "a+")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fd.close()
            return False
        fd.seek(0)
        fd.truncate()
        fd.write(str(os.getpid()))
        fd.flush()
        self.fd = fd
        return True

    def release(self) -> None:
        if self.fd is not None:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            finally:
                self.fd.close()
                self.fd = None


def running_pid() -> Optional[int]:
    """Process id of whichever watcher is running right now, or None."""
    if fcntl is None or not lock_path().exists():
        return None
    try:
        fd = open(lock_path(), "a+")
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fd.seek(0)
            text = fd.read().strip()
            return int(text) if text.isdigit() else -1
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        fd.close()


def stop_background() -> bool:
    pid = running_pid()
    if not pid or pid < 0 or pid == os.getpid():
        return False
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False


def spawn_background() -> bool:
    """Start a detached watcher that keeps running after the window closes."""
    try:
        subprocess.Popen(
            [sys.executable, "-m", "smartrename.watcher", "run", "--quiet"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError:
        return False


# ------------------------------------------------------------------ autostart

def autostart_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "autostart" / "smartrename-watch.desktop"


def autostart_enabled() -> bool:
    return autostart_file().exists()


def set_autostart(on: bool) -> None:
    f = autostart_file()
    if on:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(
            "[Desktop Entry]\nType=Application\nName=Smart Rename watcher\n"
            "Comment=Renames new files in the folders you chose\n"
            f'Exec="{sys.executable}" -m smartrename.watcher run --quiet\n'
            "Terminal=false\nX-GNOME-Autostart-enabled=true\n",
            encoding="utf-8",
        )
    elif f.exists():
        f.unlink()


# -------------------------------------------------------------------- inotify

class Inotify:
    """Linux's own "something changed in this folder" signal, so nothing has to poll."""

    MASK = 0x8 | 0x80 | 0x100  # file closed after writing, moved in, created

    def __init__(self, libc, fd):
        self.libc, self.fd, self.added = libc, fd, set()

    @classmethod
    def create(cls):
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        except (OSError, AttributeError):
            return None
        return cls(libc, fd) if fd >= 0 else None

    def watch(self, folder: Path, recursive: bool) -> None:
        folders = [folder]
        if recursive:
            for n, (root, dirs, _files) in enumerate(os.walk(folder)):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                folders += [Path(root) / d for d in dirs]
                if n > 2000:
                    break
        for f in folders:
            if f not in self.added and self.libc.inotify_add_watch(self.fd, os.fsencode(f), self.MASK) >= 0:
                self.added.add(f)

    def wait(self, timeout: float) -> bool:
        """True if something changed."""
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if not ready:
            return False
        try:
            os.read(self.fd, 65536)
        except BlockingIOError:
            pass
        return True

    def close(self) -> None:
        os.close(self.fd)


# --------------------------------------------------------------------- watcher

class Watcher:
    def __init__(self, log=None, stop=None, notify=False):
        self.log = log
        self.stop = stop or threading.Event()
        self.notify = notify
        self.samples = {}   # path -> (size, mtime_ns, first_seen_with_these_values)
        self.done = set()   # (path, size, mtime_ns) already handled
        self.moved = {}     # (folder, old_name_without_extension) -> where the video or song went
        self.stamps = {}    # folder -> its modification time when it was last listed

    def say(self, message: str) -> None:
        line = time.strftime("%Y-%m-%d %H:%M:%S  ") + message
        try:
            log_path().parent.mkdir(parents=True, exist_ok=True)
            with open(log_path(), "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
        if self.log:
            self.log(line)

    def run(self) -> None:
        util.lower_priority()  # on Linux this lowers only this thread
        self.trim_log()
        self.say("watcher started")
        notifier = Inotify.create()
        while not self.stop.is_set():
            poll = 10.0
            try:
                cfg = config.load()
                poll = max(2.0, float(cfg["watch"].get("poll_seconds", 10)))
                if notifier:
                    for e in cfg["watch"]["folders"]:
                        if e.get("enabled") and Path(e["path"]).is_dir():
                            notifier.watch(Path(e["path"]), bool(e.get("recursive")))
                self.cycle()
            except Exception as err:  # keep going whatever happens
                self.say(f"error: {err}")
                log.get().exception("watcher cycle failed")
            # With nothing still settling, sleep long: a change in a watched folder wakes us at once.
            self.sleep(poll if self.samples or not notifier else 60.0, notifier)
        if notifier:
            notifier.close()
        self.say("watcher stopped")

    def sleep(self, seconds: float, notifier) -> None:
        end = time.time() + seconds
        while not self.stop.is_set() and time.time() < end:
            step = min(1.0, end - time.time())
            if notifier:
                if notifier.wait(step):
                    return
            else:
                self.stop.wait(step)

    @staticmethod
    def trim_log(keep: int = 500) -> None:
        try:
            lines = log_path().read_text(encoding="utf-8").splitlines()
            if len(lines) > keep:
                log_path().write_text("\n".join(lines[-keep:]) + "\n", encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def files_in(folder: Path, recursive: bool):
        try:
            it = folder.rglob("*") if recursive else folder.iterdir()
            for f in it:
                if f.is_file() and not any(p.startswith(".") for p in f.relative_to(folder).parts):
                    if handlers.kind_of(f):
                        yield f
        except OSError:
            return

    @staticmethod
    def sidecar_files(folder: Path, recursive: bool):
        try:
            it = folder.rglob("*") if recursive else folder.iterdir()
            for f in it:
                if f.suffix.lower() in core.SIDECAR_EXT and f.is_file() \
                        and not any(p.startswith(".") for p in f.relative_to(folder).parts):
                    yield f
        except OSError:
            return

    def settled(self, f: Path, st, now: float, settle: float) -> bool:
        """True once a file has stopped changing for long enough."""
        prev = self.samples.get(f)
        if prev is None or prev[:2] != (st.st_size, st.st_mtime_ns):
            self.samples[f] = (st.st_size, st.st_mtime_ns, now)
            return False
        return now - prev[2] >= settle

    def follow_subtitles(self, folder: Path, entry: dict, since: float, now: float, settle: float, seen: set) -> int:
        """A subtitle that arrives after its video was already renamed gets the new name too."""
        moves = []
        for f in self.sidecar_files(folder, bool(entry.get("recursive"))):
            try:
                st = f.stat()
            except OSError:
                continue
            sig = (f, st.st_size, st.st_mtime_ns)
            if max(st.st_mtime, st.st_ctime) < since or sig in self.done:
                continue
            stem = f.name[: -len(f.suffix)]
            while True:
                owner = self.moved.get((f.parent, stem))
                if owner or "." not in stem:
                    break
                stem = stem.rsplit(".", 1)[0]
            if not owner:
                continue
            seen.add(f)
            if not self.settled(f, st, now, settle):
                continue
            new = owner.with_name(owner.stem + f.name[len(stem):])
            self.done.add(sig)
            if new != f and not os.path.lexists(new):
                moves.append((f, new))
        done = []
        for old, new in moves:
            try:
                util.safe_rename(old, new)
                done.append((old, new))
                self.say(f"{folder.name}:   + {old.name}  ->  {new.name}  (came after its video)")
            except OSError as err:
                self.say(f"{folder.name}: failed {old.name}: {util.reason(err)}")
        if done:
            history.record(done, source="watcher")
        return len(done)

    def cycle(self) -> int:
        cfg = config.load()
        wcfg = cfg["watch"]
        settle = float(wcfg.get("settle_seconds", 12))
        allow_guesses = bool(wcfg.get("allow_guesses"))
        now = time.time()
        renamed = 0
        seen_now = set()
        for entry in wcfg["folders"]:
            if not entry.get("enabled"):
                continue
            folder = Path(entry["path"]).expanduser()
            try:
                stamp = folder.stat().st_mtime_ns
            except OSError:
                continue
            # Nothing was added, removed or renamed since last time, and nothing is still settling: skip the listing.
            if not entry.get("recursive") and not self.samples and self.stamps.get(folder) == stamp:
                continue
            self.stamps[folder] = stamp
            since = float(entry.get("since", 0))
            ready = []
            for f in self.files_in(folder, bool(entry.get("recursive"))):
                try:
                    st = f.stat()
                except OSError:
                    continue
                # ctime is when the file arrived here, even if a downloader kept an old mtime
                if max(st.st_mtime, st.st_ctime) < since:
                    continue
                sig = (f, st.st_size, st.st_mtime_ns)
                if sig in self.done:
                    continue
                seen_now.add(f)
                if self.settled(f, st, now, settle):
                    ready.append(sig)
            renamed += self.follow_subtitles(folder, entry, since, now, settle, seen_now)
            if not ready:
                continue

            run_cfg = copy.deepcopy(cfg)
            use_ai = bool(wcfg.get("use_ai")) and allow_guesses  # AI names are guesses, so both must be on
            run_cfg["ai"]["enabled"] = use_ai
            rows = core.build_plan([s[0] for s in ready], set(handlers.KINDS), run_cfg, roots=[folder],
                                   deep={"ai"} if use_ai else ())
            todo = [r for r in rows if r.dst and (allow_guesses or not r.guess)]
            finished, failed = core.apply(todo, source="watcher")
            renamed += len(finished)
            for r in finished:
                self.say(f"{folder.name}: {r.src.name}  ->  {os.path.relpath(r.dst, folder)}"
                         + ("  (a guess)" if r.guess else ""))
                for old, new in r.extra_moves():
                    self.say(f"{folder.name}:   + {old.name}  ->  {new.name}")
                if r.kind in ("video", "music"):
                    self.moved[(r.src.parent, r.src.stem)] = r.dst
                    while len(self.moved) > 2000:
                        self.moved.pop(next(iter(self.moved)))
            for r in rows:
                if r.dst and r.guess and not allow_guesses:
                    self.say(f"{folder.name}: left {r.src.name} alone (only a guess: {r.dst.stem})")
                elif not r.dst and r.note != "already named":
                    self.say(f"{folder.name}: left {r.src.name} alone ({r.note})")
            for msg in failed:
                self.say(f"{folder.name}: failed {msg}")
            self.done.update(ready)
            for r in finished:
                try:
                    st = r.dst.stat()
                    self.done.add((r.dst, st.st_size, st.st_mtime_ns))
                except OSError:
                    pass
        self.samples = {p: v for p, v in self.samples.items() if p in seen_now}
        if renamed and self.notify and shutil.which("notify-send"):
            subprocess.Popen(["notify-send", "Smart Rename", f"Renamed {renamed} new file(s)"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return renamed


class Background:
    """A watcher that runs inside the window, on a thread."""

    def __init__(self, log=None):
        self.log = log
        self.lock = Lock()
        self.thread = None
        self.stop_event = threading.Event()

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self) -> bool:
        if self.running:
            return True
        if not self.lock.acquire():
            return False
        self.stop_event = threading.Event()
        watcher = Watcher(log=self.log, stop=self.stop_event, notify=True)
        self.thread = threading.Thread(target=watcher.run, daemon=True)
        self.thread.start()
        return True

    def stop(self) -> None:
        if self.thread:
            self.stop_event.set()
            self.thread.join(timeout=6)
            self.thread = None
        self.lock.release()


def log_tail(lines: int = 60) -> str:
    try:
        return "\n".join(log_path().read_text(encoding="utf-8").splitlines()[-lines:])
    except OSError:
        return ""


# ------------------------------------------------------------------------ CLI

def _edit(fn) -> None:
    cfg = config.load()
    fn(cfg)
    config.save(cfg)


def _lower_io_priority() -> None:
    exe = shutil.which("ionice")
    if exe:
        subprocess.run([exe, "-c3", "-p", str(os.getpid())], capture_output=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="smartrename-watch",
        description="Rename new files in chosen folders automatically, once they finish downloading.",
    )
    sub = ap.add_subparsers(dest="cmd")
    run = sub.add_parser("run", help="watch in the foreground (default); Ctrl+C stops it")
    run.add_argument("--quiet", action="store_true", help="no output, only the log file")
    sub.add_parser("list", help="show watched folders")
    add = sub.add_parser("add", help="start watching a folder")
    add.add_argument("folder")
    add.add_argument("-r", "--recursive", action="store_true", help="include subfolders")
    for name, text in (("remove", "forget a folder"), ("on", "switch a folder on"), ("off", "switch a folder off")):
        p = sub.add_parser(name, help=text)
        p.add_argument("folder")
    auto = sub.add_parser("autostart", help="start the watcher when you log in")
    auto.add_argument("state", choices=["on", "off", "status"])
    sub.add_parser("status", help="is a watcher running?")
    sub.add_parser("stop", help="stop the background watcher")
    sub.add_parser("log", help="show the recent log")
    args = ap.parse_args(argv)
    cmd = args.cmd or "run"

    if cmd == "list":
        folders = config.load()["watch"]["folders"]
        if not folders:
            print("No folders yet. Add one with: smartrename-watch add ~/Downloads")
        for e in folders:
            state = "on " if e.get("enabled") else "off"
            print(f"[{state}] {e['path']}{'  (with subfolders)' if e.get('recursive') else ''}")
        return 0
    if cmd == "add":
        if not Path(args.folder).expanduser().is_dir():
            print(f"Not a folder: {args.folder}", file=sys.stderr)
            return 1
        _edit(lambda c: config.set_watch(c, args.folder, True, args.recursive))
        print(f"Watching {Path(args.folder).expanduser().resolve()} from now on.")
        if args.recursive and util.is_system_folder(args.folder):
            print("Won't watch the subfolders of a system folder.")
        return 0
    if cmd in ("on", "off"):
        if config.find_watch(config.load(), args.folder) is None:
            print("That folder isn't in the list. Add it first.", file=sys.stderr)
            return 1
        _edit(lambda c: config.set_watch(c, args.folder, cmd == "on"))
        return 0
    if cmd == "remove":
        _edit(lambda c: config.remove_watch(c, args.folder))
        return 0
    if cmd == "autostart":
        if args.state == "status":
            print("on" if autostart_enabled() else "off")
        else:
            set_autostart(args.state == "on")
            print(f"Watcher will {'now' if args.state == 'on' else 'no longer'} start when you log in.")
        return 0
    if cmd == "status":
        pid = running_pid()
        print(f"running (process {pid})" if pid else "not running")
        return 0
    if cmd == "stop":
        print("Asked the watcher to stop." if stop_background() else "No background watcher is running.")
        return 0
    if cmd == "log":
        print(log_tail(100) or "(empty)")
        return 0

    # run
    lock = Lock()
    if not lock.acquire():
        print(f"A watcher is already running (process {running_pid()}).", file=sys.stderr)
        return 1
    _lower_io_priority()
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    quiet = getattr(args, "quiet", False)
    if not quiet:
        n = sum(1 for e in config.load()["watch"]["folders"] if e.get("enabled"))
        print(f"Watching {n} folder(s). Press Ctrl+C to stop.")
    Watcher(log=None if quiet else print, stop=stop, notify=True).run()
    lock.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
