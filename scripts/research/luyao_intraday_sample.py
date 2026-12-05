"""Read-only physical minute sample for the independent Luyao flow proxy."""

from collections import Counter
from dataclasses import asdict
from hashlib import sha256

from app.market_data.domain import BarFrequency, ContractTradingDayQuery, canonical_bar_source_sha256
from guiyi_quant.luyao_intraday import FLOW_PROFILE_ID, FlowMinute, flow_replay


def flow_report(market, product, contract, since, through):
    request = ContractTradingDayQuery(product, contract, BarFrequency.M1, since, through)
    result = market.query_contract_trading_days(request)
    if result.requested_trading_day_window != (since, through):
        raise ValueError("FLOW_WINDOW_CLIPPED")
    bars = result.bars
    if not bars:
        raise ValueError("FLOW_WINDOW_EMPTY")
    windows = {day: market.session_windows(symbol=product, trading_day=day)
               for day in dict.fromkeys(b.trading_day for b in bars)}
    minutes = []
    digest = sha256()
    for bar in bars:
        matching = [w for w in windows[bar.trading_day] if w.start < bar.bar_end <= w.end]
        if len(matching) != 1:
            raise ValueError("FLOW_SESSION_OR_CONTRACT_MISMATCH")
        minutes.append(FlowMinute(request.contract, matching[0].start.isoformat(), bar.bar_end, bar.bar_end,
                                  bar.high, bar.low, bar.close, bar.volume, bar.open_interest, bar.is_strict_no_trade))
        digest.update(bytes.fromhex(canonical_bar_source_sha256(bar)))
    observations = flow_replay(minutes, contract=request.contract, as_of=minutes[-1].bar_end)
    return dict(
        profile_id=FLOW_PROFILE_ID, source="MarketDataService · RQData 历史物理合约 1m",
        physical_contract=request.contract, frequency="1m", since=since.isoformat(), through=through.isoformat(),
        source_revision=digest.hexdigest(), bars=len(minutes), observed_sessions=len({b.session for b in minutes}),
        count=len(observations), counts_by_side=dict(Counter(o.side for o in observations)),
        clock_policy="historical bar_end models availability; decisions strictly later",
        examples=[{k: str(v) if k not in ("bar_end", "available_at") else v.isoformat()
                   for k, v in asdict(o).items()} for o in observations[:10]],
    )
