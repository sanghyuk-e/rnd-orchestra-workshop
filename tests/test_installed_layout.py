"""An analysis script, run by a python laid out the way the installer lays it out.

The installer puts everything in one folder inside the student's home:

    ~/rnd-orchestra-workshop/
      python/cpython-3.12.16-macos-aarch64-none/   the interpreter uv downloaded
      python/cpython-3.12-macos-aarch64-none  ->   the same folder, a link uv keeps
      .venv/bin/python  ->  python/cpython-3.12-macos-aarch64-none/bin/python3.12

The virtual environment's python reaches the interpreter *through the link*,
and the link sits inside the home folder, which the guard denies whole. Every
other test ran a python that lives outside home (a developer's Homebrew, a CI
runner's tool cache), so none of them went through such a link -- and on a
real install not one analysis script started: ``sandbox-exec: execvp() of
'python' failed: Operation not permitted``, three times, in 0.11 s.

Here the same shape is built in a pretend home around whatever python runs the
tests: a link inside the home pointing at the real interpreter folder, and a
virtual environment whose python goes through it. A child process started
from that python computes its own rules -- as the installed app does -- and
runs a script under them.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from workshop import dataguard

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="a symlink needs a privilege on Windows; "
                                "the installed-app CI job runs a study there")

LAYERS = [
    pytest.param("hook", id="hook"),
    pytest.param("hook,seatbelt", id="hook+seatbelt",
                 marks=pytest.mark.skipif(not dataguard.seatbelt_available(), reason="macOS sandbox-exec only")),
]


def _site_packages() -> list[str]:
    import site

    return [p for p in site.getsitepackages() if Path(p).is_dir()]


@pytest.fixture
def installed(tmp_path):
    """A pretend home holding an app folder in the installer's shape."""
    home = tmp_path / "home"
    app = home / "rnd-orchestra-workshop"
    (app / "python").mkdir(parents=True)
    # The real interpreter folder, reached through a link named like uv's
    # minor-version link. Where the real folder lives does not matter: what
    # broke was the link itself sitting inside the home folder.
    alias = app / "python" / "cpython-3.12-macos-aarch64-none"
    alias.symlink_to(Path(sys.base_prefix).resolve(), target_is_directory=True)
    exe_name = f"python{sys.version_info.major}.{sys.version_info.minor}"
    venv = app / ".venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").symlink_to(alias / "bin" / exe_name)
    (venv / "pyvenv.cfg").write_text(
        f"home = {alias / 'bin'}\ninclude-system-site-packages = false\n"
        f"version_info = {sys.version_info.major}.{sys.version_info.minor}\n", encoding="utf-8")
    # The analysis stack and this package come from the test's own environment.
    site_dir = venv / "lib" / exe_name / "site-packages"
    site_dir.mkdir(parents=True)
    (site_dir / "workshop-dev.pth").write_text("\n".join([str(ROOT / "src"), *_site_packages()]) + "\n",
                                                encoding="utf-8")
    study = app / "studies" / "mine"
    study.mkdir(parents=True)
    data = app / "data"
    data.mkdir()
    (data / "cohort.csv").write_text("person_id,age,y\nSYN00001,50,0\nSYN00002,60,1\nSYN00003,70,1\n",
                                     encoding="utf-8", newline="\n")
    (home / "Documents").mkdir()
    (home / "Documents" / "thesis.txt").write_text("MUST-NOT-BE-READ", encoding="utf-8")
    return {"home": home, "app": app, "python": venv / "bin" / "python", "study": study, "data": data,
            "alias": alias}


DRIVER = textwrap.dedent("""
    import json, sys
    from workshop import runner
    study, script, data, home, layers = sys.argv[1:6]
    run = runner.run(study, script, data, home=home, layers=set(layers.split(",")))
    print(json.dumps({"outcome": run.outcome, "exit": run.exit_code, "stderr": run.stderr[-600:]}))
""")


def _run(installed, body: str, layers: str) -> dict:
    script = installed["study"] / "analysis" / "probe.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(textwrap.dedent(body), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "SYSTEMROOT")}
    done = subprocess.run(
        [str(installed["python"]), "-c", DRIVER, str(installed["study"]), str(script),
         str(installed["data"] / "cohort.csv"), str(installed["home"]), layers],
        capture_output=True, text=True, env=env, timeout=120, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_pretend_install_goes_through_a_link_inside_home(installed):
    # The shape itself, so the test below cannot pass by not reproducing it.
    out = subprocess.run([str(installed["python"]), "-c", "import sys; print(sys.executable); print(sys.prefix)"],
                         capture_output=True, text=True, check=True).stdout.split()
    assert Path(out[0]) == installed["python"]
    assert installed["alias"].is_symlink()
    assert installed["home"] in installed["alias"].parents
    assert installed["home"] not in Path(sys.base_prefix).resolve().parents


@pytest.mark.parametrize("layers", LAYERS)
def test_a_script_starts_under_an_installed_python(installed, layers):
    result = _run(installed, """
        import os, pandas
        from workshop import study_api as study
        frame = study.load()
        study.save_metric('n', len(frame))
    """, layers)
    assert result["outcome"] == "ok", result
    metrics = json.loads((installed["study"] / "results" / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["n"]["value"] == 3 if isinstance(metrics["n"], dict) else metrics["n"] == 3


@pytest.mark.parametrize("layers", LAYERS)
def test_the_installed_python_still_cannot_read_the_home_folder(installed, layers):
    # The link is allowed back for following it, and for nothing else: the
    # student's files stay shut, and so does listing the app's python folder.
    thesis = installed["home"] / "Documents" / "thesis.txt"
    result = _run(installed, f"""
        import os
        for attempt in (lambda: open({str(thesis)!r}).read(),
                        lambda: os.listdir({str(installed['home'])!r}),
                        lambda: os.listdir({str(installed['app'] / 'python')!r})):
            try:
                attempt()
            except PermissionError:
                continue
            raise SystemExit('ALLOWED')
    """, layers)
    assert result["outcome"] == "ok", result
