"""One small rotating log file, for problems that would otherwise vanish."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from . import config

_logger = None


def get() -> logging.Logger:
    global _logger
    if _logger is not None:
        return _logger
    lg = logging.getLogger("smartrename")
    lg.propagate = False
    if not lg.handlers:
        try:
            config.data_dir().mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(config.data_dir() / "smartrename.log", maxBytes=200_000,
                                          backupCount=1, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            lg.addHandler(handler)
        except OSError:
            lg.addHandler(logging.NullHandler())
    lg.setLevel(logging.INFO)
    _logger = lg
    return lg
