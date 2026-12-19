"""Launch the existing JM pilot only in verified sessions. Never retry a failed child."""
import argparse
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo
import json
import os
from pathlib import Path
import signal
import sqlite3
import stat
import subprocess
import sys
from threading import Event

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.market_data.catalog import MarketCatalog
from app.market_data.market_data_service import MarketDataService
from app.market_data.storage import CanonicalMonthlyStore
from app.runtime_handover import runtime_directory
from app.subing_portfolio_supervision import trading_day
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


def continuation(book, approved_previous, *, incident=None):
    info = book.lstat()
    if (book.resolve() != book or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("PRIVATE_LEDGER_REQUIRED")
    db = sqlite3.connect(book.as_uri() + "?mode=ro", uri=True)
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
            if (not held or seq != incident or
                    (last.get("failure") or {}).get("reason") != "SIMNOW_SHARED_DELAYED_AFTER_ACTIVATION"):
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


def scheduled_request(workdir, now, *, claim=False):
    """One reviewed local request. Never infer permission from a held account."""
    path = workdir / "morning-reconciliation.json"
    if not path.exists() and not path.is_symlink():
        return None
    info = path.lstat()
    if (path.resolve() != path or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("PRIVATE_REQUEST_REQUIRED")
    request = json.loads(path.read_text())
    if (set(request) != {"day", "incident", "book", "code"} or type(request["incident"]) is not int
            or request["incident"] <= 0):
        raise ValueError("SIMNOW_MORNING_APPROVAL_INVALID")
    marker = workdir / f"morning-{request['incident']}.claimed"
    if marker.exists() or marker.is_symlink():
        return None
    due = datetime.combine(date.fromisoformat(request["day"]), time(8, 45), ZoneInfo("Asia/Shanghai"))
    if now >= due + timedelta(minutes=1):
        return None
    if claim:
        if now < due:
            raise ValueError("SIMNOW_MORNING_NOT_DUE")
        from subing_simnow_host import execution_code
        book = workdir / "jm-shared-simnow.sqlite3"
        continuation(book, None, incident=request["incident"])
        if request["code"] != execution_code() or request["book"] != sha256(book.read_bytes()).hexdigest():
            raise ValueError("SIMNOW_MORNING_APPROVAL_CHANGED")
        # Durable before any cabinet I/O. Even an unknown exit cannot repeat the attempt.
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as file:
            file.write(now.isoformat())
            file.flush()
            os.fsync(file.fileno())
        directory = os.open(workdir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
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
                                        incident=args.reconcile_incident)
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
    pending = scheduled_request(workdir, datetime.now(UTC))
    if pending:
        request, due = pending
        balance, _ = continuation(workdir / "jm-shared-simnow.sqlite3", args.previous_code)
        if balance is not None or args.previous_code == request["code"]:
            raise ValueError("SIMNOW_INCIDENT_MISMATCH")
        print("SIMNOW_MORNING_ARMED", request["incident"], due.isoformat(), flush=True)
        while not stop.is_set():
            remaining = (due - datetime.now(UTC)).total_seconds()
            if remaining <= 0:
                if supervise([sys.executable, "-B", "-u", str(Path(__file__)), "--scheduled-morning"], stop):
                    return 1
                if str(active_day(datetime.now(UTC))) == request["day"]:
                    raise ValueError("UNEXPECTED_SESSION_EXIT")
                break
            stop.wait(min(30, remaining))
    while not stop.is_set():
        now = datetime.now(UTC)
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
            return 0 if stop.is_set() else 1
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
