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


def archive(root, name):
    """A pre-limiter archive with no launcher, research package or venv."""
    tree = root.parent / name
    for package in ("services/quant-api/app/backtest_center", "packages/quant-core/guiyi_quant"):
        folder = tree / package
        folder.mkdir(parents=True)
        (folder / "__init__.py").write_text(f"origin = {name!r}")
    folder = tree / "scripts/research"
    folder.mkdir(parents=True)
    (folder / "old.py").write_text("""
import os, sys, time
from pathlib import Path
import app.backtest_center, guiyi_quant
base = Path(__file__).resolve().parents[2]
assert Path.cwd() == base
assert app.backtest_center.origin == guiyi_quant.origin == base.name
assert sys.dont_write_bytecode
assert os.getpriority(0, 0) == 19 and os.environ['OMP_NUM_THREADS'] == '1'
assert all(Path(p).is_relative_to(base) for p in os.environ['PYTHONPATH'].split(os.pathsep))
assert all(not Path(p).name == 'project' for p in sys.path)
assert not any((Path(p) / 'app/offline_research.py').exists() for p in sys.path)
if 'switch' in sys.argv:
    assert Path.cwd() == base
    os.execve(sys.executable, [sys.executable, __file__, sys.argv[1], 'held'], os.environ)
Path(sys.argv[1]).write_text(str(os.getpid()))
if 'held' in sys.argv:
    time.sleep(30)
""")
    return tree


def test_frozen_and_current_share_slots_before_import(workspace):
    root, job = workspace
    first, second = (archive(root, name) for name in ('old-a', 'old-b'))
    path = 'scripts/research/old.py'

    def arrived(proc, name):
        until = time.monotonic() + 6
        while not (root / name).exists():
            assert time.monotonic() < until
            if proc.poll() is not None:
                pytest.fail(proc.communicate()[1])
            time.sleep(.03)
        assert str(proc.pid) in (root / name).read_text()

    plain = job("scripts/research/study.py", "a", "wait", wait=False)
    arrived(plain, 'a')
    launched = job("scripts/run_research.py", "--frozen-root", first, path, root / 'b', 'switch',
                   wait=False, PYTHONPATH=str(root))
    arrived(launched, 'b')
    shadow = os.pathsep.join(map(str, [root, root / "services/quant-api"]))
    direct = job(second / path, root / 'c', 'held', wait=False, PYTHONPATH=shadow)
    time.sleep(.6)
    assert direct.poll() is None and not (root / 'c').exists()
    launched.kill()
    launched.wait(timeout=5)
    arrived(direct, 'c')
    module = job('-m', 'scripts.research.old', root / 'd', cwd=first, wait=False)
    time.sleep(.6)
    assert module.poll() is None and not (root / 'd').exists()
    plain.terminate()
    plain.wait(timeout=5)
    assert module.communicate(timeout=5)[1] == '' and module.returncode == 0
    assert (root / 'd').read_text() == str(module.pid)
    job('-m', 'old', root / 'e', cwd=first / 'scripts/research')
    job('-m', 'research.old', root / 'f', PYTHONPATH=str(first / 'scripts'))
    job('../old-a/scripts/research/old.py', root / 'g')
    assert not any(first.rglob('*.pyc')) and not any(second.rglob('*.pyc'))


def test_frozen_boundary_and_foreign_scripts(workspace):
    root, job = workspace
    tree = archive(root, 'old')
    args = ['scripts/run_research.py', '--frozen-root']
    path = 'scripts/research/old.py'
    alias = root.parent / 'alias'
    alias.symlink_to(tree)
    (tree / 'scripts/research/link.py').symlink_to(root / 'scripts/research/study.py')
    for command in ([*args], [*args, tree, path, '--native'], [*args, alias, path],
                    [*args, tree, root / 'scripts/research/study.py'],
                    [*args, tree, 'scripts/research/link.py'], [*args, tree, '../project/scripts/research/study.py']):
        code, _, err = job(*command, check=False)
        assert code == 2 and 'RESEARCH_' in err
    (tree / 'packages/quant-core/guiyi_quant/__init__.py').unlink()
    assert 'FROZEN_ROOT_INVALID' in job(tree / path, check=False)[2]
    other = root.parent / 'other/scripts/research/script.py'
    other.parent.mkdir(parents=True)
    other.write_text("import os; print(os.environ['OPENBLAS_NUM_THREADS'])")
    assert job(other)[1] == '9'


def test_upgrade_only_recognized_guard(workspace):
    _, job = workspace
    job('-c', """import scripts.research_env as guard
from pathlib import Path
p = Path(guard.sysconfig.get_path('purelib')) / guard.NAME
p.write_bytes(guard.contents(previous=True))
assert guard.configure('status') == 'upgrade-required'
assert guard.configure('install') == 'installed' and p.read_bytes() == guard.contents()
p.write_bytes(b'# unrelated')
""")
    assert 'GUARD_CONFLICT' in job('scripts/research_env.py', 'install', check=False)[2]


def test_clean_environment_verifier_cannot_deadlock_full_queue(workspace):
    root, job = workspace
    old = archive(root, 'old')
    (root / 'scripts/research/regime_ml_sector.py').write_text("""
import os, subprocess, sys
from pathlib import Path
tree = Path(sys.argv[1])
subprocess.run([sys.executable, '-m', 'scripts.research.old', tree / 'done'], cwd=tree,
               env={'HOME': os.environ['HOME'], 'PYTHONPATH': str(tree)}, check=True, timeout=4)
""")
    job('scripts/research/regime_ml_sector.py', old)
    assert (old / 'done').is_file()


def test_frozen_launcher_requires_isolated_imports(workspace):
    root, job = workspace
    old = archive(root, 'old')
    job('scripts/research_env.py', 'remove')
    result = job('scripts/run_research.py', '--frozen-root', old,
                 'scripts/research/old.py', root / 'done', check=False)
    assert result[0] == 2 and 'FROZEN_GUARD_REQUIRED' in result[2]
    assert not (root / 'done').exists()


def test_replaced_frozen_tree_cannot_start_after_wait(workspace):
    root, job = workspace
    old = archive(root, 'old')
    parent = job('scripts/research/regime_ml_sector.py', 'busy', 'wait', wait=False)
    until = time.monotonic() + 5
    while not (root / 'busy').exists():
        assert parent.poll() is None and time.monotonic() < until
        time.sleep(.03)
    waiting = job('scripts/run_research.py', '--frozen-root', old, 'scripts/research/old.py',
                  root / 'done', wait=False)
    time.sleep(.6)
    assert waiting.poll() is None
    old.rename(root.parent / 'replaced')
    archive(root, 'old')
    parent.terminate()
    parent.wait(timeout=4)
    assert 'SCRIPT_CHANGED_WHILE_WAITING' in waiting.communicate(timeout=5)[1]
    assert waiting.returncode == 2 and not (root / 'done').exists()
