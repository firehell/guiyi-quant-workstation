"""Real disposable CPython venv. Never installs anything into the test runner."""

from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import venv

import pytest


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path.resolve() / "project"
    research = root / "scripts/research"
    research.mkdir(parents=True)
    for name in ("run_research.py", "research_env.py"):
        shutil.copy(Path(__file__).with_name(name), research.parent / name)
    app = root / "services/quant-api/app"
    (app / "backtest_center").mkdir(parents=True)
    source = Path(__file__).resolve().parents[1] / "services/quant-api/app"
    for file in ("offline_research.py", "backtest_center/__init__.py"):
        shutil.copy(source / file, app / file)
    shutil.copy(Path(__file__).parent / "research/__init__.py", research / "__init__.py")
    (research / "study.py").write_text("""
import os, sys, time
from pathlib import Path
if Path(__file__).name != 'htdy_forward.py':
    expected = str(Path(__file__).resolve().parents[2] / 'services/quant-api')
    assert expected in sys.path and os.environ['PYTHONPATH'].split(os.pathsep).count(expected) == 1
if 'again' in sys.argv:
    os.execve(sys.executable, [sys.executable, __file__, sys.argv[1], 'native'], os.environ)
Path(sys.argv[1]).write_text(str((os.getpid(), os.getpriority(os.PRIO_PROCESS, 0),
    os.environ['OPENBLAS_NUM_THREADS'], sys.argv[2:])))
if 'wait' in sys.argv or 'native' in sys.argv:
    time.sleep(30)
""")
    for name in ("htdy_forward.py", "newow_period_inputs.py", "regime_ml_sector.py"):
        shutil.copy(research / "study.py", research / name)
    env = dict(os.environ, HOME=str(tmp_path.resolve()), OPENBLAS_NUM_THREADS="9", PYTHONPATH="")
    env.pop("GUIYI_RESEARCH_SLOTS", None)
    prefix = root / "services/quant-api/.venv"
    venv.EnvBuilder(with_pip=False, symlinks=True).create(prefix)
    python = str(prefix / "bin/python")
    with ExitStack() as stack:
        def job(*args, wait=True, check=True, cwd=root, **extra):
            proc = subprocess.Popen([python, "-B", *args], cwd=cwd, env=env | extra,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            stack.enter_context(proc)
            stack.callback(proc.kill)
            if not wait:
                return proc
            out, err = proc.communicate(timeout=10)
            if check:
                assert proc.returncode == 0 and not err, (out, err)
            return proc.returncode, out.strip(), err.strip()

        assert job("scripts/research_env.py", "install")[1] == "installed"
        yield root, job


def test_direct_and_module_queue_with_launcher_and_reexec(workspace):
    root, job = workspace

    def entered(proc, name, args):
        marker = root / name
        deadline = time.monotonic() + 8
        while not marker.exists() or not marker.stat().st_size:
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.02)
        assert marker.read_text() == str((proc.pid, 19, "1", args))

    a = job("scripts/research/study.py", "a", "again", wait=False)
    b = job("scripts/run_research.py", "scripts/research/study.py", "b", "wait", wait=False)
    entered(a, "a", ["native"])
    entered(b, "b", ["wait"])
    c = job("-m", "scripts.research.study", "c", "wait", wait=False)
    time.sleep(0.7)
    assert c.poll() is None and not (root / "c").exists()
    # Non-batch paths must stay responsive even with the whole queue occupied.
    job("scripts/research/htdy_forward.py", "service")
    assert ", '9', []" in (root / "service").read_text()
    assert job("-c", "import os; print(os.environ['OPENBLAS_NUM_THREADS'])")[1] == "9"
    a.kill()
    a.wait(timeout=5)
    entered(c, "c", ["wait"])
    b.terminate()
    b.wait(timeout=5)
    d = job("regime_ml_sector.py", str(root / "d"), "wait", cwd=root / "scripts/research", wait=False)
    time.sleep(0.7)
    assert d.poll() is None and not (root / "d").exists()
    c.terminate()
    c.wait(timeout=5)
    entered(d, "d", ["wait"])


def test_direct_limits_and_removal(workspace):
    root, job = workspace
    script = "scripts/research/newow_period_inputs.py"
    # The probe takes its output path first, so use a standalone argv reader.
    (root / script).write_text("import sys; print(sys.argv[1:])")
    assert job(script)[1] == "['--workers', '1']"
    assert job("scripts/run_research.py", script)[1] == "['--workers', '1']"
    for args in (["--w=8"], ["--workers", "3"], ["--native"]):
        code, _, err = job(script, *args, check=False)
        assert code != 0 and "RESEARCH_" in err
    assert job("scripts/research_env.py", "install")[1] == "installed"
    assert job("scripts/research_env.py", "remove")[1] == "removed"
    assert job(script)[1] == "[]"


def test_two_parents_can_each_verify_in_a_fresh_interpreter(workspace):
    root, job = workspace
    study = root / "scripts/research/parent.py"
    study.write_text("""
import sys, subprocess, os, time
from pathlib import Path
depth = int(sys.argv[1])
assert os.getpriority(os.PRIO_PROCESS, 0) == 19
if depth == 0:
    Path('parent-' + str(os.getpid())).touch()
    while len(list(Path('.').glob('parent-*'))) < 2:
        time.sleep(.02)
if depth < 2:
    subprocess.run([sys.executable, '-m', 'scripts.research.parent', str(depth + 1)],
                   check=True, timeout=6)
""")
    pair = [job("scripts/research/parent.py", "0", wait=False) for _ in range(2)]
    for parent in pair:
        _, err = parent.communicate(timeout=10)
        assert parent.returncode == 0, err


def test_module_origin_and_failure_boundary(workspace):
    root, job = workspace
    (root / "study.py").write_text("import os; print(os.environ['OPENBLAS_NUM_THREADS'])")
    assert job("-m", "study")[1] == "9"
    script = root / "scripts/research/newow_period_inputs.py"
    script.write_text("import sys; print(sys.argv[1:])")
    assert job("-m", "research.newow_period_inputs", cwd=root / "scripts")[1] == "['--workers', '1']"
    assert job("scripts/research_env.py", "install", check=False, GUIYI_RUNTIME_COMMIT="x")[0] != 0
    (root / "scripts/run_research.py").unlink()
    code, out, err = job(str(script), check=False)
    assert code and not out and "RESEARCH_ADMISSION_FAILED" in err
    assert job("scripts/research_env.py", "status", check=False)[0] != 0
    assert job("scripts/research_env.py", "remove")[1] == "removed"


def test_native_and_module_without_venv_startup_check(workspace):
    root, job = workspace
    assert job("scripts/research_env.py", "remove")[1] == "removed"
    env = {"PYTHONPATH": str(root / "services/quant-api")}
    script = root / "scripts/research/native_study.py"
    script.write_text("import app.backtest_center, os; print(os.getpriority(os.PRIO_PROCESS, 0))")
    assert job(str(script), "--native", **env)[1] == "19"
    script.write_text("import os; print(os.getpriority(os.PRIO_PROCESS, 0))")
    assert job("-m", "scripts.research.native_study", **env)[1] == "19"
    # Importing the package in a server/test process cannot lower its priority.
    other = root / "api.py"
    other.write_text("import os; n=os.getpriority(0,0); import app.backtest_center; print(n==os.getpriority(0,0))")
    assert job(str(other), **env)[1] == "True"


def test_double_slot_spawn_does_not_queue_workers_again(workspace):
    root, job = workspace
    script = root / "scripts/research/newow_period_reentry_native.py"
    script.write_text("""
import multiprocessing as mp
import app.backtest_center
import os
def meet(barrier):
    assert os.getpriority(os.PRIO_PROCESS, 0) == 19
    barrier.wait(4)

if __name__ == '__main__':
    ctx = mp.get_context("spawn")
    barrier = ctx.Barrier(2)
    workers = [ctx.Process(target=meet, args=(barrier,)) for _ in range(2)]
    for p in workers:
        p.start()
    for p in workers:
        p.join(6)
        assert p.exitcode == 0
""")
    job(str(script))
