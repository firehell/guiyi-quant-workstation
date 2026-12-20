"""Read existing committed reference results and matching chart evidence."""

from __future__ import annotations

from datetime import UTC, date, datetime
import json
from pathlib import Path
import re

from app.db.readonly import readonly_transaction
from app.market_data.after_market_history import _bytes
from app.reference_trading.historical_refresh import canonical_newow_history_identity
from app.reference_trading.recording_scope import FREQUENCIES, STRATEGIES


_CONSUMED = "newow-reference-consumed"


def _acknowledged_routes(sandbox: Path, identity: str) -> tuple[str, ...]:
    try:
        existing = json.loads(_bytes(sandbox / _CONSUMED / f"{identity}.json"))
    except FileNotFoundError:
        return ()
    routes = existing.get("routes") if isinstance(existing, dict) else None
    if (not isinstance(routes, list) or not routes
            or any(not isinstance(key, str) or re.fullmatch(r"reference-stream:[0-9a-f]{64}", key) is None
                   for key in routes)
            or routes != sorted(set(routes)) or existing.get("receipt") != identity):
        raise ValueError("MARKET_REFERENCE_ACK_INVALID")
    return tuple(routes)


def latest_reference(product: str, strategy: str, frequency: str, *, session_factory) -> dict | None:
    """Select the existing committed calculation and expose its exact read window."""
    from sqlalchemy import and_, func, select

    from app.market_data.product_retirement import assert_not_retired
    from app.reference_trading.models import ReferenceBatch, ReferenceRevision, ReferenceStream

    assert_not_retired(product)
    if re.fullmatch(r"[a-z]{1,8}", product) is None or strategy not in STRATEGIES or frequency not in FREQUENCIES:
        raise ValueError("MARKET_REFERENCE_SCOPE_INVALID")
    identity = canonical_newow_history_identity(product, strategy, frequency)
    with session_factory() as session, readonly_transaction(session, timeout_seconds=15):
        row = session.execute(select(
            ReferenceBatch.revision_id, ReferenceBatch.seq,
            ReferenceBatch.computed_through, ReferenceBatch.processed_at,
            ReferenceBatch.dependency_manifest["query_since"].as_string(),
            func.coalesce(
                ReferenceBatch.source_evidence["page_material_v1"]["binding"]["result_trading_day"].as_string(),
                ReferenceBatch.dependency_manifest["query_through"].as_string(),
            ),
        ).select_from(ReferenceStream).join(ReferenceRevision, and_(
            ReferenceRevision.stream_id == ReferenceStream.stream_id,
            ReferenceRevision.revision_id == ReferenceStream.active_revision_id,
        )).join(ReferenceBatch, and_(
            ReferenceBatch.batch_id == ReferenceRevision.checkpoint_batch_id,
            ReferenceBatch.stream_id == ReferenceStream.stream_id,
            ReferenceBatch.revision_id == ReferenceRevision.revision_id,
            ReferenceBatch.seq == ReferenceRevision.last_seq,
            ReferenceBatch.seq == ReferenceStream.latest_seq,
        )).where(
            ReferenceStream.stream_id == identity.stream_id,
            ReferenceRevision.status == "active",
            ReferenceBatch.kind == "calculation",
            ReferenceBatch.outcome == "committed",
        )).one_or_none()
    if row is None:
        return None
    revision, sequence, cutoff, processed, since, through = row
    if (cutoff is None or processed is None or not isinstance(since, str)
            or not isinstance(through, str) or date.fromisoformat(since) > date.fromisoformat(through)):
        raise ValueError("MARKET_REFERENCE_RESULT_INVALID")
    # SQLite strips timezone information from test rows. Canonical endpoints are UTC.
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=UTC)
    if processed.tzinfo is None:
        processed = processed.replace(tzinfo=UTC)
    return {
        "stream_id": identity.stream_id, "revision_id": revision, "seq": sequence,
        "since": since, "through": through, "cutoff": cutoff, "computed_at": processed,
    }


def latest_formal_reference(
    product: str, strategy: str, frequency: str, *, session_factory, develop: bool = False,
) -> dict | None:
    """Expose the Market result only after the exact formal receipt was acknowledged."""
    from app.market_data.market_archive import current_retained_receipt, current_scope_receipt, formal_archive_root
    from app.market_data.operational_universe import load_operational_products
    from app.market_data.product_retirement import assert_not_retired

    assert_not_retired(product)
    root = formal_archive_root()
    receipt = current_retained_receipt(root, now=datetime.now(UTC))
    if receipt is None and not develop:
        return None
    products = set(load_operational_products())
    receipt_products = set(receipt.revisions) if receipt is not None else set()
    if not (develop and receipt_products < products):
        receipt = current_scope_receipt(receipt, products)
    if product not in products:
        return None
    routes = _acknowledged_routes(root, receipt.identity) if receipt is not None and receipt_products == products else ()
    if not routes and not develop:
        return None
    result = latest_reference(product, strategy, frequency, session_factory=session_factory)
    if result is None:
        return None
    if receipt is not None and result["stream_id"] in routes and result["cutoff"] <= receipt.finished_at:
        return {**result, "receipt": receipt.identity}
    if develop:
        return {**result, "source_kind": "develop_saved_reference"}
    return None


def present_saved_chart(
    reader, stream_id: str, *, since: date, through: date, cutoff: datetime,
    snapshot: str, bar_from: datetime, bar_through: datetime,
    include_closed_trades: bool = True,
) -> dict:
    """Relate stored actions and hints to a matching persisted, hashed chart frame."""
    stored = reader.presentation_facts(
        stream_id, since=since, through=through, cutoff=cutoff, snapshot_token=snapshot,
        bar_from=bar_from, bar_through=bar_through, kinds=("indicator", "action", "hint"),
        max_points=8_000,
    )
    frames = []
    indexed = {}
    for point in stored["indicator"]:
        row = point["value"]
        source_hash = row.get("source_bar_sha256")
        if (row.get("version") != "newow_bar_state_v1" or not isinstance(source_hash, str)
                or re.fullmatch(r"[a-f0-9]{64}", source_hash) is None
                or not isinstance(row.get("physical_contract"), str)
                or not isinstance(row.get("main_values"), dict)):
            continue
        frame = {
            **row, "trading_day": point["trading_day"], "formula_versions": point["formula_versions"],
            "actions": [], "hints": [],
        }
        frames.append(frame)
        for key, target in (("action_ids", "actions"), ("hint_ids", "hints")):
            for identifier in row.get(key, ()):
                identity = (target, point["trading_day"], row["bar_end"], identifier)
                # Ambiguous matches carry no display authority.
                indexed[identity] = None if identity in indexed else frame

    for key, destination in (("action", "actions"), ("hint", "hints")):
        for point in stored[key]:
            value = point["value"]
            identifier = (value.get("signal_id") or value.get("source_signal_id")
                          if key == "action" else value.get("hint_id"))
            target = indexed.get((destination, point["trading_day"], value["bar_end"], identifier))
            if target is not None and all(value.get(field, target.get(field)) == target.get(field)
                                          for field in ("physical_contract", "segment_id", "calculation_segment_id")):
                target[destination].append(value)
    exit_ids = {action.get("signal_id") for frame in frames for action in frame["actions"]
                if include_closed_trades and action.get("kind") == "CLEAR" and isinstance(action.get("signal_id"), str)}
    closed_trades = reader.closed_trades_for_chart(
        stream_id, since=since, through=through, cutoff=cutoff, snapshot_token=snapshot, exit_ids=sorted(exit_ids),
    ) if exit_ids else []
    return {"snapshot": snapshot, "frames": frames, "closed_trades": closed_trades,
            "main_status": "saved" if frames else "not_materialized",
            "auxiliary_status": "not_materialized",
            "explanation_status": "not_materialized",
            "comparator_status": "not_materialized"}


def saved_trade_endpoint(
    reader, stream_id, *, snapshot, through, cutoff, trade_id, leg, since=None, cursor=None, expected_product=None,
):
    """Resolve an endpoint from the same bounded trade page as Strategy Center."""
    from decimal import Decimal
    from app.reference_trading.query import QueryConflict

    if since is None and cursor is not None:
        raise QueryConflict("CURSOR_CONFLICT")
    page = reader.trades(stream_id, since=since or through, through=through, cutoff=cutoff,
                         snapshot_token=snapshot, limit=8 if since is None else 30, cursor=cursor,
                         expected_product=expected_product)
    stream = page["stream"]
    if (expected_product is not None and stream["product"] != expected_product
            or stream["recording_mode"] != "historical_replay"
            or not stream["strategy_code"].replace("-", "_").startswith("newow_")):
        raise QueryConflict("REFERENCE_TRADE_ENDPOINT_UNAVAILABLE")
    trades = [row for row in page["items"] if row["reference_trade_id"] == trade_id]
    if len(trades) != 1 or leg not in ("entry", "exit"):
        raise QueryConflict("REFERENCE_TRADE_ENDPOINT_UNAVAILABLE")
    row = trades[0]
    if row["status"] not in {"OPEN", "CLOSED"} or (leg == "exit" and row["status"] != "CLOSED"):
        raise QueryConflict("REFERENCE_TRADE_ENDPOINT_UNAVAILABLE")
    end = datetime.fromisoformat(row[f"{leg}_bar_end"])
    day = date.fromisoformat(row[f"{leg}_trading_day"])
    action_id = row[f"{leg}_action_id"]
    price = row[f"{leg}_reference_price"]
    chart = present_saved_chart(reader, stream_id, since=day, through=day, cutoff=cutoff,
                                snapshot=snapshot, bar_from=end, bar_through=end, include_closed_trades=False)
    matches = [frame for frame in chart["frames"]
               if datetime.fromisoformat(frame["bar_end"]) == end
               and str(frame["trading_day"]) == day.isoformat()
               and frame["physical_contract"] == row["physical_contract"]
               and frame["product"] == stream["product"] and frame["frequency"] == stream["frequency"]
               and frame["formula_versions"] == stream["formula_versions"]
               and frame["calculation_segment_id"] == row["calculation_segment_id"]
               and frame.get("segment_id") == row["owner_segment_id"]
               for action in frame["actions"]
               if (action.get("signal_id") or action.get("source_signal_id")) == action_id
               and action["kind"] == ("BUILD" if leg == "entry" else "CLEAR")
               and action.get("reference_price") is not None
               and Decimal(str(action["reference_price"])) == Decimal(str(price))]
    if len(matches) != 1:
        raise QueryConflict("REFERENCE_TRADE_FRAME_UNVERIFIED")
    return {"trade_id": trade_id, "leg": leg, "action_id": action_id, "bar_end": end,
            "trading_day": day, "contract": row["physical_contract"], "product": stream["product"],
            "frequency": stream["frequency"], "reference_price": price,
            "segment_id": row["calculation_segment_id"], "revision_id": page["revision_id"],
            "seq": page["seq"], "source_bar_sha256": matches[0]["source_bar_sha256"]}
