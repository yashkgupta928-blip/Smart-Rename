"""Planning and applying renames. Shared by the command line, the window and the watcher."""
from __future__ import annotations

import os
import re
import string
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from . import ai, cache, handlers, history, log, util

DEFAULT_TEMPLATES = {
    "music": "{artist} - {title}",
    "movie": "{title} ({year})",
    "episode": "{show} - {season_episode} - {episode_title}",
    "image": "{datetime}",
    "video": "{datetime}",
    "pdf": "{title}",
    "ai": "{title}",
}

# Folders to sort files into (only when "Organize into folders" is on). Blank means no folder.
DEFAULT_FOLDERS = {
    "music": "{artist}/{album}",
    "movie": "",
    "episode": "{show}/Season {season:02d}",
    "image": "{year}/{month}",
    "video": "{year}/{month}",
    "pdf": "",
    "ai": "",
}

TEMPLATE_LABELS = {
    "music": "Music",
    "movie": "Movies",
    "episode": "TV episodes",
    "image": "Photos",
    "video": "Phone and camera videos",
    "pdf": "PDFs",
    "ai": "AI suggestions",
}

_DATE_FIELDS = "{datetime} {date} {time} {year} {month} {day}"
FIELD_HELP = {
    "music": "{artist} {title} {album} {albumartist} {track} {year}",
    "movie": "{title} {year}",
    "episode": "{show} {season_episode} {season} {episode} {episode_title}",
    "image": _DATE_FIELDS,
    "video": _DATE_FIELDS,
    "pdf": "{title}",
    "ai": "{title}",
}

_SAMPLE_DATE = {"datetime": "2026-10-30_14-22-05", "date": "2026-10-30", "time": "14-22-05",
                "year": 2026, "month": "10", "day": "30"}
SAMPLES = {
    "music": {"artist": "Arijit Singh", "albumartist": "Arijit Singh", "title": "Tum Hi Ho",
              "album": "Aashiqui 2", "track": 3, "year": 2013},
    "movie": {"title": "Inception", "year": 2010},
    "episode": {"show": "The Office", "season": 3, "episode": 5, "season_episode": "S03E05",
                "episode_title": "Women's Appreciation"},
    "image": _SAMPLE_DATE,
    "video": _SAMPLE_DATE,
    "pdf": {"title": "Quarterly Sales Report"},
    "ai": {"title": "Sunset over the harbour"},
}

ALL_FIELDS = {"artist", "albumartist", "title", "album", "track", "year", "show", "season",
              "episode", "season_episode", "episode_title", "date", "time", "datetime",
              "month", "day"}

SIDECAR_EXT = {".srt", ".sub", ".idx", ".ass", ".ssa", ".vtt", ".sup", ".lrc"}
_MIDDLE = re.compile(r"^(\.[A-Za-z0-9_-]{1,12})*$")


# ------------------------------------------------------------------ templates

class _Formatter(string.Formatter):
    """Missing or empty fields become blank, even with a format like {track:02d}."""

    def get_value(self, key, args, kwargs):
        return kwargs.get(key, "")

    def format_field(self, value, format_spec):
        return "" if value in (None, "") else super().format_field(value, format_spec)


_FORMATTER = _Formatter()


def validate_template(template: str, require_field: bool = True) -> Optional[str]:
    """Returns a plain-words problem, or None when the template is fine."""
    try:
        names = [n for _, n, _, _ in string.Formatter().parse(template) if n is not None]
    except ValueError as err:
        return str(err)
    if not names and require_field:
        return "needs at least one field, such as {title}"
    for name in names:
        if name not in ALL_FIELDS:
            return "unknown field {" + name + "}"
    return None


def validate_folders(template: str) -> Optional[str]:
    for part in template.split("/"):
        problem = validate_template(part, require_field=False) if part.strip() else None
        if problem:
            return problem
    return None


def render(template: str, fields: dict, fallback: str, require_field: bool = True) -> str:
    values = {k: v for k, v in fields.items() if v not in (None, "") and not k.startswith("_")}
    for tpl in (template, fallback):
        if validate_template(tpl, require_field):
            continue
        try:
            text = _FORMATTER.vformat(tpl, (), values)
        except (ValueError, TypeError, KeyError, IndexError):
            continue
        text = re.sub(r"\(\s*\)|\[\s*\]", "", text)
        text = re.sub(r"\s+", " ", text)
        text = re.sub(r"(?:\s-)(?:\s-)+\s", " - ", text)
        return text.strip(" -_.")
    return ""


def template_for(cfg: dict, key: str) -> str:
    return (cfg.get("templates") or {}).get(key) or DEFAULT_TEMPLATES[key]


def folder_template(cfg: dict, key: str) -> str:
    saved = (cfg["organize"].get("folders") or {}).get(key)
    return DEFAULT_FOLDERS.get(key, "") if saved is None else saved


def folder_parts(cfg: dict, key: str, fields: dict) -> list:
    """Folder names to sort a file into, or [] when organizing is off for this type."""
    if not cfg["organize"].get("enabled"):
        return []
    parts = []
    for part in folder_template(cfg, key).split("/"):
        try:
            used = [n for _, n, _, _ in string.Formatter().parse(part) if n]
        except ValueError:
            used = []
        if used and all(fields.get(n) in (None, "") for n in used):
            continue  # "Season {season}" with no season: no folder at all, not a folder called "Season"
        text = handlers.clean(render(part, fields, "", require_field=False)) if part.strip() else ""
        if text:
            parts.append(text)
    return parts


# ----------------------------------------------------------------------- plan

@dataclass
class Row:
    src: Path
    kind: str = ""
    dst: Optional[Path] = None
    source: str = ""
    note: str = ""
    need: Optional[str] = None  # "sound" or "ocr": a slow step the user can ask for
    guess: bool = False  # the name is only a guess: shown unticked, never renamed by itself
    tags: Optional[dict] = None  # tags to write into the song after renaming
    extras: list = field(default_factory=list)  # [(sidecar_path, ".en.srt")]

    def extra_moves(self):
        if not self.dst:
            return []
        return [(s, self.dst.with_name(self.dst.stem + rest)) for s, rest in self.extras]


MAX_FILES = 50000


def _walk(root: Path, recursive: bool, cancel, limit: int, notes: list) -> list:
    out, stack = [], [root]
    while stack:
        if cancel is not None and cancel.is_set():
            break
        folder = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        for e in entries:
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if recursive and e.name not in util.JUNK_DIRS:
                        stack.append(Path(e.path))
                elif e.is_file():
                    out.append(Path(e.path))
            except OSError:
                continue
            if len(out) >= limit:
                notes.append(f"Stopped at {limit:,} files. Scan a smaller folder to see the rest.")
                return out
    return out


def collect(paths, recursive: bool, cancel=None, notes=None, limit: int = MAX_FILES) -> List[Path]:
    """The files to look at. notes (a list) collects plain-words remarks about what was skipped."""
    notes = notes if notes is not None else []
    files, seen = [], set()
    for raw in paths:
        p = Path(raw).expanduser()
        deep = recursive
        if p.is_file():
            found = [p]
        elif p.is_dir():
            if deep and util.is_system_folder(p):
                notes.append(f"Didn't look inside the subfolders of {p}: it's a system folder.")
                deep = False
            found = sorted(_walk(p, deep, cancel, limit - len(files), notes))
        else:
            print(f"Not found: {raw}", file=sys.stderr)
            continue
        for f in found:
            if f not in seen:
                seen.add(f)
                files.append(f)
    return files


def sidecars_by_owner(listing) -> dict:
    """{video_or_song: [(subtitle_path, '.en.srt')]}. A subtitle belongs to the longest matching name."""
    media = {p.stem: p for p in listing if handlers.kind_of(p) in ("video", "music")}
    owned = {}
    for other in listing:
        if other.suffix.lower() not in SIDECAR_EXT:
            continue
        base = other.name[: -len(other.suffix)]
        stem = base
        while True:
            if stem in media and _MIDDLE.match(base[len(stem):]):
                owned.setdefault(media[stem], []).append((other, other.name[len(stem):]))
                break
            if "." not in stem:
                break
            stem = stem.rsplit(".", 1)[0]
    return owned


def unique_target(src: Path, folder: Path, stem: str, taken: set, extras: list) -> Optional[Path]:
    """First free name: 'Stem.ext', then 'Stem (2).ext', and so on."""
    for n in range(1, 1000):
        label = stem if n == 1 else f"{stem} ({n})"
        cand = folder / (label + src.suffix)
        if cand == src:
            return cand
        moves = [cand] + [folder / (label + rest) for _, rest in extras]
        if all(m not in taken and not m.exists() for m in moves):
            return cand
    return None


class _Planner:
    """Works out the new name for one file at a time, remembering what is already claimed."""

    def __init__(self, cfg: dict, taken: set, roots, deep):
        self.cfg = {**cfg, "_deep": frozenset(deep)}
        # AI only ever runs when it was asked for: "ai" is in deep for that one run.
        self.session = ai.Session(self.cfg) if "ai" in deep and ai.ready(self.cfg) else None
        self.taken = taken
        self.roots = [Path(r) for r in roots]
        self.owned, self.sigs = {}, {}

    def sidecars(self, f: Path) -> list:
        if f.parent not in self.owned:
            try:
                listing = [p for p in f.parent.iterdir() if p.is_file()]
            except OSError:
                listing = []
            self.owned[f.parent] = sidecars_by_owner(listing)
        return self.owned[f.parent].get(f, [])

    def root_for(self, f: Path) -> Path:
        best = f.parent
        for root in self.roots:
            try:
                f.relative_to(root)
            except ValueError:
                continue
            if best == f.parent or len(root.parts) > len(best.parts):
                best = root
        return best

    def detect(self, f: Path, kind: str):
        """What the file says about itself, using the cache. Raises Skip."""
        if kind not in self.sigs:
            self.sigs[kind] = handlers.signature(kind, self.cfg)
        sig = self.sigs[kind]
        hit = cache.get(f, sig)
        # A remembered "needs the slow step" answer is out of date once that step is requested.
        if hit and not (hit[0] == "skip" and hit[2] in self.cfg["_deep"]):
            if hit[0] == "ok":
                return hit[1], hit[2], hit[3]
            raise handlers.Skip(hit[1], need=hit[2])
        try:
            out = handlers.HANDLERS[kind](f, self.cfg)
        except handlers.Skip as why:
            if why.cache:
                cache.put(f, sig, ["skip", str(why), why.need])
            raise
        if not out[0].get("_nocache"):  # a name made while a lookup was down isn't remembered
            cache.put(f, sig, ["ok", *out])
        return out

    def ask_ai(self, f: Path, kind: str, reason: str):
        try:
            guess = self.session.suggest(f, kind)
        except ai.AIError as err:
            raise handlers.Skip(f"{reason} (AI: {err})")
        if not guess:
            raise handlers.Skip(f"{reason} (AI couldn't tell either)")
        return {"title": guess, "_guess": True}, "ai", self.session.label

    def refine_pdf(self, f: Path, fields: dict, tkey: str, source: str):
        """A title picked by size or position is only a guess, so let the AI do better."""
        try:
            better = self.session.suggest(f, "pdf", fields.get("_snippet", ""))
        except ai.AIError:
            return fields, tkey, source
        return ({"title": better, "_guess": True}, "ai", self.session.label) if better else (fields, tkey, source)

    def plan(self, f: Path, kind: str) -> Row:
        cfg = self.cfg
        row = Row(f, kind=kind)
        try:
            try:
                fields, tkey, row.source = self.detect(f, kind)
                if self.session and ai.allowed(cfg, kind) and fields.get("_guess") and fields.get("_snippet"):
                    fields, tkey, row.source = self.refine_pdf(f, fields, tkey, row.source)
            except handlers.Skip as why:
                row.need = why.need
                if not self.session or not ai.allowed(cfg, kind):
                    raise
                fields, tkey, row.source = self.ask_ai(f, kind, str(why))
            row.guess = bool(fields.get("_guess"))
            stem = handlers.clean(render(template_for(cfg, tkey), fields, DEFAULT_TEMPLATES[tkey]))
            if not stem:
                raise handlers.Skip("name came out empty")
        except handlers.Skip as why:
            row.note = str(why)
            return row
        except Exception as err:  # one broken file must not stop the batch
            row.note = f"error: {err}"
            return row

        extras = self.sidecars(f) if cfg.get("sidecars", True) and kind in ("video", "music") else []
        parts = folder_parts(cfg, tkey, fields)
        folder = self.root_for(f).joinpath(*parts) if parts else f.parent
        album = fields.get("album")
        if tkey == "music" and album:  # two songs with one name: tell them apart by album before numbering
            plain = folder / (stem + f.suffix)
            if plain != f and (plain in self.taken or plain.exists()):
                stem = handlers.clean(f"{stem} ({album})")
        target = unique_target(f, folder, stem, self.taken, extras)
        if target is None:
            row.note = "no free name found"
        elif target == f:
            row.note = "already named"
        else:
            row.dst, row.extras = target, extras
            row.tags = fields.get("_tags") if cfg.get("write_tags") else None
            self.taken.add(target)
            self.taken.update(d for _, d in row.extra_moves())
        return row


def iter_plan(files, kinds: set, cfg: dict, cancel=None, progress=None, taken=None, roots=(), deep=()):
    """Yields one Row per supported file, as it is worked out. Stops early if cancel is set.

    taken: names already claimed by other planned renames.
    roots: folders that organizing sorts files into (default: each file's own folder).
    deep: slow steps to run, from {"sound", "ocr"}.
    """
    planner = _Planner(cfg, set() if taken is None else taken, roots, deep)
    try:
        for i, f in enumerate(files, 1):
            if cancel is not None and cancel.is_set():
                break
            if progress:
                progress(i, len(files))
            kind = handlers.kind_of(f)
            if kind in kinds:
                yield planner.plan(f, kind)
    finally:
        cache.flush()


def build_plan(files, kinds: set, cfg: dict, **kwargs) -> List[Row]:
    return list(iter_plan(files, kinds, cfg, **kwargs))


# ---------------------------------------------------------------------- apply

def write_tags(path: Path, tags: dict) -> None:
    from mutagen import File

    audio = File(str(path), easy=True)
    if audio is None:
        raise ValueError("not an audio file mutagen can tag")
    if audio.tags is None:
        audio.add_tags()
    for key, value in tags.items():
        audio[key] = value
    audio.save()


def _make_dirs(folder: Path, made: list) -> None:
    missing = []
    while not folder.exists():
        missing.append(folder)
        folder = folder.parent
    for d in reversed(missing):
        d.mkdir()
        made.append(d)


def apply(rows: List[Row], source: str = ""):
    """Rename every row that has a target. Returns (rows_done, failure_messages).

    A name that is taken at the last moment is never overwritten.
    """
    done, failed, made, finished = [], [], [], []
    for r in rows:
        if not r.dst:
            continue
        try:
            _make_dirs(r.dst.parent, made)
            util.safe_rename(r.src, r.dst)
        except FileExistsError:
            failed.append(f"{r.src.name}: {r.dst.name} appeared in the meantime")
            continue
        except OSError as err:
            failed.append(f"{r.src.name}: {util.reason(err)}")
            continue
        done.append((r.src, r.dst))
        finished.append(r)
        for old, new in r.extra_moves():
            try:
                util.safe_rename(old, new)
                done.append((old, new))
            except OSError as err:
                failed.append(f"{old.name}: {util.reason(err)}")
        if r.tags:
            try:
                write_tags(r.dst, r.tags)
            except Exception:
                failed.append(f"{r.dst.name}: renamed, but the tags couldn't be written")
    if done and not history.record(done, made, source):
        failed.append("the renames worked, but the undo history couldn't be saved")
    lg = log.get()
    if done:
        lg.info("renamed %d file(s) from %s", len(done), source or "unknown")
    for msg in failed:
        lg.warning("rename problem: %s", msg)
    return finished, failed
