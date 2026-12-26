"""A small, fast parser for common movie and TV filenames.

It handles names like Title.2010.1080p.BluRay.x264-GRP and Show.S01E02.Episode.Name.720p.
The heavier guessit library is only loaded for unusual names.
"""
from __future__ import annotations

import re
from typing import Optional

_STRONG = re.compile(
    r"^(?:\d{3,4}[pi]|4k|uhd|web-?dl|web-?rip|blu-?ray|bdrip|brrip|hdtv|pdtv|dvdrip|hdrip|remux|"
    r"[xh]26[45]|hevc|xvid|divx|av1|10bit|aac\d*|ac3|eac3|dts|ddp?\d+|truehd|atmos)$", re.I)
_EPISODE = re.compile(r"^s(\d{1,2})e(\d{1,3})(?:-?e?(\d{1,3}))?$", re.I)
_NXM = re.compile(r"^(\d{1,2})x(\d{2,3})$", re.I)
_YEAR = re.compile(r"^(?:19|20)\d{2}$")
_COMPLEX = re.compile(r"^\[|\b(?:season|episode)\b|\be\d{2,3}\b", re.I)


def _tokens(stem: str) -> list:
    stem = re.sub(r"(?i)\b([xh])[. ]?(26[45])\b", r"\1\2", stem)
    stem = re.sub(r"(?i)\b(aac|ac3|eac3|dts|ddp|dd)\+?[ ._-]?(\d)\.(\d)\b", r"\1\2\3", stem)
    return [t for t in re.split(r"[ ._]+", stem) if t]


def _bare(token: str) -> str:
    return token.strip("[](){}")


def _release(token: str) -> bool:
    t = _bare(token)
    return bool(_STRONG.match(t) or _STRONG.match(t.split("-")[0]))


def _join(tokens: list) -> str:
    tokens = [t for t in tokens]
    while tokens and _bare(tokens[-1]) in ("-", ""):
        tokens.pop()
    while tokens and _bare(tokens[0]) in ("-", ""):
        tokens.pop(0)
    return " ".join(tokens).strip()


def looks_complex(stem: str) -> bool:
    """Names this parser shouldn't be trusted with, like anime releases."""
    return bool(_COMPLEX.search(stem))


def parse(stem: str) -> Optional[dict]:
    """Returns {"type": "episode"|"movie", "title", ...} or None when it isn't sure."""
    toks = _tokens(stem)
    for i, tok in enumerate(toks):
        if i == 0:
            continue
        t = _bare(tok)
        m, n = _EPISODE.match(t), _NXM.match(t)
        if not (m or n):
            continue
        season = int((m or n).group(1))
        eps = [int(m.group(2))] + ([int(m.group(3))] if m and m.group(3) else []) if m else [int(n.group(2))]
        show = toks[:i]
        if len(show) > 1 and _YEAR.match(_bare(show[-1])):
            show = show[:-1]
        after = []
        for t2 in toks[i + 1:]:
            if _release(t2) or t2.startswith("["):
                break
            after.append(t2)
        title = _join(after)
        return {"type": "episode", "title": _join(show), "season": season, "episode": eps,
                "episode_title": title[:100] or None, "via": "filename"}

    year_at = None
    for i in range(1, len(toks)):
        if _YEAR.match(_bare(toks[i])):
            rest = toks[i + 1:]
            if not rest or rest[0].startswith("[") or any(_release(t) for t in rest):
                year_at = i
    if year_at is not None:
        title, year = _join(toks[:year_at]), int(_bare(toks[year_at]))
    else:
        cut = next((i for i, t in enumerate(toks) if i >= 1 and _release(t)), None)
        if cut is None:
            return None
        title, year = _join(toks[:cut]), None
    if not title:
        return None
    return {"type": "movie", "title": title, "year": year, "via": "filename"}
