"""Read-only account projections and user-authored review material."""

from datetime import datetime
import os
from decimal import Decimal, InvalidOperation

import psycopg
from sqlalchemy.exc import SQLAlchemyError

from app.api import subing_portfolio
from app.simulation_center.store import read_execution_days

from .sources import _direction, _row
from .store import JournalError, encode, period_end


def summarize_fills(rows, source):
    if not rows:
        return {"status": "OBSERVED_EMPTY", "fills": 0, "net": None}
    fees = [row.get("fee") for row in rows]
    gross = [
        0 if row.get("action", row.get("offset")) in {"OPEN", "ADD"} else row.get("gross_realized")
        for row in rows
    ]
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
    scopes, days, status = [], {}, "NO_EVIDENCE"
    try:
        if source == "SUBING_PAPER":
            scope, days = subing_portfolio.read_execution_days(month.isoformat(), end.isoformat(), scope)
            scopes = [scope] if scope else []
        else:
            dsn = os.getenv("GUIYI_SIMULATION_READER_DSN")
            if dsn:
                scopes, days = read_execution_days(dsn, month.isoformat(), end.isoformat(), scope)
                if scope not in scopes:
                    status = "SCOPE_REQUIRED" if scopes else "NO_EVIDENCE"
            else:
                status = "NOT_CONFIGURED"
    except (OSError, LookupError, RuntimeError, ValueError, SQLAlchemyError, psycopg.Error):
        status = "UNAVAILABLE"

    counts = store.many("""
        SELECT DISTINCT activity.day, c.id, c.closed,
            (SELECT count(*)=5 FROM jsonb_each(coalesce(c.review->'dimensions', '{}'::jsonb)) AS a
                WHERE a.value->>'rating' <> 'UNASSESSED') AS reviewed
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

    return {"scope": scope, "scopes": scopes, "status": "AVAILABLE" if days else status,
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


def fill_inbox(store, day, source, scope):
    key = day.isoformat()
    scopes, days, status = [], {}, "NO_EVIDENCE"
    try:
        if source == "SUBING_PAPER":
            scope, days = subing_portfolio.read_execution_days(key, key, scope)
            scopes = [scope] if scope else []
        else:
            dsn = os.getenv("GUIYI_SIMULATION_READER_DSN")
            if not dsn:
                status = "NOT_CONFIGURED"
            else:
                scopes, days = read_execution_days(dsn, key, key, scope)
                if scope not in scopes and scopes:
                    status = "SCOPE_REQUIRED"
    except (OSError, LookupError, RuntimeError, ValueError, SQLAlchemyError, psycopg.Error):
        status = "UNAVAILABLE"
    if key not in days:
        return {"status": status, "scope": scope, "scopes": scopes, "items": []}
    links = store.many("""
        SELECT native_id, case_id FROM trade_journal_events
        WHERE kind='FILL' AND removed_at IS NULL AND source=:source AND scope=:scope AND trading_day=:day
    """, source=source, scope=scope, day=day)
    by_id = {row["native_id"]: row["case_id"] for row in links}
    items = []
    for fill in days[key]:
        if source == "SUBING_PAPER":
            item = _row(fill["fill_id"], fill["contract"], fill["fill_at"], fill["side"], fill["action"],
                        price=fill["price"], fee=fill["fee"], quantity=fill["quantity"])
        else:
            item = _row(fill["id"], fill["contract"], fill["occurred_at"],
                        _direction(fill["direction"], fill["offset"] == "OPEN"), fill["offset"],
                        price=fill["price"], fee=fill.get("fee"), quantity=fill["quantity"],
                        **({"attribution": fill["attribution"]} if "attribution" in fill else {}))
        if item:
            items.append({**item, "case_id": by_id.get(item["native_id"])})
    items.sort(key=lambda item: (datetime.fromisoformat(item["occurred_at"]), item["native_id"]))
    return {"status": "AVAILABLE" if items else "VERIFIED_EMPTY", "scope": scope, "scopes": scopes, "items": items}


def case_amounts(store, case_ids):
    """Project amounts only when every linked Paper fill is available."""
    if not case_ids:
        return {}
    links = store.many("""
        SELECT case_id, source, scope, trading_day, native_id
        FROM trade_journal_events
        WHERE case_id=ANY(:ids) AND kind='FILL' AND removed_at IS NULL
        ORDER BY trading_day, native_id
    """, ids=case_ids)
    groups = {}
    for link in links:
        if link["source"] == "SUBING_PAPER":
            groups.setdefault(link["scope"], []).append(link)
    found = {}
    for scope, group in groups.items():
        start = group[0]["trading_day"].isoformat()
        end = group[-1]["trading_day"].isoformat()
        try:
            _, days = subing_portfolio.read_execution_days(start, end, scope)
        except (OSError, LookupError, RuntimeError, ValueError, SQLAlchemyError):
            continue
        owned = {(day, row["fill_id"]): row for day, rows in days.items() for row in rows}
        for link in group:
            row = owned.get((link["trading_day"].isoformat(), link["native_id"]))
            found.setdefault(link["case_id"], []).append(row)
    return {case_id: summarize_fills(rows, "SUBING_PAPER")["net"]
            for case_id, rows in found.items() if all(row is not None for row in rows)}


def case_execution(events):
    active = [row for row in events if row["kind"] == "FILL" and not row["removed_at"]]
    if not active or any(row.get("evidence") is None or row["source"] != "SUBING_PAPER" for row in active):
        return None
    return summarize_fills([row["evidence"] for row in active], "SUBING_PAPER")["net"]
