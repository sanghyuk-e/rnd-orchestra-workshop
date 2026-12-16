"""Where this app keeps its things.

Everything the app writes lives under one folder, the *app home*:

    ~/rnd-orchestra-workshop/
      bin/        uv (put there by the install script)
      python/     the interpreter uv downloaded
      cache/      uv's download cache
      app/        this repository's files (replaced by an update)
      .venv/      the virtual environment
      tools/      an AI command-line program the installer downloaded
      studies/    what the student made -- never touched by an update
      state/      which port the running server is on, a path typed by hand
      logs/

That is why removing the app is "delete one folder and the icon".
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_ID

#: A file the installer leaves in the app home. A virtual environment whose
#: parent holds it is an installed app, whatever the folder is called.
HOME_MARKER = ".workshop-home"


def home() -> Path:
    """The app home, decided in this order.

    1. ``WORKSHOP_HOME`` -- every test sets it, so no test can reach a real one.
    2. The folder holding the running virtual environment, when the installer's
       marker is in it. This is what the Windows shortcut relies on: a ``.lnk``
       cannot carry an environment variable.
    3. A source checkout runs out of ``<checkout>/.dev-home`` (git-ignored), so
       ``uv run python -m workshop`` in a clone never writes into a student-style
       install in the developer's own home folder.
    4. ``~/rnd-orchestra-workshop``.
    """
    named = os.environ.get("WORKSHOP_HOME")
    if named:
        return Path(named).expanduser()
    venv_parent = Path(sys.prefix).parent
    if (venv_parent / HOME_MARKER).is_file():
        return venv_parent
    checkout = Path(__file__).resolve().parents[2]
    if (checkout / "pyproject.toml").is_file() and (checkout / ".git").exists():
        return checkout / ".dev-home"
    return Path.home() / APP_ID


def state_dir(app_home: Path | None = None) -> Path:
    return (app_home or home()) / "state"


def logs_dir(app_home: Path | None = None) -> Path:
    return (app_home or home()) / "logs"


def studies_dir(app_home: Path | None = None) -> Path:
    return (app_home or home()) / "studies"


def tools_dir(app_home: Path | None = None) -> Path:
    return (app_home or home()) / "tools"


def data_dir() -> Path:
    """The synthetic cohort and its codebook, shipped with the app (``app/data``)."""
    return Path(__file__).resolve().parents[2] / "data"


def static_dir() -> Path:
    return Path(__file__).resolve().parent / "static"


def venv_python(app_home: Path, platform: str = sys.platform, windowed: bool = False) -> Path:
    """The virtual environment's interpreter inside ``app_home``.

    ``windowed`` asks for ``pythonw.exe`` on Windows -- the one that opens no
    console window, which is what a desktop shortcut starts.
    """
    if platform == "win32":
        return app_home / ".venv" / "Scripts" / ("pythonw.exe" if windowed else "python.exe")
    return app_home / ".venv" / "bin" / "python"
