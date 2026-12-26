"""Shared set-up for the tests: private settings folders and small sample-file makers."""
from __future__ import annotations

import http.server
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from smartrename import ai, cache, config, core, handlers, log, lookup

FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413  # one valid MP3 frame
ENV_KEYS = ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "TMDB_API_KEY",
            "ACOUSTID_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "SMARTRENAME_AI_KEY")


class TempEnv(unittest.TestCase):
    """Every test gets its own settings, cache and work folder, and puts the environment back."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sr-test-")).resolve()
        self._saved = {k: os.environ.get(k) for k in ENV_KEYS}
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        (self.tmp / "home").mkdir()
        os.environ.update(HOME=str(self.tmp / "home"), XDG_CONFIG_HOME=str(self.tmp / "cfg"),
                          XDG_DATA_HOME=str(self.tmp / "data"), XDG_CACHE_HOME=str(self.tmp / "cache"))
        self.work = self.tmp / "work"
        self.work.mkdir()
        cache.reset()
        lookup._cache.reset()
        lookup._tmdb_fails, lookup._tmdb_down_until, lookup._down_until = 0, 0.0, 0.0
        ai._CACHE.clear()
        self.close_log()

    def close_log(self):
        import logging

        for handler in list(logging.getLogger("smartrename").handlers):
            handler.close()
            logging.getLogger("smartrename").removeHandler(handler)
        log._logger = None

    def tearDown(self):
        cache.reset()
        self.close_log()
        for k, v in self._saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- settings
    def cfg(self, **changes) -> dict:
        cfg = config.load()
        for key, value in changes.items():
            if isinstance(value, dict) and isinstance(cfg.get(key), dict):
                cfg[key].update(value)
            else:
                cfg[key] = value
        return cfg

    # ---- sample files
    def touch(self, *names) -> list:
        out = []
        for name in names:
            p = self.work / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"")
            out.append(p)
        return out[0] if len(out) == 1 else out

    def mp3(self, name, **tags) -> Path:
        from mutagen.easyid3 import EasyID3

        p = self.work / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(FRAME * 8)
        if tags:
            t = EasyID3()
            for k, v in tags.items():
                t[k] = v
            t.save(str(p))
        return p

    def jpg(self, name, taken=None) -> Path:
        from PIL import Image

        p = self.work / name
        im = Image.new("RGB", (8, 8), "red")
        if taken:
            exif = Image.Exif()
            exif.get_ifd(0x8769)[36867] = taken
            im.save(p, exif=exif)
        else:
            im.save(p)
        return p

    def pdf(self, name, lines=(), title=None) -> Path:
        """A real, tiny PDF. lines is [(font_size, text)] from the top of the page down."""
        stream, y = [], 760
        for size, text in lines:
            stream.append(f"BT /F1 {size} Tf 72 {y} Td ({text}) Tj ET")
            y -= size + 14
        content = "\n".join(stream).encode()
        objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
                b"/Resources << /Font << /F1 5 0 R >> >> >>",
                b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
        if title:
            objs.append(b"<< /Title (%s) >>" % title.encode())
        out, offsets = b"%PDF-1.4\n", []
        for i, body in enumerate(objs, 1):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
        out += b"trailer\n<< /Size %d /Root 1 0 R%s >>\nstartxref\n%d\n%%%%EOF\n" % (
            len(objs) + 1, b" /Info 6 0 R" if title else b"", xref)
        p = self.work / name
        p.write_bytes(out)
        return p

    # ---- planning shortcuts
    def plan(self, files=None, kinds=None, cfg=None, **kw):
        files = files if files is not None else core.collect([str(self.work)], False)
        return core.build_plan(files, kinds or set(handlers.KINDS), cfg or self.cfg(), **kw)

    def names(self, rows):
        return {r.src.name: (r.dst.name if r.dst else None) for r in rows}

    def listing(self):
        return sorted(str(p.relative_to(self.work)) for p in self.work.rglob("*") if p.is_file())


class MockServer:
    """A throwaway local web server. handler(path, headers, body) -> (status, json_obj)."""

    def __init__(self, handler):
        outer = self
        self.requests = []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _serve(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                headers = {k.lower(): v for k, v in self.headers.items()}  # header names arrive in any case
                outer.requests.append((self.path, headers, body))
                status, obj, extra = handler(self.path, headers, body)
                raw = json.dumps(obj).encode()
                self.send_response(status)
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = _serve

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=lambda: self.srv.serve_forever(poll_interval=0.02), daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
