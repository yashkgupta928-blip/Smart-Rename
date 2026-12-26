"""The Smart Rename window. Nothing is scanned until you press Scan."""
from __future__ import annotations

import copy
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk
except ImportError:  # python3-tk is not installed
    tk = None

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except Exception:  # drag and drop is a bonus; the rest works without it
    TkinterDnD = DND_FILES = None

from . import __version__, ai, config, core, gui_theme, handlers, history, launcher, log, lookup, util, watcher
from .gui_dialogs import SettingsDialog, WatchDialog
from .gui_theme import DARK, DOT, LIGHT, OFF, ON

PAGE = 2000  # rows shown at a time, to keep the window quick on old hardware
KIND_NAMES = {"music": "music", "video": "videos", "image": "photos", "pdf": "PDFs"}

SHORTCUTS = """F5            Scan
Esc           Cancel a scan
Ctrl+O        Open a folder
Ctrl+L        Type a folder path
Alt+Left      Back
Alt+Right     Forward
Alt+Up        Up one folder  (also Backspace in the list)
Alt+Home      Home folder
Space         Tick / untick the selected rows
Double-click  Edit a new name
Ctrl+,        Settings
Ctrl+Q        Quit

You can also drag folders or files from the file manager onto this window."""


def places():
    """Folders for the sidebar: home, the usual folders, drives, and the whole disk."""
    home = Path.home()
    labels = {"DOWNLOAD": "Downloads", "MUSIC": "Music", "VIDEOS": "Videos",
              "PICTURES": "Pictures", "DOCUMENTS": "Documents"}
    found = {}
    try:
        for line in (home / ".config" / "user-dirs.dirs").read_text(encoding="utf-8").splitlines():
            m = re.match(r'XDG_(\w+)_DIR="(.*)"', line.strip())
            if m and m.group(1) in labels:
                found[m.group(1)] = Path(m.group(2).replace("$HOME", str(home)))
    except OSError:
        pass
    out = [("Home", home)]
    for key, label in labels.items():
        p = found.get(key, home / label)
        if p.is_dir() and p != home:
            out.append((label, p))
    for base in (Path("/media") / os.environ.get("USER", "-"), Path("/mnt")):
        try:
            for d in sorted(base.iterdir()):
                if d.is_dir() and not d.name.startswith("."):
                    out.append((f"{d.name}  (drive)", d))
        except OSError:
            pass
    out.append(("File system", Path("/")))
    return out


class App:
    def __init__(self, root, start=None):
        self.root = root
        root.title("Smart Rename")
        root.geometry("1120x680")
        root.minsize(820, 480)

        self.cfg = config.load()
        self.rows, self.index, self.unchecked = [], {}, set()
        self.shown, self.n_top, self.limit = set(), 0, PAGE
        self.total, self.base, self.roots = 0, None, []
        self.scanned_kinds = set()
        self.scanning, self.cancel, self.after_scan = False, threading.Event(), None
        self.notes = []
        self.queue, self.watchq = queue.Queue(), queue.Queue()
        self.hist, self.hpos = [], -1
        self.current, self.sources = None, None
        self.nodes, self.labels = {}, {}
        self._quiet, self._sel_job = False, None
        self.menus = []

        self.folder = tk.StringVar()
        self.recursive = tk.BooleanVar(value=False)
        self.kind_vars = {k: tk.BooleanVar(value=True) for k in KIND_NAMES}
        self.dark = tk.BooleanVar(value=bool(self.cfg["gui"].get("dark", True)))
        self.watch_here = tk.BooleanVar(value=False)
        self.bg_var = tk.BooleanVar(value=False)
        self.autostart_var = tk.BooleanVar(value=watcher.autostart_enabled())
        self.status = tk.StringVar(value="Pick a folder, then press Scan.")
        self.wstatus = tk.StringVar()
        self.bg = watcher.Background(log=self.watchq.put)

        ttk.Style(root).theme_use("clam")
        self._build()
        self._theme()
        self._bindings()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.report_callback_exception = self.on_error
        self.update_watch_status()
        self._tick_job = self._poll_job = None
        self._tick_job = root.after(2500, self.tick)

        last = self.cfg["recent"][0] if self.cfg["recent"] else ""
        self.go(start or (last if Path(last).is_dir() else Path.home()))

    # ------------------------------------------------------------------ layout
    def _build(self):
        self._menubar()

        top = ttk.Frame(self.root, padding=(10, 10, 10, 4))
        top.pack(fill="x")
        for text, cmd in (("\u2190", self.back), ("\u2192", self.forward),
                          ("\u2191", self.up), ("\u2302", self.home)):
            ttk.Button(top, text=text, width=3, command=cmd).pack(side="left", padx=(0, 4))
        self.path_box = ttk.Combobox(top, textvariable=self.folder, values=self.cfg["recent"])
        self.path_box.pack(side="left", fill="x", expand=True, padx=(4, 0))
        self.path_box.bind("<Return>", lambda e: self.go(self.folder.get()))
        self.path_box.bind("<<ComboboxSelected>>", lambda e: self.go(self.folder.get()))
        ttk.Button(top, text="Browse\u2026", command=self.browse).pack(side="left", padx=(6, 0))
        self.scan_btn = ttk.Button(top, text="Scan", style="Accent.TButton", command=self.scan)
        self.scan_btn.pack(side="left", padx=(6, 0))
        self.cancel_btn = ttk.Button(top, text="Cancel", command=self.stop_scan, state="disabled")
        self.cancel_btn.pack(side="left", padx=(4, 0))
        ttk.Checkbutton(top, text="Watch this folder", variable=self.watch_here,
                        command=self.toggle_watch_here).pack(side="left", padx=(12, 0))

        opts = ttk.Frame(self.root, padding=(10, 0, 10, 6))
        opts.pack(fill="x")
        ttk.Checkbutton(opts, text="Include subfolders", variable=self.recursive,
                        command=self.options_changed).pack(side="left")
        for key, label in (("music", "Music"), ("video", "Videos"), ("image", "Photos"), ("pdf", "PDFs")):
            ttk.Checkbutton(opts, text=label, variable=self.kind_vars[key],
                            command=self.kinds_changed).pack(side="left", padx=(14, 0))
        ttk.Checkbutton(opts, text="Dark mode", variable=self.dark, command=self._toggle_dark).pack(side="right")

        sbar = ttk.Frame(self.root, padding=(10, 4))
        sbar.pack(side="bottom", fill="x")
        ttk.Label(sbar, textvariable=self.status).pack(side="left")
        ttk.Label(sbar, textvariable=self.wstatus, style="Dim.TLabel").pack(side="right")

        bar = ttk.Frame(self.root, padding=10)
        bar.pack(side="bottom", fill="x")
        ttk.Button(bar, text="Select all", command=lambda: self.set_all(True)).pack(side="left")
        ttk.Button(bar, text="Select none", command=lambda: self.set_all(False)).pack(side="left", padx=6)
        ttk.Button(bar, text="Undo last batch", command=self.undo).pack(side="left", padx=(12, 0))
        self.sound_btn = ttk.Button(bar, text="Identify by sound", command=lambda: self.deep_run("sound"))
        self.ocr_btn = ttk.Button(bar, text="Read scanned PDFs", command=lambda: self.deep_run("ocr"))
        self.ai_btn = ttk.Button(bar, text="Suggest names with AI", command=self.ai_run)
        self.more_btn = ttk.Button(bar, text="Show more", command=self.show_more)
        self.rename_btn = ttk.Button(bar, text="Rename 0 files", style="Accent.TButton",
                                     command=self.rename, state="disabled")
        self.rename_btn.pack(side="right")

        paned = ttk.PanedWindow(self.root, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=10)

        left = ttk.Frame(paned)
        self.side = ttk.Treeview(left, show="tree", selectmode="browse")
        sscroll = ttk.Scrollbar(left, orient="vertical", command=self.side.yview)
        self.side.configure(yscrollcommand=sscroll.set)
        self.side.pack(side="left", fill="both", expand=True)
        sscroll.pack(side="left", fill="y")
        self.side.bind("<<TreeviewOpen>>", self.on_side_open)
        self.side.bind("<<TreeviewSelect>>", self.on_side_select)
        paned.add(left, weight=0)
        for label, path in places():
            self._add_node("", label, path)

        mid = ttk.Frame(paned)
        self.table = ttk.Treeview(mid, columns=("ok", "old", "new", "why"), show="headings",
                                  selectmode="extended")
        for col, text, width, stretch in (
            ("ok", "", 40, False),
            ("old", "Current name", 280, True),
            ("new", "New name  (double-click to edit)", 280, True),
            ("why", "Based on", 170, True),
        ):
            self.table.heading(col, text=text, anchor="w")
            self.table.column(col, width=width, minwidth=40, stretch=stretch,
                              anchor="center" if col == "ok" else "w")
        tscroll = ttk.Scrollbar(mid, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=tscroll.set)
        self.table.pack(side="left", fill="both", expand=True)
        tscroll.pack(side="left", fill="y")
        paned.add(mid, weight=1)

        self.table.bind("<Button-1>", self.on_click)
        self.table.bind("<Double-1>", self.on_double)
        self.table.bind("<space>", self.on_space)
        self.table.bind("<BackSpace>", lambda e: self.up())

        self.dnd = bool(TkinterDnD and getattr(self.root, "drop_target_register", None))
        if self.dnd:
            try:
                for w in (self.root, self.table, self.side, paned):
                    w.drop_target_register(DND_FILES)
                    w.dnd_bind("<<Drop>>", self.on_drop)
            except Exception:
                self.dnd = False

    def _menubar(self):
        bar = tk.Menu(self.root)
        self.menus = [bar]

        def sub(label):
            m = tk.Menu(bar, tearoff=0)
            bar.add_cascade(label=label, menu=m)
            self.menus.append(m)
            return m

        m = sub("File")
        m.add_command(label="Scan", accelerator="F5", command=self.scan)
        m.add_command(label="Cancel scan", accelerator="Esc", command=self.stop_scan)
        m.add_separator()
        m.add_command(label="Open folder\u2026", accelerator="Ctrl+O", command=self.browse)
        m.add_command(label="Type a path", accelerator="Ctrl+L", command=self.focus_path)
        m.add_separator()
        m.add_command(label="Quit", accelerator="Ctrl+Q", command=self.on_close)

        m = sub("Go")
        m.add_command(label="Back", accelerator="Alt+Left", command=self.back)
        m.add_command(label="Forward", accelerator="Alt+Right", command=self.forward)
        m.add_command(label="Up", accelerator="Alt+Up", command=self.up)
        m.add_command(label="Home", accelerator="Alt+Home", command=self.home)

        m = sub("Watch")
        m.add_checkbutton(label="Watch this folder", variable=self.watch_here, command=self.toggle_watch_here)
        m.add_command(label="Manage watched folders\u2026", command=lambda: WatchDialog(self))
        m.add_separator()
        m.add_checkbutton(label="Run the watcher while this window is open", variable=self.bg_var,
                          command=self.toggle_bg)
        m.add_checkbutton(label="Start the watcher when I log in", variable=self.autostart_var,
                          command=self.toggle_autostart)
        m.add_command(label="Stop the background watcher", command=self.stop_background)

        m = sub("Settings")
        m.add_command(label="Names, folders, lookups and AI\u2026", accelerator="Ctrl+,",
                      command=lambda: SettingsDialog(self))

        m = sub("Help")
        m.add_command(label="Keyboard shortcuts", command=lambda: messagebox.showinfo("Shortcuts", SHORTCUTS))
        m.add_command(label="Add to the applications menu", command=self.add_launcher)
        m.add_command(label="About", command=self.about)
        self.root.configure(menu=bar)

    def _bindings(self):
        r = self.root
        r.bind("<F5>", lambda e: self.scan())
        r.bind("<Escape>", lambda e: self.stop_scan())
        r.bind("<Control-o>", lambda e: self.browse())
        r.bind("<Control-l>", lambda e: self.focus_path())
        r.bind("<Control-q>", lambda e: self.on_close())
        r.bind("<Control-comma>", lambda e: SettingsDialog(self))
        r.bind("<Alt-Left>", lambda e: self.back())
        r.bind("<Alt-Right>", lambda e: self.forward())
        r.bind("<Alt-Up>", lambda e: self.up())
        r.bind("<Alt-Home>", lambda e: self.home())

    def colors(self):
        return DARK if self.dark.get() else LIGHT

    def _theme(self):
        gui_theme.apply(self.root, self.colors(), self.table, self.side, self.menus)

    def _toggle_dark(self):
        self._theme()
        self.edit_cfg(lambda c: c["gui"].update(dark=self.dark.get()))

    def edit_cfg(self, fn):
        """Change the saved settings without clobbering edits made elsewhere."""
        cfg = config.load()
        fn(cfg)
        config.save(cfg)
        self.cfg = cfg

    # ------------------------------------------------------------- sidebar
    def _add_node(self, parent, label, path):
        iid = self.side.insert(parent, "end", text=label)
        try:
            self.nodes[iid] = path.resolve()
        except OSError:
            self.nodes[iid] = path
        self.labels[iid] = label
        self.side.insert(iid, "end", text="\u2026", tags=("dummy",))
        return iid

    def populate(self, iid):
        kids = self.side.get_children(iid)
        if len(kids) == 1 and "dummy" in self.side.item(kids[0], "tags"):
            self.side.delete(kids[0])
            try:
                subs = sorted((p for p in self.nodes[iid].iterdir()
                               if p.is_dir() and not p.name.startswith(".")), key=lambda p: p.name.lower())
            except OSError:
                subs = []
            for p in subs:
                self._add_node(iid, p.name, p)
            self.mark_watched()

    def on_side_open(self, _event):
        iid = self.side.focus()
        if iid:
            self.populate(iid)

    def on_side_select(self, _event):
        if self._quiet:
            return
        sel = self.side.selection()
        path = self.nodes.get(sel[0]) if sel else None
        if path is None:
            return
        if self._sel_job:
            self.root.after_cancel(self._sel_job)
        self._sel_job = self.root.after(200, lambda: self.go(path, from_tree=True))

    def reveal(self, path: Path):
        """Open the sidebar down to this folder and highlight it."""
        best = None
        for iid in self.side.get_children(""):
            base = self.nodes[iid]
            try:
                path.relative_to(base)
            except ValueError:
                continue
            if best is None or len(base.parts) > len(self.nodes[best].parts):
                best = iid
        if best is None:
            return
        iid, cur = best, self.nodes[best]
        for part in path.relative_to(cur).parts:
            self.populate(iid)
            cur = cur / part
            nxt = next((c for c in self.side.get_children(iid) if self.nodes.get(c) == cur), None)
            if nxt is None:
                break
            self.side.item(iid, open=True)
            iid = nxt
        self._quiet = True
        self.side.selection_set(iid)
        self.side.focus(iid)
        self.side.see(iid)
        self.root.after(80, lambda: setattr(self, "_quiet", False))

    def mark_watched(self):
        on = {e["path"] for e in self.cfg["watch"]["folders"] if e.get("enabled")}
        for iid, label in self.labels.items():
            text = f"{label}   {DOT}" if str(self.nodes[iid]) in on else label
            if self.side.item(iid, "text") != text:
                self.side.item(iid, text=text)

    # ---------------------------------------------------------- navigation
    def go(self, path, push=True, from_tree=False):
        """Open a folder. This never scans; press Scan for that."""
        if self.scanning:
            self.stop_scan()
            self.after_scan = lambda: self.go(path, push, from_tree)
            return
        p = Path(str(path)).expanduser()
        try:
            p = p.resolve()
        except OSError:
            pass
        if not p.is_dir():
            self.status.set(f"Can't open {p}")
            return
        changed = p != self.current or bool(self.sources)
        self.sources = None
        self.current = p
        self.folder.set(str(p))
        if push and (self.hpos < 0 or self.hist[self.hpos] != p):
            self.hist = self.hist[: self.hpos + 1] + [p]
            self.hpos = len(self.hist) - 1
            self.edit_cfg(lambda c: config.add_recent(c, p))
            self.path_box.configure(values=self.cfg["recent"])
        self.watch_here.set(config.is_watched(self.cfg, p))
        if not from_tree:
            self.reveal(p)
        if changed:
            self.clear_table(f"Press Scan to look at {p.name or '/'}.")

    def back(self):
        if self.hpos > 0:
            self.hpos -= 1
            self.go(self.hist[self.hpos], push=False)

    def forward(self):
        if self.hpos < len(self.hist) - 1:
            self.hpos += 1
            self.go(self.hist[self.hpos], push=False)

    def up(self):
        if self.current and self.current.parent != self.current:
            self.go(self.current.parent)

    def home(self):
        self.go(Path.home())

    def focus_path(self):
        self.path_box.focus_set()
        self.path_box.selection_range(0, "end")

    def browse(self):
        chosen = filedialog.askdirectory(initialdir=str(self.current or Path.home()), title="Choose a folder")
        if chosen:
            self.go(chosen)

    def on_drop(self, event):
        found = []
        for item in self.root.tk.splitlist(event.data):
            if item.startswith("file://"):
                item = unquote(item[7:])
            if Path(item).exists():
                found.append(Path(item))
        self.open_sources(found)
        return event.action

    def open_sources(self, paths):
        if not paths:
            return
        if len(paths) == 1 and paths[0].is_dir():
            self.go(paths[0])
            return
        if self.scanning:
            self.stop_scan()
            self.after_scan = lambda: self.open_sources(paths)
            return
        self.sources = paths
        self.folder.set(f"{len(paths)} dropped items")
        self.watch_here.set(False)
        self.clear_table(f"{len(paths)} dropped items ready. Press Scan.")

    # ------------------------------------------------------- table contents
    def clear_table(self, message=None):
        self.rows, self.index, self.unchecked = [], {}, set()
        self.shown, self.n_top, self.limit = set(), 0, PAGE
        self.total, self.scanned_kinds = 0, set()
        self.table.delete(*self.table.get_children())
        if message:
            self.status.set(message)
        self.refresh_controls()

    def kinds_ticked(self):
        return {k for k, v in self.kind_vars.items() if v.get()}

    def listed(self, row):
        return row.kind in self.kinds_ticked() and bool(row.dst or row.note != "already named")

    def label(self, path):
        if not self.recursive.get() or self.base is None:
            return path.name
        try:
            return str(path.relative_to(self.base))
        except ValueError:
            return str(path)

    def row_tags(self, i):
        if self.rows[i].guess:
            return ("guess",)
        return ("off",) if i in self.unchecked else ()

    def show_row(self, i):
        row, iid = self.rows[i], str(i)
        if row.dst:
            why = row.source + ("  (a guess: check it)" if row.guess else "")
            why += f"  (+{len(row.extras)} subtitle/lyrics)" if row.extras else ""
            self.table.insert("", self.n_top, iid=iid, tags=self.row_tags(i),
                              values=(OFF if i in self.unchecked else ON, self.label(row.src),
                                      os.path.relpath(row.dst, row.src.parent), why))
            self.n_top += 1
        else:
            self.table.insert("", "end", iid=iid, tags=("skip",),
                              values=("", self.label(row.src), "\u2014", row.note))
        self.shown.add(i)

    def add_row(self, row):
        i = len(self.rows)
        self.rows.append(row)
        self.index[row.src] = i
        if row.guess:
            self.unchecked.add(i)  # a guess is never renamed unless you tick it
        if len(self.shown) < self.limit and self.listed(row):
            self.show_row(i)

    def render_view(self):
        """Redraw the table from the rows already found: no rescanning."""
        self.table.delete(*self.table.get_children())
        self.shown, self.n_top = set(), 0
        order = [i for i, r in enumerate(self.rows) if r.dst and self.listed(r)]
        order += [i for i, r in enumerate(self.rows) if not r.dst and self.listed(r)]
        for i in order[: self.limit]:
            self.show_row(i)

    def counts(self):
        listed = [r for r in self.rows if r.kind in self.kinds_ticked()]
        return {
            "todo": sum(1 for r in listed if r.dst),
            "guesses": sum(1 for r in listed if r.dst and r.guess),
            "same": sum(1 for r in listed if r.note == "already named"),
            "skipped": sum(1 for r in listed if not r.dst and r.note != "already named"),
            "hidden": sum(1 for r in listed if r.dst or r.note != "already named") - len(self.shown),
        }

    def chosen(self):
        return [self.rows[i] for i in sorted(self.shown) if self.rows[i].dst and i not in self.unchecked]

    def needing(self, need):
        return [r for r in self.rows if r.need == need and self.listed(r) and not r.dst]

    def refresh_controls(self):
        n = len(self.chosen())
        self.rename_btn.configure(text=f"Rename {n} file{'s' if n != 1 else ''}")
        self.rename_btn.state(["!disabled"] if n and not self.scanning else ["disabled"])
        for btn in (self.sound_btn, self.ocr_btn, self.ai_btn, self.more_btn):
            btn.pack_forget()
        if not self.scanning:
            if self.needing("sound"):
                self.sound_btn.pack(side="left", padx=(6, 0))
            if self.needing("ocr"):
                self.ocr_btn.pack(side="left", padx=(6, 0))
            if ai.ready(self.cfg) and self.ai_candidates():
                self.ai_btn.pack(side="left", padx=(6, 0))
            hidden = self.counts()["hidden"]
            if hidden > 0:
                self.more_btn.configure(text=f"Show {min(hidden, PAGE)} more")
                self.more_btn.pack(side="left", padx=(6, 0))

    def summary(self):
        c = self.counts()
        parts = [f"{c['todo']} to rename"]
        if c["guesses"]:
            parts[0] += f" ({c['guesses']} only guesses, unticked)"
        if c["same"]:
            parts.append(f"{c['same']} already fine")
        if c["skipped"]:
            parts.append(f"{c['skipped']} skipped")
        return ", ".join(parts)

    def show_more(self):
        self.limit += PAGE
        self.render_view()
        self.refresh_controls()

    # ------------------------------------------------------------ scanning
    def options_changed(self):
        if self.rows:
            self.status.set("Press Scan to apply the subfolders setting.")

    def kinds_changed(self):
        """Ticking or unticking a file type only changes what is shown."""
        self.render_view()
        self.refresh_controls()
        missing = self.kinds_ticked() - self.scanned_kinds
        if self.rows and missing:
            names = ", ".join(KIND_NAMES[k] for k in sorted(missing))
            self.status.set(f"{self.summary()}. Press Scan to include {names}.")
        elif self.rows:
            self.status.set(self.summary() + ".")

    def scan(self):
        if self.scanning:
            return
        if not (self.sources or self.current):
            self.status.set("Pick a folder first.")
            return
        kinds = self.kinds_ticked()
        if not kinds:
            self.status.set("Tick at least one file type.")
            return
        self.clear_table()
        self.scanned_kinds = kinds
        self.base = None if self.sources else self.current
        self.roots = [] if self.sources else [self.current]
        paths = [str(p) for p in (self.sources or [self.current])]
        self.start_job(kinds, paths=paths)

    def deep_run(self, need):
        """Run a slow step (identify songs, read scanned PDFs) on the rows that need it."""
        problem = lookup.sound_ready(self.cfg) if need == "sound" else lookup.ocr_ready()
        if problem:
            messagebox.showinfo("Not ready yet", problem[0].upper() + problem[1:] + ".")
            if need == "sound":
                SettingsDialog(self, tab=2)
            return
        targets = [self.rows[int(i)] for i in self.table.selection()
                   if int(i) < len(self.rows) and self.rows[int(i)].need == need]
        if not targets:
            targets = self.needing(need)
            if len(targets) > 5 and not messagebox.askyesno(
                    "This can be slow",
                    f"Nothing is selected, so this will go through all {len(targets)} files, "
                    "one after another. Continue?"):
                return
        taken = {r.dst for r in self.rows if r.dst} | {d for r in self.rows for _, d in r.extra_moves()}
        self.start_job({targets[0].kind}, files=[r.src for r in targets], deep={need}, taken=taken)

    def start_job(self, kinds, paths=None, files=None, deep=(), taken=None):
        self.scanning, self.cancel = True, threading.Event()
        cancel, cfg, roots, recursive = self.cancel, copy.deepcopy(self.cfg), list(self.roots), self.recursive.get()
        self.scan_btn.state(["disabled"])
        self.cancel_btn.state(["!disabled"])
        self.status.set("Looking for files\u2026" if paths else "Working\u2026")
        self.refresh_controls()

        self.notes = []
        notes = self.notes

        def work():
            util.lower_priority()  # keep the rest of the desktop smooth on a slow machine
            last = 0.0

            def progress(i, n):
                nonlocal last
                if time.time() - last > 0.15 or i == n:
                    last = time.time()
                    self.queue.put(("progress", i, n))

            try:
                found = files if files is not None else core.collect(paths, recursive, cancel, notes)
                self.queue.put(("total", len(found), files is None))
                for row in core.iter_plan(found, kinds, cfg, cancel=cancel, progress=progress,
                                          taken=taken, roots=roots, deep=deep):
                    self.queue.put(("row", row))
            except Exception as err:
                log.get().exception("scan failed")
                self.queue.put(("error", str(err)))
            self.queue.put(("done",))

        threading.Thread(target=work, daemon=True).start()
        self._poll_job = self.root.after(40, self.poll)

    def stop_scan(self):
        if self.scanning and not self.cancel.is_set():
            self.cancel.set()
            self.cancel_btn.state(["disabled"])
            self.status.set("Cancelling\u2026")

    def poll(self):
        for _ in range(300):  # a batch at a time, so the window stays responsive
            try:
                msg = self.queue.get_nowait()
            except queue.Empty:
                break
            kind = msg[0]
            if kind == "row":
                self.add_replace(msg[1])
            elif kind == "total":
                self.total = msg[1] if msg[2] else self.total
            elif kind == "progress" and not self.cancel.is_set():
                self.status.set(f"Working\u2026 {msg[1]} of {msg[2]}  |  {self.counts()['todo']} to rename so far")
            elif kind == "error":
                self.status.set(f"Stopped: {msg[1]}")
            elif kind == "done":
                self.finish_job()
                return
        self.refresh_controls()
        self._poll_job = self.root.after(40, self.poll)

    def add_replace(self, row):
        """A new row, or an updated one when a slow step was run on an existing row."""
        i = self.index.get(row.src)
        if i is None:
            self.add_row(row)
        else:
            self.rows[i] = row
            if row.guess:
                self.unchecked.add(i)

    def finish_job(self):
        cancelled = self.cancel.is_set()
        self.scanning = False
        self.scan_btn.state(["!disabled"])
        self.cancel_btn.state(["disabled"])
        self.render_view()
        text = self.summary()
        ignored = self.total - len(self.rows)
        if ignored > 0 and not cancelled:
            text += f", {ignored} other file{'s' if ignored != 1 else ''} ignored"
        self.status.set(("Cancelled. " if cancelled else "") + text + "." + "".join(" " + n for n in self.notes))
        self.refresh_controls()
        if self.after_scan:
            later, self.after_scan = self.after_scan, None
            later()

    # ---------------------------------------------------------- checkboxes
    def set_checked(self, i, value):
        if i not in self.shown or not self.rows[i].dst:
            return
        (self.unchecked.discard if value else self.unchecked.add)(i)
        self.table.set(str(i), "ok", ON if value else OFF)
        self.table.item(str(i), tags=self.row_tags(i))

    def set_all(self, value):
        for i in list(self.shown):
            self.set_checked(i, value)
        self.refresh_controls()

    def on_click(self, event):
        if self.table.identify_region(event.x, event.y) != "cell" or self.table.identify_column(event.x) != "#1":
            return None
        iid = self.table.identify_row(event.y)
        if iid and int(iid) in self.shown and self.rows[int(iid)].dst:
            self.set_checked(int(iid), int(iid) in self.unchecked)
            self.refresh_controls()
            return "break"
        return None

    def on_space(self, event):
        sel = [int(i) for i in self.table.selection() if self.rows[int(i)].dst]
        if sel:
            value = sel[0] in self.unchecked
            for i in sel:
                self.set_checked(i, value)
            self.refresh_controls()
        return "break"

    def on_double(self, event):
        if self.table.identify_column(event.x) != "#3":
            return
        iid = self.table.identify_row(event.y)
        if not iid or not self.rows[int(iid)].dst:
            return
        row = self.rows[int(iid)]
        answer = simpledialog.askstring("Edit name", "New name (without the extension):",
                                        initialvalue=row.dst.stem, parent=self.root)
        stem = handlers.clean(answer) if answer else ""
        if not stem:
            return
        new = row.dst.with_name(stem + row.src.suffix)
        if new == row.src:
            self.set_checked(int(iid), False)
            self.refresh_controls()
            return
        side_targets = [new.with_name(stem + rest) for _, rest in row.extras]
        used = {o.dst for o in self.rows if o is not row and o.dst}
        used |= {d for o in self.rows if o is not row for _, d in o.extra_moves()}
        if any(t in used or (t.exists() and t != row.dst) for t in [new] + side_targets):
            messagebox.showwarning("Name taken", f"{new.name} (or a matching subtitle file) already exists here.")
            return
        row.dst, row.source, row.guess = new, "edited by you", False
        self.unchecked.discard(int(iid))
        self.table.item(iid, tags=())
        self.table.set(iid, "ok", ON)
        self.table.set(iid, "new", os.path.relpath(new, row.src.parent))
        self.table.set(iid, "why", row.source + (f"  (+{len(row.extras)} subtitle/lyrics)" if row.extras else ""))

    # ------------------------------------------------------ rename / undo
    def rename(self):
        chosen = self.chosen()
        if not chosen or self.scanning:
            return
        if not messagebox.askyesno(
            "Rename files",
            f"Rename {len(chosen)} file(s)?\n\nYou can reverse it with \"Undo last batch\".",
        ):
            return
        finished, failed = core.apply(chosen, source="window")
        if failed:
            messagebox.showwarning("Some files were not renamed", "\n".join(failed[:8]))
        for r in finished:  # they are done: show them as already named
            del self.index[r.src]
            r.src, r.dst, r.extras, r.note, r.need = r.dst, None, [], "already named", None
            self.index[r.src] = self.rows.index(r)
        self.render_view()
        self.status.set(f"Renamed {len(finished)} file(s). {self.summary()}.")
        self.refresh_controls()

    def undo(self):
        if self.scanning:
            return
        info = history.describe_last()
        if info is None:
            messagebox.showinfo("Undo", "Nothing to undo.")
            return
        lines = [f"{info['count']} file(s) renamed from the {info['source']} at {info['time']} will go back:", ""]
        lines += [f"  {new}  \u2192  {old}" for old, new in info["examples"]]
        if info["count"] > len(info["examples"]):
            lines.append(f"  and {info['count'] - len(info['examples'])} more")
        if not messagebox.askyesno("Undo", "\n".join(lines + ["", "Reverse them?"])):
            return
        restored, problems = history.undo_last()
        if problems:
            messagebox.showwarning("Undo", "\n".join(problems[:8]))
        self.clear_table(f"Restored {len(restored)} file(s). Press Scan to look again." if restored else None)

    # ----------------------------------------------------------------- AI
    def ai_candidates(self):
        """Rows the AI could help with: files nothing could name, and PDF titles that are only a guess."""
        out = []
        for r in self.rows:
            if not self.listed(r) or not ai.allowed(self.cfg, r.kind):
                continue
            if not r.dst and r.note != "already named":
                out.append(r)
            elif r.dst and r.guess and r.kind == "pdf" and not r.source.startswith("AI"):
                out.append(r)
        return out

    def ai_run(self):
        """Ask the AI for names. It only runs when you press the button, and says what it will send."""
        candidates = self.ai_candidates()
        targets = [self.rows[int(i)] for i in self.table.selection()
                   if int(i) < len(self.rows) and self.rows[int(i)] in candidates] or candidates
        left = min(ai.left_today(self.cfg), int(self.cfg["ai"].get("max_files") or 40))
        if not targets or left <= 0:
            messagebox.showinfo("AI", "The daily AI limit is used up." if targets else "Nothing here needs the AI.")
            return
        targets = targets[:left]
        photos = sum(1 for r in targets if r.kind == "image")
        pdfs = sum(1 for r in targets if r.kind == "pdf")
        lines = [f"These will be sent to {ai.provider_name(self.cfg)}:", "",
                 f"\u2022 the file names ({len(targets)} file{'s' if len(targets) != 1 else ''})"]
        if photos:
            lines.append(f"\u2022 a small copy of each of {photos} photo{'s' if photos != 1 else ''}")
        if pdfs:
            lines.append(f"\u2022 text from page 1 of {pdfs} PDF{'s' if pdfs != 1 else ''}")
        lines += ["", "The names it suggests are only guesses, so they come back unticked for you to check.",
                  f"AI files left today: {ai.left_today(self.cfg)}.", "", "Continue?"]
        if not messagebox.askyesno("Send to an AI?", "\n".join(lines)):
            return
        taken = {r.dst for r in self.rows if r.dst and r not in targets}
        taken |= {d for r in self.rows if r not in targets for _, d in r.extra_moves()}
        self.start_job({r.kind for r in targets}, files=[r.src for r in targets], deep={"ai"}, taken=taken)

    # --------------------------------------------------------------- watch
    def toggle_watch_here(self):
        if not self.current:
            self.watch_here.set(False)
            return
        on = self.watch_here.get()
        self.edit_cfg(lambda c: config.set_watch(c, self.current, on))
        self.mark_watched()
        if on and not self.bg.running and not watcher.running_pid():
            if self.bg.start():
                self.bg_var.set(True)
        self.update_watch_status()

    def toggle_bg(self):
        if self.bg_var.get():
            if not self.bg.start():
                messagebox.showinfo("Already running", "A watcher is already running in the background.")
                self.bg_var.set(False)
        else:
            self.bg.stop()
        self.update_watch_status()

    def toggle_autostart(self):
        watcher.set_autostart(self.autostart_var.get())
        self.status.set("The watcher will start when you log in." if self.autostart_var.get()
                        else "The watcher will no longer start at login.")

    def stop_background(self):
        if self.bg.running:
            self.bg.stop()
            self.bg_var.set(False)
        elif not watcher.stop_background():
            messagebox.showinfo("Watcher", "No background watcher is running.")
        self.root.after(1200, self.update_watch_status)
        self.update_watch_status()

    def update_watch_status(self):
        n = sum(1 for e in self.cfg["watch"]["folders"] if e.get("enabled"))
        plural = f"{n} folder{'s' if n != 1 else ''}"
        if self.bg.running:
            text = f"Watching {plural} while this window is open"
        elif watcher.running_pid():
            text = f"Watching {plural} in the background"
        elif n:
            text = f"Watcher is off ({plural} set up)"
        else:
            text = ""
        self.bg_var.set(self.bg.running)
        self.wstatus.set(text)

    def tick(self):
        self.cfg = config.load()
        renamed_here, last = False, None
        try:
            while True:
                last = self.watchq.get_nowait()
                renamed_here = renamed_here or "->" in last
        except queue.Empty:
            pass
        self.mark_watched()
        self.update_watch_status()
        if last:
            self.wstatus.set("Watcher: " + last.split("  ", 1)[-1][:70])
        if renamed_here and not self.scanning and self.current and config.is_watched(self.cfg, self.current):
            self.status.set("The watcher renamed new files in this folder. Press Scan to refresh.")
        self._tick_job = self.root.after(2500, self.tick)

    # ------------------------------------------------------------- misc
    def after_settings(self):
        self.cfg = config.load()
        self.clear_table("Settings saved. Press Scan to use them." if self.rows else None)

    def add_launcher(self):
        if launcher.installed() and not messagebox.askyesno("Applications menu", "It is already there. Refresh it?"):
            return
        launcher.install()
        messagebox.showinfo("Applications menu", "Added. Look for Smart Rename in your applications menu "
                            "(under Accessories or Utilities). It can take a moment to show up.")

    def on_error(self, exc, value, trace):
        """Anything unexpected goes in the log, and the window carries on."""
        log.get().error("unexpected error", exc_info=(exc, value, trace))
        self.status.set("Something went wrong. Details are in " + str(config.data_dir() / "smartrename.log"))

    def about(self):
        messagebox.showinfo("Smart Rename", f"Smart Rename {__version__}\n\nSettings file:\n{config.config_path()}")

    def shutdown(self):
        """Stop the timers and background work before the window goes away."""
        self.cancel.set()
        for job in (self._tick_job, self._poll_job, self._sel_job):
            if job:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass

    def on_close(self):
        self.cancel.set()
        if self.bg.running:
            answer = messagebox.askyesnocancel(
                "Keep watching?",
                "The watcher is running inside this window.\n\n"
                "Keep watching in the background after you close it?")
            if answer is None:
                return
            self.bg.stop()
            if answer:
                watcher.spawn_background()
        self.shutdown()
        self.root.destroy()


# ======================================================================== main

def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if args and args[0] in ("-h", "--help"):
        print("usage: smartrename-gui [folder]\n       smartrename-gui --install-launcher | --remove-launcher\n\n"
              "Opens the Smart Rename window, optionally on a folder.")
        return 0
    if args and args[0] == "--version":
        print(f"smartrename {__version__}")
        return 0
    if args and args[0] == "--install-launcher":
        print(f"Added {launcher.install()}")
        return 0
    if args and args[0] == "--remove-launcher":
        launcher.remove()
        print("Removed from the applications menu.")
        return 0
    if tk is None:
        print("The window needs Tkinter. Install it with:\n  sudo apt install python3-tk", file=sys.stderr)
        return 1
    start = None
    if args:
        p = Path(args[0]).expanduser()
        start = str(p if p.is_dir() else p.parent)
    try:
        root = TkinterDnD.Tk() if TkinterDnD else tk.Tk()
    except Exception:
        try:
            root = tk.Tk()
        except tk.TclError as err:
            print(f"Can't open a window: {err}", file=sys.stderr)
            return 1
    App(root, start)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
