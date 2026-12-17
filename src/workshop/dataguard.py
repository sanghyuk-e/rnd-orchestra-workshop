"""What an analysis script may read and write -- computed once, read twice.

Trimmed from rnd-orchestra `src/research_orchestrator/tools/dataguard.py` @ 53b76e5
(`Rules`, the home folder denied whole with named read-backs, the most
specific root winning, the seatbelt profile's order). Gone: the tools layer,
`PROJECTS_ROOTS` / `DATA_ROOTS`, reference items, the two off-switches. New:
the profile denies writes everywhere but the study, and denies the network
and child processes -- the research edition left those to its hook alone.

The rule, on a student's laptop, where the risk is not the synthetic data but
**the student's own files**:

* **write**: the study's own folder, and nowhere else;
* **read**: the study's folder, the data folder (read-only), and what the
  interpreter needs -- the virtual environment, the python it was made from,
  and this package. The rest of the home folder is refused, other studies
  included. Outside the home folder reads are allowed: an allow-list of what
  the standard library touches there (the timezone database, the system
  version) works on one laptop and breaks on the next -- measured in the
  research edition.

Two layers read `Rules`: the audit hook inside the script's interpreter
(`script_guard`, the only one on Windows) and, on macOS, the seatbelt profile.

**On Windows there is no real boundary.** The hook is a layer: it stops every
route python itself takes to a file, and code written to get around it gets
around it. The research edition's boundary is docker, which a student's
laptop does not have. `runner.WINDOWS_NOTE` says that to the student.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

#: Named inside the home folder although home is denied whole: a study folder
#: may sit somewhere home is allowed back, and these must stay shut anyway --
#: the two AI programs' logins and transcripts, and ssh keys.
HOME_DENY = (".claude", ".codex", ".ssh")

SEATBELT_BIN = "/usr/bin/sandbox-exec"

#: What a script may still write outside its folder: the null device, which
#: python and its libraries open for writing as a matter of course.
DEVICE_WRITES = ("/dev/null", "/dev/zero", "/dev/dtracehelper")


def _under(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def package_root() -> Path:
    """The folder ``workshop`` is imported from: ``src/`` in a checkout and in
    the installed app (an editable install), site-packages otherwise. The
    launcher and `study_api` live here, so a script cannot start without it."""
    return Path(__file__).resolve().parent.parent


def links_along(path: str | Path, limit: int = 40) -> list[Path]:
    """Every symbolic link the system follows on the way from ``path`` to the file.

    In the order they are met, each as the path *of the link* (not its target).
    The installed app's python is ``.venv/bin/python`` -> ``python/cpython-3.12-
    macos-aarch64-none/bin/python3.12``, and that middle folder is itself a link
    uv keeps to ``cpython-3.12.16-...``: two links, both inside the home folder.
    """
    found: list[Path] = []
    pending = list(Path(os.path.abspath(path)).parts)
    current = Path(pending.pop(0))
    while pending and len(found) < limit:
        part = pending.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            current = current.parent
            continue
        step = current / part
        if step.is_symlink():
            found.append(step)
            target = Path(os.readlink(step))
            if target.is_absolute():
                current = Path(target.anchor)
                pending = list(target.parts[1:]) + pending
            else:
                pending = list(target.parts) + pending
        else:
            current = step
    return found


def _venv_home() -> Path | None:
    """The ``home`` a virtual environment names in ``pyvenv.cfg``, as written."""
    try:
        text = (Path(sys.prefix) / "pyvenv.cfg").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "home" and value.strip():
            return Path(value.strip())
    return None


def interpreter_links(executable: str | Path | None = None) -> list[Path]:
    """The links a script's interpreter is reached through, so they can be followed.

    The seatbelt checks a file against its *resolved* path, which is why the
    read-backs are the real folders. But to follow a link the system first reads
    the link itself, at the link's own path -- and a link inside the home folder
    is denied with the rest of it. So each link on the way is allowed back for
    its metadata alone: following it, never listing or reading anything there.
    """
    from_exe = links_along(executable or sys.executable)
    home = _venv_home()
    from_home = links_along(home) if home is not None else []
    return list(dict.fromkeys([*from_exe, *from_home]))


def interpreter_roots() -> list[Path]:
    """The virtual environment and the python it was made from. Commonly under
    the home folder (uv puts the app's python in the app folder), which is why
    they are named rather than left to luck."""
    return [Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()]


@dataclass(frozen=True)
class Rules:
    study: Path
    data: Path
    #: Everywhere a script may read. The study and the data are two of them.
    read_roots: tuple[Path, ...]
    #: Read *and* write denied: the other studies beside this one.
    deny_all: tuple[Path, ...]
    #: Read denied wholesale, before the read-backs: the home folder.
    deny_broad: tuple[Path, ...]
    #: Read denied after the read-backs, because each sits inside one.
    deny_read: tuple[Path, ...]
    #: Links on the way to the interpreter: their metadata alone comes back,
    #: so the system can follow them (`interpreter_links`).
    links: tuple[Path, ...] = ()

    def payload(self) -> dict:
        """The rules as `script_guard` reads them (it cannot import this module)."""
        return {
            "project": str(self.study),
            "data": str(self.data),
            "read_only": [str(self.data)],
            "write_roots": [str(self.study)],
            "read_roots": [str(p) for p in self.read_roots],
            "deny_all": [str(p) for p in self.deny_all],
            "deny_broad": [str(p) for p in self.deny_broad],
            "deny_read": [str(p) for p in self.deny_read],
            # Always: this edition has no switch that relaxes the isolation.
            "strict": True,
            # Always false, so the hook refuses every child process on both
            # systems -- even where the seatbelt would hold the child.
            "os_sandbox": False,
        }


def rules(study: str | Path, data: str | Path, *, home: str | Path | None = None) -> Rules:
    """This study's policy. ``data`` is the data *folder*; ``home`` is the
    student's home folder (a test passes a pretend one)."""
    study_path = Path(study).resolve()
    data_path = Path(data).resolve()
    home_path = Path(home).resolve() if home is not None else Path.home().resolve()
    read_roots = (study_path, data_path, package_root(), *interpreter_roots())
    for root in read_roots[2:]:
        if _under(root, study_path.parent):
            # The profile would deny it with the other studies, and the
            # interpreter would not start. A layout error, said at once.
            raise ValueError(f"{root} is inside the studies folder {study_path.parent}")
    deny_read = [home_path / name for name in HOME_DENY]
    links = tuple(link for link in interpreter_links() if not _under(link, study_path.parent))
    return Rules(
        study=study_path,
        data=data_path,
        read_roots=tuple(dict.fromkeys(read_roots)),
        # The folder holding every study. This one comes back by being more
        # specific; its neighbours do not.
        deny_all=(study_path.parent,),
        deny_broad=(home_path,),
        deny_read=tuple(deny_read),
        links=links,
    )


# --- the macOS profile ----------------------------------------------------------------


def seatbelt_available() -> bool:
    return sys.platform == "darwin" and Path(SEATBELT_BIN).exists()


def _sb(path: Path | str) -> str:
    text = str(path).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def _subpaths(paths) -> str:
    return " ".join(f"(subpath {_sb(p)})" for p in paths)


def seatbelt_profile(r: Rules) -> str:
    """The profile a script runs under on macOS. Seatbelt applies the *last*
    matching rule, so this is an order, and the order is the policy:

    1. allow everything, then take away the network, child processes and
       every write;
    2. deny the home folder for reading, with metadata on the way to each
       folder allowed back (without it the interpreter does not start:
       measured in the research edition), and on each link the interpreter
       is reached through (without it the installed app's python does not
       start: measured, ``execvp() ... Operation not permitted``);
    3. allow back, for reading, what a script needs;
    4. deny the other studies, read and write -- *after* the read-backs,
       which may contain them;
    5. allow the study, read and write; allow the data for reading and deny
       it for writing;
    6. deny the AI programs' folders and ssh keys, which sit inside home.
    """
    lines = ["(version 1)", "(allow default)", "(deny network*)", "(deny process-fork)",
             "(deny file-write*)",
             "(allow file-write* " + " ".join(f"(literal {_sb(d)})" for d in DEVICE_WRITES) + ")",
             f"(deny file-read* {_subpaths(r.deny_broad)})"]
    walk = [root for root in r.read_roots if any(_under(root, wide) for wide in r.deny_broad)]
    if walk:
        lines.append("(allow file-read-metadata "
                     + " ".join(f"(path-ancestors {_sb(p)})" for p in walk) + ")")
    if r.links:
        # The real folders are the read-backs; a link on the way is named
        # literally, for its metadata, so that the system can follow it.
        lines.append("(allow file-read-metadata "
                     + " ".join(f"(literal {_sb(p)})" for p in r.links) + ")")
    backs = [p for p in r.read_roots if p not in (r.study, r.data)]
    lines.append(f"(allow file-read* {_subpaths(backs)})")
    lines.append(f"(deny file-read* file-write* {_subpaths(r.deny_all)})")
    lines.append(f"(allow file-read* file-write* (subpath {_sb(r.study)}))")
    lines.append(f"(allow file-read* (subpath {_sb(r.data)}))")
    lines.append(f"(deny file-write* (subpath {_sb(r.data)}))")
    lines.append(f"(deny file-read* {_subpaths(r.deny_read)})")
    return "\n".join(lines) + "\n"
