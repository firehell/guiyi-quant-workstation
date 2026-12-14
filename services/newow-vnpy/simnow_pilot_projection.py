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
from psycopg.types.json import Jsonb

from subing_simnow import HTDY, SUBING, PilotError, reconcile

from app.api.workstation_settings import PROFILE, READER, profile
from app.private_settings import read_private_settings_content
from app.runtime_handover import runtime_directory
from app.simulation_center.config import read_config
from app.simulation_center.readback import ReadbackError
from app.simulation_center.store import MAX_READ_AGE, Writer, preflight_writer
from guiyi_quant.subing_decision import _digest


def local_book(path, account_key):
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
        db.execute("PRAGMA query_only=ON")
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
        claims = {}
        resolutions = {}
        unsent = set()
        for kind, raw, key in db.execute(
            "SELECT kind,payload,identity FROM events WHERE kind IN ('claim','resolution','halt') ORDER BY sequence"
        ):
            row = json.loads(raw)
            if kind == "claim":
                if key != "claim:" + row["decision_id"] or row["native_id"] in claims:
                    raise ReadbackError("SIMNOW_PROJECTION_CLAIM_CONFLICT")
                claims[row["native_id"]] = row
            elif row.get("unsent"):
                unsent.add(key.removeprefix("resolution:"))
            elif row.get("fill"):
                resolutions[key.split(":", 1)[1]] = row["fill"]
        claims = {k: v for k, v in claims.items() if v["decision_id"] not in unsent}
        checkpoint = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pilot_checkpoint'").fetchone():
            row = db.execute("SELECT payload FROM pilot_checkpoint WHERE slot=1").fetchone()
            checkpoint = json.loads(row[0]) if row else None
    if any(
        at.utcoffset() is None or datetime.fromisoformat(body["observed_at"]) != at
        for at, body in samples
    ) or any(later[0] <= earlier[0] for earlier, later in zip(samples, samples[1:])):
        raise ReadbackError("SIMNOW_PROJECTION_BOOK_TIME_INVALID")
    return samples, evidence_rows(samples, claims, resolutions, checkpoint)


def evidence_rows(samples, claims, resolutions, checkpoint):
    """Attach only evidence proven by the same cabinet round. Never infer old owners."""
    rows = []
    seen = set()
    for at, sample in samples:
        if checkpoint and checkpoint["observed_at"] == sample["observed_at"]:
            rows.append(("checkpoint", at.isoformat(), sample, checkpoint))
        for order in sample["orders"]:
            native = order["id"]
            action = claims.get(native)
            if not action or not action.get("attribution"):
                continue
            trace = action["attribution"]
            if (trace.get("schema") != 1 or trace["strategy"] not in {SUBING, HTDY}
                    or trace["strategy"] != action["strategy"]
                    or not native.startswith(sample["trading_day"] + ":DCE:")
                    or datetime.fromisoformat(action["claimed_at"]) > at):
                continue
            detail = dict(trace, decision_id=action["decision_id"], order_id=native,
                          claimed_at=action["claimed_at"], contract=action["contract"])
            try:
                outcome = reconcile(sample, action, {})
            except PilotError:
                # A partial/cancelled or conflicting order stops the execution host.
                # The cabinet record must remain visible even without attribution.
                continue
            if native not in seen:
                rows.append(("order", native, sample, detail))
                seen.add(native)
            if not outcome or action["decision_id"] not in resolutions:
                continue
            if resolutions[action["decision_id"]] != outcome:
                continue
            for fill in outcome.get("native_fills", [outcome]):
                if fill["id"] not in seen:
                    rows.append(("fill", fill["id"], sample, detail))
                    seen.add(fill["id"])
    return rows


def publish_evidence(writer, rows):
    for kind, identity, sample, facts in rows:
        args = (writer.alias, kind, identity)
        existing = writer.connection.execute(
            """SELECT facts FROM guiyi_simulation.pilot_evidence
               WHERE alias=%s AND kind=%s AND identity=%s""", args
        ).fetchone()
        if existing:
            if existing["facts"] != facts:
                raise ReadbackError("SIMNOW_PROJECTION_EVIDENCE_CONFLICT")
            continue
        inserted = writer.connection.execute(
            """INSERT INTO guiyi_simulation.pilot_evidence(alias,kind,identity,observed_at,facts)
               SELECT alias,%s,%s,observed_at,%s FROM guiyi_simulation.readbacks
               WHERE alias=%s AND observed_at=%s AND facts=%s""",
            (kind, identity, Jsonb(facts), writer.alias, sample["observed_at"], Jsonb(sample)),
        )
        if inserted.rowcount != 1:
            raise ReadbackError("SIMNOW_PROJECTION_SAMPLE_CONFLICT")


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


def sync(writer, samples, *, follow, first, now, evidence=()):
    with writer.connection.transaction():
        previous = writer.connection.execute(
            """SELECT observed_at,facts FROM guiyi_simulation.readbacks
               WHERE alias=%s ORDER BY observed_at DESC LIMIT 1""",
            (writer.alias,),
        ).fetchone()
        pending = pending_samples(previous, samples)
        if pending:
            writer.publish(*pending)
        publish_evidence(writer, evidence)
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
        preflight_writer(dsn, reader, config, pilot=True)
        with Writer.claim(dsn, config, registered_only=True) as writer:
            first = True
            while True:
                samples, evidence = local_book(book, key)
                count = sync(
                    writer,
                    samples,
                    evidence=evidence,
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
