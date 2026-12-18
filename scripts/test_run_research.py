"""Exercise process-level admission through the same exec chain used by native studies."""

from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from run_research import _policy

launcher = _policy()


def test_script_boundary(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    base = root / "scripts/research"
    base.mkdir(parents=True)
    monkeypatch.setattr(launcher, "ROOT", root)
    monkeypatch.setattr(launcher, "RESEARCH", base)
    (root / "outside.py").touch()
    (base / "alias.py").symlink_to(root / "outside.py")
    (base / "htdy_forward.py").touch()
    (base / "subing_model_facts.py").touch()
    (base / "case.py").touch()
    os.link(root / "outside.py", base / "linked.py")
    for name in ("scripts/research/CASE.py", "scripts/research/linked.py", "outside.py", "scripts/research/alias.py", "scripts/research/htdy_forward.py",
                 "scripts/research/subing_model_facts.py", "scripts/research/../../outside.py", "scripts/research/absent.py"):
        with pytest.raises(ValueError):
            launcher.command(name, [])


@pytest.mark.parametrize("flag", ["--native", "--native-colors"])
def test_internal_entry_cannot_bypass_profile(flag):
    with pytest.raises(ValueError, match="INTERNAL"):
        launcher.command("scripts/research/newow_period_native.py", [flag])


def test_recheck_script_after_wait(monkeypatch, tmp_path, capsys):
    from contextlib import contextmanager

    root = tmp_path.resolve()
    folder = root / "scripts/research"
    folder.mkdir(parents=True)
    script = folder / "probe.py"
    script.write_text("pass")
    monkeypatch.setattr(launcher, "ROOT", root)
    monkeypatch.setattr(launcher, "RESEARCH", folder)
    monkeypatch.chdir(root)
    monkeypatch.setattr(os, "setpriority", lambda *_: None)
    monkeypatch.setattr(os, "execve", lambda *_: pytest.fail("ran changed script"))

    @contextmanager
    def replace(*args):
        script.write_text("raise SystemExit(1)")
        yield

    monkeypatch.setattr(launcher, "capacity", replace)
    assert launcher.main([str(script)]) == 2
    assert "SCRIPT_CHANGED" in capsys.readouterr().err


def test_nested_concurrency(tmp_path, monkeypatch):
    # A published tree need not ship every historical study in the policy.
    root = tmp_path.resolve()
    research = root / "scripts/research"
    research.mkdir(parents=True)
    monkeypatch.setattr(launcher, "ROOT", root)
    monkeypatch.setattr(launcher, "RESEARCH", research)
    for name in launcher.WORKER_FLAGS | launcher.TWO_WORKERS:
        (research / name).touch()
    for name in launcher.WORKER_FLAGS:
        cmd, slots, _ = launcher.command(launcher.RESEARCH / name, ["input.json"])
        assert slots == 1 and cmd[-3:] == ["--workers", "1", "input.json"]
        native, _, _ = launcher.command(launcher.RESEARCH / name, ["--native", *cmd[4:]], inherited=True)
        assert native[4:] == ["--workers", "1", "--native", "input.json"]
        for args in (["--workers", "8"], ["--workers=2"], ["--w", "6"]):
            with pytest.raises(ValueError):
                launcher.command(launcher.RESEARCH / name, args)
    for name in launcher.TWO_WORKERS:
        assert launcher.command(launcher.RESEARCH / name, [])[1] == 2


def test_unsafe_lock_is_not_replaced(tmp_path):
    root = tmp_path.resolve()
    destination = root / "keep"
    destination.write_text("unchanged")
    (root / "slot-0.lock").symlink_to(destination)
    with pytest.raises(OSError), launcher.capacity(root, 1):
        pytest.fail("admitted")
    assert destination.read_text() == "unchanged"


def test_crash_frees_slot_across_worktrees_after_second_exec(tmp_path):
    home = tmp_path.resolve()
    env = dict(os.environ, HOME=str(home), OMP_NUM_THREADS="15", OPENBLAS_NUM_THREADS="9")
    for repo in ("one", "two"):
        folder = home / repo / "scripts/research"
        folder.mkdir(parents=True)
        shutil.copy(Path(__file__).with_name("run_research.py"), folder.parent / "run_research.py")
        app = home / repo / "services/quant-api/app"
        app.mkdir(parents=True)
        shutil.copy(launcher.__file__, app / "offline_research.py")
        probe = folder / "probe.py"
        probe.write_text("""
import os, sys, time
from pathlib import Path
if len(sys.argv) == 2:
    os.execve(sys.executable, [sys.executable, __file__, sys.argv[1], 'native'], os.environ)
assert os.getpriority(os.PRIO_PROCESS, 0) == 19
assert os.environ["OMP_NUM_THREADS"] == os.environ["OPENBLAS_NUM_THREADS"] == "1"
Path(sys.argv[1]).write_text(str(os.getpid()))
time.sleep(30)
""")
        shutil.copy(probe, folder / "newow_period_reentry_native.py")

    with ExitStack() as cleanup:
        def launch(repo, name, study="probe.py"):
            ready = home / name
            proc = subprocess.Popen([sys.executable, str(home / repo / "scripts/run_research.py"),
                                     "scripts/research/" + study, str(ready)], env=env)
            cleanup.enter_context(proc)
            cleanup.callback(proc.kill)
            return proc, ready

        def admitted(job):
            proc, ready = job
            deadline = time.monotonic() + 8
            while not ready.exists():
                assert proc.poll() is None and time.monotonic() < deadline
                time.sleep(0.02)
            assert ready.read_text() == str(proc.pid)

        def held(job):
            proc, ready = job
            time.sleep(0.65)
            assert proc.poll() is None and not ready.exists()

        a, b = launch("one", "a"), launch("two", "b")
        admitted(a)
        admitted(b)
        c = launch("one", "c")
        held(c)
        a[0].kill()
        a[0].wait(timeout=5)
        admitted(c)
        both = launch("two", "both", "newow_period_reentry_native.py")
        b[0].terminate()
        b[0].wait(timeout=5)
        held(both)
        c[0].terminate()
        c[0].wait(timeout=5)
        admitted(both)
