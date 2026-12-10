"""Read original actions and verify their stored chart input identities."""
from datetime import date, datetime

from app.market_data.newow.market_reference_after_close import present_saved_chart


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
