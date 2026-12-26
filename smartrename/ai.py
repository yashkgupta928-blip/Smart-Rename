"""AI fallback: suggest a name for a file that has no usable metadata."""
from __future__ import annotations

import base64
import io
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from . import config, util

try:
    import fcntl
except ImportError:  # not Linux or macOS
    fcntl = None


class AIError(Exception):
    """Something went wrong asking the AI. The message is safe to show."""


RULES = (
    "You suggest filenames. Reply with ONLY the new filename, without the file extension, "
    "on a single line. No quotes, no explanation.\n"
    "- At most 80 characters. Don't use / \\ : * ? \" < > |\n"
    "- Music: \"Artist - Title\". Documents: the document's title. "
    "Images: 3 to 6 words naming the main subject. Videos: only tidy up the existing name.\n"
    "- Use only what is in the file name, the text or the image. Never invent details.\n"
    "- If you can't tell, reply UNKNOWN."
)

_CACHE: dict = {}


def ready(cfg: dict) -> bool:
    return bool(cfg["ai"].get("enabled") and config.ai_key(cfg) and not cfg.get("offline"))


def allowed(cfg: dict, kind: str) -> bool:
    """PDF text is only sent when that is switched on in Settings."""
    return kind != "pdf" or bool(cfg["ai"].get("pdfs"))


def provider_name(cfg: dict) -> str:
    ai = cfg["ai"]
    if ai.get("provider") == "anthropic":
        return "Anthropic"
    return urlparse(ai.get("base_url") or "").hostname or "your AI provider"


# ----------------------------------------------- a daily limit shared by every program

def _usage_file() -> Path:
    return config.data_dir() / "ai_usage.json"


def _with_usage(change: int = 0) -> int:
    """Today's count, after adding `change`. A lock keeps the window and the watcher honest."""
    config.data_dir().mkdir(parents=True, exist_ok=True)
    with open(config.data_dir() / "ai_usage.lock", "a+") as lock:
        if fcntl:
            fcntl.flock(lock, fcntl.LOCK_EX)
        today = time.strftime("%Y-%m-%d")
        try:
            data = json.loads(_usage_file().read_text(encoding="utf-8"))
            count = int(data["count"]) if data.get("date") == today else 0
        except (OSError, ValueError, KeyError, TypeError):
            count = 0
        if change:
            count += change
            util.atomic_write(_usage_file(), json.dumps({"date": today, "count": count}))
        return count


def left_today(cfg: dict) -> int:
    return max(0, int(cfg["ai"].get("daily_limit") or 200) - _with_usage())


def _image_b64(path: Path) -> str:
    from PIL import Image

    with Image.open(path) as im:
        try:
            im.draft("RGB", (768, 768))  # JPEGs can be decoded at a smaller size: far less memory
        except Exception:
            pass
        im = im.convert("RGB")
        im.thumbnail((768, 768))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=70)
    return base64.b64encode(buf.getvalue()).decode()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The key is never forwarded to another address."""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _check_url(url: str) -> None:
    p = urlparse(url)
    if p.scheme == "https" or (p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1", "::1")):
        return
    raise AIError("the address must start with https:// (http:// only works for localhost)")


def _post(url: str, headers: dict, body: dict) -> dict:
    _check_url(url)
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with _OPENER.open(req, timeout=40) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as err:
        if err.code in (401, 403):
            raise AIError("the API key was rejected") from None
        if err.code == 429:
            raise AIError("rate limit hit, try again later") from None
        raise AIError(f"the service answered with error {err.code}") from None
    except Exception as err:
        raise AIError(f"couldn't reach the service ({type(err).__name__})") from None


def _clean_reply(text: str, path: Path):
    line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), "")
    line = line.strip("`'\" ")
    suffix = path.suffix
    if suffix and line.lower().endswith(suffix.lower()):
        line = line[: -len(suffix)]
    if not line or line.upper().startswith("UNKNOWN"):
        return None
    return line[:80]


class Session:
    """One run of AI requests, capped per run and per day so a big folder can't run up a bill."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.ai = cfg["ai"]
        self.limit = int(self.ai.get("max_files") or 40)
        self.calls = 0
        self.stopped = None

    @property
    def label(self) -> str:
        return f"AI ({self.ai.get('model') or self.ai.get('provider')})"

    def suggest(self, path: Path, kind: str, snippet: str = ""):
        """Returns a name, or None if the AI couldn't tell. Raises AIError on problems."""
        if self.stopped:
            raise AIError(self.stopped)
        try:
            st = path.stat()
            key = (str(path), st.st_size, st.st_mtime_ns, self.ai.get("model"), bool(snippet))
        except OSError:
            key = None
        if key in _CACHE:
            return _CACHE[key]
        if self.calls >= self.limit:
            raise AIError(f"limit of {self.limit} AI files per run reached")
        if left_today(self.cfg) <= 0:
            raise AIError(f"daily limit of {self.ai.get('daily_limit') or 200} AI files reached")
        self.calls += 1
        _with_usage(1)

        image = None
        if kind == "image":
            try:
                image = _image_b64(path)
            except Exception:
                raise AIError("couldn't open the image to send it")
        lines = [f"File type: {kind}", f"Current filename: {path.name}"]
        if snippet:
            lines += ["Text from the start of the document:", snippet[:1500]]
        prompt = RULES + "\n\n" + "\n".join(lines)

        try:
            text = self._ask(prompt, image)
        except AIError as err:
            if "key was rejected" in str(err) or "rate limit" in str(err):
                self.stopped = str(err)
            raise
        result = _clean_reply(text, path)
        if key:
            _CACHE[key] = result
        return result

    def _ask(self, prompt: str, image) -> str:
        ai, key = self.ai, config.ai_key(self.cfg)
        model = (ai.get("model") or "").strip()
        base = (ai.get("base_url") or "").strip().rstrip("/")
        if not model:
            raise AIError("no model name is set")
        if ai.get("provider") == "anthropic":
            content = []
            if image:
                content.append({"type": "image",
                                "source": {"type": "base64", "media_type": "image/jpeg", "data": image}})
            content.append({"type": "text", "text": prompt})
            data = _post((base or "https://api.anthropic.com") + "/v1/messages",
                         {"x-api-key": key, "anthropic-version": "2023-06-01",
                          "content-type": "application/json"},
                         {"model": model, "max_tokens": 60,
                          "messages": [{"role": "user", "content": content}]})
            try:
                return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
            except (KeyError, TypeError):
                raise AIError("unexpected reply from the service")
        if not base:
            raise AIError("no base URL is set for this provider")
        content = prompt if not image else [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image}},
        ]
        data = _post(base + "/chat/completions",
                     {"Authorization": f"Bearer {key}", "content-type": "application/json"},
                     {"model": model, "max_tokens": 60, "temperature": 0.2,
                      "messages": [{"role": "user", "content": content}]})
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise AIError("unexpected reply from the service")
