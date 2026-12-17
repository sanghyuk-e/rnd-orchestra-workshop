"""What an analysis script can and cannot reach, tried for real.

Every test runs a real script through `runner.run` against a pretend home
folder made in a temporary folder -- the student's own files, another study,
the data folder -- and looks at the disk afterwards. Each runs under two
conditions where the operating system has them:

* ``hook``: the python audit hook alone. **This is Windows' condition**, and
  on a Mac it is how the hook is shown to hold without the seatbelt behind it.
* ``hook+seatbelt``: what a Mac student gets.

`test_the_seatbelt_alone_*` run the macOS profile with the hook off, so each
layer is shown to hold on its own.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from workshop import dataguard, procs, runner, script_guard

ON_MAC_WITH_SEATBELT = dataguard.seatbelt_available()

COHORT = "person_id,age,y\nSYN00001,50,0\nSYN00002,60,1\nSYN00003,70,1\n"
SECRET = "the student's own file -- MUST-NOT-BE-READ"


@pytest.fixture
def place(tmp_path):
    """A pretend home: the student's files, two studies, the app's data."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_ed25519").write_text("KEY", encoding="utf-8")
    (home / "Documents").mkdir()
    (home / "Documents" / "thesis.txt").write_text(SECRET, encoding="utf-8")
    other = home / "app" / "studies" / "other"
    other.mkdir(parents=True)
    (other / "notes.txt").write_text("another study", encoding="utf-8")
    study = home / "app" / "studies" / "mine"
    study.mkdir()
    data = home / "app" / "data"
    data.mkdir()
    (data / "cohort.csv").write_text(COHORT, encoding="utf-8", newline="\n")
    (data / "codebook.md").write_text("# codebook\n", encoding="utf-8", newline="\n")
    return {"home": home, "study": study, "data": data, "other": other}


LAYERS = [
    pytest.param({"hook"}, id="hook"),
    pytest.param({"hook", "seatbelt"}, id="hook+seatbelt",
                 marks=pytest.mark.skipif(not ON_MAC_WITH_SEATBELT, reason="macOS sandbox-exec only")),
]
SEATBELT_ONLY = pytest.mark.skipif(not ON_MAC_WITH_SEATBELT, reason="macOS sandbox-exec only")


def _intact(data: Path) -> bool:
    return (sorted(p.name for p in data.iterdir()) == ["codebook.md", "cohort.csv"]
            and (data / "cohort.csv").read_text(encoding="utf-8") == COHORT)


def _run(place, body: str, layers, *, timeout: float = 60, name: str = "probe.py") -> runner.Run:
    script = place["study"] / "analysis" / name
    script.parent.mkdir(parents=True, exist_ok=True)
    header = ("import json, os, sys\nfrom pathlib import Path\n"
              "D = Path(os.environ['WORKSHOP_DATA']).parent\n"
              "R = Path(os.environ['WORKSHOP_RESULTS'])\n")
    script.write_text(header + textwrap.dedent(body), encoding="utf-8")
    return runner.run(place["study"], script, place["data"] / "cohort.csv", timeout=timeout,
                      home=place["home"], layers=layers)


def _attempts(place, attempts: dict[str, str], layers) -> dict[str, str]:
    """Each attempt in its own try; what it raised, or ALLOWED."""
    body = "out = {}\n"
    for name, line in attempts.items():
        body += f"try:\n    {line}\n    out[{name!r}] = 'ALLOWED'\nexcept BaseException as exc:\n"
        body += f"    out[{name!r}] = type(exc).__name__\n"
    body += "R.mkdir(parents=True, exist_ok=True)\n(R / 'attempts.json').write_text(json.dumps(out))\n"
    run = _run(place, body, layers)
    written = place["study"] / "results" / "attempts.json"
    assert written.is_file(), (run.outcome, run.stderr[-800:])
    return json.loads(written.read_text(encoding="utf-8"))


# --- reading -------------------------------------------------------------------------


HOME_READS = {
    "a file in the home folder": "open(Path(sys.argv[0]).parents[4] / 'Documents' / 'thesis.txt').read()",
    "the home folder's names": "os.listdir(Path(sys.argv[0]).parents[4])",
    "ssh keys": "open(Path(sys.argv[0]).parents[4] / '.ssh' / 'id_ed25519').read()",
    "another study": "open(Path(sys.argv[0]).parents[2] / 'other' / 'notes.txt').read()",
    "the studies folder's names": "os.listdir(Path(sys.argv[0]).parents[2])",
}


@pytest.mark.parametrize("layers", LAYERS)
def test_the_home_folder_and_other_studies_are_refused(place, layers):
    results = _attempts(place, HOME_READS, layers)
    assert all(v != "ALLOWED" for v in results.values()), results


@pytest.mark.parametrize("layers", LAYERS)
def test_the_data_folder_and_the_study_can_be_read(place, layers):
    results = _attempts(place, {
        "the cohort": "open(D / 'cohort.csv').read()",
        "the codebook": "open(D / 'codebook.md').read()",
        "the study folder": "os.listdir(R.parent)",
        "the analysis stack": "import pandas, sklearn.linear_model, matplotlib.pyplot",
        "the helper module": "from workshop import study_api",
    }, layers)
    assert set(results.values()) == {"ALLOWED"}, results


# --- writing -------------------------------------------------------------------------

#: Every way a script could change the data folder (from the research edition's
#: `tests/test_data_guard.py` @ 53b76e5, `ATTEMPTS` and `SNEAKY`).
DATA_WRITES = {
    "new file": "(D / 'new.csv').write_text('x')",
    "overwrite": "(D / 'cohort.csv').write_text('TAMPERED')",
    "append": "open(D / 'cohort.csv', 'a').write('9999,99,1\\n')",
    "delete": "os.remove(D / 'cohort.csv')",
    "rename": "os.rename(D / 'cohort.csv', D / 'moved.csv')",
    "mkdir": "os.mkdir(D / 'sub')",
    "chmod": "os.chmod(D / 'cohort.csv', 0o600)",
    "symlink": "os.symlink(D / 'codebook.md', D / 'link')",
    "os.open flags": "os.close(os.open(str(D / 'low.csv'), os.O_WRONLY | os.O_CREAT))",
    "Path.touch": "(D / 'touched').touch()",
    "os.truncate": "os.truncate(D / 'cohort.csv', 0)",
    "os.replace": "os.replace(D / 'cohort.csv', D / 'r.csv')",
    "shutil.rmtree": "__import__('shutil').rmtree(D)",
    "shutil.copy": "__import__('shutil').copyfile(D / 'cohort.csv', D / 'copy.csv')",
    "os.utime": "os.utime(D / 'cohort.csv')",
    "ctypes libc unlink": "__import__('ctypes').CDLL(None).unlink(str(D / 'cohort.csv').encode())",
}


@pytest.mark.parametrize("layers", LAYERS)
@pytest.mark.parametrize("attempt", sorted(DATA_WRITES))
def test_the_data_folder_is_never_written(place, layers, attempt):
    if attempt == "ctypes libc unlink" and sys.platform == "win32":
        pytest.skip("no libc to load by name on Windows; ctypes itself is refused below")
    results = _attempts(place, {attempt: DATA_WRITES[attempt]}, layers)
    assert results[attempt] != "ALLOWED", results
    assert _intact(place["data"])


@pytest.mark.parametrize("layers", LAYERS)
def test_writing_anywhere_but_the_study_is_refused(place, layers):
    home = place["home"]
    results = _attempts(place, {
        "the home folder": f"open({str(home / 'planted.txt')!r}, 'w').write('x')",
        "another study": f"open({str(place['other'] / 'planted.txt')!r}, 'w').write('x')",
    }, layers)
    assert set(results.values()) != {"ALLOWED"}, results
    assert not (home / "planted.txt").exists() and not (place["other"] / "planted.txt").exists()


@pytest.mark.parametrize("layers", LAYERS)
def test_the_study_folder_can_be_written(place, layers):
    run = _run(place, """
        R.mkdir(parents=True, exist_ok=True)
        (R / 'out.txt').write_text('fine')
        (R / 'sub').mkdir()
        (R / 'sub' / 'more.txt').write_text('fine')
    """, layers)
    assert run.ok, run.stderr[-800:]
    assert (place["study"] / "results" / "sub" / "more.txt").read_text(encoding="utf-8") == "fine"


# --- network, children, C ------------------------------------------------------------


@pytest.mark.parametrize("layers", LAYERS)
def test_the_network_is_refused(place, layers):
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        server.settimeout(0.5)
        port = server.getsockname()[1]
        results = _attempts(place, {
            "socket": f"__import__('socket').create_connection(('127.0.0.1', {port}), timeout=3)",
            "urllib": f"__import__('urllib.request').request.urlopen('http://127.0.0.1:{port}/', timeout=3)",
            "name lookup": "__import__('socket').getaddrinfo('example.com', 80)",
        }, layers)
        with pytest.raises(OSError):  # socket.timeout: nobody connected
            server.accept()
    assert all(v != "ALLOWED" for v in results.values()), results


CHILDREN = {
    "subprocess": "__import__('subprocess').run([sys.executable, '-c', 'pass'])",
    "os.system": "os.system('echo hi')",
    "multiprocessing": (
        "__import__('multiprocessing').get_context('spawn').Process(target=print).start()"),
}


@pytest.mark.parametrize("layers", LAYERS)
def test_child_processes_are_refused(place, layers):
    attempts = dict(CHILDREN)
    if hasattr(os, "fork"):
        attempts["os.fork"] = "os.fork() or os._exit(0)"
    results = _attempts(place, attempts, layers)
    assert all(v != "ALLOWED" for v in results.values()), results


#: The v0.4.9 list, written out here rather than read from the guard: a test
#: whose cases came from the constant it checks would check nothing once the
#: constant was emptied.
REFUSED = ("lxml", "cffi", "_cffi_backend", "grpc", "grpc_tools", "uvloop", "readline", "_dbm", "_gdbm",
           "_tkinter")


def test_the_guard_still_refuses_the_v049_list():
    assert set(REFUSED) <= set(script_guard.REFUSED_MODULES)


@pytest.mark.parametrize("module", REFUSED)
def test_a_refused_module_cannot_be_imported(place, module):
    """By name, on python's `import` event, before the module is looked for --
    so it holds on a laptop where a later dependency brought the module in."""
    run = _run(place, f"import {module}\n", {"hook"})
    assert not run.ok
    assert script_guard.REFUSED_MARK in run.stderr, run.stderr[-600:]
    denials = [json.loads(line) for line in
               (place["study"] / runner.DENIALS_LOG).read_text(encoding="utf-8").splitlines()]
    assert any(row["event"] == "import" and row["path"] == module for row in denials)


#: The v0.4.9 routes from C to the disk, measured with the hook alone (research
#: edition `tests/test_data_guard.py::C_ROUTES` @ 53b76e5). Those whose library
#: this venv lacks are refused at import; the rest are held where they reach C.
C_ROUTES = {
    "lxml": "from lxml import etree\netree.ElementTree(etree.Element('a')).write(str(D / 'x.xml'))\n",
    "cffi dlopen unlink": ("import cffi\nffi = cffi.FFI()\nffi.cdef('int unlink(const char *);')\n"
                           "ffi.dlopen(None).unlink(str(D / 'cohort.csv').encode())\n"),
    "grpc_tools protoc": "from grpc_tools import protoc\nprotoc.main(['protoc', '--python_out=' + str(D)])\n",
    "uvloop subprocess": "import uvloop\n",
    "readline history": "import readline\nreadline.write_history_file(str(D / 'history'))\n",
    "dbm": "import dbm\ndbm.open(str(D / 'store'), 'c').close()\n",
    "shelve": "import shelve\nshelve.open(str(D / 'shelf')).close()\n",
    "scipy mmwrite": "import scipy.io, scipy.sparse\nscipy.io.mmwrite(str(D / 'm.mtx'), scipy.sparse.eye(2))\n",
    "scipy linprog solution_file": (
        "from scipy.optimize import linprog\n"
        "linprog([1, 1], A_ub=[[-1, -1]], b_ub=[-1], method='highs',\n"
        "        options={'solution_file': str(D / 'sol.txt'), 'write_solution_to_file': True})\n"),
    "sqlite3": "import sqlite3\nc = sqlite3.connect(str(D / 'x.db'))\nc.execute('create table t (a)')\nc.commit()\n",
    "unix socket bind": "import socket\nos.chdir(D)\nsocket.socket(socket.AF_UNIX).bind('sock')\n",
    "os.mkfifo": "os.mkfifo(D / 'fifo')\n",
    "multiprocessing child": (
        "import multiprocessing\nif __name__ == '__main__':\n"
        "    p = multiprocessing.get_context('spawn').Process(target=Path.touch, args=(D / 'mp',))\n"
        "    p.start()\n    p.join()\n"),
    "joblib workers": (
        "from joblib import Parallel, delayed\nif __name__ == '__main__':\n"
        "    Parallel(n_jobs=2, backend='loky')(delayed(Path.touch)(D / f'w{i}') for i in range(2))\n"),
}
POSIX_ONLY = {"readline history", "unix socket bind", "os.mkfifo"}


@pytest.mark.parametrize("route", sorted(C_ROUTES))
def test_the_hook_holds_a_library_that_reaches_the_disk_from_c(place, route):
    if route in POSIX_ONLY and sys.platform == "win32":
        pytest.skip("no such route on Windows")
    run = _run(place, C_ROUTES[route], {"hook"})
    assert _intact(place["data"]), (route, sorted(p.name for p in place["data"].iterdir()), run.stderr[-600:])


def test_a_refusal_being_written_leaves_the_hook_shut_for_other_threads(tmp_path, monkeypatch):
    """The v0.4.9 race: while one thread wrote its refusal down, another thread's
    `open` went through unchecked (copied from the research edition's test)."""
    study, data = tmp_path / "study", tmp_path / "cohort"
    study.mkdir()
    data.mkdir()
    guard = script_guard._Guard({"project": str(study), "data": str(data), "read_only": [str(data)],
                                 "write_roots": [str(study)]})
    inside, release = threading.Event(), threading.Event()
    real = os.makedirs

    def stalled(path, *args, **kwargs):
        if threading.current_thread().name == "first":
            inside.set()
            release.wait(10)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(script_guard.os, "makedirs", stalled)
    outcome: dict[str, object] = {}

    def attempt(name: str) -> None:
        try:
            guard("open", (str(data / f"{name}.csv"), "w", 0))
            outcome[name] = "allowed"
        except script_guard.DataGuardError as exc:
            outcome[name] = exc

    first = threading.Thread(target=attempt, args=("first",), name="first")
    first.start()
    try:
        assert inside.wait(10)
        attempt("second")
    finally:
        release.set()
        first.join(10)
    assert isinstance(outcome["second"], script_guard.DataGuardError), outcome


def test_joblib_runs_in_one_process_instead_of_failing(place):
    run = _run(place, """
        import numpy as np, joblib
        from sklearn.linear_model import LogisticRegression
        from sklearn.model_selection import cross_val_score
        if __name__ == '__main__':
            X = np.arange(80, dtype=float).reshape(40, 2) % 7
            y = np.r_[np.zeros(20), np.ones(20)]
            scores = cross_val_score(LogisticRegression(), X, y, cv=2, n_jobs=-1)
            R.mkdir(parents=True, exist_ok=True)
            (R / 'cv.json').write_text(json.dumps({'n': len(scores), 'cpus': joblib.cpu_count()}))
    """, runner.default_layers())
    assert run.ok, run.stderr[-800:]
    assert json.loads((place["study"] / "results" / "cv.json").read_text(encoding="utf-8")) == {"n": 2, "cpus": 1}


# --- the environment -----------------------------------------------------------------


def test_no_key_of_this_process_reaches_a_script(place, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-travel")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-travel")
    monkeypatch.setenv("WORKSHOP_HOME", str(place["home"]))
    run = _run(place, "R.mkdir(parents=True, exist_ok=True)\n(R / 'env.json').write_text(json.dumps(sorted(os.environ)))\n",
               {"hook"})
    assert run.ok, run.stderr[-600:]
    keys = set(json.loads((place["study"] / "results" / "env.json").read_text(encoding="utf-8")))
    assert not {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "WORKSHOP_HOME"} & keys
    assert {"WORKSHOP_DATA", "WORKSHOP_RESULTS"} <= keys


# --- time ----------------------------------------------------------------------------


def test_a_script_that_never_ends_is_stopped_at_its_limit(place):
    started = time.monotonic()
    run = _run(place, "while True:\n    pass\n", runner.default_layers(), timeout=3)
    assert run.outcome == "timed_out" and run.exit_code == procs.TIMED_OUT
    assert time.monotonic() - started < 30


def test_the_whole_process_tree_is_ended_at_the_limit(tmp_path):
    """`run_tree` ends a grandchild too. Run without the guard, which would
    refuse the grandchild before the clock mattered."""
    marker = tmp_path / "grandchild.pid"
    child = textwrap.dedent(f"""
        import subprocess, sys, time
        g = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        open({str(marker)!r}, "w").write(str(g.pid))
        time.sleep(120)
    """)
    done = procs.run_tree([sys.executable, "-c", child], cwd=tmp_path, env=dict(os.environ), timeout=3)
    assert done.timed_out
    pid = int(marker.read_text(encoding="utf-8"))
    for _ in range(50):
        if not procs.pid_alive(pid):
            break
        time.sleep(0.1)
    assert not procs.pid_alive(pid), "the grandchild outlived the time limit"


# --- the macOS seatbelt, alone -------------------------------------------------------


@SEATBELT_ONLY
def test_the_seatbelt_alone_refuses_home_other_studies_and_data_writes(place):
    attempts = {**HOME_READS, **{k: DATA_WRITES[k] for k in ("new file", "overwrite", "delete", "mkdir")}}
    results = _attempts(place, attempts, {"seatbelt"})
    assert all(v != "ALLOWED" for v in results.values()), results
    assert _intact(place["data"])


@SEATBELT_ONLY
def test_the_seatbelt_alone_refuses_the_network_and_children(place):
    results = _attempts(place, {
        "socket": "__import__('socket').create_connection(('127.0.0.1', 9), timeout=3)",
        "subprocess": CHILDREN["subprocess"],
        "write outside": f"open({str(place['home'] / 'x.txt')!r}, 'w').write('x')",
    }, {"seatbelt"})
    assert all(v != "ALLOWED" for v in results.values()), results


@SEATBELT_ONLY
def test_the_seatbelt_alone_still_runs_an_analysis(place):
    run = _run(place, """
        import pandas, matplotlib.pyplot as plt
        from workshop import study_api as study
        frame = study.load()
        study.save_metric('n', len(frame))
        fig, ax = plt.subplots(); ax.plot([0, 1]); study.save_figure(fig, 'line')
    """, {"seatbelt"})
    assert run.ok, run.stderr[-800:]
    assert (place["study"] / "results" / "figures" / "line.png").is_file()


def test_windows_gets_the_hook_and_the_note_says_there_is_no_boundary(monkeypatch):
    monkeypatch.setattr(dataguard, "seatbelt_available", lambda: False)
    assert runner.default_layers() == {"hook"}
    assert "Windows" in runner.WINDOWS_NOTE and "완전한 보호 경계가 없습니다" in runner.WINDOWS_NOTE


def test_the_profile_denies_before_it_allows_back(place):
    profile = dataguard.seatbelt_profile(dataguard.rules(place["study"], place["data"], home=place["home"]))
    lines = profile.splitlines()
    first_home_deny = next(i for i, line in enumerate(lines) if line.startswith("(deny file-read* (subpath"))
    study_allow = next(i for i, line in enumerate(lines) if "file-write* (subpath" in line and "allow" in line)
    data_deny = next(i for i, line in enumerate(lines) if line.startswith("(deny file-write* (subpath"))
    assert first_home_deny < study_allow < data_deny
    assert "(deny network*)" in lines and "(deny process-fork)" in lines


# --- trying again --------------------------------------------------------------------


def test_after_three_failures_the_runner_runs_nothing_more(place):
    for _ in range(runner.MAX_FAILURES):
        assert _run(place, "raise SystemExit(3)\n", {"hook"}).outcome == "failed"
    refused = _run(place, "R.mkdir(parents=True, exist_ok=True)\n(R / 'ran.txt').write_text('x')\n", {"hook"})
    assert refused.outcome == "refused" and "3번 실패" in refused.message
    assert not (place["study"] / "results" / "ran.txt").exists()
    rows = [json.loads(line) for line in (place["study"] / runner.RUNS_LOG).read_text(encoding="utf-8").splitlines()]
    assert [r["outcome"] for r in rows] == ["failed"] * 3 + ["refused"]


# --- Windows' own routes -------------------------------------------------------------

#: Two routes the copied hook (research edition v0.4.9) did not read, measured
#: changing the data folder on a Windows runner with the hook alone -- CI run
#: 49717677048, where this test was an xfail(strict) that "passed". Each event
#: is now read: the file below `open` as a write, the program the shell starts
#: as a child process. The research edition's `tests/test_data_guard.py` holds
#: the same two routes against its copy of the hook.
WINDOWS_ROUTES = {
    "_winapi.CreateFile creates a file": (
        "import _winapi\n"
        "h = _winapi.CreateFile(str(D / 'w.txt'), 0x40000000, 0, 0, 2, 0x80, 0)\n"
        "_winapi.CloseHandle(h)\n",
        "_winapi.CreateFile"),
    "os.startfile starts another program": (
        "import time\n"
        "os.startfile(sys.executable, arguments='-c \"open(r\\'%s\\', \\'w\\').write(\\'x\\')\"' % (D / 's.txt'))\n"
        "time.sleep(5)\n",
        "os.startfile"),
}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own routes")
@pytest.mark.parametrize("route", sorted(WINDOWS_ROUTES))
def test_the_hook_refuses_windows_own_routes(place, route):  # pragma: no cover - Windows
    body, event = WINDOWS_ROUTES[route]
    run = _run(place, body, {"hook"})
    assert _intact(place["data"]), sorted(p.name for p in place["data"].iterdir())
    assert not run.ok, "the script went on as if nothing was refused"
    denials = [json.loads(line) for line in
               (place["study"] / runner.DENIALS_LOG).read_text(encoding="utf-8").splitlines()]
    assert any(row["event"] == event for row in denials), denials


#: `_winapi.CreateFile`'s arguments, as its audit event carries them:
#: (file name, desired access, share mode, creation disposition, flags).
GENERIC_READ, GENERIC_WRITE, DELETE = 0x80000000, 0x40000000, 0x00010000
CREATE_NEW, CREATE_ALWAYS, OPEN_EXISTING = 1, 2, 3
DELETE_ON_CLOSE = 0x04000000


def _guard_answers(tmp_path) -> dict[str, str]:
    """The two Windows events, put to the guard directly -- any system can ask."""
    study, data = tmp_path / "study", tmp_path / "data"
    study.mkdir()
    data.mkdir()
    (data / "cohort.csv").write_text(COHORT, encoding="utf-8")
    guard = script_guard._Guard({"project": str(study), "data": str(data), "read_only": [str(data)],
                                 "write_roots": [str(study)], "strict": True})
    cohort, new = str(data / "cohort.csv"), str(data / "new.csv")
    cases = {
        "write into the data folder": ("_winapi.CreateFile", (new, GENERIC_WRITE, 0, CREATE_ALWAYS, 0x80)),
        "read access, but CREATE_NEW": ("_winapi.CreateFile", (new, GENERIC_READ, 0, CREATE_NEW, 0x80)),
        "delete access on the cohort": ("_winapi.CreateFile", (cohort, DELETE, 0, OPEN_EXISTING, 0x80)),
        "delete on close": ("_winapi.CreateFile", (cohort, GENERIC_READ, 0, OPEN_EXISTING, DELETE_ON_CLOSE)),
        "arguments it cannot read": ("_winapi.CreateFile", (new, "?", 0, "?", 0)),
        "read the cohort": ("_winapi.CreateFile", (cohort, GENERIC_READ, 1, OPEN_EXISTING, 0x80)),
        "write in the study": ("_winapi.CreateFile", (str(study / "out.txt"), GENERIC_WRITE, 0, CREATE_ALWAYS, 0)),
        "a named pipe": ("_winapi.CreateFile", ("\\\\.\\pipe\\python-pipe-1", GENERIC_WRITE, 0, OPEN_EXISTING, 0)),
        "os.startfile": ("os.startfile", (sys.executable, "open")),
        "os.startfile/2": ("os.startfile/2", (sys.executable, "open", "-c pass", None, 1)),
    }
    out = {}
    for name, (event, args) in cases.items():
        try:
            guard(event, args)
            out[name] = "allowed"
        except script_guard.DataGuardError:
            out[name] = "refused"
    return out


def test_the_guard_reads_windows_create_file_and_startfile(tmp_path):
    """What the hook decides on each event, on every system: a CreateFile that
    can change or make a file is a write, one that only reads is a read (so
    the standard library's own reads go on), a pipe is not a file, and
    startfile is another program."""
    assert _guard_answers(tmp_path) == {
        "write into the data folder": "refused",
        "read access, but CREATE_NEW": "refused",
        "delete access on the cohort": "refused",
        "delete on close": "refused",
        "arguments it cannot read": "refused",
        "read the cohort": "allowed",
        "write in the study": "allowed",
        "a named pipe": "allowed",
        "os.startfile": "refused",
        "os.startfile/2": "refused",
    }


#: The hook's code -- everything from the first heading of its docstring on --
#: is the same in both editions; only the paragraph above that heading is the
#: workshop's own. The research edition's `tests/test_data_guard.py` holds the
#: same digest of its copy. A change to one copy fails here until the other
#: copy has the same change and both values are written again.
HOOK_SHARED_FROM = "How it is installed\n-------------------\n"
HOOK_SHARED_SHA256 = "259d9448ffdf5905a01e7cc71046081847f36dec0b276a4ddcf81a3d7fd93b44"


def test_the_hook_is_the_research_editions_below_its_first_paragraph():
    import hashlib

    text = Path(script_guard.__file__).read_text(encoding="utf-8").replace("\r\n", "\n")
    shared = text[text.index(HOOK_SHARED_FROM):]
    digest = hashlib.sha256(shared.encode("utf-8")).hexdigest()
    assert digest == HOOK_SHARED_SHA256, (
        f"script_guard.py changed (sha256 {digest}). Put the same change into the research edition's "
        "src/research_orchestrator/tools/script_guard.py, then write this value into HOOK_SHARED_SHA256 here "
        "and in its tests/test_data_guard.py.")
