"""RnD Orchestra, workshop edition."""

from __future__ import annotations

APP_ID = "rnd-orchestra-workshop"
APP_TITLE = "RnD Orchestra 실습판"


def version() -> str:
    """The installed version, or the checkout's when nothing is installed."""
    from importlib import metadata

    try:
        return metadata.version(APP_ID)
    except metadata.PackageNotFoundError:  # pragma: no cover - a bare checkout
        return "0.0.0"
