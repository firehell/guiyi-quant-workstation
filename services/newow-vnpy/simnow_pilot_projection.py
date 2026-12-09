"""Project the existing SimNow pilot's native snapshots into the workstation."""

import argparse
from contextlib import closing
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import signal
import sqlite3
import stat
from threading import Event

import psycopg

from app.api.workstation_settings import PROFILE, READER, profile
from app.private_settings import read_private_settings_content
from app.runtime_handover import runtime_directory
from app.simulation_center.config import read_config
from app.simulation_center.readback import ReadbackError
from app.simulation_center.store import MAX_READ_AGE, Writer, preflight_writer
from guiyi_quant.subing_decision import _digest


def local_samples(path, account_key):
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or info.st_mode & 0o077
        or path.resolve() != path
    ):
        raise ReadbackError("SIMNOW_PROJECTION_PRIVATE_BOOK_REQUIRED")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        bound = db.execute(
            "SELECT account_key FROM account_binding WHERE slot=1"
        ).fetchone()
        if bound != (account_key,):
            raise ReadbackError("SIMNOW_PROJECTION_ACCOUNT_MISMATCH")
        samples = [
            (datetime.fromisoformat(stamp), json.loads(raw))
            for stamp, raw in db.execute(
                "SELECT observed_at,payload FROM cabinet_samples ORDER BY sequence"
            )
        ]
    if any(
        at.utcoffset() is None or datetime.fromisoformat(body["observed_at"]) != at
        for at, body in samples
    ) or any(later[0] <= earlier[0] for earlier, later in zip(samples, samples[1:])):
        raise ReadbackError("SIMNOW_PROJECTION_BOOK_TIME_INVALID")
    return samples


def pending_samples(previous, samples):
    if not samples:
        raise ReadbackError("SIMNOW_PROJECTION_BOOK_EMPTY")
    if previous is None:
        return [body for _, body in samples]
    cutoff = previous["observed_at"]
    if cutoff >= samples[0][0] and not any(
        at == cutoff and body == previous["facts"] for at, body in samples
    ):
        raise ReadbackError("SIMNOW_PROJECTION_DESTINATION_DIVERGED")
    return [body for at, body in samples if at > cutoff]


def sync(writer, samples, *, follow, first, now):
    with writer.connection.transaction():
        previous = writer.connection.execute(
            """SELECT observed_at,facts FROM guiyi_simulation.readbacks
               WHERE alias=%s ORDER BY observed_at DESC LIMIT 1""",
            (writer.alias,),
        ).fetchone()
        pending = pending_samples(previous, samples)
        if pending:
            writer.publish(*pending)
        if (not pending and first) or (
            pending and (not follow or now - samples[-1][0] > MAX_READ_AGE)
        ):
            writer.status("STOPPED")
        return len(pending)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--writer-dsn-file", type=Path, required=True)
    parser.add_argument("--follow", action="store_true")
    args = parser.parse_args()
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    root = runtime_directory()
    try:
        config = read_config(root / "simulation-center-local" / "observer.json")
        if config.alias != "simnow-first" or config.deployment is not None:
            raise ReadbackError("SIMNOW_PROJECTION_ACCOUNT_MISMATCH")
        key = _digest(config.account_id)
        book = root / "simnow-jm-shared-pilot" / "jm-shared-simnow.sqlite3"
        reader = profile(root / PROFILE)[0][READER]
        dsn = read_private_settings_content(args.writer_dsn_file).decode().strip()
        preflight_writer(dsn, reader, config)
        with Writer.claim(dsn, config, registered_only=True) as writer:
            first = True
            while True:
                samples = local_samples(book, key)
                count = sync(
                    writer,
                    samples,
                    follow=args.follow,
                    first=first,
                    now=datetime.now(UTC),
                )
                first = False
                if count or not args.follow:
                    print(
                        f"SIMNOW_PILOT_PROJECTED {count} {samples[-1][0].isoformat()}",
                        flush=True,
                    )
                if not args.follow or stop.wait(10):
                    break
            if args.follow:
                writer.status("STOPPED")
    except ReadbackError as exc:
        parser.exit(1, f"{exc}\n")
    except (KeyError, OSError, ValueError, psycopg.Error, sqlite3.Error):
        parser.exit(1, "SIMNOW_PILOT_PROJECTION_UNAVAILABLE\n")


if __name__ == "__main__":
    main()
