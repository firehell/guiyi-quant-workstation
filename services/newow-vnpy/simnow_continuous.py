"""Own JM sessions and one bounded morning reconciliation per eligible incident."""
import argparse
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import signal
import sqlite3
import stat
import subprocess
import sys
from threading import Event
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.market_data.catalog import MarketCatalog
from app.market_data.market_data_service import MarketDataService
from app.market_data.storage import CanonicalMonthlyStore
from app.runtime_handover import runtime_directory
from app.subing_portfolio_supervision import trading_day
from subing_simnow import AUTO_MORNING, MARKET_DELAYS
from subing_simnow_market import formal_market_settings


def active_day(now):
    settings, database, root = formal_market_settings()
    sql = create_engine(database, connect_args={"connect_timeout": 5})
    try:
        day, first = trading_day(settings, sql, now)
        if now < first:
            return None
        with Session(sql, autoflush=False) as db, readonly_transaction(db):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            if any(w.start <= now < w.end for w in market.session_windows(symbol="jm", trading_day=day)):
                return day
        return None
    finally:
        sql.dispose()


def private_book(book):
    info = book.lstat()
    if (book.resolve() != book or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("PRIVATE_LEDGER_REQUIRED")
    return sqlite3.connect(book.as_uri() + "?mode=ro", uri=True)


def continuation(book, approved_previous, *, incident=None, automatic=False):
    db = private_book(book)
    try:
        events = db.execute("""SELECT kind,payload FROM events
            WHERE kind IN ('baseline','execution_revision','flat_resume','contract_roll','delayed_warmup','query_resume','query_warmup','delayed_close','statement_close')
            ORDER BY sequence""").fetchall()
        if not events or events[0][0] != "baseline":
            raise ValueError("BASELINE_REQUIRED")
        before = json.loads(events[-1][1])["identity"]
        seq, kind, raw = db.execute(
            "SELECT sequence,kind,payload FROM events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        last = json.loads(raw)
        held = kind == "connection" and last.get("phase") == "MANUAL_REQUIRED" and last.get("hold")
        if incident is not None:
            reasons = MARKET_DELAYS if automatic else {"SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION"}
            if (not held or seq != incident or (last.get("failure") or {}).get("reason") not in reasons
                    or automatic and last.get("morning_policy") != AUTO_MORNING):
                raise ValueError("SIMNOW_INCIDENT_MISMATCH")
            return before["balance"], ["--reconcile-statement-from", before["code"], "--acknowledge-hold", held]
        if held or (events[-1][0] == "statement_close" and "morning" in json.loads(events[-1][1])):
            # Only the original locked child may complete the first morning handoff.
            return None, []
        if events[-1][0] in {"flat_resume", "contract_roll", "delayed_warmup", "query_resume", "query_warmup", "delayed_close", "statement_close"} and before["code"] != approved_previous:
            return before["balance"], []
        if before["code"] != approved_previous:
            raise ValueError("UNEXPECTED_EXECUTION_VERSION")
        return before["balance"], ["--resume-flat-run-from", approved_previous]
    finally:
        db.close()


def private_json(path, *, expected_hash=None):
    if not path.exists() and not path.is_symlink():
        return None
    info = path.lstat()
    if (path.resolve() != path or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > 4096):
        raise ValueError("PRIVATE_REQUEST_REQUIRED")
    raw = path.read_bytes()
    if expected_hash is not None and sha256(raw).hexdigest() != expected_hash:
        raise ValueError("SIMNOW_MORNING_APPROVAL_CHANGED")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("SIMNOW_MORNING_APPROVAL_INVALID")
    return data


def save_once(path, content):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def standing_policy(workdir):
    policy = private_json(workdir / "morning-policy.json")
    if policy is None:
        return None
    if (set(policy) != {"schema", "account_key", "run_id", "code", "after", "pending_sha256"}
            or policy["schema"] != AUTO_MORNING or type(policy["after"]) is not int or policy["after"] < 0
            or not policy["run_id"] or not all(re.fullmatch(r"[a-f0-9]{64}", policy[k])
                for k in ("account_key", "code", "pending_sha256"))):
        raise ValueError("SIMNOW_MORNING_POLICY_INVALID")
    return policy


def matches_policy(policy, identity):
    return bool(policy and all(policy[k] == identity[k] for k in ("account_key", "run_id", "code")))


def following_day(previous, first_open):
    # At the exact next session boundary, the official calendar also handles
    # a Friday evening assigned to Monday and first sessions after holidays.
    settings, database, _ = formal_market_settings()
    sql = create_engine(database, connect_args={"connect_timeout": 5})
    try:
        day, first = trading_day(settings, sql, first_open)
        if first != first_open or day <= previous:
            raise ValueError("SIMNOW_MORNING_CALENDAR_MISMATCH")
        return day
    finally:
        sql.dispose()


def due_at(day):
    return datetime.combine(day, time(8, 45), ZoneInfo("Asia/Shanghai"))


def automatic_request(workdir, policy, now, *, claim):
    book = workdir / "jm-shared-simnow.sqlite3"
    if not policy:
        return None
    db = private_book(book)
    try:
        seq, kind, raw = db.execute(
            "SELECT sequence,kind,payload FROM events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        held = json.loads(raw)
        failure = held.get("failure") or {}
        if (seq <= policy["after"] or kind != "connection" or not held.get("hold")
                or held.get("phase") != "MANUAL_REQUIRED" or held.get("morning_policy") != AUTO_MORNING
                or failure.get("reason") not in MARKET_DELAYS or failure.get("recovered_at")
                or failure.get("generation") != held.get("generation")):
            return None
        marker = workdir / f"morning-{seq}.claimed"
        if marker.exists() or marker.is_symlink():
            return None
        last = db.execute("SELECT payload FROM events WHERE kind='observe' ORDER BY sequence DESC LIMIT 1").fetchone()
        if not last:
            return None
        observation = json.loads(last[0])
        previous = date.fromisoformat(observation["technical"]["trading_day"])
        if (failure.get("trading_day") != previous.strftime("%Y%m%d")
                or db.execute("SELECT account_key FROM account_binding WHERE slot=1").fetchone()
                != (policy["account_key"],)):
            return None
        first = datetime.fromisoformat(observation["schedule"]["next_open"])
    finally:
        db.close()
    from subing_simnow_host import execution_code
    if execution_code() != policy["code"]:
        raise ValueError("SIMNOW_MORNING_APPROVAL_CHANGED")
    day = following_day(previous, first)
    if now >= due_at(day) + timedelta(minutes=1):
        print("SIMNOW_MORNING_EXPIRED", seq, day, flush=True)
        return None
    request = dict(incident=seq, day=str(day), code=policy["code"], book=sha256(book.read_bytes()).hexdigest(),
                   policy=AUTO_MORNING)
    # Freeze the exact ledger before waiting. On restart never regenerate a different request.
    path = workdir / f"morning-{seq}.json"
    if not claim and not path.exists():
        save_once(path, json.dumps(request, sort_keys=True))
    if private_json(path) != request:
        raise ValueError("SIMNOW_MORNING_APPROVAL_CHANGED")
    return request


def scheduled_request(workdir, now, *, claim=False):
    path = workdir / "morning-reconciliation.json"
    policy = standing_policy(workdir)
    request = private_json(path, expected_hash=policy["pending_sha256"] if policy else None)
    if request is not None:
        if (set(request) != {"day", "incident", "book", "code"} or type(request["incident"]) is not int
                or request["incident"] <= 0):
            raise ValueError("SIMNOW_MORNING_APPROVAL_INVALID")
        marker = workdir / f"morning-{request['incident']}.claimed"
        if (marker.exists() or marker.is_symlink()
                or now >= due_at(date.fromisoformat(request["day"])) + timedelta(minutes=1)):
            request = None
        elif policy:
            if request["incident"] != policy["after"]:
                raise ValueError("SIMNOW_MORNING_APPROVAL_CHANGED")
            # The approved upgrade pins the exact outstanding ticket and successor code.
            # Keep the original file, day, incident, book and one-shot rules unchanged.
            request = dict(request, code=policy["code"], handoff=policy["pending_sha256"])
    if request is None:
        request = automatic_request(workdir, policy, now, claim=claim)
    if request is None:
        return None
    due = due_at(date.fromisoformat(request["day"]))
    if claim:
        if not due <= now < due + timedelta(minutes=1):
            raise ValueError("SIMNOW_MORNING_NOT_DUE")
        from subing_simnow_host import execution_code
        book = workdir / "jm-shared-simnow.sqlite3"
        continuation(book, None, incident=request["incident"], automatic=request.get("policy") == AUTO_MORNING)
        if request["code"] != execution_code() or request["book"] != sha256(book.read_bytes()).hexdigest():
            raise ValueError("SIMNOW_MORNING_APPROVAL_CHANGED")
        save_once(workdir / f"morning-{request['incident']}.claimed", now.isoformat())
    return request, due


def supervise(command, stop):
    if stop.is_set():
        return 1
    with subprocess.Popen(command) as child:
        while child.poll() is None:
            if stop.wait(0.5):
                child.terminate()
                child.wait()
                return 1
        return child.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--previous-code")
    modes.add_argument("--scheduled-morning", action="store_true")
    modes.add_argument("--reconcile-incident", type=int, help="one reviewed delayed event sequence")
    parser.add_argument("--day", help="authoritative next trading day for the statement check")
    args = parser.parse_args()
    root = runtime_directory()
    workdir = root / "simnow-jm-shared-pilot"
    request = None
    if args.scheduled_morning:
        if args.day:
            parser.error("scheduled day is fixed by the request")
        pending = scheduled_request(workdir, datetime.now(UTC), claim=True)
        if not pending:
            raise ValueError("SIMNOW_MORNING_NOT_DUE")
        request, _ = pending
        args.reconcile_incident, args.day = request["incident"], request["day"]
    if args.reconcile_incident is not None:
        if not args.day:
            parser.error("--day required for reconciliation")
        from subing_simnow_host import main as check_statement
        balance, options = continuation(workdir / "jm-shared-simnow.sqlite3", None,
                                        incident=args.reconcile_incident,
                                        automatic=bool(request and request.get("policy") == AUTO_MORNING))
        # Keep the incident token in-process, never in the launch agent or process list.
        return check_statement([*options, "--day", args.day, "--expected-balance", balance,
                                "--workdir", str(workdir), "--account-config",
                                str(root / "simulation-center-local" / "observer.json")],
                               morning_request=request)
    if args.day:
        parser.error("--day requires --reconcile-incident")
    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    policy = standing_policy(workdir)
    if policy:
        from subing_simnow_host import execution_code
        if policy["code"] != execution_code():
            raise ValueError("SIMNOW_MORNING_APPROVAL_CHANGED")
        print("SIMNOW_AUTO_MORNING_ENABLED", policy["after"], flush=True)
    inspect_incident = True
    failed = False
    while not stop.is_set():
        now = datetime.now(UTC)
        if inspect_incident:
            inspect_incident = False
            pending = scheduled_request(workdir, now)
            if pending:
                request, due = pending
                continuation(workdir / "jm-shared-simnow.sqlite3", None, incident=request["incident"],
                             automatic=request.get("policy") == AUTO_MORNING)
                if args.previous_code == request["code"]:
                    raise ValueError("SIMNOW_INCIDENT_MISMATCH")
                print("SIMNOW_MORNING_ARMED", request["incident"], due.isoformat(), flush=True)
                while not stop.is_set():
                    remaining = (due - datetime.now(UTC)).total_seconds()
                    if remaining <= 0:
                        break
                    stop.wait(min(30, remaining))
                failed = bool(supervise([sys.executable, "-B", "-u", str(Path(__file__)),
                                         "--scheduled-morning"], stop))
                if not failed and str(active_day(datetime.now(UTC))) == request["day"]:
                    raise ValueError("UNEXPECTED_SESSION_EXIT")
                inspect_incident = True
                continue
            if failed:
                return 1
        day = active_day(now)
        if day is None:
            stop.wait(30)
            continue
        balance, resume = continuation(workdir / "jm-shared-simnow.sqlite3", args.previous_code)
        if balance is None:
            stop.wait(30)
            continue
        command = [
            sys.executable, "-B", "-u", str(Path(__file__).with_name("subing_simnow_host.py")),
            "--run", "--day", str(day), "--expected-balance", balance,
            "--workdir", str(workdir), "--account-config", str(root / "simulation-center-local" / "observer.json"),
            "--capture-facts", "--wait-market-until", (now + timedelta(minutes=8)).isoformat(), *resume,
        ]
        if supervise(command, stop):
            failed = inspect_incident = True
            continue
        # A clean session end is the only automatic continuation.
        if active_day(datetime.now(UTC)) == day:
            raise ValueError("UNEXPECTED_SESSION_EXIT")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print("SIMNOW_SHARED_SUPERVISION_STOPPED", type(exc).__name__, flush=True)
        raise SystemExit(1) from None
