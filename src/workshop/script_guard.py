"""The audit hook an analysis script runs under, and the launcher that installs it.

Copied whole from rnd-orchestra `src/research_orchestrator/tools/script_guard.py`
@ 53b76e5 -- the v0.4.9 hook: the refused modules, the C entry-point checks,
the process seal and the per-thread re-entrancy flag. Only this paragraph is
new. Standard library only, and it must stay that way: it runs inside the
analysis script's interpreter before the script's first line, and it imports
nothing of the app. In this edition the runner always hands it
``strict: true`` and ``os_sandbox: false`` -- so it refuses every child
process on both systems, the seatbelt or not -- and there is no docker: where
the text below says ``SANDBOX=docker`` is the boundary, the workshop has no
boundary at all on Windows, and says so (`runner.WINDOWS_NOTE`). Refusals for
libraries this venv does not have (lxml, cffi, grpc, uvloop) are kept on
purpose: a later dependency could bring one in. The two copies change
together: everything from "How it is installed" on is held identical by a
digest in each repository's tests (`tests/test_guard.py` here,
`tests/test_data_guard.py` there).

This is the only one of the guards that exists on every operating system: the
macOS seatbelt profile is macOS's, and on Windows this file is the whole of it.

How it is installed
-------------------

The runner starts a script as::

    python -I -P -X utf8 .../script_guard.py --rules <rules.json> <script.py> [args]

and this module installs `sys.addaudithook` before the script's first line
runs. Three details are deliberate:

* **A launcher, not ``sitecustomize``.** ``-I`` implies ``-E``, so
  ``PYTHONPATH`` is ignored and a ``sitecustomize`` planted there is never
  imported -- measured. (A homebrew interpreter also ships a
  ``sitecustomize`` of its own, so the name is not ours to take.)
* **``-I -P``** keep the researcher's ``PYTHONPATH``, their user site-packages
  and the script's own folder out of ``sys.path``. The launcher puts the
  script's folder back, because ``analysis/`` may hold a helper module the
  script imports, and nothing else.
* **``-X utf8``** because ``-I`` implies ``-E``, and an implied ``-E`` throws
  away the ``PYTHONUTF8=1`` every other child of ours inherits. Measured on a
  Korean Windows install: a guarded script reading a UTF-8 file died with a
  ``cp949`` ``UnicodeDecodeError`` while the unguarded one read it fine. The
  environment variable stays where it is -- it is what the children that are
  *not* isolated read.
* **An audit hook cannot be removed.** There is no API to take one off, and
  rebinding ``sys.addaudithook`` does nothing to a hook already installed.

What it is not
--------------

A python-level guard, not an operating-system boundary. It stops every route
python itself takes to a file, and a C extension calling ``libc`` directly
raises no audit event at all -- ``ctypes`` is the reachable version of that,
which is why it is locked below. A script written to get around this will get
around it. ``SANDBOX=docker`` is the boundary; this layer is what keeps an
honest script from doing damage by mistake, and it is what Windows has.

Libraries that reach the disk from C
------------------------------------

Measured 2026-12-04 by trying each installed library's own writer against a
cohort folder with the seatbelt off: thirteen routes changed the folder and
exited 0. Three answers, by what the analysis stack needs:

* **Refused at import** (`REFUSED_MODULES`) -- nothing an analysis imports
  needs them, and each writes, deletes or starts a process from C: lxml (it
  came in with python-pptx, the app's old deck template, and is refused by
  name whether or not a machine still has it), cffi (``ctypes`` by
  another name), grpc and its ``protoc``, uvloop's child processes, readline's
  history file, and the C ``dbm`` modules. The refusal is an ``ImportError``
  so that a library's own fallback still runs -- ``dbm.open`` goes on to
  ``dbm.dumb``, which is python and is held like any other write.
* **Checked in front of the C call** (`C_ENTRY_POINTS`) -- scipy needs these
  loaded, so they cannot be refused: Matrix Market read/write, which is a C++
  stream, and HiGHS's ``*_file`` options, which ``linprog``/``milp`` pass to it
  verbatim. A meta-path finder wraps the function as its module loads.
* **Events and calls this hook did not read** -- ``sqlite3.connect`` and
  ``socket.bind`` raise events with a path in them; ``os.mkfifo`` and
  ``os.mknod`` raise none and are wrapped by the launcher; and a child process
  started through ``multiprocessing`` or joblib's workers (``_posixsubprocess``
  on POSIX, ``_winapi.CreateProcess`` on Windows) is not under this hook at
  all. Where the seatbelt is in force a child inherits the profile, so the
  children stay; where this hook is the only guard they are refused, and the
  runner sets ``JOBLIB_MULTIPROCESSING=0`` so ``n_jobs=-1`` runs in-process
  rather than failing.
* **Two Windows routes, measured past this hook on a Windows runner**
  (2026-12-17) -- ``_winapi.CreateFile`` makes a file below python's ``open``
  and raises only its own event, and ``os.startfile`` has the shell start
  another program, which is not under this hook. The first is read as a write
  or a read by its arguments (`_create_file`), the second is refused as a
  child process.

What was looked at and left alone is in `docs/DEVLOG.md` (v0.4.9): numpy,
pandas, matplotlib, Pillow, joblib, statsmodels and the rest of ``scipy.io``
all write through python's ``open``; Pillow's FreeType and lcms, and the Rust
extensions, only ever *read* a path, and only a font or a profile; HiGHS's
private ``_core._Highs.writeModel`` takes a deliberate act to reach.

The one rule that is not negotiable
-----------------------------------

``SCRIPT_GUARD=off`` relaxes the isolation rules -- reads outside the run's
folders, sockets, child processes -- for a researcher whose analysis this
layer broke. It does **not** relax the cohort folder, which stays read-only
with the switch off, because that is the rule the others exist to serve.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime

#: Relative to ``project_dir``. Not `denials.LOG_FILE`: this process must not
#: import the application, and a refusal in here is the script's own rather
#: than a tool call's.
DENIAL_LOG = "logs/script_denials.jsonl"

#: A refusal that is correct, harmless and certain to happen again. matplotlib's
#: font manager looks for system fonts on its first run in a fresh
#: `MPLCONFIGDIR`: it shells out to `fc-list` and `system_profiler` and walks
#: the user's font folders. The guard says no to all of it, the script carries
#: on with matplotlib's bundled fonts and exits 0 -- measured on a live run,
#: which logged eight such refusals and produced all four of its figures.
#:
#: They are still recorded, because a layer that hides what it refused is not a
#: layer anybody can audit. They are *classified*, so that the screen and the
#: doctor count the refusals a researcher has to think about and leave the ones
#: nobody does out of the total. Eight lines of font probing is how a real
#: refusal goes unread.
NOISE_COMMANDS = ("fc-list", "fc-match", "fc-cache", "system_profiler")

#: Path fragments whose refusal is font discovery rather than a study reaching
#: somewhere it should not. Windows keeps fonts in two more places, and the
#: first Windows run is what added them -- along with the normalisation below,
#: since every one of these was written with `/` and every Windows path
#: arrives with `\\`.
NOISE_PATH_PARTS = (
    "/fonts",
    "/.fonts",
    "/fontconfig",
    "/library/fonts",
    "/windows/fonts",
    "/microsoft/windows/fonts",
)

#: The interpreter looking after its own bytecode cache. `runner` now stops it
#: happening at all (`-B`, `PYTHONDONTWRITEBYTECODE`), and this stays for the
#: logs already written and for any route that gets past those: an import
#: writes `__pycache__/x.pyc` beside the module, which for anything outside
#: `project_dir` is a refused write -- one python ignores and the script never
#: notices. Measured on a just-installed Windows virtualenv: **360 of them in
#: one replay**, no import blocked, every script exit 0.
NOISE_CACHE_PARTS = ("/__pycache__/", ".pyc", ".pyo")

#: Where the interpreter's own files live. A *read* refused here is worth
#: reading -- the rules allow the venv on purpose, so a denial would mean an
#: allow rule stopped firing, which is the serious version of this bug. Only a
#: **write** is noise.
NOISE_INTERPRETER_PARTS = ("/site-packages/", "/dist-packages/", "/.venv/")

KIND_NOISE = "noise"
KIND_DENIAL = "denial"

#: What `check_write`'s two refusals say. `classify` reads it to tell a write
#: refusal from a read one without being handed the event's mode again.
_WRITE_REASONS = ("and nowhere else", "read-only")


def normalise(path: object) -> str:
    """One spelling for matching: lower case, forward slashes, trailing slash.

    Every fragment above is written the POSIX way, and on Windows every path
    arrives with backslashes -- so before this the whole table matched nothing
    on the operating system that needed it most.
    """
    text = str(path).replace("\\", "/").lower()
    return text if text.endswith("/") else text + "/"


def classify(event: str, path: object, reason: str = "") -> str:
    """`noise` for a known-harmless refusal, `denial` for one worth reading."""
    text = normalise(path)
    if any(name in text for name in NOISE_COMMANDS):
        return KIND_NOISE
    if any(part in text for part in NOISE_CACHE_PARTS):
        return KIND_NOISE
    if event in ("os.scandir", "os.listdir", "glob.glob") and any(
        part in text for part in NOISE_PATH_PARTS
    ):
        return KIND_NOISE
    if any(part in text for part in NOISE_INTERPRETER_PARTS) and any(
        phrase in reason for phrase in _WRITE_REASONS
    ):
        return KIND_NOISE
    return KIND_DENIAL

#: Open flags that mean "this may change the file".
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_WRITE_MODES = frozenset("wxa+")

#: Events that change a file or a folder. Every path argument is checked.
_MUTATE = frozenset(
    {
        "os.remove",
        "os.rmdir",
        "os.mkdir",
        "os.chmod",
        "os.chown",
        "os.truncate",
        "os.utime",
        "os.rename",
        "os.replace",
        "shutil.rmtree",
        "shutil.copyfile",
        "shutil.copymode",
        "shutil.copystat",
        "shutil.move",
        "os.setxattr",
        "os.removexattr",
    }
)
#: Events whose *second* argument is the thing being created.
_CREATE_AT = frozenset({"os.symlink", "os.link"})
#: Reading a folder's names rather than a file's bytes.
_LIST = frozenset({"os.listdir", "os.scandir", "glob.glob", "pathlib.Path.glob"})
#: Starting another process: it would not be under this hook. ``os.startfile``
#: (Windows) hands a path to the shell, which starts whatever program opens
#: it; ``os.startfile/2`` is the same call with arguments and a folder.
_SPAWN = frozenset(
    {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "pty.spawn",
     "os.startfile", "os.startfile/2"}
)
#: Windows opens -- and makes -- a file through this below python's `open`,
#: which then raises no `open` event. Its arguments here are (name, desired
#: access, share mode, creation disposition, flags and attributes).
_WIN_CREATE_FILE = "_winapi.CreateFile"
#: Access bits that let the handle change the file or remove it: GENERIC_WRITE,
#: GENERIC_ALL, MAXIMUM_ALLOWED, FILE_WRITE_DATA, FILE_APPEND_DATA,
#: FILE_WRITE_EA, FILE_WRITE_ATTRIBUTES, DELETE, WRITE_DAC, WRITE_OWNER.
_WIN_WRITE_ACCESS = (
    0x40000000 | 0x10000000 | 0x02000000 | 0x00000002 | 0x00000004
    | 0x00000010 | 0x00000100 | 0x00010000 | 0x00040000 | 0x00080000
)
#: Dispositions that make or empty a file whatever the access asked for:
#: CREATE_NEW, CREATE_ALWAYS, OPEN_ALWAYS, TRUNCATE_EXISTING. A handle opened
#: for reading alone with CREATE_NEW still leaves a new, empty file behind.
_WIN_CREATING = frozenset({1, 2, 4, 5})
#: FILE_FLAG_DELETE_ON_CLOSE: closing the handle deletes the file.
_WIN_DELETE_ON_CLOSE = 0x04000000
#: Named pipes are a namespace of their own, not a folder on a disk.
_WIN_PIPE_PREFIX = "//./pipe/"
#: Reaching the network. An analysis script computes over a cohort on disk;
#: `SANDBOX=docker` already runs with `--network none`, and host mode had
#: nothing until now.
_NETWORK = frozenset({"socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "urllib.Request"})
#: Calling into C through `ctypes`, which is how a script reaches `libc.unlink`
#: -- the one bypass measured against an earlier version of this hook.
#: `ctypes.dlopen` is deliberately **not** here: numpy calls `PyDLL(None)` while
#: it imports, so denying it takes pandas with it.
_CTYPES = frozenset({"ctypes.dlsym", "ctypes.dlsym/handle", "ctypes.call_function", "ctypes.cdata"})
#: Windows starts every process through this, `multiprocessing` and joblib's
#: workers included -- which reach it without passing `subprocess.Popen`.
_WIN_SPAWN = "_winapi.CreateProcess"

#: Modules an analysis script may not import, and what to use instead. Each
#: reaches the disk (or another process) from C, where this hook sees nothing,
#: and nothing the analysis stack imports needs it -- measured: none is loaded
#: by numpy, pandas, scikit-learn, statsmodels, lifelines, scipy.stats,
#: scipy.optimize, matplotlib or tabulate. A dotted name covers its submodules.
REFUSED_MODULES: dict[str, str] = {
    "lxml": "XML 은 xml.etree.ElementTree 로 읽고 쓰십시오(pandas 의 read_xml · to_xml 은 parser='etree')",
    "cffi": "C 함수는 부르지 말고 numpy · pandas 로 계산하십시오",
    "_cffi_backend": "C 함수는 부르지 말고 numpy · pandas 로 계산하십시오",
    "grpc": "분석 스크립트는 네트워크와 코드 생성기를 쓰지 않습니다",
    "grpc_tools": "분석 스크립트는 네트워크와 코드 생성기를 쓰지 않습니다",
    "uvloop": "asyncio 의 기본 이벤트 루프를 쓰거나, 비동기 없이 쓰십시오",
    "readline": "남길 것은 results/ 아래 파일로 쓰십시오",
    "_dbm": "dbm.dumb 을 쓰십시오(dbm.open 은 저절로 그쪽으로 갑니다)",
    "_gdbm": "dbm.dumb 을 쓰십시오(dbm.open 은 저절로 그쪽으로 갑니다)",
    "_tkinter": "그림은 matplotlib 의 Agg 로 저장하십시오",
}

#: What the refusal says, in the words the role and the researcher both read.
#: `REFUSED_MARK` is what `runner.missing_packages` looks for in a run log.
REFUSED_MARK = "분석 스크립트에서 쓸 수 없습니다"


def refused_message(name: str) -> str:
    instead = REFUSED_MODULES.get(name, "")
    return (
        f"이 부품({name})은 {REFUSED_MARK}: C 코드가 파일을 직접 열거나 프로세스를 띄워서, "
        f"자료 폴더를 읽기 전용으로 지키는 장치가 볼 수 없습니다. 대신 {instead}. "
        f"(refused by the study's data guard: {name} reaches files from C, where the audit hook "
        "cannot see them)"
    )


def refused_root(name: str) -> str | None:
    """The `REFUSED_MODULES` entry ``name`` falls under, or None."""
    for root in REFUSED_MODULES:
        if name == root or name.startswith(root + "."):
            return root
    return None


class DataGuardError(PermissionError):
    """Raised in the script's own stack, so its traceback names the line."""


class RefusedModuleError(ImportError):
    """A refused import. An ``ImportError`` so a library's fallback still runs."""


class _Guard:
    def __init__(self, rules: dict) -> None:
        self.project = _norm(rules["project"])
        self.data = _norm(rules["data"]) if rules.get("data") else None
        self.read_only = tuple(_norm(p) for p in rules.get("read_only") or ())
        self.write_roots = tuple(_norm(p) for p in rules.get("write_roots") or ())
        self.read_roots = tuple(_norm(p) for p in rules.get("read_roots") or ())
        self.deny_all = tuple(_norm(p) for p in rules.get("deny_all") or ())
        #: The home folder, denied whole; `read_roots` names what comes back.
        self.deny_broad = tuple(_norm(p) for p in rules.get("deny_broad") or ())
        self.deny_read = tuple(_norm(p) for p in rules.get("deny_read") or ())
        self.strict = bool(rules.get("strict", True))
        #: Whether an operating-system sandbox (the macOS seatbelt) holds this
        #: script too. A child process inherits that one, never this hook.
        self.os_sandbox = bool(rules.get("os_sandbox", False))
        self.log_path = os.path.join(self.project, *DENIAL_LOG.split("/"))
        self.script = ""
        #: Set once the script's own code starts. Until then the analysis stack
        #: is importing, and `ctypes` has to work.
        self.started = False
        #: Re-entrancy: writing the denial log opens a file, which fires `open`.
        #: Per *thread*: a flag on the guard let every other thread's events
        #: through while one thread wrote its refusal down -- measured, two
        #: joblib threads touching the cohort, one refused and one file on disk.
        self._local = threading.local()
        #: Refused imports already announced on stderr, so a library that
        #: tries twice does not print twice.
        self._announced: set[str] = set()

    @property
    def _busy(self) -> bool:
        return getattr(self._local, "busy", False)

    @_busy.setter
    def _busy(self, value: bool) -> None:
        self._local.busy = value

    # -- the rules ---------------------------------------------------------

    def read_only_root(self, path: str) -> str | None:
        for root in self.read_only:
            if _under(path, root):
                return root
        return None

    def _blocked(self, path: str, allow: tuple[str, ...], deny: tuple[str, ...]) -> bool:
        """Whether a deny root beats every allow root for ``path``.

        The most specific root wins -- the same resolution the seatbelt profile
        gets from "last rule wins" (`tools/dataguard.Rules._verdict`), which is
        what keeps the two layers answering the same question the same way.
        """
        best = max((len(r) for r in allow if _under(path, r)), default=-1)
        # Strictly longer: an allow wins a tie, as it does in the profile,
        # where the allows are written after the matching deny.
        return any(_under(path, r) and len(r) > best for r in deny)

    def check_write(self, event: str, path: str) -> None:
        root = self.read_only_root(path)
        if root is not None:
            self._deny(
                event,
                path,
                f"the cohort folder ({root}) is read-only: this study never writes, "
                "deletes, moves or adds to the original data. Write under results/.",
            )
        # Writes *are* an allow-list: there is one folder a script may write.
        if self._blocked(path, self.write_roots, self.deny_all) or not any(
            _under(path, root) for root in self.write_roots
        ):
            if not self.strict:
                return
            self._deny(event, path, f"an analysis script writes under {self.project} and nowhere else")

    def check_read(self, event: str, path: str) -> None:
        """What `dataguard.Rules.refuse_read` and the seatbelt profile deny:
        the whole home folder bar the interpreter and this repository, every
        run folder and cohort root but this run's own two, the CLIs' state,
        `.env`, and reference items this role may not see.

        A deny-list rather than an allow-list *outside* home, because an
        allow-list there was measured refusing the timezone database out from
        under ``datetime`` and the platform version out from under
        ``platform``."""
        if not self.strict:
            return
        if self._blocked(path, self.read_roots, self.deny_all + self.deny_broad + self.deny_read):
            self._deny(
                event,
                path,
                "an analysis script reads its own study folder, its cohort folder and the "
                "interpreter -- not the rest of the home folder",
            )

    # -- recording ---------------------------------------------------------

    def _deny(self, event: str, path: object, reason: str) -> None:
        self._record(event, path, reason)
        raise DataGuardError(f"{reason} ({event}: {path})")

    def refuse_import(self, name: str) -> None:
        """Refuse ``name`` (a `REFUSED_MODULES` root): logged, said, raised.

        Said on stderr as well as in the exception, because a library that
        imports an optional dependency usually catches the error and raises
        its own ("Missing optional dependency 'lxml'. Use pip ...") -- which
        would send the role off to install something the guard refused.
        """
        message = refused_message(name)
        self._record("import", name, message)
        if name not in self._announced:
            self._announced.add(name)
            try:
                sys.stderr.write(f"[data guard] {message}\n")
            except (OSError, ValueError):
                pass
        raise RefusedModuleError(message, name=name)

    def check_path(self, event: str, path: object, *, writing: bool) -> None:
        target = _norm(path)
        if target is None:
            return
        if writing:
            self.check_write(event, target)
        else:
            self.check_read(event, target)

    def _sqlite(self, event: str, database: object) -> None:
        """``sqlite3.connect``: the library opens (and creates) the file in C."""
        if not isinstance(database, (str, bytes, os.PathLike)):
            return
        text = os.fsdecode(database)
        if not text or text == ":memory:":
            return
        writing = True
        if text.startswith("file:"):
            text, _, query = text[len("file:"):].partition("?")
            if "mode=memory" in query:
                return
            writing = not ("mode=ro" in query or "immutable=1" in query)
            if text.startswith("//"):
                # file://host/path -- only an empty host or localhost is local.
                text = "/" + text[2:].partition("/")[2]
        self.check_path(event, text, writing=writing)

    def _create_file(self, event: str, args: tuple) -> None:
        """``_winapi.CreateFile``: a write when the handle can change, make or
        delete the file, otherwise a read -- the same two checks `open` gets,
        so the standard library's own reads go on as they did.

        An argument that is not a number counts as every bit set: an event
        this hook cannot read is a write, not a pass.
        """
        name = args[0] if args else None
        if not isinstance(name, (str, bytes, os.PathLike)):
            return
        text = os.fsdecode(name)
        if text.replace("\\", "/").lower().startswith(_WIN_PIPE_PREFIX):
            return  # looked at before `_norm`, whose realpath would open the pipe
        padded = tuple(args) + (None,) * 5
        access, disposition, flags = padded[1], padded[3], padded[4]

        def bits(value: object) -> int:
            return value if isinstance(value, int) else -1

        writing = (
            bool(bits(access) & _WIN_WRITE_ACCESS)
            or not isinstance(disposition, int)
            or disposition in _WIN_CREATING
            or bool(bits(flags) & _WIN_DELETE_ON_CLOSE)
        )
        self.check_path(event, text, writing=writing)

    def _bind(self, event: str, address: object) -> None:
        """``socket.bind``: an AF_UNIX address is a new entry on disk."""
        if isinstance(address, (str, bytes, os.PathLike)):
            text = os.fsdecode(address)
            if text and not text.startswith("\0"):
                self.check_path(event, text, writing=True)
        if self.strict:
            self._deny(event, address, "an analysis script has no network")

    def refuse_process(self, event: str, what: object) -> None:
        self._deny(
            event,
            what,
            "an analysis script may not start another process: a child is not under this guard. "
            "joblib and scikit-learn n_jobs run in this one process here",
        )

    def _record(self, event: str, path: object, reason: str) -> None:
        if self._busy:
            return
        self._busy = True
        try:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(
                        {
                            "at": datetime.now().isoformat(timespec="seconds"),
                            "event": event,
                            "path": str(path),
                            "reason": reason,
                            "script": self.script,
                            "kind": classify(event, path, reason),
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except OSError:
            pass
        finally:
            self._busy = False

    # -- the hook ----------------------------------------------------------

    def __call__(self, event: str, args: tuple) -> None:
        if self._busy:
            return
        if event == "open":
            path, mode, flags = args
            target = _norm(path)
            if target is None:
                return
            writing = bool(_WRITE_MODES & set(str(mode or ""))) or bool((flags or 0) & _WRITE_FLAGS)
            if writing:
                self.check_write(event, target)
            else:
                self.check_read(event, target)
        elif event in _MUTATE:
            for arg in args:
                target = _norm(arg)
                if target is not None:
                    self.check_write(event, target)
        elif event in _CREATE_AT:
            target = _norm(args[1]) if len(args) > 1 else None
            if target is not None:
                self.check_write(event, target)
        elif event in _LIST:
            target = _norm(args[0]) if args else None
            if target is not None:
                self.check_read(event, target)
        elif event == "import":
            if self.started and args:
                root = refused_root(str(args[0]))
                if root is not None:
                    self.refuse_import(root)
        elif event in _SPAWN:
            if self.strict:
                self._deny(event, args[:1], "an analysis script may not start another process")
        elif event == _WIN_SPAWN:
            if self.strict and not self.os_sandbox:
                self.refuse_process(event, args[1:2])
        elif event == _WIN_CREATE_FILE:
            self._create_file(event, args)
        elif event == "sqlite3.connect":
            self._sqlite(event, args[0] if args else None)
        elif event == "socket.bind":
            self._bind(event, args[1] if len(args) > 1 else None)
        elif event in _NETWORK:
            if self.strict:
                self._deny(event, args[:1], "an analysis script has no network")
        elif event in _CTYPES:
            if self.started:
                self._deny(
                    event,
                    args[:1],
                    "ctypes reaches C directly, where this guard cannot see the file it "
                    "opens; run under SANDBOX=docker if an analysis really needs it",
                )


def _norm(path: object) -> str | None:
    """``path`` as an absolute real path, or None when it is not a path at all.

    ``realpath`` rather than ``abspath``: a symlink into the cohort folder has
    to resolve into the cohort folder, or the link *is* the bypass. A file
    descriptor (``open`` on an already-open fd) is not a path and is left to
    whoever opened it, which this hook saw.
    """
    if isinstance(path, int) or path is None:
        return None
    try:
        return os.path.realpath(os.fsdecode(path))
    except (TypeError, ValueError):
        return None


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _check_matrix_market(guard: _Guard, module) -> None:
    """scipy's Matrix Market reader and writer open the path in C++."""
    for name, writing in (("open_read_file", False), ("open_write_file", True)):
        original = getattr(module, name, None)
        if original is None:
            continue

        def checked(path, *args, _original=original, _writing=writing, _event=f"scipy.io.{name}", **kwargs):
            guard.check_path(_event, path, writing=_writing)
            return _original(path, *args, **kwargs)

        setattr(module, name, checked)


def _check_highs(guard: _Guard, module) -> None:
    """HiGHS writes (and reads) whatever its ``*_file`` options name, in C++.

    ``linprog`` and ``milp`` hand it their ``options`` verbatim, so a path a
    script passes there never meets python's ``open``.
    """
    original = getattr(module, "_highs_wrapper", None)
    if original is None:
        return

    def checked(*args, **kwargs):
        options = kwargs.get("options", args[9] if len(args) > 9 else None) or {}
        for key, value in dict(options).items():
            if str(key).endswith("_file") and isinstance(value, (str, bytes, os.PathLike)) and value:
                guard.check_path(f"highs option {key}", value, writing=not str(key).startswith("read_"))
        return original(*args, **kwargs)

    module._highs_wrapper = checked


#: Modules the analysis stack needs loaded, so they cannot be refused, whose C
#: code opens a path python never sees: a check goes in front as they load.
C_ENTRY_POINTS = {
    "scipy.io._fast_matrix_market._fmm_core": _check_matrix_market,
    "scipy.optimize._highspy._highs_wrapper": _check_highs,
}


class _CheckAfterImport:
    """A meta-path finder that runs `C_ENTRY_POINTS` as a module finishes loading.

    It finds nothing itself: it asks the finders after it, and wraps the
    loader's ``exec_module`` so the check is in place before any other module
    can bind the function by name (``from ._highs_wrapper import
    _highs_wrapper``).
    """

    def __init__(self, guard: _Guard) -> None:
        self.guard = guard

    def find_spec(self, name, path=None, target=None):
        patch = C_ENTRY_POINTS.get(name)
        if patch is None:
            return None
        for finder in sys.meta_path:
            if finder is self or not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(name, path, target)
            if spec is not None:
                break
        else:
            return None
        loader = spec.loader
        exec_module = getattr(loader, "exec_module", None)
        if exec_module is None:
            return spec
        guard = self.guard

        def exec_and_check(module):
            exec_module(module)
            patch(guard, module)

        loader.exec_module = exec_and_check
        return spec

    def invalidate_caches(self) -> None:
        return None


def _seal(guard: _Guard) -> None:
    """What the hook cannot see, closed in the script's own process.

    `os.mkfifo` and `os.mknod` raise no audit event. A child process -- on
    POSIX through `_posixsubprocess.fork_exec`, which `multiprocessing` and
    joblib's workers call without passing `subprocess.Popen` -- raises none
    either, and is not under this hook. Where the seatbelt holds the script
    the child inherits it and may run; where this hook is all there is, it may
    not (Windows' route is the `_winapi.CreateProcess` event, read above).
    """
    for name in ("mkfifo", "mknod"):
        original = getattr(os, name, None)
        if original is None:
            continue

        def checked(path, *args, _original=original, _event=f"os.{name}", dir_fd=None, **kwargs):
            if dir_fd is not None:
                guard._deny(_event, path, "an analysis script names a whole path here")
            guard.check_path(_event, path, writing=True)
            return _original(path, *args, **kwargs)

        setattr(os, name, checked)

    if guard.os_sandbox or not guard.strict:
        return
    try:
        import _posixsubprocess
    except ImportError:  # Windows
        return

    def refused(*args, **kwargs):
        guard.refuse_process("_posixsubprocess.fork_exec", args[1:2] if len(args) > 1 else ())

    _posixsubprocess.fork_exec = refused


def install(rules: dict) -> _Guard:
    """Install the hook. There is no uninstall, which is the point."""
    guard = _Guard(rules)
    sys.addaudithook(guard)
    sys.meta_path.insert(0, _CheckAfterImport(guard))
    for name, patch in C_ENTRY_POINTS.items():
        if name in sys.modules:
            patch(guard, sys.modules[name])
    return guard


def main(argv: list[str] | None = None) -> int:
    import runpy

    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) < 3 or argv[0] != "--rules":
        print("usage: script_guard.py --rules <rules.json> <script.py> [args]", file=sys.stderr)
        return 2
    with open(argv[1], encoding="utf-8") as handle:
        rules = json.load(handle)
    target = os.path.abspath(argv[2])

    guard = install(rules)

    # numpy calls `ctypes.PyDLL(None)` while it imports, so the ctypes lock can
    # only go on once the analysis stack is loaded. Importing it here rather
    # than waiting for the script's own `import pandas` is what makes the lock
    # possible at all; a stack that is not installed is simply skipped.
    for module in ("numpy", "pandas"):
        try:
            __import__(module)
        except Exception:  # noqa: BLE001 - an absent or broken library is the script's problem
            pass
    # A refused module the stack happened to load is dropped, so the script's
    # own `import` of it fires the event again rather than finding it cached.
    for name in [n for n in sys.modules if refused_root(n)]:
        del sys.modules[name]
    _seal(guard)
    guard.started = True
    guard.script = os.path.basename(target)

    # `-P` kept the script's folder out of sys.path; `analysis/` may hold a
    # helper module the script imports, and that folder alone goes back.
    sys.path.insert(0, os.path.dirname(target))
    sys.argv = argv[2:]
    runpy.run_path(target, run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
