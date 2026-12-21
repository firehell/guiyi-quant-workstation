"""Completed chart signals. Execution and PnL belong to the pinned Backtest Run."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from guiyi_quant.newow.escape_d123 import calculate_escape_series
from guiyi_quant.newow.historical_path import build_historical_path
from guiyi_quant.newow.profile import NEWOW_TREND_D1_PAGE_V2
from guiyi_quant.newow.subplots import calculate_zhaoyao_mirror


def _risk_hits(frames, reduce_ends):
    """Use the full calculation prefix for repainting geometry, not the viewport."""
    tail = frames[-1].bar
    bars = []
    for frame in reversed(frames):
        item = frame.bar
        if (item.calculation_segment_id != tail.calculation_segment_id
                or item.bar.physical_contract != tail.bar.physical_contract
                or item.bar.segment_id != tail.bar.segment_id):
            break
        bars.append(item.bar)
    bars.reverse()
    if len(bars) < 2:
        return None
    mirror = calculate_zhaoyao_mirror(tuple(bars))
    # Last six escape tests need the prior MA120, not an unbounded history.
    escape = calculate_escape_series(tuple(bars[-126:]), profile=NEWOW_TREND_D1_PAGE_V2)
    hits = {}
    for ago, bar in enumerate(reversed(bars[-6:])):
        if not bar.observation_eligible:
            continue
        for label, matched in (
            ("逃顶", bool(escape[-1-ago].markers)),
            ("小心", mirror is not None and mirror.caution[-1-ago] == 50),
            ("J减仓", ago <= 3 and bar.bar_end in reduce_ends),
        ):
            if matched and label not in hits:
                hits[label] = dict(label=label, ago=ago, day=bar.trading_day.isoformat(), end=bar.bar_end.isoformat())
    return list(hits.values())


def project_chart_study(replay, cutoff, anchor, *, fusion, reduce_ends):
    """Same owner and cutoff as the chart. Never infer a trade from the visible slice."""
    identity = replay.identity
    end = anchor.bar.bar
    if replay.frames[-1].bar != anchor.bar or not end.observation_eligible or end.bar_end > cutoff:
        return None
    first = anchor.bar
    for frame in reversed(replay.frames):
        item = frame.bar
        if (not item.bar.observation_eligible or item.calculation_segment_id != anchor.bar.calculation_segment_id
                or item.bar.physical_contract != end.physical_contract or item.bar.segment_id != end.segment_id):
            break
        first = item
    return dict(version="newow_chart_study_v2", executable=False,
                guard_version="newow_signal_guard_v3532_v1", risk_hits=_risk_hits(replay.frames, reduce_ends),
                strategy="dual_fusion" if fusion else identity.strategy.value, frequency=identity.frequency.value,
                physical_contract=end.physical_contract, segment_id=end.segment_id,
                calculation_segment_id=anchor.bar.calculation_segment_id, bar_end=end.bar_end.isoformat(),
                since=first.bar.trading_day.isoformat(), first_end=first.bar.bar_end.isoformat(),
                through=end.trading_day.isoformat())


@dataclass(frozen=True, eq=False)
class WorkstationPath:
    """Request-local input. Never reuse a path across Run or chart snapshots."""
    study: dict | None
    bars: tuple
    account: dict | None

    @property
    def cache_key(self):
        study, account = self.study or {}, self.account or {}
        return ("native_fills_v1", study.get("strategy"), study.get("frequency"), study.get("bar_end"),
                study.get("physical_contract"), study.get("segment_id"), study.get("calculation_segment_id"),
                study.get("first_end"), account.get("status"), account.get("source"),
                account.get("run_id"), account.get("result_digest"))

    def project(self, *, daily, weekly, cutoff, strategy, price_overrides, calendar_context, **_):
        from .path_calendar import apply_path_date

        account, study = self.account, self.study
        empty = dict(version="guiyi_backtest_path_v1", reference_policy="native_fills", status="unavailable",
                     reason="BACKTEST_SCOPE_UNAVAILABLE", buys=[], sells=[], background=[], eta=None, holding=False,
                     current=None, target=None, cost=None, page_parity=False, executable=False)
        if not account or account["status"] != "ready" or not study:
            return empty
        last = self.bars[-1]
        contract, segment = last.bar.physical_contract, last.bar.segment_id
        start = datetime.fromisoformat(study["first_end"])
        # The exchange snapshot uses a strict-before cutoff one microsecond after the session.
        if (cutoff - last.bar.bar_end not in (timedelta(0), timedelta(microseconds=1))
                or last.bar.bar_end != datetime.fromisoformat(study["bar_end"]) or not last.bar.observation_eligible):
            return empty

        def owned(other):
            frames = [f for f in other.frames if f.bar.bar.observation_eligible and f.bar.bar.bar_end <= cutoff
                      and (f.bar.bar.physical_contract, f.bar.bar.segment_id) == (contract, segment)] if other else []
            return [f for f in frames if f.bar.calculation_segment_id == frames[-1].bar.calculation_segment_id]

        def local(at):
            return at.astimezone(ZoneInfo("Asia/Shanghai")).isoformat()

        def sample(row):
            if not row or row["contract"] != contract:
                return None
            entry, exit_leg = row["entry"], row["exit"]
            opened = datetime.fromisoformat(entry["at"])
            if opened < start:
                return None
            result = dict(buyDate=local(opened), buyTradingDay=entry["day"], buyPrice=entry["price"])
            if exit_leg:
                result.update(sellDate=local(datetime.fromisoformat(exit_leg["at"])),
                              sellTradingDay=exit_leg["day"], sellPrice=exit_leg["price"])
            return result

        trades = [item for row in reversed(account["closed"]) if (item := sample(row))]
        opened = sample(account["opened"])
        if account["opened"] and not opened:
            return empty
        dates = [local(item.bar.bar_end) for item in self.bars if item.bar.bar_end >= start]
        daily_dates = [f.bar.bar.trading_day.isoformat() for f in owned(daily)]
        weekly_signals = [dict(date=local(a.bar_end), type="buy" if a.kind.value == "BUILD" else "sell")
                          for f in owned(weekly) for a in f.actions if a.kind.value in ("BUILD", "CLEAR")
                          and strategy != "fusion"]
        path = build_historical_path(
            trades=trades, open_reference=opened, unified_trueup=True, kline_dates=dates, daily_dates=daily_dates,
            period=study["frequency"], today=local(cutoff)[:10], trading_day=study["through"],
            current=str(last.bar.close), target=price_overrides["target"], cost=price_overrides["cost"],
            weekly_signals=weekly_signals,
        )
        path.update(version=empty["version"], reference_policy=empty["reference_policy"])
        if path["status"] == "ready":
            apply_path_date(path, calendar_context, last.bar.trading_day)
        path["source"] = dict(
            run_id=account["run_id"], result_digest=account["result_digest"], source=account["source"],
            physical_contract=contract, segment_id=segment, calculation_segment_id=last.calculation_segment_id,
            frequency=study["frequency"], bar_end=local(last.bar.bar_end), as_of=local(cutoff), strategy=strategy,
            trading_day=study["through"], snapshot_trading_day=study["through"],
            calendar_identity=(calendar_context or {}).get("identity"),
            price_source="canonical_channel_not_private_batch",
            background_status="ready" if path["background"] else "unavailable",
        )
        return path
