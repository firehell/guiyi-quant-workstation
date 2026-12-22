"""Read-only account projections and user-authored review material."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .contracts import OPENING_ACTIONS, PAPER_SOURCES
from .sources import account_days
from .store import REVIEWED, JournalError, encode, period_end


def summarize_fills(rows, source):
    if not rows:
        return {"status": "OBSERVED_EMPTY", "fills": 0, "net": None}
    fees = [row.get("fee") for row in rows]
    # FOUR644 fee already includes slippage. Without a native gross amount even
    # an opening leg cannot establish a journal P&L.
    gross = [0 if source == "SUBING_PAPER" and row.get("action") in OPENING_ACTIONS
             else row.get("gross_realized") for row in rows]
    if source == "SIMNOW" or any(value is None for value in (*fees, *gross)):
        return {"status": "PNL_UNAVAILABLE", "fills": len(rows), "net": None}
    try:
        net = sum(map(Decimal, gross), Decimal(0)) - sum(map(Decimal, fees), Decimal(0))
        if not net.is_finite():
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError):
        return {"status": "PNL_UNAVAILABLE", "fills": len(rows), "net": None}
    return {"status": "AVAILABLE", "fills": len(rows), "net": format(net, "f")}


def read_calendar(store, month, source, scope):
    end = period_end("month", month)
    scope, scopes, days, status = account_days(source, month.isoformat(), end.isoformat(), scope, calendar=True)
    counts = store.many(f"""
        SELECT DISTINCT activity.day, c.id, c.closed, {REVIEWED} AS reviewed
        FROM trade_journal_cases c
        JOIN LATERAL (
            SELECT c.trading_day AS day
            UNION
            SELECT trading_day FROM trade_journal_events
            WHERE case_id=c.id AND removed_at IS NULL AND kind <> 'COMPARISON'
        ) activity ON activity.day BETWEEN :start AND :end
        WHERE EXISTS (
            SELECT 1 FROM trade_journal_events
            WHERE case_id=c.id AND removed_at IS NULL AND kind='FILL'
                AND source=:source AND scope=:scope
        )
        ORDER BY activity.day, c.id
    """, start=month, end=end, source=source, scope=scope)

    return {"scope": scope, "scopes": scopes, "status": status,
            "days": {day: summarize_fills(rows, source) for day, rows in days.items()},
            "cases": counts, "latest_day": max(days, default=None)}


def list_library(store):
    return {
        "entries": store.many("""
            SELECT id, version, content, case_id, observation_id FROM trade_journal_library
            ORDER BY updated_at DESC, id
        """),
        "tags": store.many("""
            SELECT known.tag, coalesce(p.label, known.tag) AS label, coalesce(p.disabled, false) AS disabled
            FROM (
                SELECT DISTINCT unnest(tags) AS tag FROM trade_journal_cases
                UNION SELECT tag FROM trade_journal_tag_preferences
            ) known LEFT JOIN trade_journal_tag_preferences p USING (tag)
            ORDER BY label, known.tag
        """),
    }


def save_entry(store, entry_id, entry):
    if entry.case_id:
        store.case(entry.case_id)
    if entry.observation_id and not store.one(
        "SELECT id FROM trade_journal_observations WHERE id=:id", id=entry.observation_id
    ):
        raise JournalError("JOURNAL_OBSERVATION_NOT_FOUND", 404)
    params = dict(id=entry_id, content=encode(entry.model_dump(exclude={"expected_version", "case_id", "observation_id"})),
                  case=entry.case_id, obs=entry.observation_id)
    if entry.expected_version == 0:
        row = store.one("""
            INSERT INTO trade_journal_library (id, version, content, case_id, observation_id)
            VALUES (:id, 1, cast(:content AS jsonb), :case, :obs) ON CONFLICT DO NOTHING
            RETURNING id, version
        """, **params)
    else:
        row = store.one("""
            UPDATE trade_journal_library SET version=version+1, content=cast(:content AS jsonb),
                case_id=:case, observation_id=:obs, updated_at=clock_timestamp()
            WHERE id=:id AND version=:version RETURNING id, version
        """, **params, version=entry.expected_version)
    if row is None:
        raise JournalError("JOURNAL_LIBRARY_VERSION_CONFLICT")
    return row


def save_tag(store, preference):
    return store.one("""
        INSERT INTO trade_journal_tag_preferences (tag, label, disabled)
        VALUES (:tag, :label, :disabled)
        ON CONFLICT (tag) DO UPDATE SET label=excluded.label, disabled=excluded.disabled
        RETURNING tag, label, disabled
    """, **preference.model_dump())


def _same_fill(link, item):
    return (item["trading_day"] == link["trading_day"].isoformat()
            and item["contract"] == link["contract"]
            and item["direction"] == link["direction"]
            and datetime.fromisoformat(item["occurred_at"]) == link["occurred_at"])


def _inbox(store, day, source, scope, product=None):
    start, end = (day, day) if day else (date.min, date.max)
    scope, scopes, days, status = account_days(source, start.isoformat(), end.isoformat(), scope)
    items = [dict(item, trading_day=key, case_id=None) for key, rows in days.items() for item in rows
             if product is None or item["contract"].rstrip("0123456789") == product]
    if items:
        # The active assignment key is (source, scope, native_id). Verify its
        # trading day, physical leg and timestamp before hiding an assigned fill.
        by_id = {item["native_id"]: item for item in items}
        if len(by_id) != len(items):
            raise JournalError("JOURNAL_FILL_IDENTITY_CONFLICT", 503)
        links = store.many("""
            SELECT e.native_id, e.case_id, e.trading_day, e.occurred_at, c.contract, c.direction
            FROM trade_journal_events e JOIN trade_journal_cases c ON c.id=e.case_id
            WHERE e.kind='FILL' AND e.removed_at IS NULL AND e.source=:source AND e.scope=:scope
                AND e.native_id=ANY(:ids)
        """, source=source, scope=scope, ids=list(by_id))
        for link in links:
            item = by_id[link["native_id"]]
            if not _same_fill(link, item):
                raise JournalError("JOURNAL_FILL_LINK_UNVERIFIED", 503)
            item["case_id"] = link["case_id"]
    elif status == "AVAILABLE":
        status = "VERIFIED_EMPTY"
    return {"status": status, "scope": scope, "scopes": scopes, "items": items}


def _fill_order(item):
    return datetime.fromisoformat(item["occurred_at"]), item["native_id"]


def fill_inbox(store, day, source, scope, native_id=None):
    result = _inbox(store, day, source, scope)
    result["items"].sort(key=_fill_order)
    if native_id is not None:
        match = next((row for row in result["items"] if row["native_id"] == native_id), None)
        result["matching_cases"] = (
            store.matching_cases(source, result["scope"], day, match) if match and not match["case_id"] else []
        )
    return result


def pending_fills(store, source, product, day, offset, limit):
    result = _inbox(store, day, source, None, product)
    response = dict(source=source, scope=result["scope"], status=result["status"],
                    items=[], total=None, matched_total=None, next_offset=None)
    if result["status"] not in ("AVAILABLE", "VERIFIED_EMPTY"):
        return response
    pending = sorted((row for row in result["items"] if row["case_id"] is None), key=_fill_order, reverse=True)
    return dict(response, status="AVAILABLE" if pending else "VERIFIED_EMPTY",
                items=pending[offset:offset + limit], total=len(pending), matched_total=len(result["items"]),
                next_offset=offset + limit if offset + limit < len(pending) else None)


def linked_paper_evidence(links):
    """Batch all linked trading days for each owner, without a UI page limit."""
    groups = {}
    for link in links:
        if link["source"] in PAPER_SOURCES:
            groups.setdefault((link["source"], link["scope"]), []).append(link)
    results = {}
    for (source, scope), group in groups.items():
        dates = [link["trading_day"].isoformat() for link in group]
        _, _, days, status = account_days(source, min(dates), max(dates), scope)
        index = {row["native_id"]: row for rows in days.values() for row in rows}
        for link in group:
            item = index.get(link["native_id"])
            if item and _same_fill(link, item):
                results[link["id"]] = {"evidence_status": "AVAILABLE", "evidence": item}
            else:
                results[link["id"]] = {"evidence_status": "NO_EVIDENCE" if status == "AVAILABLE" else status}
    return results


def case_amounts(store, case_ids):
    if not case_ids:
        return {}
    links = store.many("""
        SELECT e.id, e.case_id, e.source, e.scope, e.trading_day, e.native_id,
               e.occurred_at, e.kind, e.removed_at, c.contract, c.direction
        FROM trade_journal_events e JOIN trade_journal_cases c ON c.id=e.case_id
        WHERE e.case_id=ANY(:ids) AND e.kind='FILL' AND e.removed_at IS NULL
        ORDER BY e.trading_day, e.native_id
    """, ids=case_ids)
    evidence = linked_paper_evidence(links)
    cases = {}
    for link in links:
        cases.setdefault(link["case_id"], []).append({**link, **evidence.get(link["id"], {})})
    return {case_id: case_execution(events) for case_id, events in cases.items()}


def case_execution(events):
    active = [row for row in events if row["kind"] == "FILL" and not row["removed_at"]]
    if not active or any(row.get("evidence") is None for row in active):
        return None
    if len({(row["source"], row["scope"]) for row in active}) != 1 or active[0]["source"] not in PAPER_SOURCES:
        return None
    return summarize_fills([row["evidence"] for row in active], active[0]["source"])["net"]
