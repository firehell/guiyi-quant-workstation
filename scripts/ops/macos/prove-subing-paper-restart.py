"""Emit a read-only restart proof using the old run's exact source tree."""

import argparse
from datetime import date
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen-root", type=Path, required=True)
    parser.add_argument("--missing-day", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    root = args.frozen_root.resolve(strict=True)
    sys.path[:0] = [str(root / "services/quant-api"), str(root / "packages/quant-core"), str(root)]

    from sqlalchemy import text
    from app.api.subing_portfolio import read_registration
    from app.private_settings import read_private_settings_content
    from app.subing_model.store import digest, ModelStore
    from app.subing_portfolio_journal import PortfolioJournal
    from app.subing_portfolio_paths import ACTIVE_PORTFOLIO, DB_PATH

    before = read_registration(ACTIVE_PORTFOLIO)
    run_id = before["run_id"]
    store = ModelStore(read_private_settings_content(DB_PATH).decode())
    try:
        store.engine.update_execution_options(isolation_level="REPEATABLE READ", postgresql_readonly=True)
        with store.engine.connect() as connection:
            if connection.scalar(text("SHOW transaction_read_only")) != "on":
                raise ValueError("PORTFOLIO_REPLAY_REQUIRES_READ_ONLY_DATABASE")
        row, events = store.load(run_id)
        journal = PortfolioJournal.restore(store, run_id)
        if (not events or journal.projection() != row["state"] or journal.sequence != row["sequence"]
                or read_registration(ACTIVE_PORTFOLIO) != before
                or journal.portfolio.last_at != journal.calendar_ends[-1] or args.missing_day <= journal.day):
            raise ValueError("PORTFOLIO_REPLAY_DRIFT")
        portfolio = journal.portfolio
        if (portfolio.exit_owed or portfolio.unproven_marks
                or any(account.layers or account.model.pending for account in portfolio.accounts.values())):
            raise ValueError("PORTFOLIO_PREDECESSOR_NOT_FLAT")
        print(json.dumps({"schema": "subing_paper_flat_restart_v1", "run_id": run_id,
                          "sequence": row["sequence"], "tail_hash": row["tail_hash"],
                          "projection_sha256": digest(row["state"]), "trading_day": events[-1]["day"],
                          "missing_day": args.missing_day.isoformat()},
                         separators=(",", ":")))
    finally:
        store.engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("SUBING_PAPER_RESTART_PROOF_UNAVAILABLE") from None
