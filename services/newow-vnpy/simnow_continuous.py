"""Launch the existing JM pilot only in verified sessions. Never retry a failed child."""
import argparse
from datetime import UTC, datetime, timedelta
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


def continuation(book, approved_previous):
    info = book.lstat()
    if (book.resolve() != book or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("PRIVATE_LEDGER_REQUIRED")
    db = sqlite3.connect(book.as_uri() + "?mode=ro", uri=True)
    try:
        events = db.execute("""SELECT kind,payload FROM events
            WHERE kind IN ('baseline','execution_revision','flat_resume','contract_roll','delayed_warmup','query_resume','query_warmup','delayed_close')
            ORDER BY sequence""").fetchall()
        if not events or events[0][0] != "baseline":
            raise ValueError("BASELINE_REQUIRED")
        before = json.loads(events[-1][1])["identity"]
        if events[-1][0] in {"flat_resume", "contract_roll", "delayed_warmup", "query_resume", "query_warmup", "delayed_close"} and before["code"] != approved_previous:
            return before["balance"], []
        if before["code"] != approved_previous:
            raise ValueError("UNEXPECTED_EXECUTION_VERSION")
        return before["balance"], ["--resume-flat-run-from", approved_previous]
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous-code", required=True)
    args = parser.parse_args()
    root = runtime_directory()
    workdir = root / "simnow-jm-shared-pilot"
    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    while not stop.is_set():
        now = datetime.now(UTC)
        day = active_day(now)
        if day is None:
            stop.wait(30)
            continue
        balance, resume = continuation(workdir / "jm-shared-simnow.sqlite3", args.previous_code)
        command = [
            sys.executable, "-B", "-u", str(Path(__file__).with_name("subing_simnow_host.py")),
            "--run", "--day", str(day), "--expected-balance", balance,
            "--workdir", str(workdir), "--account-config", str(root / "simulation-center-local" / "observer.json"),
            "--capture-facts", "--wait-market-until", (now + timedelta(minutes=8)).isoformat(), *resume,
        ]
        if stop.is_set():
            return 0
        with subprocess.Popen(command) as child:
            while child.poll() is None:
                if stop.wait(0.5):
                    child.terminate()
                    child.wait()
                    return 0
            if child.returncode:
                return 1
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
