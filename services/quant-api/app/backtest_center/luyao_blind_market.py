"""Prefix-only evidence and post-lock scoring for Luyao blind studies in the Backtest Center."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal as D, ROUND_CEILING
from hashlib import sha256
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy.exc import SQLAlchemyError

from app.db.readonly import readonly_transaction
from app.db.session import SessionLocal
from app.market_data.catalog import CatalogError
from app.market_data.composition import build_market_data_service
from app.market_data.domain import (
    BarFrequency,
    ContractTradingDayQuery,
    SeriesKind,
    SeriesPageQuery,
    canonical_bar_source_sha256,
)
from app.market_data.market_data_service import MarketDataError
from guiyi_quant.compute import BarSeries, CompletedBar, SeriesIdentity
from guiyi_quant.compute.patterns import DEFAULT_PIVOT_WINDOW
from guiyi_quant.compute.price_action import strict_pivot
from app.backtest_center.luyao_strategy import (
    CASH_RISK,
    MARGIN_BUDGET,
    opposing_pivot_space,
    replay,
)

from .codec import digest
from .execution_ticks import execution_tick
from .errors import BacktestError
from .native_products import GUIDED_PRODUCTS
from .plus_costs import DatedCosts, reviewed_cost_path

ZONE = ZoneInfo("Asia/Shanghai")
HORIZON = 8
PROTOCOL = {
    "version": "luyao_blind_close_30m_v3",
    "archive_scope": "排除已知教学样本及已登记盲标窗口；按实际前缀起点核对正式 Run 库与本工作区开发预览库的已成功回测覆盖。",
    "mask": "隐去合约、日期、后续行情和另一评者答案；价格保留原刻度。历史完成时间以收盘建模。",
    "judgment": "固定标多、空或中性；写下入场所依托的锚线和顺向首个阻挡，标做或放弃。"
    "空头的顺向阻挡为下方支撑。缺少有效水平时填空。做是图形研究意向，按当前参考价复核2R。",
    "score": "收盘后同一主力物理合约接下来8根30m。收盘变动不超过前14根平均真实波幅的四分之一为中性。"
    "线位一致容差为该波幅的四分之一或一跳，取较大者；双空不计线位命中。换月与不足8根单列。",
    "risk": "用固定20万保证金和2.4万货币风险、历史交易所参数估算整手2R空间；不估计成交或收益。",
    "criteria": "两个独立品种组分别检验。候选为就近已确认同侧/对侧拐点、空间不足2R时放弃。"
    "只在同向的非中性案例比较位置。空间否决还要求双方标出的顺向阻挡均不足2R且双方都放弃。每组至少4个适用案例，且两位同时匹配的比例均达80%，记为可复验的研究候选。"
    "双跳过及多数类一致需结合分母、做单比例和行情验证解读。",
}


def _fail(code):
    raise BacktestError("LUYAO_BLIND_" + code)


def _s(value):
    return format(value.normalize(), "f")


def _bar(i, b):
    return dict(
        i=i,
        o=_s(b.open),
        h=_s(b.high),
        l=_s(b.low),
        c=_s(b.close),
        v=_s(b.volume),
        oi=None if b.open_interest is None else _s(b.open_interest),
    )


SPEC_SHA256 = "2837295d571da75bccf6697d8bc38d3730bd34e0b347a27bf302ce84cb6b5b48"
SPEC_FILE = (
    Path(__file__).resolve().parents[4]
    / "output/newow-full-execution-inputs-20261202/rqdata-contract-specs.json"
)


def _historical_terms(contract, day):
    from .worker import Settings

    settings = Settings.local()
    index = settings.cost_profile
    if index is None or index.name != "index.json":
        bundle = settings.bundle_path()
        if bundle is None:
            _fail("HISTORICAL_TERMS_UNAVAILABLE")
        index = bundle.parent / "historical-terms-2023-2026-v2" / "index.json"
    costs = DatedCosts.read_historical_costs(index, contract, (day,))
    try:
        raw = Path(
            os.environ.get("GUIYI_BACKTEST_CONTRACT_SPECS", SPEC_FILE)
        ).read_bytes()
    except OSError:
        _fail("CONTRACT_SPECS_UNAVAILABLE")
    if sha256(raw).hexdigest() != SPEC_SHA256:
        _fail("CONTRACT_SPECS_CHANGED")
    spec = json.loads(raw)["contracts"].get(contract)
    product = contract[:-4].lower()
    if (
        not spec
        or product not in GUIDED_PRODUCTS
        or not spec["catalog_identity_match"]
        or spec["product"] != product
        or not spec["listed"] <= day.isoformat() < spec["expired"]
    ):
        _fail("CONTRACT_SPEC_MISSING")
    tick = execution_tick(product, day)
    return (
        tick,
        D(spec["multiplier"]),
        costs.rows[day],
        digest([costs.artifact_sha256, SPEC_SHA256, str(tick)]),
    )


def _terms(contract, day, close):
    path = reviewed_cost_path(contract)
    costs = None
    if path is not None:
        try:
            costs = DatedCosts.load(path, contract, (day,), signal_frequency="30m")
        except BacktestError as exc:
            if exc.code != "PLUS_COST_PROFILE_COVERAGE_MISSING":
                raise
    if costs is None:
        tick, multiple, row, terms_hash = _historical_terms(contract, day)
    else:
        raw = costs.path.read_bytes()
        if sha256(raw).hexdigest() != costs.artifact_sha256:
            _fail("TERMS_CHANGED")
        spec = json.loads(raw)["contract_specs"][contract]
        tick, multiple = D(spec["tick_size"]), D(spec["multiplier"])
        row, terms_hash = costs.rows[day], costs.artifact_sha256
    risks, rewards = {}, {}
    for side in ("LONG", "SHORT"):
        per_lot = close * multiple * D(row[side.lower() + "_margin_ratio"])
        lots = MARGIN_BUDGET // per_lot
        ticks = CASH_RISK / (lots * multiple * tick) if lots else None
        risks[side] = _s(ticks * tick) if ticks is not None else None
        rewards[side] = (
            _s((2 * ticks).to_integral_value(rounding=ROUND_CEILING) * tick)
            if ticks is not None
            else None
        )
    return tick, risks, rewards, terms_hash


def _pivots(bars):
    found = []
    n = DEFAULT_PIVOT_WINDOW
    for i in range(n, len(bars) - n):
        before, after = bars[i - n : i], bars[i + 1 : i + 1 + n]
        marks = [
            (key, getattr(bars[i], key))
            for key in ("high", "low")
            if strict_pivot(
                getattr(bars[i], key),
                [getattr(b, key) for b in before],
                [getattr(b, key) for b in after],
                high=key == "high",
            )
        ]
        if len(marks) == 1:
            key, px = marks[0]
            found.append(dict(i=i, confirmed_i=i + n, side=key, price=_s(px)))
    return found


def _prefix(market, w):
    product = w["product"]
    cutoff = datetime.fromisoformat(w["cutoff"]).astimezone(ZONE)
    if cutoff.time() != time(15):
        _fail("CUTOFF_REQUIRES_DAY_CLOSE")
    day, since = cutoff.date(), date.fromisoformat(w["since"])
    owner = market.dominant_segment_for_day(product, day)
    contract = owner.contract
    result = market.query_contract_trading_days(
        ContractTradingDayQuery(product, contract, BarFrequency.M30, since, day)
    )
    bars = result.bars
    if (
        result.requested_trading_day_window != (since, day)
        or len(bars) < 48
        or len(bars) > 450
        or bars[-1].bar_end != cutoff
        or any(b.is_strict_no_trade or b.low <= 0 for b in bars)
    ):
        _fail("PREFIX_COVERAGE")
    # Completed daily context strictly before the case's current trading day.
    daily = market.query_page(
        SeriesPageQuery(
            SeriesKind.CONTRACT,
            product,
            BarFrequency.D1,
            before=datetime.combine(day, time.min, ZONE),
            limit=20,
            contract=contract,
        )
    ).bars
    if len(daily) != 20 or any(
        b.trading_day >= day or b.is_strict_no_trade or b.low <= 0 for b in daily
    ):
        _fail("DAILY_COVERAGE")
    revision = digest([canonical_bar_source_sha256(b) for b in (*daily, *bars)])
    identity = SeriesIdentity(
        product, contract, "physical:" + contract, "30m", revision
    )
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
    positions = {b.bar_end: i for i, b in enumerate(bars)}
    observations = [
        dict(
            i=positions[e.bar_end],
            kind=e.kind,
            trigger=e.trigger,
            side=e.side,
            level=_s(e.boundary_price),
        )
        for e in replay(series, as_of=cutoff)
    ]
    atr = (
        sum(
            max(b.high, a.close) - min(b.low, a.close)
            for a, b in zip(bars[-15:-1], bars[-14:])
        )
        / 14
    )
    tick, risks, rewards, terms_hash = _terms(contract, day, bars[-1].close)
    if atr <= 0:
        _fail("FLAT_PREFIX")
    prefix = dict(
        bars=[_bar(i, b) for i, b in enumerate(bars)],
        daily=[_bar(i, b) for i, b in enumerate(daily)],
        pivots=_pivots(bars),
        observations=observations,
        atr=_s(atr),
        tick=_s(tick),
        current=_s(bars[-1].close),
        risk_distance=risks,
        reward_distance=rewards,
        source_digest=revision,
        terms_digest=terms_hash,
        owner_digest=digest([product, contract, str(owner.start_trading_day)]),
    )
    if w.get("sampling_arm"):
        from .luyao_sampling import sampling_prefix
        prefix.update(sampling_prefix(market, w, contract, cutoff, prefix))
    return prefix, contract, min(bars[0].trading_day, daily[0].trading_day).isoformat()


def prepare(windows):
    try:
        with SessionLocal() as db, readonly_transaction(db):
            market = build_market_data_service(db)
            prefixes = []
            for w in windows:
                prefix, _, first = _prefix(market, w)
                prefixes.append({**prefix, "_visible_since": first})
            return prefixes
    except (SQLAlchemyError, MarketDataError, CatalogError) as exc:
        raise BacktestError(
            getattr(exc, "code", "LUYAO_BLIND_MARKET_UNAVAILABLE")
        ) from None


def _levels(prefix, side):
    here = D(prefix["current"])
    reward = prefix["reward_distance"][side]
    highs = [D(p["price"]) for p in prefix["pivots"] if p["side"] == "high"]
    lows = [D(p["price"]) for p in prefix["pivots"] if p["side"] == "low"]
    obstacle, veto = opposing_pivot_space(
        side,
        here,
        D(reward) if reward is not None else None,
        highs if side == "LONG" else lows,
    )
    anchor, _ = opposing_pivot_space(
        "SHORT" if side == "LONG" else "LONG",
        here,
        None,
        lows if side == "LONG" else highs,
    )
    return anchor, obstacle, veto


def _near(first, second, tolerance):
    return (
        first is not None
        and second is not None
        and abs(D(first) - D(second)) <= tolerance
    )


def _score(prefix, labels, path):
    current = D(prefix["current"])
    tol = max(D(prefix["tick"]), D(prefix["atr"]) / 4)
    a, b = labels["A"], labels["B"]
    agreement = {
        "direction": a["direction"] == b["direction"],
        "take": a["take"] == b["take"],
    }
    for key in ("anchor", "pressure"):
        agreement[key] = (
            _near(a[key], b[key], tol)
            if a[key] is not None or b[key] is not None
            else None
        )
    candidates = {"nearest_anchor": None, "nearest_obstacle": None, "veto_2r": None}
    if agreement["direction"] and a["direction"] != "NEUTRAL":
        anchor, obstacle, veto = _levels(prefix, a["direction"])
        for name, key, line in (
            ("nearest_anchor", "anchor", anchor),
            ("nearest_obstacle", "pressure", obstacle),
        ):
            if line is not None:
                candidates[name] = all(
                    _near(label[key], line, tol) for label in labels.values()
                )
        room = prefix["reward_distance"][a["direction"]]
        if veto:
            sign = 1 if a["direction"] == "LONG" else -1
            candidates["veto_2r"] = all(
                not label["take"]
                and label["pressure"] is not None
                and 0 < sign * (D(label["pressure"]) - current) < D(room)
                for label in labels.values()
            )
    if not path:
        return dict(agreement=agreement, candidates=candidates, by_reviewer={})
    delta = path[-1].close - current
    direction = (
        "NEUTRAL"
        if abs(delta) <= D(prefix["atr"]) / 4
        else "LONG"
        if delta > 0
        else "SHORT"
    )
    scored = {}
    for reviewer, label in labels.items():

        def touched(key):
            if label[key] is None:
                return None
            px = D(label[key])
            return any(row.low <= px <= row.high for row in path)

        scored[reviewer] = dict(
            direction_correct=label["direction"] == direction,
            anchor_touched=touched("anchor"),
            pressure_touched=touched("pressure"),
        )
    return dict(
        delta=_s(delta),
        outcome_direction=direction,
        first_close=_s(path[0].close),
        last_close=_s(path[-1].close),
        high=_s(max(b.high for b in path)),
        low=_s(min(b.low for b in path)),
        agreement=agreement,
        candidates=candidates,
        by_reviewer=scored,
    )


def _summarize(cases, labels):
    grouped = {}
    names = {
        "nearest_anchor": "最近已确认的同侧拐点作为锚定线",
        "nearest_obstacle": "最近已确认的对侧拐点作为阻挡",
        "veto_2r": "最近对侧拐点不足2R时放弃",
    }
    for cohort in ("discovery", "replication"):
        rows = [c for c in cases if c["cohort"] == cohort]

        def rate(values):
            return {
                "matched": sum(x is True for x in values),
                "eligible": sum(x is not None for x in values),
            }

        grouped[cohort] = {
            "cases": len(rows),
            "scored": sum(c["status"] == "SCORED" for c in rows),
            "agreement": {
                k: rate([c["agreement"][k] for c in rows])
                for k in ("direction", "take", "anchor", "pressure")
            },
            "candidates": {k: rate([c["candidates"][k] for c in rows]) for k in names},
            "direction_accuracy": {
                r: rate(
                    [c["by_reviewer"].get(r, {}).get("direction_correct") for c in rows]
                )
                for r in ("A", "B")
            },
            "take_count": {
                r: sum(labels[r][c["case_id"]]["take"] for c in rows)
                for r in ("A", "B")
            },
        }
    passed = [
        name
        for k, name in names.items()
        if all(
            (v := grouped[g]["candidates"][k])["eligible"] >= 4
            and v["matched"] * 5 >= 4 * v["eligible"]
            for g in grouped
        )
    ]
    return grouped, (
        [s + "：两组均通过复现门槛，仅作为研究候选。" for s in passed]
        or ["三条候选均未同时通过发现组和复验组的盲评门槛。"]
    )


def _outcome_path(market, product, contract, cutoff, end):
    # Traverse authoritative trading days rather than requiring coverage beyond the eighth bar.
    start = cutoff.date() + timedelta(days=1)
    path = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        facts = market.calendar_day_facts(symbol=product, since=day, through=day)
        if len(facts) != 1 or facts[0][0] != day or type(facts[0][1]) is not bool:
            return path, "INSUFFICIENT", {"source_reason": "TRADING_CALENDAR_MISSING"}
        if not facts[0][1]:
            continue
        owner = market.dominant_segment_for_day(product, day).contract
        if owner != contract:
            return path, "ROLLOVER_INTERRUPTED", {"next_contract": owner}
        try:
            bars = market.query_contract_trading_days(
                ContractTradingDayQuery(product, contract, BarFrequency.M30, day, day)
            ).bars
        except MarketDataError as exc:
            if exc.code != "DATASET_OR_PARTITION_MISSING":
                raise
            return path, "INSUFFICIENT", {"source_reason": exc.code}
        path.extend(b for b in bars if b.bar_end > cutoff)
        if len(path) >= HORIZON:
            horizon = path[:HORIZON]
            if any(b.is_strict_no_trade or b.low <= 0 for b in horizon):
                return horizon, "INSUFFICIENT", {}
            return horizon, "SCORED", {}
    return path, "INSUFFICIENT", {}


def reveal(windows, prefixes, labels):
    by_id = {r: {label["case_id"]: label for label in labels[r]} for r in ("A", "B")}
    cases = []
    try:
        with SessionLocal() as db, readonly_transaction(db):
            market = build_market_data_service(db)
            for w, stored in zip(windows, prefixes, strict=True):
                prefix, contract, _ = _prefix(market, w)
                case = stored["case_id"]
                if digest(prefix) != digest(
                    {k: v for k, v in stored.items() if k != "case_id"}
                ):
                    _fail("SEALED_PREFIX_CHANGED")
                cutoff = datetime.fromisoformat(w["cutoff"]).astimezone(ZONE)
                end = date.fromisoformat(w["through"])
                path, status, detail = _outcome_path(
                    market, w["product"], contract, cutoff, end
                )
                if any(by_id[r][case].get("route") for r in by_id):
                    from .luyao_sampling import trigger_times
                    detail["first_trigger_at"] = trigger_times(
                        market, w, contract, {r: by_id[r][case] for r in by_id})
                cases.append(
                    dict(
                        case_id=case,
                        contract=contract,
                        **w,
                        status=status,
                        **detail,
                        path_digest=digest(
                            [canonical_bar_source_sha256(b) for b in path]
                        ),
                        future_bars=[
                            dict(at=b.bar_end.isoformat(), **_bar(i, b))
                            for i, b in enumerate(path)
                        ],
                        **_score(
                            prefix,
                            {r: by_id[r][case] for r in by_id},
                            path if status == "SCORED" else [],
                        ),
                    )
                )
                joint = [by_id[r][case] for r in ("A", "B")]
                if (status == "SCORED" and all(label["take"] for label in joint)
                    and joint[0]["direction"] == joint[1]["direction"]):
                    from .luyao_risk_path import reference_path
                    cases[-1]["risk_reference_path"] = reference_path(
                        market, w["product"], contract, cutoff, path, prefix, joint[0]["direction"])
    except (SQLAlchemyError, MarketDataError, CatalogError) as exc:
        raise BacktestError(
            getattr(exc, "code", "LUYAO_BLIND_MARKET_UNAVAILABLE")
        ) from None
    groups, conclusions = _summarize(cases, by_id)
    result = dict(cases=cases, groups=groups, conclusions=conclusions)
    if any(label.get("route") for label in labels["A"]):
        from .luyao_sampling import entry_conclusions, entry_groups
        result["entry_groups"] = entry_groups(cases, by_id)
        result["conclusions"] = entry_conclusions(result["entry_groups"])
    return result
