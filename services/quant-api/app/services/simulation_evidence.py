"""Verify exact committed evidence behind the simulation read routes."""
from collections import Counter
from datetime import datetime

from app.simulation_center.readback import ReadbackError
from app.simulation_center.store import SOURCE, connect
from app.subing_model.store import ZERO, digest


def verify_journal(run_id, rows, sequence, tail_hash):
    previous = ZERO
    seen = set()
    for expected, row in enumerate(rows, 1):
        event_id = row["event_id"]
        if (row["sequence"] != expected or row["previous_hash"] != previous
                or event_id in seen or row["input_hash"] != digest(row["payload"])):
            raise ValueError("MODEL_JOURNAL_INVALID")
        previous = digest(dict(run_id=run_id, sequence=expected, event_id=event_id,
                               input_hash=row["input_hash"], previous_hash=previous))
        if previous != row["event_hash"]:
            raise ValueError("MODEL_JOURNAL_INVALID")
        seen.add(event_id)
    if len(seen) != sequence or previous != tail_hash:
        raise ValueError("MODEL_TAIL_INVALID")


def read_sample(dsn: str, alias: str, observed_at: datetime):
    """Only expose facts from the requested committed native query round."""
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        row = conn.execute("""
            SELECT facts FROM guiyi_simulation.readbacks WHERE alias=%s AND observed_at=%s
        """, (alias, observed_at)).fetchone()
    if row is None:
        raise LookupError("SIMULATION_SAMPLE_NOT_FOUND")
    return _verified_sample(alias, observed_at, row["facts"])


def read_fill_sample(dsn: str, alias: str, native_id: str):
    """Resolve a committed fill to the earliest retained cabinet readback containing it."""
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        row = conn.execute("""
            SELECT sample.observed_at, sample.facts
            FROM guiyi_simulation.fills AS fill
            JOIN guiyi_simulation.readbacks AS sample ON sample.alias = fill.alias
            WHERE fill.alias = %s AND fill.native_id = %s
              AND sample.facts->>'trading_day' = %s
              AND EXISTS (SELECT 1 FROM jsonb_array_elements(sample.facts->'fills') AS captured(value)
                          WHERE captured.value = fill.facts)
            ORDER BY sample.observed_at LIMIT 1
        """, (alias, native_id, native_id.split(":", 1)[0])).fetchone()
    if row is None:
        raise LookupError("SIMULATION_SAMPLE_NOT_FOUND")
    return _verified_sample(alias, row["observed_at"], row["facts"])


def _verified_sample(alias: str, observed_at: datetime, sample: dict):
    if (datetime.fromisoformat(sample["observed_at"]) != observed_at
            or not isinstance(sample.get("account"), dict) or "equity" not in sample["account"]
            or not all(isinstance(sample.get(k), list) for k in ("orders", "fills", "positions"))
            or type(sample.get("generation")) is not int):
        raise ReadbackError("SIMULATION_SAMPLE_UNVERIFIED")
    orders = {row["id"]: row for row in sample["orders"]}
    fill_ids = set()
    quantities = Counter()
    for fill in sample["fills"]:
        order = orders.get(fill["order_id"])
        if (order is None or fill["id"] in fill_ids or type(fill["quantity"]) is not int
                or fill["quantity"] <= 0 or any(order[k] != fill[k] for k in ("contract", "direction", "offset"))):
            raise ReadbackError("SIMULATION_FILL_LINK_UNVERIFIED")
        fill_ids.add(fill["id"])
        quantities[order["id"]] += fill["quantity"]
    if len(orders) != len(sample["orders"]) or any(o["filled"] != quantities[o["id"]] for o in orders.values()):
        raise ReadbackError("SIMULATION_FILL_LINK_UNVERIFIED")
    return {"source": SOURCE, "alias": alias, "sample": sample}
