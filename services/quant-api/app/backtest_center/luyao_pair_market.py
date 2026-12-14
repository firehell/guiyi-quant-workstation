"""Paired trigger/close packets. Enrolment stops on an intraday event before the close."""

from collections import Counter
from datetime import date, datetime, time, timedelta
from decimal import Decimal as D

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.domain import (
    BarFrequency,
    ContractTradingDayQuery,
    SeriesKind,
    SeriesPageQuery,
    SeriesQuery,
    canonical_bar_source_sha256,
)
from guiyi_quant.compute import BarSeries, CompletedBar, SeriesIdentity
from app.backtest_center.luyao_intraday import FlowMinute, flow_replay
from app.backtest_center.luyao_strategy import replay

from .codec import digest
from .errors import BacktestError
from .luyao_blind import _check_unseen, _preview_reader
from .luyao_blind_market import (
    ZONE,
    SessionLocal,
    readonly_transaction,
    build_market_data_service,
    CatalogError,
    MarketDataError,
    _bar,
    _levels,
    _pivots,
    _s,
    _terms,
)

DESIGN = "luyao_trigger_close_202508_v2"
ANCHOR_DESIGN = "luyao_anchor_all_202511_v1"
ANCHOR_START = date(2025, 11, 3)
ANCHOR_DAYS = 60
ANCHOR_QUOTA = 16
START = date(2025, 8, 4)
DAYS = 50
QUOTA = 6
PRODUCTS = "c rm ma sr l pp y oi m ta al fg zn eg au ag sf sm hc ru sa rb cu cf bu sn eb pg v ni jd lh sc a".split()
ROUTES = ("ANCHOR", "ABSOLUTE_REVERSAL")
# One predetermined decision clock per route per date. No filtering on a later date/price/event.
ANCHOR_CLOCKS = (time(9, 30), time(10), time(11), time(11, 30), time(14), time(14, 30))
FLOW_CLOCKS = tuple(
    time(h, m)
    for h, minutes in (
        (9, range(21, 60, 3)),
        (10, range(0, 15, 3)),
        (11, range(0, 30, 3)),
        (13, range(51, 60, 3)),
        (14, range(0, 40, 3)),
    )
    for m in minutes
)


def _prior(market, product, day):
    if market.calendar_day_facts(symbol=product, since=day, through=day) != (
        (day, True),
    ):
        raise BacktestError("PAIR_NON_TRADING_DAY")
    previous = market.previous_trading_day(product, day)
    contract = market.dominant_segment_for_day(product, previous).contract
    since = day - timedelta(days=14)
    history = market.query_contract_trading_days(
        ContractTradingDayQuery(product, contract, BarFrequency.M30, since, previous)
    ).bars
    sessions = market.session_windows(symbol=product, trading_day=day)
    daily = market.query_page(
        SeriesPageQuery(
            SeriesKind.CONTRACT,
            product,
            BarFrequency.D1,
            before=sessions[0].start,
            limit=20,
            contract=contract,
        )
    ).bars
    if (
        len(history) < 48
        or len(daily) != 20
        or daily[-1].trading_day != previous
        or any(
            b.is_strict_no_trade or b.low <= 0 or b.trading_day > previous
            for b in (*history, *daily)
        )
    ):
        raise BacktestError("PAIR_PRIOR_COVERAGE")
    return contract, previous, history, daily, sessions


def _intraday(market, product, contract, sessions, freq, cutoff):
    ends = [t for t in expected_intraday_ends(sessions, freq) if t <= cutoff]
    if not ends:
        return ()
    bars = market.query(
        SeriesQuery(
            SeriesKind.CONTRACT,
            product,
            freq,
            sessions[0].start,
            ends[-1],
            contract=contract,
        )
    ).bars
    if [b.bar_end for b in bars] != ends or any(
        b.is_strict_no_trade or b.low <= 0 for b in bars
    ):
        raise BacktestError("PAIR_INTRADAY_COVERAGE")
    return tuple(bars)


def _shapes(product, contract, bars):
    identity = SeriesIdentity(product, contract, "physical:" + contract, "30m", DESIGN)
    series = BarSeries(
        identity,
        tuple(
            CompletedBar(
                contract,
                identity.segment_id,
                b.trading_day,
                str(b.trading_day),
                b.bar_end,
                b.bar_end,
                b.bar_end,
                float(b.open),
                float(b.high),
                float(b.low),
                float(b.close),
                float(b.volume),
                "VALID",
            )
            for b in bars
        ),
    )
    indices = {b.bar_end: i for i, b in enumerate(bars)}
    return [
        dict(
            i=indices[e.bar_end],
            kind=e.kind,
            side=e.side,
            trigger=e.trigger,
            level=_s(e.boundary_price),
        )
        for e in replay(series, as_of=bars[-1].bar_end)
    ]


def _flow(contract, minutes, sessions):
    source = []
    session_indices = []
    for b in minutes:
        indices = [i for i, s in enumerate(sessions) if s.start < b.bar_end <= s.end]
        if len(indices) != 1:
            raise BacktestError("PAIR_MINUTE_SESSION")
        session_indices.append(indices[0])
        source.append(
            FlowMinute(
                contract,
                str(indices[0]),
                b.bar_end,
                b.bar_end,
                b.high,
                b.low,
                b.close,
                b.volume,
                b.open_interest,
                b.is_strict_no_trade,
            )
        )
    positions = {b.bar_end: i for i, b in enumerate(minutes)}
    try:
        obs = flow_replay(source, contract=contract, as_of=minutes[-1].bar_end)
    except ValueError as exc:
        raise BacktestError("PAIR_FLOW_UNVERIFIED") from exc
    return [
        dict(
            i=positions[o.bar_end],
            side=o.side,
            close=_s(o.close),
            volume=_s(o.volume),
            oi_change=_s(o.open_interest_change),
        )
        for o in obs
    ], session_indices


def _build(
    prior, product, route, side, case_id, bars, minutes, shapes, flows, session_indices
):
    contract, previous, _, daily, _ = prior
    current = minutes[-1].close
    tick, risks, rewards, terms_hash = _terms(contract, previous, current)
    atr = (
        sum(
            max(b.high, a.close) - min(b.low, a.close)
            for a, b in zip(bars[-15:-1], bars[-14:])
        )
        / 14
    )
    return dict(
        case_id=case_id,
        route=route,
        direction=side,
        current=_s(current),
        tick=_s(tick),
        bars=[_bar(i, b) for i, b in enumerate(bars)],
        daily=[_bar(i, b) for i, b in enumerate(daily)],
        minute_bars=[
            {**_bar(i, b), "session": session_indices[i]} for i, b in enumerate(minutes)
        ],
        pivots=_pivots(bars),
        observations=shapes,
        flow_observations=flows,
        atr=_s(atr),
        daily_range_location=dict(
            low=_s(min(b.low for b in daily)),
            high=_s(max(b.high for b in daily)),
            lookback=20,
        ),
        risk_distance=risks,
        reward_distance=rewards,
        terms_digest=terms_hash,
        source_digest=digest(
            [canonical_bar_source_sha256(b) for b in (*daily, *bars, *minutes)]
        ),
    )


def _at(
    market,
    prior,
    product,
    route,
    cutoff,
    case_id,
    *,
    side=None,
    screen=True,
    all_anchors=False,
):
    contract, _, history, daily, sessions = prior
    if route == "ANCHOR":
        current_bars = _intraday(
            market, product, contract, sessions, BarFrequency.M30, cutoff
        )
        if not current_bars or (screen and current_bars[-1].bar_end != cutoff):
            return None
        bars = (*history, *current_bars)
        shapes = _shapes(product, contract, bars)
        if screen:
            events = [e for e in shapes if e["i"] == len(bars) - 1]
            if not events or len({e["side"] for e in events}) != 1:
                return None
            side = events[0]["side"]
    minutes = _intraday(market, product, contract, sessions, BarFrequency.M1, cutoff)
    if not minutes or minutes[-1].bar_end != cutoff:
        return None
    flows, sessions_i = _flow(contract, minutes, sessions)
    if route == "ABSOLUTE_REVERSAL":
        if screen:
            event = next(
                (e for e in reversed(flows) if e["i"] == len(minutes) - 1), None
            )
            if not event:
                return None
            side = event["side"]
            lo, hi = min(b.low for b in daily), max(b.high for b in daily)
            if hi <= lo:
                return None
            loc = (minutes[-1].close - lo) / (hi - lo)
            if (side == "LONG" and loc > D(".2")) or (
                side == "SHORT" and loc < D(".8")
            ):
                return None
        bars = (
            *history,
            *_intraday(market, product, contract, sessions, BarFrequency.M30, cutoff),
        )
        shapes = _shapes(product, contract, bars)
    packet = _build(
        prior, product, route, side, case_id, bars, minutes, shapes, flows, sessions_i
    )
    if (
        screen
        and not all_anchors
        and route == "ANCHOR"
        and _levels(packet, side)[2] is not False
    ):
        return None
    return packet


def _clocks(day, route):
    # Advance physically as well as logically. No price row beyond the current
    # decision clock is requested, including during candidate selection.
    return (
        datetime.combine(day, t, ZONE)
        for t in (ANCHOR_CLOCKS if route == "ANCHOR" else FLOW_CLOCKS)
    )


def select_pairs(store):
    windows = []
    packets = []
    used = set()
    counts = {r: Counter() for r in ROUTES}
    with (
        SessionLocal() as db,
        readonly_transaction(db),
        store.connection() as archive,
        _preview_reader(store) as preview,
    ):
        market = build_market_data_service(db)
        for route in ROUTES:
            accepted = 0
            for offset in range(DAYS):
                if accepted == QUOTA:
                    break
                day = START + timedelta(days=offset)
                for product in PRODUCTS[::2] if route == "ANCHOR" else PRODUCTS[1::2]:
                    if product in used:
                        continue
                    if accepted == QUOTA:
                        break
                    counts[route]["screened"] += 1
                    w = dict(
                        product=product,
                        since=str(day - timedelta(days=14)),
                        through=str(day),
                        cutoff=datetime.combine(day, time(15), ZONE).isoformat(),
                        route=route,
                    )
                    try:
                        _check_unseen(archive, [w], preview)
                        prior = _prior(market, product, day)
                        contract, previous, history, daily, _ = prior
                        w.update(
                            _visible_since=str(
                                min(history[0].trading_day, daily[0].trading_day)
                            ),
                            contract=contract,
                            prior_rank_day=str(previous),
                        )
                        _check_unseen(archive, [w], preview)
                        # Also exclude prior paired studies registered outside the original blind schema.
                        case_id = f"W{len(windows) + 1:02d}"
                        found = None
                        for cutoff in _clocks(day, route):
                            found = _at(market, prior, product, route, cutoff, case_id)
                            if found:
                                break
                        if not found:
                            counts[route]["no_trigger"] += 1
                            continue
                        w.update(
                            case_id=case_id,
                            trigger_at=cutoff.isoformat(),
                            direction=found["direction"],
                        )
                        packets.append(found)
                        windows.append(w)
                        used.add(product)
                        accepted += 1
                        counts[route]["selected"] += 1
                    except (BacktestError, MarketDataError, CatalogError) as exc:
                        counts[route][exc.code] += 1
    return (
        windows,
        packets,
        dict(
            design=DESIGN,
            start=str(START),
            calendar_day_budget=DAYS,
            quota_per_route=QUOTA,
            products_by_route=dict(
                ANCHOR=PRODUCTS[::2], ABSOLUTE_REVERSAL=PRODUCTS[1::2]
            ),
            counts=counts,
            contract_policy="previous_completed_trading_day_rank1",
            risk_policy="previous_trading_day_margin_at_observation_price",
            anchor_clocks=[t.isoformat() for t in ANCHOR_CLOCKS],
            flow_clocks=[t.isoformat() for t in FLOW_CLOCKS],
        ),
    )


def select_anchors(store):
    """First eligible completed 30m trigger per product, independent of engine space."""
    windows, packets = [], []
    used = set()
    counts = Counter()
    with (
        SessionLocal() as db,
        readonly_transaction(db),
        store.connection() as archive,
        _preview_reader(store) as preview,
    ):
        market = build_market_data_service(db)
        for offset in range(ANCHOR_DAYS):
            if len(windows) >= ANCHOR_QUOTA:
                break
            day = ANCHOR_START + timedelta(days=offset)
            close = datetime.combine(day, time(15), ZONE)
            active = {}
            schedule = {}
            for product in PRODUCTS:
                if product in used:
                    continue
                counts["product_days"] += 1
                w = dict(
                    product=product,
                    since=str(day - timedelta(days=14)),
                    through=str(day),
                    cutoff=close.isoformat(),
                    route="ANCHOR",
                    design=ANCHOR_DESIGN,
                )
                try:
                    _check_unseen(archive, [w], preview)
                    prior = _prior(market, product, day)
                    contract, previous, history, daily, sessions = prior
                    w.update(
                        _visible_since=str(
                            min(history[0].trading_day, daily[0].trading_day)
                        ),
                        contract=contract,
                        prior_rank_day=str(previous),
                    )
                    _check_unseen(archive, [w], preview)
                    active[product] = (prior, w)
                    for cutoff in expected_intraday_ends(sessions, BarFrequency.M30):
                        if cutoff < close:
                            schedule.setdefault(cutoff, []).append(product)
                except (BacktestError, MarketDataError, CatalogError) as exc:
                    counts[exc.code] += 1
            for cutoff, products in sorted(schedule.items()):
                for product in products:
                    if product not in active or len(windows) >= ANCHOR_QUOTA:
                        continue
                    prior, w = active[product]
                    case_id = f"W{len(windows) + 1:02d}"
                    try:
                        counts["clocks"] += 1
                        found = _at(
                            market,
                            prior,
                            product,
                            "ANCHOR",
                            cutoff,
                            case_id,
                            all_anchors=True,
                        )
                    except (BacktestError, MarketDataError, CatalogError) as exc:
                        counts[exc.code] += 1
                        del active[product]
                        continue
                    if found is None:
                        continue
                    w.update(
                        case_id=case_id,
                        trigger_at=cutoff.isoformat(),
                        direction=found["direction"],
                    )
                    windows.append(w)
                    packets.append(found)
                    used.add(product)
                    del active[product]
                    counts["selected"] += 1
            counts["no_trigger"] += len(active) if len(windows) < ANCHOR_QUOTA else 0
    return (
        windows,
        packets,
        dict(
            design=ANCHOR_DESIGN,
            start=str(ANCHOR_START),
            calendar_day_budget=ANCHOR_DAYS,
            distinct_product_quota=ANCHOR_QUOTA,
            products=list(PRODUCTS),
            counts=counts,
            clock_policy="all completed session 30m ends before 15:00; chronological then product order",
            trigger_policy="first single-direction anchor event independent of engine pivot or space",
            contract_policy="previous_completed_trading_day_rank1",
            risk_policy="previous_trading_day_margin_at_observation_price",
        ),
    )


def close_packets(windows, trigger_packets):
    packets = []
    with SessionLocal() as db, readonly_transaction(db):
        market = build_market_data_service(db)
        for w, old in zip(windows, trigger_packets, strict=True):
            day = date.fromisoformat(w["through"])
            product = w["product"]
            route = w["route"]
            prior = _prior(market, product, day)
            if prior[0] != w["contract"] or str(prior[1]) != w["prior_rank_day"]:
                raise BacktestError("PAIR_SEALED_OWNER_CHANGED")
            trigger = _at(
                market,
                prior,
                product,
                route,
                datetime.fromisoformat(w["trigger_at"]),
                w["case_id"],
                all_anchors=w.get("design") == ANCHOR_DESIGN,
            )
            if digest(trigger) != digest(old):
                raise BacktestError("PAIR_TRIGGER_PREFIX_CHANGED")
            packet = _at(
                market,
                prior,
                product,
                route,
                datetime.fromisoformat(w["cutoff"]),
                w["case_id"],
                side=w["direction"],
                screen=False,
            )
            if packet is None:
                raise BacktestError("PAIR_CLOSE_COVERAGE_MISSING")
            packets.append(packet)
    return packets
