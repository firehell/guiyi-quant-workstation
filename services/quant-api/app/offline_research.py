"""Start an offline study at low priority before loading its data or Plus runtime."""

import atexit
from contextlib import contextmanager, ExitStack
import errno
import fcntl
from importlib.machinery import PathFinder
from hashlib import sha256
import os
from pathlib import Path
import stat
import sys
import time


ROOT = Path(__file__).resolve().parents[3]
RESEARCH = ROOT / "scripts" / "research"
SLOTS = 2
SLOT_ENV = "GUIYI_RESEARCH_SLOTS"
THREAD_LIMITS = (
    "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "BLIS_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS", "RAYON_NUM_THREADS", "POLARS_MAX_THREADS",
)
WORKER_FLAGS = {"newow_period_inputs.py", "newow_period_native.py", "newow_period_verify.py"}
TWO_WORKERS = {"newow_period_reentry_native.py", "regime_ml_train.py", "regime_ml_benchmark.py", "regime_ml_sector.py"}
NON_BATCH = {"htdy_forward.py", "htdy_forward_feed.py", "htdy_forward_terms.py", "htdy_paper_observe.py",
             "start_develop_preview.py", "jm_paper.py", "subing_original_forward93.py", "subing_model_facts.py"}
FROZEN_MARKERS = ("services/quant-api/app/backtest_center/__init__.py",
                  "packages/quant-core/guiyi_quant/__init__.py")


def frozen_identity(source):
    """Accept owned workstation trees, including archives predating the launcher."""
    if not source.is_absolute() or source == ROOT or source.resolve() != source:
        raise ValueError("RESEARCH_FROZEN_ROOT_INVALID")
    directory = source / "scripts/research"
    markers = [source / name for name in FROZEN_MARKERS]
    if not directory.is_dir() or not all(path.is_file() for path in markers):
        raise ValueError("RESEARCH_FROZEN_ROOT_INVALID")
    for path in (directory, *markers):
        if path.resolve() != path:
            raise ValueError("RESEARCH_FROZEN_ROOT_INVALID")
        while path != source.parent:
            info = path.stat()
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise ValueError("RESEARCH_FROZEN_ROOT_INVALID")
            path = path.parent
    root = source.stat()
    return root.st_dev, root.st_ino


def script_digest(script, source=None):
    source = source or ROOT
    directory = source / "scripts/research"
    if (script.parent != directory or script.suffix != ".py" or script.name in NON_BATCH
            or script.name not in os.listdir(directory) or script.resolve() != script):
        raise ValueError("OFFLINE_RESEARCH_SCRIPT_REQUIRED")
    identity = frozen_identity(source) if source != ROOT else None
    fd = os.open(script, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1
                or (identity and (st.st_uid != os.getuid() or st.st_mode & 0o022))):
            raise ValueError("OFFLINE_RESEARCH_SCRIPT_REQUIRED")
        return identity, sha256(stream.read()).digest()


def command(path, args, *, inherited=False, source=None):
    source = source or ROOT
    script = source / path
    digest = script_digest(script, source)
    if not inherited and any(a in {"--native", "--native-colors"} for a in args):
        raise ValueError("RESEARCH_INTERNAL_ARGUMENT")
    if script.name in WORKER_FLAGS:
        # Respect argument boundaries and leave the experiment inputs untouched.
        # A native interpreter prepends --native to the already limited flags.
        if "--workers" in args:
            pos = args.index("--workers")
            if args[pos:pos + 2] == ["--workers", "1"]:
                args = args[:pos] + args[pos + 2:]
        if any(a.startswith("--w") or a == "--" for a in args):
            raise ValueError("RESEARCH_WORKERS_MANAGED_BY_LAUNCHER")
        args = ["--workers", "1", *args]
    return [sys.executable, "-B", "-u", str(script), *args], (SLOTS if script.name in TWO_WORKERS else 1), digest


@contextmanager
def _lock(directory, name):
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(name, flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
    except (FileExistsError, FileNotFoundError):
        # Concurrent first opens on macOS can return ENOENT to the losing
        # creator. Join only an existing lock in the same pinned directory.
        fd = os.open(name, flags, dir_fd=directory)
    try:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                or st.st_nlink != 1 or st.st_mode & 0o077):
            raise ValueError("RESEARCH_LOCK_INVALID")
        yield fd
    finally:
        os.close(fd)


@contextmanager
def capacity(root, count):
    """Wait outside all business locks. Only the occupied slot fds survive exec."""
    if not 1 <= count <= SLOTS or root.resolve() != root:
        raise ValueError("RESEARCH_CAPACITY_INVALID")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = os.open(root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(directory)
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("RESEARCH_DIRECTORY_INVALID")
        with ExitStack() as stack:
            # One applicant at a time prevents two multi-slot studies each holding one.
            with _lock(directory, "queue.lock") as turn:
                fcntl.flock(turn, fcntl.LOCK_EX)
                available = [stack.enter_context(_lock(directory, f"slot-{n}.lock")) for n in range(SLOTS)]
                occupied = []
                while len(occupied) < count:
                    for fd in available:
                        if fd in occupied:
                            continue
                        try:
                            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            continue
                        occupied.append(fd)
                        break
                    else:
                        time.sleep(0.5)
            for fd in occupied:
                mark_holder(fd)
            yield tuple(occupied)
    finally:
        os.close(directory)


def mark_holder(fd):
    os.pwrite(fd, os.getpid().to_bytes(8, "big"), 0)
    os.set_inheritable(fd, True)


def slot_names():
    for i in range(SLOTS):
        for depth in range(4):
            yield f"slot-{i}" + "-child" * depth + ".lock"


@contextmanager
def child_capacity(root, count, *, frozen=False):
    """A synchronous verifier must not queue behind its blocked parent.

    Each occupied slot permits only one verifier per level. Check the kernel
    parent PID and a locked owner record, never trust an environment flag alone.
    """
    parent = os.getppid()
    # Historical verifiers can start with a clean environment. Look for a
    # kernel-verified parent even if they only pass PYTHONPATH.
    claimed = os.environ.get(SLOT_ENV, "").startswith(f"{parent}:")
    if not claimed and (not frozen or not root.exists()):
        with capacity(root, count) as fds:
            yield fds
        return
    if root.resolve() != root:
        raise ValueError("RESEARCH_DIRECTORY_INVALID")
    directory = os.open(root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("RESEARCH_DIRECTORY_INVALID")
        with ExitStack() as stack:
            borrowed = []
            for name in slot_names():
                if not (root / name).exists():
                    continue
                with _lock(directory, name) as owner:
                    if os.pread(owner, 8, 0) != parent.to_bytes(8, "big"):
                        continue
                    try:
                        fcntl.flock(owner, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    except BlockingIOError:
                        pass
                    else:
                        continue  # Unlocked stale PID.
                    if name.count("-child") >= 3:
                        raise ValueError("RESEARCH_NESTING_LIMIT")
                    child = stack.enter_context(_lock(directory, name[:-5] + "-child.lock"))
                    fcntl.flock(child, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    if os.getppid() != parent or os.pread(owner, 8, 0) != parent.to_bytes(8, "big"):
                        raise ValueError("RESEARCH_PARENT_CHANGED")
                    mark_holder(child)
                    borrowed.append(child)
                if len(borrowed) == count:
                    yield tuple(borrowed)
                    return
            if borrowed or claimed:
                raise ValueError("RESEARCH_PARENT_UNVERIFIED")
    finally:
        os.close(directory)
    with capacity(root, count) as fds:
        yield fds


def slot_root():
    return Path.home() / "Library/Application Support/GuiyiQuant/research-slots"


def slot_identity(fds):
    return ":".join(map(str, (os.getpid(), *fds)))


def inherited_slots(root):
    """Only reuse live lock descriptors held through exec by this same PID."""
    identity = os.environ.get(SLOT_ENV, "")
    if not identity.startswith(f"{os.getpid()}:"):
        return 0
    fds = [int(fd) for fd in identity.split(":")[1:]]
    if root.resolve() != root or not 1 <= len(fds) <= SLOTS:
        raise ValueError("RESEARCH_INHERITANCE_INVALID")
    remaining = {root / name for name in slot_names()}
    for fd in fds:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise ValueError("RESEARCH_INHERITANCE_INVALID")
        path = next((p for p in remaining if p.exists() and os.path.samestat(info, p.lstat())), None)
        if path is None or os.pread(fd, 8, 0) != os.getpid().to_bytes(8, "big"):
            raise ValueError("RESEARCH_INHERITANCE_INVALID")
        remaining.remove(path)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.set_inheritable(fd, True)
    return len(fds)


def direct_script():
    """Match only local study entry points, never modules imported by another program."""
    # spawn restores the parent's sys.argv before reimporting __mp_main__.
    # The pool has already reserved both slots in its actual entry process.
    if ("-c" in sys.orig_argv and "--multiprocessing-fork" in sys.orig_argv
            and any("multiprocessing.spawn import spawn_main" in a for a in sys.orig_argv)):
        return None
    if sys.argv[0] == "-m":
        name = sys.orig_argv[-len(sys.argv)]
        search = list(sys.path)
        if not sys.flags.safe_path:
            search.insert(0, str(Path.cwd()))
        for part in name.split("."):
            spec = PathFinder.find_spec(part, search)
            if spec is None:
                return None
            search = spec.submodule_search_locations
        if not spec.origin:
            return None
        script = Path(spec.origin).resolve()
    else:
        script = Path(sys.argv[0]).resolve()
    if (script.parent.parts[-2:] != ("scripts", "research")
            or script.suffix != ".py" or script.name in NON_BATCH
            or script.name.startswith("test_")):
        return None
    if script.parent != RESEARCH and not any(
            (script.parents[2] / marker).exists() for marker in FROZEN_MARKERS):
        return None
    return script


def study_environment(env, source):
    """Keep the project import roots across the handoff to a native interpreter."""
    env.update(dict.fromkeys(THREAD_LIMITS, "1"))
    paths = [source, source / "scripts/research", source / "services/quant-api", source / "packages/quant-core"]
    if source != ROOT:
        paths.append(source / "scripts")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
    elif env.get("PYTHONPATH"):
        paths.extend(Path(p).absolute() for p in env["PYTHONPATH"].split(os.pathsep) if p)
    entries = list(dict.fromkeys(map(str, paths)))
    env["PYTHONPATH"] = os.pathsep.join(entries)
    return entries


def admit_direct(*, native=False):
    """Before the first import of study code, join the launcher's admission queue."""
    script = direct_script()
    if script is None:
        return
    source = script.parents[2]
    root = slot_root()
    inherited = inherited_slots(root)
    cmd, count, digest = command(script, sys.argv[1:], inherited=bool(inherited) or native, source=source)
    os.setpriority(os.PRIO_PROCESS, 0, 19)
    previous = os.environ.get("PYTHONPATH", "").split(os.pathsep)
    entries = study_environment(os.environ, source)
    if source != ROOT:
        # The development venv adds editable roots during site initialization.
        # Never complete a partial historical namespace from the live checkout.
        sys.dont_write_bytecode = True
        exclude = {Path(p).resolve() for p in previous if p}
        exclude.update((ROOT, RESEARCH, ROOT / "services/quant-api", ROOT / "packages/quant-core"))
        sys.path[:] = entries + [p for p in sys.path if p not in entries and Path(p).resolve() not in exclude]
        os.chdir(source)
    else:
        sys.path.extend(path for path in entries if path not in sys.path)
    if inherited:
        if inherited < count:
            raise ValueError("RESEARCH_INHERITANCE_INVALID")
    else:
        with ExitStack() as stack:
            fds = stack.enter_context(child_capacity(root, count, frozen=source != ROOT))
            if script_digest(script, source) != digest:
                raise ValueError("RESEARCH_SCRIPT_CHANGED_WHILE_WAITING")
            os.environ[SLOT_ENV] = slot_identity(fds)
            atexit.register(stack.pop_all().close)
    sys.argv[1:] = cmd[4:]


def main(argv):
    if not argv or argv[0] in {"-h", "--help"}:
        print("usage: python scripts/run_research.py [--frozen-root ABS_ROOT] scripts/research/STUDY.py [study arguments]")
        return 0 if argv else 2
    stage = "INPUT"
    try:
        source = ROOT
        if argv[0] == "--frozen-root":
            if len(argv) < 3 or Path(argv[2]).is_absolute():
                raise ValueError("RESEARCH_FROZEN_ROOT_INVALID")
            source = Path(argv[1])
            frozen_identity(source)
            # In the API venv, site also loads editable development packages.
            # The direct-start guard removes those before the first study import.
            if Path(sys.prefix) == ROOT / "services/quant-api/.venv":
                import runpy

                guard = runpy.run_path(str(ROOT / "scripts/research_env.py"))
                if guard["configure"]("status") != "installed":
                    raise ValueError("RESEARCH_FROZEN_GUARD_REQUIRED")
            argv = argv[2:]
        cmd, count, digest = command(argv[0], argv[1:], source=source)
        env = os.environ.copy()
        study_environment(env, source)
        stage = "PRIORITY"
        os.setpriority(os.PRIO_PROCESS, 0, 19)
        root = slot_root()
        stage = "QUEUE"
        with child_capacity(root, count, frozen=source != ROOT) as fds:
            stage = "EXEC"
            os.chdir(source)
            if script_digest(Path(cmd[3]), source) != digest:
                raise ValueError("RESEARCH_SCRIPT_CHANGED_WHILE_WAITING")
            env[SLOT_ENV] = slot_identity(fds)
            os.execve(cmd[0], cmd, env)
    except (OSError, ValueError) as exc:
        print(str(exc) if isinstance(exc, ValueError) else f"RESEARCH_{stage}_{errno.errorcode.get(exc.errno, 'FAILED')}", file=sys.stderr)
        return 2
