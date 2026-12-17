"""Durable trigger → close → comparison phases in the Backtest Center's native store."""

from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field, StrictBool

from .codec import digest, encode
from .errors import BacktestError
from .luyao_blind import BlindInput, _checked_json, _check_unseen, _preview_reader
from .native_products import backtest_product_retired

Stage = Literal["trigger", "close"]
Level = Annotated[Decimal, Field(gt=0, max_digits=40)]
PAIRED_ENROLLMENT_DESIGN = "luyao_trigger_close_202508_v3"
ANCHOR_ENROLLMENT_DESIGN = "luyao_anchor_all_202511_v2"
TABLE = """CREATE TABLE IF NOT EXISTS bt_luyao_pairs (
    study_id TEXT PRIMARY KEY, design TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL,
    windows TEXT NOT NULL, audit TEXT NOT NULL, selection_digest TEXT NOT NULL,
    market_digest TEXT NOT NULL,
    trigger_packets TEXT NOT NULL, trigger_digest TEXT NOT NULL,
    close_packets TEXT, close_digest TEXT, result TEXT, result_digest TEXT, revealed_at TEXT)"""
REVIEWS = """CREATE TABLE IF NOT EXISTS bt_luyao_pair_reviews (
    study_id TEXT NOT NULL REFERENCES bt_luyao_pairs(study_id),
    stage TEXT NOT NULL CHECK(stage IN ('trigger','close')),
    reviewer TEXT NOT NULL CHECK(reviewer IN ('A','B')),
    locked_at TEXT NOT NULL, labels TEXT NOT NULL, label_digest TEXT NOT NULL,
    PRIMARY KEY(study_id,stage,reviewer))"""


class PairLabel(BlindInput):
    case_id: str = Field(pattern=r"^[A-Z][0-9]{2}$")
    direction: Literal["LONG", "SHORT", "NEUTRAL"]
    take: StrictBool
    anchor: Level | None
    pressure: Level | None
    invalidation: Level | None
    structure_ok: StrictBool | None
    trigger_valid: StrictBool | None
    reason: str = Field(min_length=1, max_length=500)


class PairSheet(BlindInput):
    prefix_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    labels: list[PairLabel] = Field(min_length=1, max_length=64)


def _source():
    from . import luyao_pair_market

    return luyao_pair_market


def _fingerprint(source, design):
    from guiyi_quant import luyao_strategy
    from app.backtest_center import luyao_intraday
    from . import luyao_pair_stats, luyao_blind_market

    extra = ()
    if design in {getattr(source, "ANCHOR_DESIGN", None), ANCHOR_ENROLLMENT_DESIGN}:
        from . import luyao_near_obstacle

        extra = (luyao_near_obstacle,)
    return digest(
        [
            sha256(Path(module.__file__).read_bytes()).hexdigest()
            for module in (
                source,
                luyao_pair_stats,
                luyao_blind_market,
                luyao_strategy,
                luyao_intraday,
                *extra,
            )
        ]
    )


def _exists(db):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='bt_luyao_pairs' AND type='table'"
    ).fetchone()


def _row(db, study_id):
    row = (
        db.execute(
            "SELECT * FROM bt_luyao_pairs WHERE study_id=?", (study_id,)
        ).fetchone()
        if _exists(db)
        else None
    )
    if row is None:
        raise BacktestError("BLIND_STUDY_NOT_FOUND")
    return row


def _now():
    return datetime.now(UTC).isoformat()


def _packets(row, stage):
    if row[stage + "_packets"] is None:
        raise BacktestError("PAIR_CLOSE_LOCKED")
    return _checked_json(row[stage + "_packets"], row[stage + "_digest"])


def _selection(row):
    windows, audit = json.loads(row["windows"]), json.loads(row["audit"])
    if digest([windows, audit]) != row["selection_digest"]:
        raise BacktestError("BLIND_ARCHIVE_DIGEST_MISMATCH")
    return windows, audit


def _review_rows(db, study_id):
    return db.execute(
        "SELECT * FROM bt_luyao_pair_reviews WHERE study_id=? ORDER BY stage, reviewer",
        (study_id,),
    ).fetchall()


def _labels(reviews):
    labels = {"trigger": {}, "close": {}}
    for r in reviews:
        labels[r["stage"]][r["reviewer"]] = _checked_json(
            r["labels"], r["label_digest"]
        )
    return labels


def _cases(row):
    windows, _ = _selection(row)
    return [
        dict(**w, trigger=t, close=c)
        for w, t, c in zip(
            windows, _packets(row, "trigger"), _packets(row, "close"), strict=True
        )
    ]


def _view(db, row, detail=True):
    reviews = _review_rows(db, row["study_id"])
    locks = {"trigger": {}, "close": {}}
    for r in reviews:
        locks[r["stage"]][r["reviewer"]] = r["locked_at"]
    status = (
        "REVEALED"
        if row["result"] is not None
        else "CLOSE"
        if row["close_packets"]
        else "CLOSE_PENDING"
        if len(locks["trigger"]) == 2
        else "TRIGGER"
    )
    result = dict(
        study_id=row["study_id"],
        status=status,
        locks=locks,
        created_at=row["created_at"],
        case_count=len(json.loads(row["windows"])),
        revealed_at=row["revealed_at"],
    )
    if detail:
        stage = "trigger" if status == "TRIGGER" else "close"
        result.update(
            packets=_packets(row, stage) if status != "CLOSE_PENDING" else [],
            prefix_digest=row[stage + "_digest"],
            cases=None,
            result=None,
            labels=None,
            sampling_audit=None,
        )
        if status == "REVEALED":
            result.update(
                cases=_cases(row),
                labels=_labels(reviews),
                sampling_audit=_selection(row)[1],
                result=_checked_json(row["result"], row["result_digest"]),
                result_digest=row["result_digest"],
            )
    return result


def read(store, study_id):
    with store.connection() as db:
        return _view(db, _row(db, study_id))


def listing(store):
    with store.connection() as db:
        rows = (
            db.execute("SELECT * FROM bt_luyao_pairs ORDER BY created_at DESC")
            if _exists(db)
            else ()
        )
        items = [_view(db, row, False) for row in rows]
        return {"items": items, "total": len(items)}


def _prior(db, design):
    if _exists(db):
        row = db.execute(
            "SELECT * FROM bt_luyao_pairs WHERE design=?", (design,)
        ).fetchone()
        if row:
            return _view(db, row)


def _align(windows, packets):
    ids = [w["case_id"] for w in windows]
    if not ids or len(set(ids)) != len(ids) or ids != [p["case_id"] for p in packets]:
        raise BacktestError("PAIR_CASE_MISMATCH")
    if any(
        (w["route"], w["direction"]) != (p["route"], p["direction"])
        for w, p in zip(windows, packets)
    ):
        raise BacktestError("PAIR_ROUTE_MISMATCH")


def create(store, design="paired"):
    source = _source()
    anchored = design == "anchor_pressure"
    design_key = ANCHOR_ENROLLMENT_DESIGN if anchored else PAIRED_ENROLLMENT_DESIGN
    with store.connection() as db:
        if existing := _prior(db, design_key):
            return existing
    version = _fingerprint(source, design_key)
    windows, packets, audit = (
        source.select_anchors if anchored else source.select_pairs
    )(store)
    if _fingerprint(source, design_key) != version:
        raise BacktestError("BLIND_PROTOCOL_CHANGED")
    # Enrollment revisions own candidate scope. Packet interpretation retains its recorded design.
    audit = {**audit, "design": design_key}
    if "products_by_route" in audit:
        audit["products_by_route"] = {
            route: [product for product in products if not backtest_product_retired(product)]
            for route, products in audit["products_by_route"].items()
        }
    if "products" in audit:
        audit["products"] = [product for product in audit["products"] if not backtest_product_retired(product)]
    _align(windows, packets)
    study_id = uuid4().hex
    with store.connection(write=True) as db:
        db.execute(TABLE)
        db.execute(REVIEWS)
        if existing := _prior(db, design_key):
            return existing
        with _preview_reader(store) as preview:
            _check_unseen(db, windows, preview)
        db.execute(
            """INSERT INTO bt_luyao_pairs(study_id,design,created_at,windows,audit,selection_digest,
            market_digest,trigger_packets,trigger_digest) VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                study_id,
                design_key,
                _now(),
                encode(windows),
                encode(audit),
                digest([windows, audit]),
                version,
                encode(packets),
                digest(packets),
            ),
        )
        return _view(db, _row(db, study_id))


def open_close(store, study_id):
    with store.connection() as db:
        row = _row(db, study_id)
        if row["close_packets"]:
            return _view(db, row)
        if len([r for r in _review_rows(db, study_id) if r["stage"] == "trigger"]) != 2:
            raise BacktestError("PAIR_CLOSE_LOCKED")
        windows, _ = _selection(row)
        trigger = _packets(row, "trigger")
    source = _source()
    if _fingerprint(source, row["design"]) != row["market_digest"]:
        raise BacktestError("BLIND_PROTOCOL_CHANGED")
    packets = source.close_packets(windows, trigger)
    _align(windows, packets)
    for packet, first in zip(packets, trigger, strict=True):
        # Preserve the exact original trigger's chart index for the second judgment.
        key = "bars" if first["route"] == "ANCHOR" else "minute_bars"
        if (
            not first[key]
            or packet[key][: len(first[key])] != first[key]
            or packet["daily"] != first["daily"]
        ):
            raise BacktestError("PAIR_TRIGGER_PREFIX_CHANGED")
        packet["paired_trigger_i"] = first[key][-1]["i"]
    fingerprint = digest(packets)
    with store.connection(write=True) as db:
        row = _row(db, study_id)
        if row["close_digest"] is not None and row["close_digest"] != fingerprint:
            raise BacktestError("PAIR_CLOSE_SOURCE_CHANGED")
        db.execute(
            "UPDATE bt_luyao_pairs SET close_packets=?,close_digest=? WHERE study_id=? AND close_digest IS NULL",
            (encode(packets), fingerprint, study_id),
        )
        return _view(db, _row(db, study_id))


def _validate_take(label, packet):
    if not label["take"]:
        return
    side = label["direction"]
    if (
        side != packet["direction"]
        or not label["structure_ok"]
        or not label["trigger_valid"]
        or (packet["route"] == "ANCHOR" and label["anchor"] is None)
    ):
        raise BacktestError("PAIR_ENTRY_SETUP_MISSING")
    from .luyao_pair_stats import _measurement

    checks = _measurement(packet, label, side)["checks"]
    if not all(v is True for v in checks.values()):
        raise BacktestError("PAIR_ENTRY_RISK_OR_LIQUIDITY")


def lock(store, study_id, stage, reviewer, sheet):
    labels = sorted(
        [l.model_dump(mode="json") for l in sheet.labels], key=lambda x: x["case_id"]
    )
    with store.connection(write=True) as db:
        row = _row(db, study_id)
        packets = _packets(row, stage)
        if row[stage + "_digest"] != sheet.prefix_digest:
            raise BacktestError("BLIND_PREFIX_MISMATCH")
        if [x["case_id"] for x in labels] != sorted(p["case_id"] for p in packets):
            raise BacktestError("BLIND_ALL_CASES_REQUIRED")
        by_id = {p["case_id"]: p for p in packets}
        for label in labels:
            _validate_take(label, by_id[label["case_id"]])
        prior = db.execute(
            "SELECT label_digest FROM bt_luyao_pair_reviews WHERE study_id=? AND stage=? AND reviewer=?",
            (study_id, stage, reviewer),
        ).fetchone()
        fingerprint = digest(labels)
        if prior:
            if prior["label_digest"] != fingerprint:
                raise BacktestError("BLIND_REVIEW_LOCKED")
        else:
            db.execute(
                "INSERT INTO bt_luyao_pair_reviews VALUES (?,?,?,?,?,?)",
                (study_id, stage, reviewer, _now(), encode(labels), fingerprint),
            )
        reviews = _review_rows(db, study_id)
        if stage == "close" and len(reviews) == 4 and row["result"] is None:
            from .luyao_pair_stats import summarize_pairs

            sealed = _labels(reviews)
            if _fingerprint(_source(), row["design"]) != row["market_digest"]:
                raise BacktestError("BLIND_PROTOCOL_CHANGED")
            result = summarize_pairs(_cases(row), sealed["trigger"], sealed["close"])
            db.execute(
                "UPDATE bt_luyao_pairs SET result=?,result_digest=?,revealed_at=? WHERE study_id=?",
                (encode(result), digest(result), _now(), study_id),
            )
        view = _view(db, _row(db, study_id))
    # The second trigger sheet must already be committed before the first close read.
    return open_close(store, study_id) if view["status"] == "CLOSE_PENDING" else view
