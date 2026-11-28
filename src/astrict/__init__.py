"""Astrict — hierarchical static analysis that enforces tribal knowledge.

``app`` is resolved lazily. The agent hooks shell out to this package on every
file write and have a sub-100ms budget; importing typer and rich eagerly spends
most of it before any work happens.
"""

from __future__ import annotations

from .__version__ import __version__

__all__ = ["__version__", "app", "main"]


def __getattr__(name: str):
    if name in ("app", "main"):
        from .main import app

        return app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
