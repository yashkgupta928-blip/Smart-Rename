"""Puts Smart Rename in the applications menu, with an icon."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect width="64" height="64" rx="12" fill="#2b2d31"/>
<rect x="10" y="14" width="30" height="8" rx="3" fill="#8a8d93"/>
<rect x="10" y="28" width="44" height="8" rx="3" fill="#3b82f6"/>
<rect x="10" y="42" width="36" height="8" rx="3" fill="#3b82f6"/>
<path d="M44 12l10 6-10 6z" fill="#e6e6e6"/>
</svg>
"""


def _data() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def desktop_file() -> Path:
    return _data() / "applications" / "smartrename.desktop"


def icon_file() -> Path:
    return _data() / "icons" / "hicolor" / "scalable" / "apps" / "smartrename.svg"


def installed() -> bool:
    return desktop_file().exists()


def install() -> Path:
    icon, entry = icon_file(), desktop_file()
    icon.parent.mkdir(parents=True, exist_ok=True)
    entry.parent.mkdir(parents=True, exist_ok=True)
    icon.write_text(ICON, encoding="utf-8")
    entry.write_text(
        "[Desktop Entry]\nType=Application\nName=Smart Rename\n"
        "Comment=Rename music, movies, photos and PDFs from what is inside them\n"
        f'Exec="{sys.executable}" -m smartrename.gui\nIcon={icon}\n'
        "Terminal=false\nCategories=Utility;AudioVideo;\nKeywords=rename;files;music;movies;\n",
        encoding="utf-8",
    )
    entry.chmod(0o755)
    return entry


def remove() -> None:
    for f in (desktop_file(), icon_file()):
        if f.exists():
            f.unlink()
