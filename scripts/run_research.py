"""Start an offline study at low priority before loading its data or Plus runtime."""

from contextlib import contextmanager, ExitStack
import errno
import fcntl
from hashlib import sha256
import os
from pathlib import Path
import stat
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT / "scripts" / "research"
SLOTS = 2
THREAD_LIMITS = (
    "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "BLIS_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS", "RAYON_NUM_THREADS", "POLARS_MAX_THREADS",
)
WORKER_FLAGS = {"newow_period_inputs.py", "newow_period_native.py", "newow_period_verify.py"}
TWO_WORKERS = {"newow_period_reentry_native.py", "regime_ml_train.py", "regime_ml_benchmark.py", "regime_ml_sector.py"}
NON_BATCH = {"htdy_forward.py", "htdy_forward_feed.py", "htdy_forward_terms.py", "htdy_paper_observe.py",
             "start_develop_preview.py", "jm_paper.py", "subing_original_forward93.py"}


def script_digest(script):
    if (script.parent != RESEARCH or script.suffix != ".py" or script.name in NON_BATCH
            or script.name not in os.listdir(RESEARCH) or script.resolve() != script):
        raise ValueError("OFFLINE_RESEARCH_SCRIPT_REQUIRED")
    fd = os.open(script, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError("OFFLINE_RESEARCH_SCRIPT_REQUIRED")
        return sha256(source.read()).digest()


def command(path, args):
    script = ROOT / path
    digest = script_digest(script)
    if any(a in {"--native", "--native-colors"} for a in args):
        raise ValueError("RESEARCH_INTERNAL_ARGUMENT")
    if script.name in WORKER_FLAGS:
        # Respect argument boundaries and leave the experiment inputs untouched.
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
                os.set_inheritable(fd, True)
            yield
    finally:
        os.close(directory)


def main(argv):
    if not argv or argv[0] in {"-h", "--help"}:
        print("usage: python scripts/run_research.py scripts/research/STUDY.py [study arguments]")
        return 0 if argv else 2
    stage = "INPUT"
    try:
        cmd, count, digest = command(argv[0], argv[1:])
        env = os.environ.copy()
        env.update(dict.fromkeys(THREAD_LIMITS, "1"))
        paths = [ROOT, RESEARCH, ROOT / "services/quant-api", ROOT / "packages/quant-core"]
        if env.get("PYTHONPATH"):
            paths.extend(Path(p).absolute() for p in env["PYTHONPATH"].split(os.pathsep) if p)
        env["PYTHONPATH"] = os.pathsep.join(map(str, paths))
        stage = "PRIORITY"
        os.setpriority(os.PRIO_PROCESS, 0, 19)
        root = Path.home() / "Library/Application Support/GuiyiQuant/research-slots"
        stage = "QUEUE"
        with capacity(root, count):
            stage = "EXEC"
            os.chdir(ROOT)
            if script_digest(Path(cmd[3])) != digest:
                raise ValueError("RESEARCH_SCRIPT_CHANGED_WHILE_WAITING")
            os.execve(cmd[0], cmd, env)
    except (OSError, ValueError) as exc:
        print(str(exc) if isinstance(exc, ValueError) else f"RESEARCH_{stage}_{errno.errorcode.get(exc.errno, 'FAILED')}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
