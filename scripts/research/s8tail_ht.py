"""Flat-start HTDY A legs for the 165-day extension of the shared Plus account."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import FunctionType

from app.backtest_center.codec import digest
from app.backtest_center.rollover_trial import _require

START, END = "2026-04-01", "2026-12-02"
DAYS = 165


def _slices(legs):
    return [
        [cfg.contract, packet.slice_hash, costs.rows_sha256, costs.artifact_sha256]
        for cfg, packet, costs in legs
    ]


def _active_signals(source, rank):
    # The 1 April trading day starts on 31 March for night-session products.
    # Preserve the original history indices, but never queue a previous day's
    # pending entry in the first callback of the new, initially empty account.
    days = {r["trading_day"]: r for r in rank}
    signals = []
    for signal in source["signals"]:
        i, contract, _ = signal
        stamp, day = source["history"][i][:2]
        if START <= day <= END:
            row = days[day]
            _require(
                row["contract"] == contract
                and datetime.fromisoformat(stamp)
                > datetime.fromisoformat(row["first_session_open"]),
                "HT_SIGNAL_CLOCK",
            )
            signals.append(signal)
    return signals


def prepare(p, bundle):
    """Caller holds bundle_access. Verify the original 726 days before slicing."""
    import htdy_portfolio_native as ht

    bundle = Path(bundle)
    _require(bundle == bundle.resolve() and p in ht.PRODUCTS, "HT_SCOPE")
    full = FunctionType(ht.prepare.__code__, {**vars(ht), "bundle": bundle})
    source, pin, specs = full(p, "60m", Decimal(200000))
    original = specs[0][1]
    identity = ht.PINS[p + ".60m"]
    _require(
        identity
        == digest(
            [
                pin,
                _slices(specs),
                original.dataset_revision,
                original.compatibility,
                ht.rollover_code_digest(),
            ]
        ),
        "HTDY_DRIFT",
    )
    rank = [r for r in source["rank1"] if START <= r["trading_day"] <= END]
    days = [r["trading_day"] for r in rank]
    _require(
        len(days) == DAYS
        and sorted(set(days)) == days
        and (days[0], days[-1]) == (START, END),
        "HT_DAYS",
    )
    legs, parts = [], []
    for (cfg, packet, costs), part in zip(specs, source["segments"], strict=True):
        if part["end"] < START:
            continue
        _require(
            part["contract"] == cfg.contract
            and part["start"] == cfg.start.isoformat()
            and part["through"] == cfg.end.isoformat() <= END,
            "HT_WINDOW",
        )
        if cfg.start.isoformat() < START:
            _require(not legs, "HT_OVERLAP")
            part = dict(part, start=START)
            cfg = replace(cfg, start=date.fromisoformat(START))
            # preflight includes config.start in the slice identity. Keep the
            # original warmup, end and physical prices, and rebind dated terms.
            sessions = {
                d: w
                for d, w in source["sessions"].items()
                if part["warmup"] <= d <= part["through"]
            }
            clipped = ht.preflight(cfg, bundle, sessions=sessions)
            _require(
                clipped.minutes == packet.minutes
                and clipped.days == packet.days
                and clipped.sessions == packet.sessions,
                "HT_PRICE_DRIFT",
            )
            packet = clipped
            costs = ht.terms(cfg, packet)
            ht.validate_bars(cfg, packet, part)
        ht.limits(cfg, packet, costs)
        legs.append((replace(cfg, slippage_ticks=0), packet, costs))
        parts.append(part)
    # Old physical packets extend through the next contract's first trading
    # day for the original close-before-handoff policy. Only rank 1 owns bars.
    mapping = [
        (day.isoformat(), cfg.contract)
        for (cfg, packet, _), part in zip(legs, parts, strict=True)
        for day in ht.execution_calendar(cfg, packet)
        if day.isoformat() <= part["end"]
    ]
    _require(
        mapping == [(r["trading_day"], r["contract"]) for r in rank]
        and all(a["through"] == b["start"] for a, b in zip(parts, parts[1:])),
        "HT_BOUNDARIES",
    )
    signals = _active_signals(source, rank)
    proof = dict(
        policy="htdy_h1_flat_trading_day_v1",
        original=identity,
        slices=_slices(legs),
        rank=digest(rank),
        signals=digest(signals),
        start=START,
        end=END,
    )
    # HTDYLeg indexes an active segment by leg number, while a signal indexes
    # the original full price history. Only the segment indices are rebased.
    inputs = dict(
        source,
        segments=parts,
        rank1=rank,
        since=START,
        through=END,
        signals=signals,
        tail_proof=proof,
    )
    return inputs, legs, parts, rank
