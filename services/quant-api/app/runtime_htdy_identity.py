"""Read-only identity checks shared by HTDY A/B observation and handover."""

from pathlib import Path
import re

from guiyi_quant.htdy_paper.execution import INDEPENDENT


def current_policies(heartbeat):
    return heartbeat.get("execution_policies") == {"A": INDEPENDENT, "B": INDEPENDENT}


def matches_process(heartbeat, *, arguments, pid, revision):
    # Activation belongs to the original journals. The running release can change.
    return (len(arguments) == 8 and type(heartbeat.get("pid")) is int and pid > 0
            and heartbeat["pid"] == pid and heartbeat.get("revision") == revision == arguments[7]
            and (heartbeat.get("id"), heartbeat.get("activated_revision")) == tuple(arguments[5:7]))


def running_owner_matches(directory, heartbeat):
    from app.runtime_bindings import _git
    from app.runtime_market_cohort_host import _pid_has_lock
    from app.runtime_retention import (
        HTDY_FORWARD_LABEL, _read_standalone_launchd, _simulation_paths, _standalone_loaded_definition,
    )

    output = _read_standalone_launchd(HTDY_FORWARD_LABEL, root=directory)
    if not output:
        return False
    args, env, paths = _standalone_loaded_definition(HTDY_FORWARD_LABEL, output)
    working = paths.get("working directory")
    pids = re.findall(r"^\tpid = (\d+)$", output, re.M)
    if not working or not Path(working).is_absolute() or len(pids) != 1 or len(args) != 8:
        return False
    _simulation_paths(HTDY_FORWARD_LABEL, args, working, env, Path.home())
    root = Path(working)
    pid = int(pids[0])
    return (Path(args[0]) == root / "services/quant-api/.venv/bin/python"
            and matches_process(heartbeat, arguments=args, pid=pid, revision=_git(root, "rev-parse", "HEAD"))
            and _pid_has_lock(pid, directory / "htdy-forward/owner.lock"))
