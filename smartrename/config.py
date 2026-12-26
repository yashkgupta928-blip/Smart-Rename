"""Settings shared by the command line, the window and the folder watcher."""
from __future__ import annotations

import copy
import json
import os
import shutil
import time
from pathlib import Path
from urllib.parse import urlparse

from . import util


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "smartrename"


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "smartrename"


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "smartrename"


def config_path() -> Path:
    return config_dir() / "config.json"


DEFAULTS = {
    "templates": {},
    "tmdb_api_key": "",
    "tmdb_language": "",
    "acoustid_key": "",
    "offline": False,
    "sidecars": True,
    "write_tags": False,
    "organize": {"enabled": False, "folders": {}},
    "ai": {
        "enabled": False,
        "provider": "anthropic",
        "api_key": "",
        "model": "claude-haiku-5-5",
        "base_url": "",
        "max_files": 40,
        "pdfs": False,
        "daily_limit": 200,
    },
    "watch": {"folders": [], "use_ai": False, "allow_guesses": False, "settle_seconds": 12,
              "poll_seconds": 10},
    "recent": [],
    "gui": {"dark": True},
}


def _merge(base: dict, extra: dict) -> dict:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def load() -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not a settings object")
        _merge(cfg, data)
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        try:  # keep the damaged file instead of silently overwriting it later
            shutil.copy2(config_path(), config_path().with_name("config.json.bad"))
        except OSError:
            pass
    return cfg


def save(cfg: dict) -> None:
    util.atomic_write(config_path(), json.dumps(cfg, indent=2, ensure_ascii=False), mode=0o600)  # it can hold API keys


def secret(cfg: dict, name: str, *env_names: str) -> str:
    value = (cfg.get(name) or "").strip()
    for env in env_names:
        value = value or os.environ.get(env, "").strip()
    return value


def ai_key(cfg: dict) -> str:
    """The AI key. A key from the environment is only used for the provider it belongs to."""
    ai = cfg["ai"]
    value = (ai.get("api_key") or "").strip() or os.environ.get("SMARTRENAME_AI_KEY", "").strip()
    if value:
        return value
    host = (urlparse(ai.get("base_url") or "").hostname or "")
    if ai.get("provider") == "anthropic" and host in ("", "api.anthropic.com"):
        return os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if ai.get("provider") != "anthropic" and host == "api.openai.com":
        return os.environ.get("OPENAI_API_KEY", "").strip()
    return ""


# ------------------------------------------------------------ watched folders

def _norm(path) -> str:
    return str(Path(path).expanduser().resolve())


def find_watch(cfg: dict, path):
    p = _norm(path)
    return next((e for e in cfg["watch"]["folders"] if e.get("path") == p), None)


def is_watched(cfg: dict, path) -> bool:
    entry = find_watch(cfg, path)
    return bool(entry and entry.get("enabled"))


def set_watch(cfg: dict, path, enabled: bool = True, recursive=None) -> dict:
    """Add a folder to the watch list, or switch it on or off."""
    if recursive and util.is_system_folder(path):
        recursive = False  # watching all of /usr or / would be both useless and slow
    entry = find_watch(cfg, path)
    if entry is None:
        entry = {"path": _norm(path), "enabled": False, "recursive": False, "since": time.time()}
        cfg["watch"]["folders"].append(entry)
    if enabled and not entry.get("enabled"):
        entry["since"] = time.time()  # only files that arrive from now on
    entry["enabled"] = bool(enabled)
    if recursive is not None:
        entry["recursive"] = bool(recursive)
    return entry


def remove_watch(cfg: dict, path) -> None:
    p = _norm(path)
    cfg["watch"]["folders"] = [e for e in cfg["watch"]["folders"] if e.get("path") != p]


def add_recent(cfg: dict, path) -> None:
    p = str(path)
    recent = [r for r in cfg.get("recent", []) if r != p]
    cfg["recent"] = ([p] + recent)[:10]
