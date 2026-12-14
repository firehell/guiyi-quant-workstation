"""Preregistered prefix-only study sampling for the Backtest Center."""

from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json

from .codec import digest, encode

from app.backtest_center.luyao_intraday import FlowMinute, flow_replay
from app.market_data.domain import (
    BarFrequency,
    ContractTradingDayQuery,
    canonical_bar_source_sha256,
)
from .errors import BacktestError

DESIGN = "luyao_entry_2024h2_2025h1_v1"
# Disjoint instruments and separated calendar periods. Within a cohort each instrument
# contributes at most one accepted window. Keep the unconditioned slots independent.
COHORTS = {
    "discovery": (
        date(2024, 7, 1),
        "c rm ma sr l pp",
        "y oi m ta al fg zn eg au ag sf sm",
    ),
    "replication": (
        date(2025, 3, 3),
        "hc ru sa rb cu cf",
        "bu ss sn eb pg v ni jd lh sc sp a",
    ),
}
NATURAL_QUOTA = 3
ROUTE_QUOTA = 3
SESSION_BUDGET = 40


def sampling_prefix(market, window, contract, cutoff, prefix):
    from .luyao_blind_market import _bar, _s

    day, product = cutoff.date(), window["product"]
    result = market.query_contract_trading_days(
        ContractTradingDayQuery(product, contract, BarFrequency.M1, day, day)
    )
    bars = result.bars
    if (
        result.requested_trading_day_window != (day, day)
        or not bars
        or bars[-1].bar_end != cutoff
    ):
        raise BacktestError("BLIND_MINUTE_COVERAGE")
    sessions = market.session_windows(symbol=product, trading_day=day)
    minutes, payload = [], []
    for i, bar in enumerate(bars):
        matched = [
            n
            for n, session in enumerate(sessions)
            if session.start < bar.bar_end <= session.end
        ]
        if len(matched) != 1 or bar.bar_end > cutoff:
            raise BacktestError("BLIND_MINUTE_SESSION")
        minutes.append(
            FlowMinute(
                contract,
                str(matched[0]),
                bar.bar_end,
                bar.bar_end,
                bar.high,
                bar.low,
                bar.close,
                bar.volume,
                bar.open_interest,
                bar.is_strict_no_trade,
            )
        )
        payload.append({**_bar(i, bar), "session": matched[0]})
    try:
        observations = flow_replay(minutes, contract=contract, as_of=cutoff)
    except ValueError as exc:
        raise BacktestError("BLIND_MINUTE_INPUT_UNVERIFIED") from exc
    low = min(Decimal(d["l"]) for d in prefix["daily"])
    high = max(Decimal(d["h"]) for d in prefix["daily"])
    index = {b.bar_end: i for i, b in enumerate(bars)}
    return dict(
        minute_bars=payload,
        minute_source_digest=sha256(
            b"".join(bytes.fromhex(canonical_bar_source_sha256(b)) for b in bars)
        ).hexdigest(),
        flow_observations=[
            dict(
                i=index[o.bar_end],
                side=o.side,
                close=_s(o.close),
                volume=_s(o.volume),
                oi_change=_s(o.open_interest_change),
            )
            for o in observations
        ],
        daily_range_location=dict(low=_s(low), high=_s(high), lookback=20),
    )


def opportunity(prefix, route):
    from .luyao_blind_market import _levels

    if route == "ANCHOR":
        # The event and the nearest obstacle were both known by cutoff. This samples
        # opportunities for manual review, including subsequently rejected setups.
        for e in prefix["observations"]:
            if e["i"] < len(prefix["bars"]) - 8:
                continue
            _, obstacle, veto = _levels(prefix, e["side"])
            if obstacle is not None and veto is False:
                return True
        return False
    low, high = (Decimal(prefix["daily_range_location"][k]) for k in ("low", "high"))
    if low >= high:
        return False
    for e in prefix["flow_observations"]:
        if e["i"] < len(prefix["minute_bars"]) - 30:
            continue
        position = (Decimal(e["close"]) - low) / (high - low)
        if (
            e["side"] == "LONG"
            and position <= Decimal(".2")
            or e["side"] == "SHORT"
            and position >= Decimal(".8")
        ):
            return True
    return False


def select_windows(store):
    from .luyao_blind import _check_unseen, _preview_reader
    from .luyao_blind_market import (
        SessionLocal,
        readonly_transaction,
        build_market_data_service,
        _prefix,
        ZONE,
    )
    from app.market_data.market_data_service import MarketDataError
    from app.market_data.catalog import CatalogError

    selected, audit = [], []
    with (
        SessionLocal() as db,
        readonly_transaction(db),
        store.connection() as archive,
        _preview_reader(store) as preview,
    ):
        market = build_market_data_service(db)
        for cohort, (start, natural_products, opportunity_products) in COHORTS.items():
            used = set()
            for arm, route, quota in (
                ("natural", None, NATURAL_QUOTA),
                ("opportunity", "ANCHOR", ROUTE_QUOTA),
                ("opportunity", "ABSOLUTE_REVERSAL", ROUTE_QUOTA),
            ):
                products = (
                    natural_products if arm == "natural" else opportunity_products
                ).split()
                counts, chosen = Counter(), 0
                for n in range(SESSION_BUDGET):
                    day = start + timedelta(days=n)
                    if day.weekday() >= 5:
                        continue
                    for product in products:
                        if product in used:
                            continue
                        cutoff = datetime.combine(
                            day, datetime.min.time(), ZONE
                        ).replace(hour=15)
                        w = dict(
                            product=product,
                            since=str(day - timedelta(days=14)),
                            cutoff=cutoff.isoformat(),
                            through=str(day + timedelta(days=7)),
                            cohort=cohort,
                            sampling_arm=arm,
                        )
                        try:
                            _check_unseen(archive, [w], preview)
                            if market.calendar_day_facts(
                                symbol=product, since=day, through=day
                            ) != ((day, True),):
                                counts["closed_or_unknown"] += 1
                                continue
                            p, _, first = _prefix(market, w)
                            _check_unseen(
                                archive, [{**w, "_visible_since": first}], preview
                            )
                            accept = route is None or opportunity(p, route)
                        except (MarketDataError, CatalogError, BacktestError) as exc:
                            counts[exc.code] += 1
                            continue
                        if not accept:
                            counts["screen_miss"] += 1
                            continue
                        selected.append(w)
                        used.add(product)
                        chosen += 1
                        if chosen == quota:
                            break
                    if chosen == quota:
                        break
                audit.append(
                    dict(
                        cohort=cohort,
                        arm=arm,
                        route=route,
                        selected=chosen,
                        requested=quota,
                        skipped=dict(counts),
                    )
                )
    return selected, audit


def trigger_times(market, window, contract, labels):
    result = {}
    day = date.fromisoformat(window["cutoff"][:10])
    product = window["product"]
    timelines = {}
    for reviewer, label in labels.items():
        i = label.get("trigger_i")
        if i is None:
            result[reviewer] = None
            continue
        flow = label["route"] == "ABSOLUTE_REVERSAL"
        freq = BarFrequency.M1 if flow else BarFrequency.M30
        if freq not in timelines:
            start = day if flow else date.fromisoformat(window["since"])
            timelines[freq] = market.query_contract_trading_days(
                ContractTradingDayQuery(product, contract, freq, start, day)
            ).bars
        result[reviewer] = timelines[freq][i].bar_end.isoformat()
    return result


def entry_groups(cases, labels):
    groups = {}
    for c in cases:
        key = (c.get("sampling_arm") or "manual") + "_" + c["cohort"]
        stats = groups.setdefault(
            key,
            dict(
                cases=0,
                both_take=0,
                one_take=0,
                both_skip=0,
                same_side_route=0,
                same_first_trigger=0,
                scored=0,
            ),
        )
        a, b = (labels[r][c["case_id"]] for r in ("A", "B"))
        takes = int(a["take"]) + int(b["take"])
        stats["cases"] += 1
        stats[("both_skip", "one_take", "both_take")[takes]] += 1
        stats["scored"] += int(c["status"] == "SCORED")
        if takes == 2 and a["route"] == b["route"] and a["direction"] == b["direction"]:
            stats["same_side_route"] += 1
            times = c["first_trigger_at"]
            stats["same_first_trigger"] += int(
                times["A"] is not None and times["A"] == times["B"]
            )
    return groups


def entry_conclusions(groups):
    arm_names = {"natural": "自然抽样", "opportunity": "机会筛选", "manual": "手工选窗"}
    cohort_names = {"discovery": "发现组", "replication": "复验组"}
    lines = []
    for key, group in groups.items():
        arm, cohort = key.split("_")
        lines.append(
            f"{arm_names[arm]}·{cohort_names[cohort]}共 {group['cases']} 例，"
            f"双方做 {group['both_take']} 例，单方做 {group['one_take']} 例，"
            f"双方放弃 {group['both_skip']} 例；同向同路线且首次触发时刻一致 {group['same_first_trigger']} 例。"
        )
    if not any(g["both_take"] for g in groups.values()):
        lines.append("本批没有共同决定做的案例，开仓一致性与持仓退出缺少可验证样本。")
    return lines


def selection_audit(windows, counts, *, provenance, source_hashes=None):
    """Counts are screening attempts per route, not deduplicated windows across routes."""
    screens = []
    cursor = 0
    for cohort, (start, natural, opportunities) in COHORTS.items():
        for arm, route, quota in (
            ("natural", None, NATURAL_QUOTA),
            ("opportunity", "ANCHOR", ROUTE_QUOTA),
            ("opportunity", "ABSOLUTE_REVERSAL", ROUTE_QUOTA),
        ):
            index = len(screens)
            if index >= len(counts):
                raise BacktestError("BLIND_SAMPLING_AUDIT_INVALID")
            row = counts[index]
            n = row["selected"]
            excluded = row["skipped"]
            if (row["cohort"], row["arm"], row["route"], row["requested"]) != (
                cohort,
                arm,
                route,
                quota,
            ) or (
                type(n) is not int
                or not 0 <= n <= quota
                or cursor + n > len(windows)
                or not all(type(x) is int and x >= 0 for x in excluded.values())
            ):
                raise BacktestError("BLIND_SAMPLING_AUDIT_INVALID")
            products = (natural if arm == "natural" else opportunities).split()
            picked = windows[cursor : cursor + n]
            if any(
                w["cohort"] != cohort
                or w.get("sampling_arm") != arm
                or w["product"] not in products
                for w in picked
            ):
                raise BacktestError("BLIND_SAMPLING_AUDIT_WINDOW_MISMATCH")
            screens.append(
                dict(
                    cohort=cohort,
                    arm=arm,
                    route=route,
                    start=str(start),
                    products=products,
                    requested=quota,
                    selected=n,
                    excluded=excluded,
                    attempts=n + sum(excluded.values()),
                    selected_case_ids=[
                        f"W{i:02d}" for i in range(cursor + 1, cursor + n + 1)
                    ],
                )
            )
            cursor += n
    if cursor != len(windows) or len(counts) != len(screens):
        raise BacktestError("BLIND_SAMPLING_AUDIT_INVALID")
    return dict(
        design=DESIGN,
        provenance=provenance,
        calendar_day_budget_per_screen=SESSION_BUDGET,
        windows_digest=digest(windows),
        attempts=sum(r["attempts"] for r in screens),
        screens=screens,
        source_hashes=source_hashes or {},
    )


def read_sampling_audit(db, study_id):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='bt_luyao_sampling_audit'"
    ).fetchone():
        return None
    row = db.execute(
        "SELECT payload, payload_digest FROM bt_luyao_sampling_audit WHERE study_id=?",
        (study_id,),
    ).fetchone()
    if not row:
        return None
    audit = json.loads(row[0])
    if digest(audit) != row[1]:
        raise BacktestError("BLIND_ARCHIVE_DIGEST_MISMATCH")
    return audit


def store_sampling_audit(db, study, audit, *, expected_prefix):
    windows = [
        {k: v for k, v in w.items() if k != "_visible_since"}
        for w in json.loads(study["windows"])
    ]
    if (
        study["request_key"] != DESIGN
        or study["prefix_digest"] != expected_prefix
        or audit["windows_digest"] != digest(windows)
    ):
        raise BacktestError("BLIND_SAMPLING_AUDIT_WINDOW_MISMATCH")
    record = {**audit, "prefix_digest": expected_prefix}
    existing = read_sampling_audit(db, study["study_id"])
    if existing is not None:
        if existing != record:
            raise BacktestError("BLIND_SAMPLING_AUDIT_CONFLICT")
        return
    db.execute("""CREATE TABLE IF NOT EXISTS bt_luyao_sampling_audit (
        study_id TEXT PRIMARY KEY REFERENCES bt_luyao_blind(study_id),
        payload TEXT NOT NULL, payload_digest TEXT NOT NULL)""")
    db.execute(
        "INSERT INTO bt_luyao_sampling_audit VALUES (?,?,?)",
        (study["study_id"], encode(record), digest(record)),
    )


def create_sampled_study(store):
    """Select and enroll via the same two-lock archive. Idempotent across API retries."""
    from .luyao_blind import _exists, _study, _view, create_study, CreateStudy

    with store.connection() as db:
        row = (
            db.execute(
                "SELECT study_id FROM bt_luyao_blind WHERE request_key=?", (DESIGN,)
            ).fetchone()
            if _exists(db)
            else None
        )
        if row:
            return _view(db, _study(db, row[0]))
    windows, counts = select_windows(store)
    if any(
        sum(c["selected"] for c in counts if c["cohort"] == group) < 3
        for group in COHORTS
    ):
        raise BacktestError("BLIND_SAMPLING_GROUP_COVERAGE_INSUFFICIENT")
    # Codes and order are fixed before suffixes are read. An unfilled quota is retained.
    return create_study(
        store,
        CreateStudy(
            request_key=DESIGN, windows=windows, review_mode="ENTRY_MANAGEMENT"
        ),
        sampling_audit=selection_audit(windows, counts, provenance="AT_ENROLLMENT"),
    )
