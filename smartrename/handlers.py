"""Work out what a file is by looking inside it.

Each handler takes (path, cfg) and returns (fields, template_key, source):
fields fill the naming template, template_key picks which template to use, and
source is a short note shown in the preview. A handler raises Skip when it can't
find anything trustworthy to go on. cfg["_deep"] holds the slow, on-request
steps that were asked for: "sound" (identify songs) and "ocr" (read scanned PDFs).
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import string
import subprocess
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from . import filenames, lookup, util

logging.getLogger("pypdf").setLevel(logging.CRITICAL)

KINDS = {
    "music": {".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wma", ".aac", ".wav"},
    "video": {".mkv", ".mp4", ".avi", ".mov", ".wmv", ".webm", ".flv", ".m4v", ".mpg", ".mpeg"},
    "image": {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".heic", ".heif",
              ".cr2", ".cr3", ".nef", ".arw", ".dng", ".orf", ".rw2"},
    "pdf": {".pdf"},
}
_NEEDS_EXIFTOOL = {".heic", ".heif", ".cr2", ".cr3", ".nef", ".arw", ".dng", ".orf", ".rw2"}
MAX_PDF_BYTES = 150 * 1024 * 1024  # bigger than this and reading it could eat the RAM of a small machine


class Skip(Exception):
    """The file has nothing usable to name it from.

    need: a slow step ("sound" or "ocr") the user can ask for to try again.
    cache: False for temporary problems that shouldn't be remembered.
    """

    def __init__(self, message, need=None, cache=True):
        super().__init__(message)
        self.need, self.cache = need, cache


def kind_of(path: Path):
    ext = path.suffix.lower()
    for kind, exts in KINDS.items():
        if ext in exts:
            return kind
    return None


def signature(kind: str, cfg: dict) -> str:
    """Settings that change what a handler returns, so cached results stay valid."""
    if kind == "video":
        return "v%d%s" % (lookup.tmdb_active(cfg), cfg.get("tmdb_language") or "")
    if kind == "music":
        return "m%d" % (lookup.sound_ready(cfg) is None)
    if kind == "pdf":
        return "p%d" % (lookup.ocr_ready() is None)
    if kind == "image":
        return "i%d" % bool(shutil.which("exiftool"))
    return kind[0]


_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def clean(name: str, max_bytes: int = 200) -> str:
    """Make a string safe to use as a filename stem."""
    name = name.replace(":", " -")
    name = _ILLEGAL.sub("", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    while len(name.encode("utf-8")) > max_bytes:
        name = name[:-1]
    return name.rstrip(" .")


def _nice(text) -> str:
    """Fix ALL CAPS or all lowercase titles, leave mixed case alone."""
    text = re.sub(r"\s+", " ", str(text)).strip()
    return string.capwords(text) if text.islower() or text.isupper() else text


def _as_list(value):
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _time_fields(when: datetime) -> dict:
    return {
        "datetime": when.strftime("%Y-%m-%d_%H-%M-%S"),
        "date": when.strftime("%Y-%m-%d"),
        "time": when.strftime("%H-%M-%S"),
        "year": when.year,
        "month": when.strftime("%m"),
        "day": when.strftime("%d"),
    }


# --------------------------------------------------------------------- music

def _first(tags, key):
    try:
        value = tags.get(key)
    except Exception:
        return None
    if not value:
        return None
    if isinstance(value, (list, tuple)):
        value = value[0]
    value = str(value).strip()
    return value or None


def _leading_int(text):
    m = re.match(r"\s*(\d+)", text or "")
    return int(m.group(1)) if m else None


def music_name(path: Path, cfg: dict):
    try:
        from mutagen import File

        audio = File(str(path), easy=True)
    except Exception:
        raise Skip("can't read audio tags")
    if audio is None:
        raise Skip("can't read audio tags")
    tags = getattr(audio, "tags", None)
    title = _first(tags, "title") if tags else None
    if title:
        artist = _first(tags, "artist") or _first(tags, "albumartist")
        return {
            "title": title,
            "artist": artist,
            "albumartist": _first(tags, "albumartist") or artist,
            "album": _first(tags, "album"),
            "track": _leading_int(_first(tags, "tracknumber")),
            "year": _leading_int(_first(tags, "date")),
        }, "music", "tags"

    # No title tag. Listening to the song is slow, so it only happens on request.
    if lookup.sound_ready(cfg):
        raise Skip("no tags")
    if "sound" not in cfg["_deep"]:
        raise Skip('no tags (select it and press "Identify by sound")', need="sound")
    try:
        hit = lookup.acoustid(path, cfg)
    except lookup.Unavailable as why:
        raise Skip(f"no tags; {why}", cache=False)
    if hit:
        hit["_tags"] = {k: hit[k] for k in ("title", "artist", "albumartist", "album") if hit.get(k)}
        return hit, "music", "AcoustID (by sound)"
    raise Skip("no tags, and no match found by sound")


# --------------------------------------------------------------------- image

def _parse_dt(raw):
    raw = str(raw or "").strip().replace("\x00", "")
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            when = datetime.strptime(raw[:19], fmt)
        except ValueError:
            continue
        return when if when.year >= 1990 else None
    return None


# IMG_20240131_142530.jpg, PXL_20240131_142530123.jpg, Screenshot from 2024-01-31 14-25-30.png ...
_DATE_IN_NAME = re.compile(
    r"(?<!\d)(\d{4})-?(\d{2})-?(\d{2})[_ T-]?(\d{2})[-._:]?(\d{2})[-._:]?(\d{2})\d{0,3}(?!\d)")


def _date_from_name(name: str):
    for m in _DATE_IN_NAME.finditer(name):
        try:
            when = datetime(*(int(g) for g in m.groups()))
        except ValueError:
            continue
        if 1990 <= when.year <= datetime.now().year + 1:
            return when
    return None


@lru_cache(maxsize=1)
def _register_heif() -> bool:
    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
        return True
    except Exception:
        return False


def _exif_date(path: Path):
    try:
        from PIL import Image

        if path.suffix.lower() in (".heic", ".heif"):
            _register_heif()
        with Image.open(path) as im:
            exif = im.getexif()
            raws = []
            try:
                sub = exif.get_ifd(0x8769)  # Exif sub-directory
                raws += [sub.get(36867), sub.get(36868)]  # taken, digitized
            except Exception:
                pass
            raws.append(exif.get(306))  # DateTime, last resort
    except Exception:
        return None
    for raw in raws:
        when = _parse_dt(raw)
        if when:
            return when
    return None


def _exiftool_date(path: Path):
    exe = shutil.which("exiftool")
    if not exe:
        return None
    try:
        out = subprocess.run(
            util.niced([exe, "-s3", "-d", "%Y:%m:%d %H:%M:%S", "-DateTimeOriginal", "-CreateDate", str(path)]),
            capture_output=True, text=True, timeout=15)
    except Exception:
        return None
    for line in out.stdout.splitlines():
        when = _parse_dt(line)
        if when:
            return when
    return None


def image_name(path: Path, cfg: dict):
    when, source = _exif_date(path), "photo date (EXIF)"
    if when is None and path.suffix.lower() in _NEEDS_EXIFTOOL:
        when = _exiftool_date(path)
    if when is None:
        when, source = _date_from_name(path.stem), "date in the file name"
    if when is None:
        if path.suffix.lower() in _NEEDS_EXIFTOOL and not shutil.which("exiftool"):
            raise Skip("can't read this photo type (install exiftool, or pillow-heif for HEIC)")
        raise Skip("no date inside (screenshot or edited photo?)")
    return _time_fields(when), "image", source


# ----------------------------------------------------------------------- pdf

_OFFICE_PREFIX = re.compile(r"^microsoft (word|powerpoint|excel) - ", re.I)
_DOC_SUFFIX = re.compile(r"\.(docx?|pptx?|xlsx?|indd|tex|rtf|odt)$", re.I)
_NOT_A_TITLE = re.compile(r"(untitled|document\d*|slide \d+)", re.I)
_JUNK_LINE = re.compile(r"^(page\s*\d+(\s*(of|/)\s*\d+)?|\d+|[\d./:-]+)$", re.I)


def _usable_title(title: str):
    title = _OFFICE_PREFIX.sub("", title.strip())
    title = _DOC_SUFFIX.sub("", title).strip()
    if len(title) < 4 or _NOT_A_TITLE.fullmatch(title):
        return None
    return title


def _first_line(text: str):
    for line in text.splitlines():
        line = line.strip()
        letters = sum(ch.isalpha() for ch in line)
        if letters < 4 or letters < 0.6 * len(line) or _JUNK_LINE.match(line):
            continue
        if re.match(r"(https?://|www\.)", line, re.I):
            continue
        return line[:90]
    return None


def _largest_text(chunks):
    """The biggest text on the page, which is usually the title."""
    chunks = [(size, text) for size, text in chunks if sum(c.isalpha() for c in text) >= 3]
    if not chunks:
        return None
    sizes = sorted(size for size, _ in chunks)
    top, body = sizes[-1], sizes[len(sizes) // 2]
    if top < body * 1.15:
        return None  # everything is the same size: there is no title to pick out by size
    picked, started = [], False
    for size, text in chunks:
        if size >= top - 0.5:
            picked.append(text)
            started = True
            if len(picked) == 3:
                break
        elif started:
            break  # only text that sits together counts as one title
    return _usable_title(" ".join(picked)[:90])


def pdf_name(path: Path, cfg: dict):
    try:
        if path.stat().st_size > MAX_PDF_BYTES:
            raise Skip("PDF is very large, skipped to save memory")
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                raise Skip("PDF is password protected") from None
        meta = reader.metadata
        title = _usable_title(str(meta.title)) if meta and meta.title else None
        if title:
            return {"title": title}, "pdf", "PDF title"

        chunks = []

        def visitor(text, cm, tm, _font, font_size):
            text = (text or "").strip()
            if text:
                try:
                    scale = (max(abs(tm[0]), abs(tm[3])) or 1.0) * (max(abs(cm[0]), abs(cm[3])) or 1.0)
                    chunks.append((abs(float(font_size or 0)) * scale, text))
                except Exception:
                    pass

        text = ""
        if reader.pages:
            try:
                text = reader.pages[0].extract_text(visitor_text=visitor) or ""
            except Exception:
                chunks.clear()
                text = reader.pages[0].extract_text() or ""
    except Skip:
        raise
    except Exception:
        raise Skip("can't read PDF (encrypted or damaged?)") from None

    # Both of these are only guesses, so they are left unticked for the user to check.
    snippet = text.strip()[:1000]  # lets the AI step improve the guess
    big = _largest_text(chunks)
    if big:
        return {"title": big, "_guess": True, "_snippet": snippet}, "pdf", "largest text on page 1"
    line = _first_line(text)
    if line:
        return {"title": line, "_guess": True, "_snippet": snippet}, "pdf", "first line of page 1"

    # No text at all: a scanned PDF. Reading it with OCR is slow, so it only happens on request.
    problem = lookup.ocr_ready()
    if problem:
        raise Skip(f"no text found (scanned PDF; {problem})")
    if "ocr" not in cfg["_deep"]:
        raise Skip('scanned PDF (select it and press "Read scanned PDFs")', need="ocr")
    try:
        text = lookup.ocr_first_page(path)
    except (OSError, subprocess.SubprocessError):
        raise Skip("OCR failed on this PDF", cache=False)
    line = _first_line(text)
    if line:
        return {"title": line, "_guess": True, "_snippet": text.strip()[:1000]}, "pdf", "OCR of page 1"
    raise Skip("OCR found no readable text")


# --------------------------------------------------------------------- video

_CAMERA = re.compile(
    r"(?:VID|PXL|MOV|IMG|VIDEO)[_-]?(\d{4})(\d{2})(\d{2})[_-]?(\d{2})(\d{2})(\d{2})", re.I
)
_DATE_NAME = re.compile(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}")


def _ffprobe_date(path: Path):
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    try:
        out = subprocess.run(
            util.niced([exe, "-v", "quiet", "-print_format", "json",
                        "-show_entries", "format_tags=creation_time", str(path)]),
            capture_output=True, text=True, timeout=15,
        )
        raw = json.loads(out.stdout or "{}").get("format", {}).get("tags", {}).get("creation_time")
        when = datetime.fromisoformat(raw.replace("Z", "+00:00")) if raw else None
    except Exception:
        return None
    if when is None or when.year < 1990:
        return None
    return when.astimezone() if when.tzinfo else when


def _guessit(name: str):
    """The heavy fallback for unusual names. Same result shape as filenames.parse."""
    try:
        from guessit import guessit

        g = guessit(name)
    except Exception:
        return None
    title = g.get("title")
    if isinstance(title, list):
        title = " ".join(map(str, title))
    released = any(g.get(k) for k in
                   ("year", "screen_size", "source", "video_codec", "release_group", "season", "episode"))
    if not title or not released:
        return None
    if g.get("type") == "episode" and g.get("episode") is not None:
        season = g.get("season")
        return {"type": "episode", "title": str(title), "via": "guessit",
                "season": _as_list(season)[0] if season is not None else None,
                "episode": _as_list(g["episode"]), "episode_title": g.get("episode_title")}
    if g.get("type") == "movie":
        return {"type": "movie", "title": str(title), "year": g.get("year"), "via": "guessit"}
    return None


def video_name(path: Path, cfg: dict):
    if _DATE_NAME.fullmatch(path.stem):
        when = datetime.strptime(path.stem, "%Y-%m-%d_%H-%M-%S")
        return _time_fields(when), "video", "already a date name"

    # Phone and camera clips: the date is already in the filename.
    m = _CAMERA.search(path.stem)
    if m:
        try:
            return _time_fields(datetime(*map(int, m.groups()))), "video", "date in filename"
        except ValueError:
            pass

    info = _guessit(path.name) if filenames.looks_complex(path.stem) else filenames.parse(path.stem)
    if info and info["type"] == "episode":
        eps, season = info["episode"], info["season"]
        code = f"E{eps[0]:02d}" + (f"-E{eps[-1]:02d}" if len(eps) > 1 else "")
        if season is not None:
            code = f"S{season:02d}" + code
        show, ep_title, via, extra = _nice(info["title"]), info.get("episode_title"), info["via"], {}
        ep_title = _nice(ep_title) if ep_title else None
        try:
            hit = lookup.tmdb_episode(info["title"], season, eps[0], cfg)
        except lookup.Unavailable:
            hit, extra["_nocache"] = None, True  # don't remember a name made without the lookup
        if hit:
            show, ep_title, via = hit[0], hit[1] or ep_title, f"{via} + TMDB"
            if not hit[2]:
                extra["_guess"] = True
        return {"show": show, "season": season, "episode": eps[0], "season_episode": code,
                "episode_title": ep_title, **extra}, "episode", via
    if info:
        title, year, via, extra = _nice(info["title"]), info["year"], info["via"], {}
        try:
            hit = lookup.tmdb_movie(info["title"], info["year"], cfg)
        except lookup.Unavailable:
            hit, extra["_nocache"] = None, True
        if hit:
            title, year, via = hit[0], hit[1], f"{via} + TMDB"
            if not hit[2]:
                extra["_guess"] = True
        return {"title": title, "year": year, **extra}, "movie", via

    when = _date_from_name(path.stem)
    if when:
        return _time_fields(when), "video", "date in the file name"
    when = _ffprobe_date(path)
    if when:
        return _time_fields(when), "video", "video creation date"
    raise Skip("can't tell what this video is")


HANDLERS = {
    "music": music_name,
    "video": video_name,
    "image": image_name,
    "pdf": pdf_name,
}
