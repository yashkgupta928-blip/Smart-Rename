"""Online lookups: TMDB for movies and TV episodes, AcoustID for songs with no tags.

Failures are handled gently: after repeated errors a service is left alone for a
while, so a dead connection doesn't make every file wait for a timeout.
"""
from __future__ import annotations

import difflib
import json
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import config, util

USER_AGENT = "smartrename/0.5"


class Unavailable(Exception):
    """A lookup can't run right now. The message says why, in plain words."""


def _similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


_cache = util.DiskCache(lambda: config.cache_dir() / "lookups.json")


def flush() -> None:
    _cache.flush()


# ---------------------------------------------------------------------- TMDB

TMDB_URL = "https://api.themoviedb.org/3"
_tmdb_fails = 0
_tmdb_down_until = 0.0


def tmdb_active(cfg: dict) -> bool:
    return bool(config.secret(cfg, "tmdb_api_key", "TMDB_API_KEY")) and not cfg.get("offline")


def _tmdb_get(path: str, params: dict, cfg: dict) -> dict:
    """One TMDB request. Returns the decoded JSON, or raises Unavailable."""
    global _tmdb_fails, _tmdb_down_until
    if time.time() < _tmdb_down_until:
        raise Unavailable("TMDB can't be reached right now")
    params = dict(params, api_key=config.secret(cfg, "tmdb_api_key", "TMDB_API_KEY"),
                  language=cfg.get("tmdb_language") or "en-US")
    url = (cfg.get("tmdb_url") or TMDB_URL) + path + "?" + urllib.parse.urlencode(params)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as err:
        if err.code in (401, 403):
            _tmdb_down_until = time.time() + 600  # the key is wrong: don't keep trying
        elif err.code == 429 or err.code >= 500:
            _tmdb_down_until = time.time() + 30
        raise Unavailable(f"TMDB answered with error {err.code}") from None
    except Exception:
        _tmdb_fails += 1
        if _tmdb_fails >= 2:  # probably offline: stop making every file wait for a timeout
            _tmdb_down_until = time.time() + 60
            _tmdb_fails = 0
        raise Unavailable("TMDB can't be reached right now") from None
    _tmdb_fails = 0
    return data if isinstance(data, dict) else {}


def tmdb_movie(title: str, year, cfg: dict):
    """Returns (official_title, year, confident), None for no match. Raises Unavailable."""
    if not tmdb_active(cfg):
        return None
    lang = cfg.get("tmdb_language") or "en-US"
    key = f"m|{title.lower()}|{year}|{lang}"
    found = _cache.get(key)
    if found is util.MISS:
        params = {"query": title, "include_adult": "false"}
        if year:
            params["year"] = str(year)
        found = None
        for hit in (_tmdb_get("/search/movie", params, cfg).get("results") or [])[:3]:
            official, original = hit.get("title") or "", hit.get("original_title") or ""
            sim = max(_similar(title, official), _similar(title, original))
            if sim >= 0.6:
                got = (hit.get("release_date") or "")[:4] or (str(year) if year else "")
                found = [official, got, sim >= 0.85]
                break
        _cache.put(key, found)
    return tuple(found) if found else None


def tmdb_episode(show: str, season, episode, cfg: dict):
    """Returns (official_show_name, episode_title, confident), or None. Raises Unavailable.

    One search per show and one request per season, both remembered, so a whole
    season costs two requests however many episodes it has.
    """
    if not tmdb_active(cfg) or season is None or episode is None:
        return None
    lang = cfg.get("tmdb_language") or "en-US"
    ck = f"t|{show.lower()}|{lang}"
    found = _cache.get(ck)
    if found is util.MISS:
        best = None
        for hit in (_tmdb_get("/search/tv", {"query": show}, cfg).get("results") or [])[:5]:
            name, original = hit.get("name") or "", hit.get("original_name") or ""
            sim = max(_similar(show, name), _similar(show, original))
            if best is None or sim > best[0] + 0.05:
                best = (sim, hit.get("id"), name)
        found = [best[1], best[2], best[0]] if best and best[0] >= 0.8 and best[1] else None
        _cache.put(ck, found)
    if not found:
        return None
    show_id, official, sim = found
    sk = f"s|{show_id}|{season}|{lang}"
    titles = _cache.get(sk)
    if titles is util.MISS:
        data = _tmdb_get(f"/tv/{show_id}/season/{int(season)}", {}, cfg)
        titles = {str(e.get("episode_number")): e.get("name") or ""
                  for e in (data.get("episodes") or []) if e.get("episode_number") is not None}
        _cache.put(sk, titles or None)
    return official, (titles or {}).get(str(int(episode))) or None, sim >= 0.9


# ------------------------------------------------------------------ AcoustID

ACOUSTID_URL = "https://api.acoustid.org/v2/lookup"
_acoustid_lock = threading.Lock()
_last_call = 0.0
_down_until = 0.0


def sound_ready(cfg: dict):
    """None when songs can be identified by sound, otherwise what is missing."""
    if cfg.get("offline"):
        return "offline mode is on"
    if not config.secret(cfg, "acoustid_key", "ACOUSTID_API_KEY"):
        return "add an AcoustID key in Settings to identify songs by sound"
    if not shutil.which("fpcalc"):
        return "install fpcalc: sudo apt install libchromaprint-tools"
    return None


def acoustid(path: Path, cfg: dict):
    """Identify a song by its sound. Returns a fields dict, None, or raises Unavailable."""
    global _last_call, _down_until
    problem = sound_ready(cfg)
    if problem:
        raise Unavailable(problem)
    if time.time() < _down_until:
        raise Unavailable("AcoustID can't be reached right now")
    try:
        out = subprocess.run(util.niced([shutil.which("fpcalc"), "-json", "-length", "45", str(path)]),
                             capture_output=True, text=True, timeout=60)
        data = json.loads(out.stdout)
        duration, fingerprint = int(round(float(data["duration"]))), data["fingerprint"]
    except Exception:
        return None  # fpcalc couldn't read this particular file

    with _acoustid_lock:  # AcoustID asks for at most 3 requests a second
        wait = 0.35 - (time.time() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.time()
    body = urllib.parse.urlencode({
        "client": config.secret(cfg, "acoustid_key", "ACOUSTID_API_KEY"),
        "meta": "recordings releasegroups", "format": "json",
        "duration": duration, "fingerprint": fingerprint,
    }).encode()
    try:
        req = urllib.request.Request(cfg.get("acoustid_url") or ACOUSTID_URL, data=body,
                                     headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.load(resp)
    except Exception:
        _down_until = time.time() + 60
        raise Unavailable("AcoustID can't be reached right now") from None

    best = None
    for result in payload.get("results") or []:
        score = result.get("score") or 0
        if score < 0.8:
            continue
        for rec in result.get("recordings") or []:
            if rec.get("title") and rec.get("artists"):
                if best is None or score > best[0]:
                    best = (score, rec)
                break
    if best is None:
        return None
    score, rec = best
    groups = rec.get("releasegroups") or []
    artists = ", ".join(a.get("name", "") for a in rec["artists"] if a.get("name"))
    return {"title": rec["title"], "artist": artists, "albumartist": artists,
            "album": groups[0].get("title") if groups else None,
            "_guess": score < 0.9}  # a weaker match is only a guess


# ------------------------------------------------------------------------ OCR

def ocr_ready():
    """None when scanned PDFs can be read, otherwise what is missing."""
    if not (shutil.which("tesseract") and shutil.which("pdftoppm")):
        return "install OCR tools: sudo apt install tesseract-ocr poppler-utils"
    return None


def ocr_first_page(path: Path) -> str:
    """Text of page 1 of a scanned PDF. Slow on old hardware, so it only runs on request."""
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(util.niced(["pdftoppm", "-r", "150", "-f", "1", "-l", "1", "-png", str(path), f"{tmp}/p"]),
                       capture_output=True, timeout=90)
        pages = sorted(Path(tmp).glob("p*.png"))
        if not pages:
            return ""
        out = subprocess.run(util.niced(["tesseract", str(pages[0]), "stdout"]),
                             capture_output=True, text=True, timeout=180)
        return out.stdout
