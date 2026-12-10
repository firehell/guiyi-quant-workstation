"""Read back historical accounts without opening a runtime or altering its ledger."""
from datetime import date, datetime
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import plistlib
import re
import stat

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

from app.runtime_bootstrap import parse_disabled_states
from app.runtime_cohort_errors import CohortError
from app.runtime_identity import read_command, read_launchd_service, safe_directory
from app.runtime_market_macos import _private
from app.subing_model.store import ZERO, digest, events, runs


def _require(condition):
    if not condition:
        raise CohortError("MARKET_SOURCE_INACTIVE_ACCOUNT_UNPROVEN")


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _unique_pairs(pairs):
    values = dict(pairs)
    _require(len(values) == len(pairs))
    return values


def _named(paths, expression):
    choices = [path for path in paths if re.fullmatch(expression, path.name)]
    _require(len(choices) == 1)
    return choices[0]


def inactive_owner(home, label):
    """Confirm no installed or loaded definition can own this account."""
    service_labels = [label]
    if label == "com.guiyi.quant-subing-paper":
        service_labels.append("com.guiyi.quant-subing-development-model")
    pattern = re.compile(
        r"\b(?:" + "|".join(map(re.escape, service_labels)) + r")(?:-candidate-[a-f0-9]{32})?(?=\s|$)"
    )
    for name in service_labels:
        _require(read_launchd_service(name, root=home) is None)
    gui = f"gui/{os.getuid()}"
    loaded = read_command(["/bin/launchctl", "print", gui], root=home)
    _require(loaded.startswith(gui + " = {") and loaded.rstrip().endswith("}"))
    _require(pattern.search(loaded) is None)
    if label == "com.guiyi.quant-tqkq-simulation":
        disabled = parse_disabled_states(read_command(["/bin/launchctl", "print-disabled", gui], root=home).encode())
        _require(disabled.get(label) is True)
    directory = home / "Library/LaunchAgents"
    with safe_directory(directory) as fd:
        _require(not any(name.endswith(".plist") and pattern.fullmatch(name[:-6]) for name in os.listdir(fd)))


def _ledger_digest(path, cache):
    with safe_directory(path.parent) as directory:
        _require(stat.S_IMODE(os.fstat(directory).st_mode) == 0o700)
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = path.with_name(path.name + suffix)
            _require(not os.path.lexists(sidecar))
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as source:
            identity = os.fstat(fd)
            _require(stat.S_ISREG(identity.st_mode) and identity.st_uid == os.getuid()
                     and identity.st_nlink == 1 and stat.S_IMODE(identity.st_mode) == 0o600
                     and 0 < identity.st_size <= (4 << 30))
            def version(info):
                return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            items = version(identity)
            saved = cache.get(path)
            result = saved[1] if saved is not None and saved[0] == items else file_digest(source, "sha256").hexdigest()
            _require(items == version(os.fstat(fd))
                     == version(os.stat(path.name, dir_fd=directory, follow_symlinks=False)))
            for suffix in ("-wal", "-shm", "-journal"):
                _require(not os.path.lexists(path.with_name(path.name + suffix)))
            cache[path] = (items, result)
            return result


def retired_tq(base, label, cache):
    archived = base / "retired-controls"
    original = _private(archived / "retirement.json")
    receipt = json.loads(original, object_pairs_hook=_unique_pairs)
    _require(receipt["label"] == label
             and datetime.fromisoformat(receipt["retired_at"]).utcoffset() is not None
             and re.fullmatch(r"[a-f0-9]{40}", receipt["source_commit"]) is not None
             and receipt["process_stopped_without_shutdown_handler"] is True
             and isinstance(receipt["last_readback"], str))
    controls = receipt["control_sha256"]
    ledgers = receipt["ledger_sha256"]
    _require(set(controls) == {label + ".plist", "config.json", "control.json", "preflight.json"}
             and set(ledgers) == {"account.sqlite", "dispatch.sqlite"}
             and all(_sha(value) for value in (*controls.values(), *ledgers.values())))
    for name, wanted in controls.items():
        _require(sha256(_private(archived / name)).hexdigest() == wanted)
    config_raw = _private(archived / "config.json")
    _require(sha256(config_raw).hexdigest() == controls["config.json"])
    account = json.loads(config_raw, object_pairs_hook=_unique_pairs)["account_id"]
    _require(isinstance(account, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", account) is not None)
    for name, wanted in ledgers.items():
        _require(_ledger_digest(base / "accounts" / account / name, cache) == wanted)
    _require(_private(archived / "retirement.json") == original)
    return {"disposition": "retired_history", "retirement_sha256": sha256(original).hexdigest()}


def _verify_subing_journal(settings, proof):
    url = make_url(settings.decode().strip())
    _require(url.get_backend_name() == "postgresql" and url.host in {"127.0.0.1", "localhost", "::1"}
             and url.database == "guiyi_subing_development" and not url.query)
    engine = create_engine(
        url, isolation_level="REPEATABLE READ",
        connect_args={"connect_timeout": 5, "options": "-c default_transaction_read_only=on "
                      "-c statement_timeout=5000 -c lock_timeout=1500"},
    )
    run_id, count = proof["run_id"], proof["sequence"]
    try:
        with engine.connect() as connection:
            _require(connection.scalar(text("SHOW transaction_read_only")) == "on")
            current = connection.execute(select(runs).where(runs.c.run_id == run_id)).mappings().one()
            _require(current["sequence"] == count and current["tail_hash"] == proof["tail_hash"]
                     and digest(current["state"]) == proof["projection_sha256"])
            rows = connection.execute(
                select(events).where(events.c.run_id == run_id).order_by(events.c.sequence).limit(count + 1)
            ).mappings().all()
    finally:
        engine.dispose()
    _require(len(rows) == count and rows[-1]["payload"]["day"] == proof["trading_day"])
    previous = ZERO
    observed_ids = set()
    for index, row in enumerate(rows, 1):
        _require(row["sequence"] == index and row["previous_hash"] == previous
                 and row["event_id"] not in observed_ids and row["input_hash"] == digest(row["payload"]))
        previous = digest({"run_id": run_id, "sequence": index, "event_id": row["event_id"],
                           "input_hash": row["input_hash"], "previous_hash": previous})
        _require(previous == row["event_hash"])
        observed_ids.add(row["event_id"])
    _require(previous == proof["tail_hash"])


def offline_subing(base, label):
    paths = tuple(base.iterdir())
    registration_path = base / "subing-portfolio-active.json"
    database_path = base / "subing-model-database.url"
    proof_path = _named(paths, r"restart-proof-[0-9]{8}\.json")
    plist_path = _named(paths, r"retired-launchd-[0-9]{8}\.plist")
    snapshots = {path: _private(path) for path in (registration_path, database_path, proof_path, plist_path)}
    registration = json.loads(snapshots[registration_path], object_pairs_hook=_unique_pairs)
    proof = json.loads(snapshots[proof_path], object_pairs_hook=_unique_pairs)
    plist = plistlib.loads(snapshots[plist_path])
    args = plist["ProgramArguments"]
    _require(plist["Label"] == label and len(args) == 3 and args[0] == "/bin/bash"
             and Path(args[2]).is_absolute() and ".." not in Path(args[2]).parts
             and Path(args[1]) == Path(args[2]) / "scripts/ops/macos/run-subing-paper.sh")
    _require(set(registration) == {"run_id"} and isinstance(registration["run_id"], str)
             and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", registration["run_id"]) is not None)
    _require(set(proof) == {"schema", "run_id", "sequence", "tail_hash", "projection_sha256",
                            "trading_day", "missing_day"}
             and proof["schema"] == "subing_paper_flat_restart_v1"
             and proof["run_id"] == registration["run_id"] and type(proof["sequence"]) is int
             and 0 < proof["sequence"] <= 50_000 and _sha(proof["tail_hash"]) and _sha(proof["projection_sha256"])
             and date.fromisoformat(proof["trading_day"]) < date.fromisoformat(proof["missing_day"]))
    _verify_subing_journal(snapshots[database_path], proof)
    _require(all(_private(path) == content for path, content in snapshots.items()))
    return {"disposition": "offline_preserved", "run_id": proof["run_id"], "sequence": proof["sequence"],
            "tail_hash": proof["tail_hash"], "trading_day": proof["trading_day"],
            "registration_sha256": sha256(snapshots[registration_path]).hexdigest(),
            "database_sha256": sha256(snapshots[database_path]).hexdigest(),
            "proof_sha256": sha256(snapshots[proof_path]).hexdigest(),
            "archived_plist_sha256": sha256(snapshots[plist_path]).hexdigest()}
