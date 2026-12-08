"""Iris - YouTube thumbnail generator (FLUX / Qwen-Image)."""
from pathlib import Path as _Path

# GitHub repository used by `iris --update` (owner/name). Change it here only.
__repo__ = "CrawlingWharf90/Iris"


def _read_version() -> str:
    """The version lives in the VERSION file at the project root (single source of truth)."""
    try:
        return (_Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"


__version__ = _read_version()
