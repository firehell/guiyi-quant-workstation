"""Prepare one cutoff-only SuBing Original chart from official Canonical bars."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "output/subing-original-blind-v1"
PROTOCOL = ROOT / "docs/research/subing-original-blind-protocol.md"
PROTOCOL_HASH = "b1ffad1ae38ef608da3822a13d33acc41776c115e38cfe9761230ca04a498d29"
CASES = {"01": date(2026, 2, 10), "02": date(2026, 2, 11)}
TZ = ZoneInfo("Asia/Shanghai")
PRODUCT = "jm"
CONTRACT = "JM2605"
CONTEXT = 28


def metadata(market, day, *, recognize_closed=False, recognize_other_rank1=False):
    from app.market_data.research_inputs import ResearchInputError, payload_hash

    calendar = market.calendar_day_facts(symbol=PRODUCT, since=day, through=day)
    if recognize_closed and calendar == ((day, False),):
        raise ResearchInputError("BLIND_TRADING_DAY_CLOSED")
    if calendar != ((day, True),):
        raise ResearchInputError("BLIND_TRADING_DAY_UNPROVEN")
    mapping = market.main_contracts(symbol=PRODUCT, since=day, through=day)
    owners = tuple(row for row in mapping if row.trade_date == day)
    if recognize_other_rank1 and len(owners) == 1 and owners[0].contract != CONTRACT:
        raise ResearchInputError("BLIND_OTHER_RANK1_CONTRACT", diagnostic={"contract": owners[0].contract})
    if len(owners) != 1 or owners[0].contract != CONTRACT:
        raise ResearchInputError("BLIND_RANK1_UNPROVEN")
    windows = market.session_windows(symbol=PRODUCT, trading_day=day)
    daytime = tuple(
        window for window in windows if window.start.astimezone(TZ).date() == day
        and window.end.astimezone(TZ).date() == day
    )
    if not daytime or datetime.now(UTC) < daytime[-1].end:
        raise ResearchInputError("BLIND_DAY_SESSION_UNPROVEN")
    facts = market.historical_metadata_evidence(symbol=PRODUCT, since=day, through=day)
    return windows, daytime, dict(
        metadata_hash=payload_hash(facts), windows=[asdict(w) for w in windows],
        day_windows=[asdict(w) for w in daytime], rank1=owners[0].contract,
        rank1_hash=payload_hash(asdict(owners[0])),
    )


def history(market, frequency, listed, prior_day, prior_close):
    from app.market_data.domain import ContractTradingDayQuery
    from app.market_data.research_inputs import ResearchInputError, validate_series

    result = market.query_contract_trading_days(
        ContractTradingDayQuery(PRODUCT, CONTRACT, frequency, listed, prior_day),
    )
    if result.requested_trading_day_window != (listed, prior_day):
        raise ResearchInputError("BLIND_WARMUP_WINDOW_CHANGED")
    expected = market.expected_contract_replay_endpoints(
        symbol=PRODUCT, contract=CONTRACT, frequency=frequency,
        trading_day=prior_day, cutoff=prior_close, since=listed,
    )
    validate_series(result, product=PRODUCT, contract=CONTRACT, frequency=frequency, expected=expected)
    if result.bars[-1].trading_day != prior_day or result.bars[-1].bar_end != prior_close:
        raise ResearchInputError("BLIND_PRIOR_CLOSE_UNPROVEN")
    return result.bars


def run_factors(frequency, bars):
    from guiyi_quant.indicators.subing_ths import SubingThs15mKernel

    kernel = SubingThs15mKernel(frequency=frequency.value)
    state = kernel.initial_state()
    for bar in bars:
        state, factor = kernel.step(state, float(bar.close), bar_end=bar.bar_end.isoformat())
        yield bar, factor


def factors_row(bar, factor):
    return {
        "bar_end": bar.bar_end.astimezone(TZ),
        "trading_day": bar.trading_day,
        **{k: getattr(bar, k) for k in ("open", "high", "low", "close", "volume")},
        "ema21": factor.ema21, "dif": factor.dif, "dea": factor.dea, "macd": factor.macd,
    }


def select(
    market, case, *, cases=CASES, protocol_hash=PROTOCOL_HASH, recognize_closed=False,
    recognize_other_rank1=False, daily_context_size=0,
):
    from itertools import chain

    from app.market_data.aggregation import bucket_window_for_bar
    from app.market_data.domain import BarFrequency, SeriesKind, SeriesQuery
    from app.market_data.research_inputs import ResearchInputError, payload_hash, validate_series
    from guiyi_quant.indicators.subing_macd import cross_point

    day = cases[case]
    windows, daytime, metadata_evidence = metadata(
        market, day, recognize_closed=recognize_closed, recognize_other_rank1=recognize_other_rank1,
    )
    prior_day = market.previous_trading_day(PRODUCT, day)
    prior_close = market.session_windows(symbol=PRODUCT, trading_day=prior_day)[-1].end
    contract_fact = market.catalog.contract_fact(PRODUCT, CONTRACT)
    if contract_fact.exchange != "DCE" or not contract_fact.listed_date <= day < contract_fact.expired_date:
        raise ResearchInputError("BLIND_CONTRACT_UNPROVEN")
    listed = contract_fact.listed_date
    m15 = BarFrequency.M15
    d1 = BarFrequency.D1
    warm = history(market, m15, listed, prior_day, prior_close)
    daily = history(market, d1, listed, prior_day, prior_close)
    derived_daily = list(run_factors(d1, daily))
    daily_bar, daily_factor = derived_daily[-1]
    if not daily_factor.ready or not daily_factor.valid:
        raise ResearchInputError("BLIND_DAILY_WARMUP_UNPROVEN")
    expected = market.expected_contract_replay_endpoints(
        symbol=PRODUCT, contract=CONTRACT, frequency=m15, trading_day=day,
        since=day, cutoff=daytime[-1].end,
    )
    if (not expected or any(owner != day for _, owner in expected)
            or any(not any(w.start < endpoint <= w.end for w in windows) for endpoint, _ in expected)
            or daytime[-1].end != expected[-1][0]):
        raise ResearchInputError("BLIND_DAY_ENDPOINT_AUTHORITY_MISMATCH")

    def successive_rows():
        for endpoint, owner in expected:
            session = next(w for w in windows if w.start < endpoint <= w.end)
            bucket = bucket_window_for_bar(session, m15, endpoint)
            if bucket.end != endpoint:
                raise ResearchInputError("BLIND_M15_ENDPOINT_INVALID")
            result = market.query(SeriesQuery(
                SeriesKind.CONTRACT, PRODUCT, m15, bucket.start, endpoint, contract=CONTRACT,
            ))
            validate_series(result, product=PRODUCT, contract=CONTRACT,
                            frequency=m15, expected=((endpoint, owner),))
            yield result.bars[0]

    rows = []
    m15_source = []
    day_endpoints = []
    prior_factor = None
    selected = None
    for bar, factor in run_factors(m15, chain(warm, successive_rows())):
        m15_source.append(bar.as_record())
        if not factor.ready or not factor.valid:
            if bar.trading_day == day:
                raise ResearchInputError("BLIND_M15_WARMUP_UNPROVEN")
            prior_factor = None
            continue
        rows.append(factors_row(bar, factor))
        if bar.trading_day == day and any(w.start < bar.bar_end <= w.end for w in daytime):
            if prior_factor is None:
                raise ResearchInputError("BLIND_PREVIOUS_BAR_UNPROVEN")
            day_endpoints.append(bar.bar_end.astimezone(TZ))
            geometry = cross_point((prior_factor.dif, prior_factor.dea), factor.dif, factor.dea)
            if geometry.cross == "GOLDEN":
                selected = geometry
                break
        prior_factor = factor
    if not day_endpoints or (selected is None and day_endpoints[-1] != daytime[-1].end):
        raise ResearchInputError("BLIND_SCAN_INCOMPLETE")
    result = {
        "case": case,
        "status": "FIRST_COMPLETED_GOLDEN_CROSS" if selected else "NO_COMPLETED_GOLDEN_CROSS",
        "contract": CONTRACT, "exchange": "DCE", "frequency": m15.value, "trading_day": day,
        "protocol_sha256": protocol_hash, "day_scan": day_endpoints,
        "provenance": {
            "provider": "RQData Canonical via MarketDataService",
            "time_basis": "historical_completed_endpoint_availability_not_observed",
            "warmup_start_trading_day": listed,
            "warmup_through_trading_day": prior_day,
            "warmup_m15_count": len(warm),
            "daily_count": len(daily),
            "m15_prefix_source_sha256": payload_hash(m15_source),
            "daily_prefix_source_sha256": payload_hash([item.as_record() for item in daily]),
            "m15_formula": factor.formula_version,
            "daily_formula": daily_factor.formula_version,
            **metadata_evidence,
        },
    }
    if selected:
        previous, current = rows[-2:]
        if len(rows) < CONTEXT or previous["volume"] < 0 or current["volume"] < 0:
            raise ResearchInputError("BLIND_M15_CONTEXT_UNPROVEN")
        result.update({
            "cutoff": current["bar_end"], "context": rows[-CONTEXT:],
            "cross_height": selected.height, "cross_distance_from_zero": abs(selected.height),
            "cross_fraction": selected.fraction,
            "volume_ratio": current["volume"] / previous["volume"] if previous["volume"] else None,
            "prior_daily": factors_row(daily_bar, daily_factor),
        })
        if daily_context_size:
            recent_daily = derived_daily[-daily_context_size:]
            if len(recent_daily) != daily_context_size or any(
                not daily_factor.ready or not daily_factor.valid or daily_bar.bar_end >= bar.bar_end
                for daily_bar, daily_factor in recent_daily
            ):
                raise ResearchInputError("BLIND_DAILY_CONTEXT_UNPROVEN")
            result["daily_context"] = [factors_row(item, derived) for item, derived in recent_daily]
    return result


def read_case(
    case, *, cases=CASES, protocol_hash=PROTOCOL_HASH, recognize_closed=False,
    recognize_other_rank1=False, daily_context_size=0,
):
    from sqlalchemy import create_engine
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import CatalogError, MarketCatalog
    from app.market_data.errors import InfrastructureError
    from app.market_data.market_data_service import MarketDataError, MarketDataService
    from app.market_data.research_inputs import ResearchInputError, _wire, safe_diagnostic
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings

    settings, _ = load_private_readonly_settings(
        Path.home() / "Library/Application Support/GuiyiQuant/project.env",
    )
    canonical = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
    engine = create_engine(normalize_database_url(settings["DATABASE_URL"]), connect_args={"connect_timeout": 5})
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=120):
            market = MarketDataService(MarketCatalog(db, canonical), CanonicalMonthlyStore(canonical))
            result = select(
                market, case, cases=cases, protocol_hash=protocol_hash, recognize_closed=recognize_closed,
                recognize_other_rank1=recognize_other_rank1, daily_context_size=daily_context_size,
            )
    except OperationalError:
        raise SystemExit("BLIND_CATALOG_UNREACHABLE") from None
    except (ResearchInputError, MarketDataError, InfrastructureError, CatalogError) as exc:
        status = {
            "BLIND_TRADING_DAY_CLOSED": "NO_TRADING_DAY",
            "BLIND_OTHER_RANK1_CONTRACT": "INELIGIBLE_OTHER_RANK1",
        }.get(exc.code, "DATA_INSUFFICIENT")
        result = dict(case=case, status=status, trading_day=cases[case],
                      protocol_sha256=protocol_hash,
                      diagnostic=safe_diagnostic(exc, product=PRODUCT, stage="blind_selection"))
    finally:
        engine.dispose()
    return _wire(result)


def capture(case, output):
    result = read_case(case)
    output.mkdir(parents=True, exist_ok=True)
    with (output / f"case-{case}.json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    print(f"case-{case} {result['status']}")


def render(case, output, *, title="盲呈现", number=None):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import font_manager, pyplot as plt
    from matplotlib.patches import Rectangle

    body = json.loads((output / f"case-{case}.json").read_text(encoding="utf-8"))
    if body["status"] != "FIRST_COMPLETED_GOLDEN_CROSS":
        return
    rows = body["context"]
    cur, prev = rows[-1], rows[-2]
    daily = body["prior_daily"]
    font = font_manager.FontProperties(fname="/System/Library/Fonts/Hiragino Sans GB.ttc")
    red, green, ema, dif, dea = "#ad2845", "#117965", "#4452a4", "#075984", "#a55013"
    fig, (price, macd, volume) = plt.subplots(
        3, 1, figsize=(12.3, 7.7), sharex=True, facecolor="white",
        gridspec_kw={"height_ratios": (2.2, 1.35, 1.0)}, layout="constrained",
    )
    at = datetime.fromisoformat(body["cutoff"]).astimezone(TZ)
    price.set_title(
        f"{title}第 {int(case) if number is None else number} 题   焦煤 JM2605 · 15 分钟\n"
        f"北京时间 {at:%Y-%m-%d %H:%M}   截至本根完成 K 线",
        loc="left", fontproperties=font, fontsize=17, pad=12,
    )
    recent_daily = body.get("daily_context")
    if recent_daily:
        daily_title = "此前已完成日线\n" + "\n".join(
            f"{row['trading_day']}   收 {Decimal(row['close']):.1f}   EMA21 {row['ema21']:.2f}"
            for row in recent_daily
        )
    else:
        daily_title = (f"上一已完成日线 {daily['trading_day']}\n"
                       f"收盘 {Decimal(daily['close']):.1f}   EMA21 {daily['ema21']:.2f}")
    price.set_title(daily_title, loc="right", fontproperties=font, fontsize=11, pad=12)
    for i, row in enumerate(rows):
        opening, high, low, close, lots = (float(row[k]) for k in ("open", "high", "low", "close", "volume"))
        color = red if close >= opening else green
        price.vlines(i, low, high, color=color, linewidth=1.0)
        price.add_patch(Rectangle((i - .31, min(opening, close)), .62, max(abs(close - opening), .05),
                                  color=color))
        volume.bar(i, lots / 1000, color=color, width=.62)
    price.plot([row["ema21"] for row in rows], color=ema, label="EMA21", linewidth=1.25)
    macd.plot([row["dif"] for row in rows], color=dif, label="DIF", linewidth=1.4)
    macd.plot([row["dea"] for row in rows], color=dea, label="DEA", linewidth=1.4)
    macd.axhline(0, color="#626d78", linewidth=.8, linestyle="--", label="零轴")
    for ax in (price, macd):
        ax.legend(loc="upper left", frameon=False, ncols=3, prop=font)
    macd.set_title(
        f"金叉交点 {body['cross_height']:+.4f}   距零轴 {body['cross_distance_from_zero']:.4f}"
        f"   当根 DIF {cur['dif']:+.4f}   DEA {cur['dea']:+.4f}",
        loc="right", fontproperties=font, fontsize=11,
    )
    macd.scatter([len(rows) - 2 + body["cross_fraction"]], [body["cross_height"]],
                 s=38, facecolor="white", edgecolor="#202a35", linewidth=1.4, zorder=5)
    ratio = "" if body["volume_ratio"] is None else f"   比值 {Decimal(body['volume_ratio']):.3f}"
    volume.set_title(
        f"本根 {Decimal(cur['volume']):,.0f} 手   前根 {Decimal(prev['volume']):,.0f} 手{ratio}",
        loc="right", fontproperties=font, fontsize=11,
    )
    ticks = (0, 5, 10, 15, 20, 24, 27)
    volume.set_xticks(ticks, [datetime.fromisoformat(rows[i]["bar_end"]).strftime("%m-%d\n%H:%M") for i in ticks])
    for ax, label in zip((price, macd, volume), ("价格", "MACD", "成交量（千手）"), strict=True):
        ax.set_ylabel(label, fontproperties=font, fontsize=11)
        ax.axvspan(len(rows) - 1.5, len(rows) - .5, facecolor="#efaf37", alpha=.17, linewidth=0)
        ax.set_xlim(-.55, len(rows) - .40)
        ax.grid(axis="y", color="#dfe4e8", linewidth=.65)
        ax.spines[["top", "right"]].set_visible(False)
    target = output / f"case-{case}.png"
    with target.open("xb") as stream:
        fig.savefig(stream, format="png", dpi=150, facecolor="white")
    plt.close(fig)
    print(target)


def require_first_case_sealed(output, *, cases=CASES, protocol_hash=PROTOCOL_HASH):
    """Prevent Case 02 warmup from exposing the unreviewed rest of Case 01."""
    try:
        original = (output / "case-01.json").read_bytes()
        first = json.loads(original)
        if (first["case"] != "01" or first["trading_day"] != cases["01"].isoformat()
                or first["protocol_sha256"] != protocol_hash):
            raise ValueError
        if first["status"] == "NO_COMPLETED_GOLDEN_CROSS" and first["day_scan"]:
            return
        if first["status"] == "DATA_INSUFFICIENT" and first["diagnostic"]["code"]:
            return
        if first["status"] == "NO_TRADING_DAY" and first["diagnostic"]["code"] == "BLIND_TRADING_DAY_CLOSED":
            return
        if first["status"] != "FIRST_COMPLETED_GOLDEN_CROSS":
            raise ValueError
        seal = json.loads((output / "case-01-owner-seal.json").read_bytes())
        if (seal["protocol_sha256"] != protocol_hash
                or seal["case_sha256"] != sha256(original).hexdigest()):
            raise ValueError
        recorded = datetime.fromisoformat(seal["recorded_at"])
        if recorded.tzinfo is None or recorded > datetime.now(UTC):
            raise ValueError
        if seal["near_zero"] not in ("YES", "NO", "UNSURE"):
            raise ValueError
        choices = "OPEN_LONG", "NO_OPEN_LONG", "UNSURE"
        if any(seal[key] not in choices for key in ("actual_volume", "equal_volume")):
            raise ValueError
        terminal = (("FINISHED", "OWNER_ENDED") if seal["actual_volume"] == "OPEN_LONG"
                    else ("NOT_STARTED",))
        if seal["holding_status"] not in terminal:
            raise ValueError
    except (OSError, TypeError, ValueError, KeyError):
        raise SystemExit("BLIND_FIRST_CASE_NOT_SEALED") from None


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Case 02 requires a terminal Case 01 or case-01-owner-seal.json with "
        "protocol_sha256, case_sha256, recorded_at (ISO 8601 with timezone), "
        "near_zero (YES/NO/UNSURE), actual_volume and equal_volume (OPEN_LONG/NO_OPEN_LONG/UNSURE), "
        "and holding_status (NOT_STARTED/FINISHED/OWNER_ENDED). Record only the owner's actual answers.",
    )
    parser.add_argument("case", choices=CASES, help="Use 02 only after sealing the first case")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--render", action="store_true")
    args = parser.parse_args()
    if sha256(PROTOCOL.read_bytes()).hexdigest() != PROTOCOL_HASH:
        parser.error("BLIND_PROTOCOL_CHANGED")
    if args.case == "02":
        require_first_case_sealed(args.output)
    (render if args.render else capture)(args.case, args.output)


if __name__ == "__main__":
    main()
