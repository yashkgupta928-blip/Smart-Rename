"""The settings and watched-folders windows."""
from __future__ import annotations

from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:  # python3-tk is not installed
    tk = None

from . import config, core, handlers, watcher
from .gui_theme import OFF, ON


def _dialog(app, title, size):
    top = tk.Toplevel(app.root)
    top.title(title)
    top.transient(app.root)
    top.geometry(size)
    top.configure(bg=app.colors()["bg"])
    return top


class SettingsDialog:
    PROVIDERS = {"Anthropic (Claude)": "anthropic", "OpenAI-compatible": "openai"}

    def __init__(self, app, tab=0):
        self.app = app
        cfg = config.load()
        self.top = _dialog(app, "Settings", "780x640")
        nb = ttk.Notebook(self.top)
        nb.pack(fill="both", expand=True, padx=10, pady=(10, 0))

        names = ttk.Frame(nb, padding=12)
        nb.add(names, text="Names")
        ttk.Label(names, text="How new names are built. Leave blank to use the default.",
                  style="Dim.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.tvars, _ = self._grid(
            names, core.DEFAULT_TEMPLATES, {k: cfg["templates"].get(k, "") for k in core.DEFAULT_TEMPLATES},
            self.preview_name)
        ttk.Button(names, text="Reset all to defaults", command=lambda: self.reset(self.tvars)).grid(
            row=40, column=1, sticky="e", pady=(8, 0))

        fold = ttk.Frame(nb, padding=12)
        nb.add(fold, text="Folders")
        self.org_on = tk.BooleanVar(value=bool(cfg["organize"].get("enabled")))
        ttk.Checkbutton(fold, text="Sort renamed files into folders, inside the folder you scan",
                        variable=self.org_on).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(fold, text="Folders are created as needed and removed again by Undo. "
                  "Blank means no folder for that type.", style="Dim.TLabel",
                  wraplength=700).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))
        keys = {k: v for k, v in core.DEFAULT_FOLDERS.items() if k != "ai"}
        self.fvars, _ = self._grid(
            fold, keys, {k: core.folder_template(cfg, k) for k in keys}, self.preview_folder, first_row=2)

        look = ttk.Frame(nb, padding=12)
        nb.add(look, text="Lookups")
        self.tmdb = tk.StringVar(value=cfg["tmdb_api_key"])
        self.tmdb_lang = tk.StringVar(value=cfg.get("tmdb_language", ""))
        self.acoustid = tk.StringVar(value=cfg["acoustid_key"])
        self.offline = tk.BooleanVar(value=cfg["offline"])
        self.sidecars = tk.BooleanVar(value=cfg.get("sidecars", True))
        self.write_tags = tk.BooleanVar(value=cfg.get("write_tags", False))
        ttk.Checkbutton(look, text="Also rename subtitle and lyrics files that go with a video or song",
                        variable=self.sidecars).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))
        ttk.Label(look, text="TMDB API key", width=18).grid(row=1, column=0, sticky="w")
        ttk.Entry(look, textvariable=self.tmdb, show="\u2022").grid(row=1, column=1, sticky="ew")
        ttk.Label(look, text="Official movie titles, show names and episode titles. "
                  "Free key: themoviedb.org > Settings > API.",
                  style="Dim.TLabel", wraplength=560).grid(row=2, column=1, sticky="w", pady=(0, 6))
        ttk.Label(look, text="TMDB language", width=18).grid(row=3, column=0, sticky="w")
        ttk.Entry(look, textvariable=self.tmdb_lang, width=10).grid(row=3, column=1, sticky="w")
        ttk.Label(look, text="For example hi-IN or fr-FR. Blank means English.", style="Dim.TLabel").grid(
            row=4, column=1, sticky="w", pady=(0, 12))
        ttk.Label(look, text="AcoustID key", width=18).grid(row=5, column=0, sticky="w")
        ttk.Entry(look, textvariable=self.acoustid, show="\u2022").grid(row=5, column=1, sticky="ew")
        ttk.Label(look, text="Names songs that have no tags, by their sound. Free key: acoustid.org/new-application. "
                  "Also needs:  sudo apt install libchromaprint-tools",
                  style="Dim.TLabel", wraplength=560).grid(row=6, column=1, sticky="w", pady=(0, 6))
        ttk.Checkbutton(look, text="Write the found title, artist and album into the song's tags",
                        variable=self.write_tags).grid(row=7, column=1, sticky="w")
        ttk.Label(look, text="This edits the song file itself, and Undo can't reverse the tags.",
                  style="Warn.TLabel").grid(row=8, column=1, sticky="w", pady=(0, 12))
        ttk.Label(look, text="Scanned PDFs need:  sudo apt install tesseract-ocr poppler-utils.  "
                  "HEIC and RAW photos need:  sudo apt install libimage-exiftool-perl",
                  style="Dim.TLabel", wraplength=560).grid(row=9, column=1, sticky="w", pady=(0, 12))
        ttk.Checkbutton(look, text="Offline mode (no internet lookups at all)",
                        variable=self.offline).grid(row=10, column=0, columnspan=2, sticky="w")
        look.columnconfigure(1, weight=1)

        box = ttk.Frame(nb, padding=12)
        nb.add(box, text="AI")
        ai_cfg = cfg["ai"]
        self.ai_enabled = tk.BooleanVar(value=bool(ai_cfg.get("enabled")))
        self.ai_pdfs = tk.BooleanVar(value=bool(ai_cfg.get("pdfs")))
        self.ai_watch = tk.BooleanVar(value=bool(cfg["watch"].get("use_ai")))
        shown = next((k for k, v in self.PROVIDERS.items() if v == ai_cfg.get("provider")), "Anthropic (Claude)")
        self.ai_provider = tk.StringVar(value=shown)
        self.ai_key = tk.StringVar(value=ai_cfg.get("api_key", ""))
        self.ai_model = tk.StringVar(value=ai_cfg.get("model", ""))
        self.ai_base = tk.StringVar(value=ai_cfg.get("base_url", ""))
        self.ai_max = tk.StringVar(value=str(ai_cfg.get("max_files", 40)))
        self.ai_daily = tk.StringVar(value=str(ai_cfg.get("daily_limit", 200)))
        ttk.Label(box, wraplength=680, style="Warn.TLabel", text=(
            "The AI only runs when you press Suggest names with AI, and that button tells you what it will send. "
            "For files nothing else could name, it sends the file name, plus a small copy of the picture for photos. "
            "Its names are only guesses, so they come back unticked.")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        ttk.Checkbutton(box, text="Allow AI suggestions (shows the Suggest names with AI button)",
                        variable=self.ai_enabled).grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(box, text="Allow it to send text from page 1 of PDFs",
                        variable=self.ai_pdfs).grid(row=2, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(box, text="Also use it in watched folders (runs by itself; needs \"rename guesses\" "
                        "ticked in Watch > Manage watched folders)",
                        variable=self.ai_watch).grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 10))
        for r, (label, widget) in enumerate((
            ("Provider", ttk.Combobox(box, textvariable=self.ai_provider, values=list(self.PROVIDERS),
                                      state="readonly")),
            ("API key", ttk.Entry(box, textvariable=self.ai_key, show="\u2022")),
            ("Model", ttk.Entry(box, textvariable=self.ai_model)),
            ("Base URL", ttk.Entry(box, textvariable=self.ai_base)),
            ("Files per run", ttk.Entry(box, textvariable=self.ai_max, width=8)),
            ("Files per day", ttk.Entry(box, textvariable=self.ai_daily, width=8)),
        ), start=4):
            ttk.Label(box, text=label, width=18).grid(row=r, column=0, sticky="w", pady=3)
            widget.grid(row=r, column=1, sticky="w" if label.startswith("Files") else "ew")
        ttk.Label(box, wraplength=680, style="Dim.TLabel", text=(
            "Anthropic: leave Base URL blank. OpenAI-compatible needs a Base URL that starts with https://, for example "
            "https://api.groq.com/openai/v1 or https://generativelanguage.googleapis.com/v1beta/openai "
            "(Gemini), and a model name from that provider. Several providers have a free tier; "
            "check their current limits. Photos need a model that can read images. The daily limit counts "
            "every program that uses this key through Smart Rename. "
            "The key is stored in your settings file, readable only by you.")).grid(
            row=10, column=0, columnspan=2, sticky="w", pady=(10, 0))
        box.columnconfigure(1, weight=1)

        nb.select(tab)
        bar = ttk.Frame(self.top, padding=10)
        bar.pack(fill="x")
        ttk.Button(bar, text="Cancel", command=self.top.destroy).pack(side="right")
        ttk.Button(bar, text="Save", style="Accent.TButton", command=self.save).pack(side="right", padx=6)

    def _grid(self, frame, defaults, saved, preview, first_row=1):
        """Rows of 'label, entry, live example' for a set of templates."""
        variables, previews = {}, {}
        for i, key in enumerate(defaults):
            r = first_row + i * 2
            ttk.Label(frame, text=core.TEMPLATE_LABELS[key], width=22).grid(row=r, column=0, sticky="w")
            variables[key] = tk.StringVar(value=saved.get(key, ""))
            ttk.Entry(frame, textvariable=variables[key]).grid(row=r, column=1, sticky="ew")
            previews[key] = ttk.Label(frame, text="", style="Dim.TLabel", wraplength=520, justify="left")
            previews[key].grid(row=r + 1, column=1, sticky="w", pady=(0, 6))
            variables[key].trace_add("write", lambda *_a, k=key: preview(k, variables, previews))
        frame.columnconfigure(1, weight=1)
        for key in defaults:
            preview(key, variables, previews)
        return variables, previews

    @staticmethod
    def preview_name(key, variables, previews):
        template = variables[key].get().strip() or core.DEFAULT_TEMPLATES[key]
        problem = core.validate_template(template)
        label = previews[key]
        if problem:
            label.configure(text=f"\u26a0 {problem}", style="Warn.TLabel")
            return
        text = handlers.clean(core.render(template, core.SAMPLES[key], core.DEFAULT_TEMPLATES[key]))
        label.configure(text=f"\u2192 {text}     fields: {core.FIELD_HELP[key]}", style="Dim.TLabel")

    @staticmethod
    def preview_folder(key, variables, previews):
        template = variables[key].get().strip()
        problem = core.validate_folders(template)
        label = previews[key]
        if problem:
            label.configure(text=f"\u26a0 {problem}", style="Warn.TLabel")
            return
        parts = [handlers.clean(core.render(p, core.SAMPLES[key], "", require_field=False))
                 for p in template.split("/") if p.strip()]
        shown = "/".join(p for p in parts if p)
        label.configure(text=f"\u2192 {shown + '/' if shown else '(no folder)'}", style="Dim.TLabel")

    @staticmethod
    def reset(variables):
        for var in variables.values():
            var.set("")

    def save(self):
        for key, var in self.tvars.items():
            text = var.get().strip()
            problem = core.validate_template(text) if text else None
            if problem:
                messagebox.showwarning("Check the names", f"{core.TEMPLATE_LABELS[key]}: {problem}", parent=self.top)
                return
        for key, var in self.fvars.items():
            problem = core.validate_folders(var.get().strip())
            if problem:
                messagebox.showwarning("Check the folders", f"{core.TEMPLATE_LABELS[key]}: {problem}", parent=self.top)
                return
        try:
            limit, daily = max(1, int(self.ai_max.get())), max(1, int(self.ai_daily.get()))
        except ValueError:
            messagebox.showwarning("Check the AI tab", "The file limits must be numbers.", parent=self.top)
            return
        base = self.ai_base.get().strip()
        if base and not (base.startswith("https://") or base.startswith(("http://localhost", "http://127.0.0.1"))):
            messagebox.showwarning("Check the AI tab", "The Base URL must start with https://", parent=self.top)
            return

        def apply(cfg):
            cfg["templates"] = {k: v.get().strip() for k, v in self.tvars.items()
                                if v.get().strip() and v.get().strip() != core.DEFAULT_TEMPLATES[k]}
            cfg["organize"] = {"enabled": self.org_on.get(),
                               "folders": {k: v.get().strip() for k, v in self.fvars.items()}}
            cfg["tmdb_api_key"] = self.tmdb.get().strip()
            cfg["tmdb_language"] = self.tmdb_lang.get().strip()
            cfg["acoustid_key"] = self.acoustid.get().strip()
            cfg["offline"] = self.offline.get()
            cfg["sidecars"] = self.sidecars.get()
            cfg["write_tags"] = self.write_tags.get()
            cfg["ai"].update(
                enabled=self.ai_enabled.get(),
                pdfs=self.ai_pdfs.get(),
                provider=self.PROVIDERS[self.ai_provider.get()],
                api_key=self.ai_key.get().strip(),
                model=self.ai_model.get().strip(),
                base_url=base,
                max_files=limit,
                daily_limit=daily,
            )
            cfg["watch"]["use_ai"] = self.ai_watch.get()

        self.app.edit_cfg(apply)
        self.top.destroy()
        self.app.after_settings()


class WatchDialog:
    def __init__(self, app):
        self.app = app
        self.top = _dialog(app, "Watched folders", "760x600")
        top = self.top
        ttk.Label(top, wraplength=720, style="Dim.TLabel", padding=(12, 10, 12, 4), text=(
            "New files that arrive in a ticked folder are renamed by themselves once they finish downloading. "
            "Files already in the folder are left alone. Every batch can be undone.")).pack(fill="x")

        mid = ttk.Frame(top, padding=(12, 4))
        mid.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(mid, columns=("on", "path", "sub"), show="headings", height=7, selectmode="browse")
        for col, text, width, stretch in (("on", "Watch", 80, False), ("path", "Folder", 460, True),
                                          ("sub", "Subfolders", 110, False)):
            self.tree.heading(col, text=text, anchor="w")
            self.tree.column(col, width=width, stretch=stretch, anchor="w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Button-1>", self.on_click)
        btns = ttk.Frame(top, padding=(12, 4))
        btns.pack(fill="x")
        ttk.Button(btns, text="Add folder\u2026", command=self.add).pack(side="left")
        ttk.Button(btns, text="Add current folder", command=self.add_current).pack(side="left", padx=6)
        ttk.Button(btns, text="Remove", command=self.remove).pack(side="left")
        ttk.Label(btns, text="Click the tick to switch a folder on or off.", style="Dim.TLabel").pack(side="left", padx=12)

        ctl = ttk.Frame(top, padding=(12, 10))
        ctl.pack(fill="x")
        self.state = tk.StringVar()
        ttk.Label(ctl, textvariable=self.state).pack(side="left")
        ttk.Button(ctl, text="Stop", command=self.stop).pack(side="right")
        ttk.Button(ctl, text="Start", style="Accent.TButton", command=self.start).pack(side="right", padx=6)
        opts = ttk.Frame(top, padding=(12, 0))
        opts.pack(fill="x")
        ttk.Checkbutton(opts, text="Start the watcher when I log in", variable=app.autostart_var,
                        command=app.toggle_autostart).pack(anchor="w")
        self.guesses = tk.BooleanVar(value=bool(app.cfg["watch"].get("allow_guesses")))
        ttk.Checkbutton(opts, text="Also rename names that are only a guess (otherwise they are left alone)",
                        variable=self.guesses, command=self.save_guesses).pack(anchor="w")

        ttk.Label(top, text="Recent activity", padding=(12, 10, 12, 2)).pack(fill="x")
        logf = ttk.Frame(top, padding=(12, 0, 12, 12))
        logf.pack(fill="both", expand=True)
        c = app.colors()
        self.log = tk.Text(logf, height=8, wrap="none", bg=c["field"], fg=c["fg"], relief="flat",
                           highlightthickness=0, font="TkFixedFont")
        self.log.pack(fill="both", expand=True)
        self.job = None
        self.top.bind("<Destroy>", lambda e: self.top.after_cancel(self.job) if self.job and e.widget is self.top else None)
        self.fill()
        self.tick()

    def fill(self):
        cfg = self.app.cfg = config.load()
        self.tree.delete(*self.tree.get_children())
        for i, e in enumerate(cfg["watch"]["folders"]):
            self.tree.insert("", "end", iid=str(i),
                             values=(ON if e.get("enabled") else OFF, e["path"], "yes" if e.get("recursive") else "no"))
        self.app.mark_watched()
        self.app.update_watch_status()

    def entry_at(self, iid):
        folders = self.app.cfg["watch"]["folders"]
        return folders[int(iid)]["path"] if iid else None

    def on_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell":
            return None
        iid = self.tree.identify_row(event.y)
        path = self.entry_at(iid)
        if not path:
            return None
        col = self.tree.identify_column(event.x)
        entry = config.find_watch(self.app.cfg, path)
        if col == "#1":
            self.app.edit_cfg(lambda c: config.set_watch(c, path, not entry.get("enabled")))
        elif col == "#3":
            self.app.edit_cfg(lambda c: config.set_watch(c, path, entry.get("enabled"), not entry.get("recursive")))
            if not config.find_watch(self.app.cfg, path).get("recursive") and not entry.get("recursive"):
                messagebox.showinfo("Subfolders", "Won't watch the subfolders of a system folder.", parent=self.top)
        else:
            return None
        self.fill()
        self.tree.selection_set(iid)
        return "break"

    def add(self):
        chosen = filedialog.askdirectory(parent=self.top, initialdir=str(self.app.current or Path.home()),
                                         title="Folder to watch")
        if chosen:
            self.app.edit_cfg(lambda c: config.set_watch(c, chosen, True))
            self.fill()

    def add_current(self):
        if self.app.current:
            self.app.edit_cfg(lambda c: config.set_watch(c, self.app.current, True))
            self.app.watch_here.set(True)
            self.fill()

    def remove(self):
        sel = self.tree.selection()
        path = self.entry_at(sel[0]) if sel else None
        if path:
            self.app.edit_cfg(lambda c: config.remove_watch(c, path))
            self.app.watch_here.set(bool(self.app.current and config.is_watched(self.app.cfg, self.app.current)))
            self.fill()

    def save_guesses(self):
        self.app.edit_cfg(lambda c: c["watch"].update(allow_guesses=self.guesses.get()))

    def start(self):
        if self.app.bg.running or watcher.running_pid():
            self.state.set("Already running")
        elif self.app.bg.start():
            self.app.bg_var.set(True)
        self.refresh_state()

    def stop(self):
        self.app.stop_background()
        self.refresh_state()

    def refresh_state(self):
        self.app.update_watch_status()
        if self.app.bg.running:
            self.state.set("Running while the main window is open")
        elif watcher.running_pid():
            self.state.set("Running in the background")
        else:
            self.state.set("Not running")

    def tick(self):
        if not self.top.winfo_exists():
            return
        self.refresh_state()
        text = watcher.log_tail(80)
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.insert("1.0", text or "Nothing yet.")
        self.log.configure(state="disabled")
        self.log.see("end")
        self.job = self.top.after(2500, self.tick)
