"""Preserve a sealed study when the physical series ends at a roll or has a coverage gap."""

from datetime import date, timedelta

from sqlalchemy.exc import SQLAlchemyError

from . import luyao_blind_market as scoring
from .codec import digest
from .errors import BacktestError


def _missing_case(market, window, sealed, judgments):
    # A missing prefix must still stop the study. Only the post-cutoff path may be unscored.
    prefix, contract, _ = scoring._prefix(market, window)
    if digest(prefix) != digest({k: v for k, v in sealed.items() if k != "case_id"}):
        raise BacktestError("LUYAO_BLIND_SEALED_PREFIX_CHANGED")
    cutoff = date.fromisoformat(window["cutoff"][:10])
    end = date.fromisoformat(window["through"])
    days = (
        market.catalog.trading_days(window["product"], cutoff + timedelta(days=1), end)
        if end > cutoff
        else ()
    )
    next_owner = (
        market.dominant_segment_for_day(window["product"], days[0]).contract
        if days
        else None
    )
    status = (
        "ROLLOVER_INTERRUPTED"
        if next_owner and next_owner != contract
        else "INSUFFICIENT"
    )
    return {
        **window,
        "case_id": sealed["case_id"],
        "contract": contract,
        "status": status,
        "source_reason": "DATASET_OR_PARTITION_MISSING",
        "next_contract": next_owner,
        "future_bars": [],
        "path_digest": digest([]),
        **scoring._score(prefix, judgments, []),
    }


def reveal_with_coverage_gaps(windows, prefixes, labels):
    """Score intact cases under the sealed protocol and retain every missing case in its cohort."""
    by_id = {
        reviewer: {r["case_id"]: r for r in rows} for reviewer, rows in labels.items()
    }
    cases = []
    try:
        with scoring.SessionLocal() as db, scoring.readonly_transaction(db):
            market = scoring.build_market_data_service(db)
            for window, sealed in zip(windows, prefixes, strict=True):
                try:
                    result = scoring.reveal([window], [sealed], labels)
                except BacktestError as exc:
                    if exc.code != "DATASET_OR_PARTITION_MISSING":
                        raise
                    judgments = {
                        key: rows[sealed["case_id"]] for key, rows in by_id.items()
                    }
                    cases.append(_missing_case(market, window, sealed, judgments))
                else:
                    cases.extend(result["cases"])
    except (SQLAlchemyError, scoring.MarketDataError, scoring.CatalogError) as exc:
        raise BacktestError(
            getattr(exc, "code", "LUYAO_BLIND_MARKET_UNAVAILABLE")
        ) from None
    groups, conclusions = scoring._summarize(cases, by_id)
    return {"cases": cases, "groups": groups, "conclusions": conclusions}
