"""Authenticated Plus state and physical-input prefixes at a timeline day close."""

from datetime import date, datetime
from decimal import Decimal
from itertools import count

from .codec import digest
from .errors import BacktestError
from .incremental import TIMELINE_VERSION, _restore_native, capture_native, cost_prefix
from .native_strategy import decode_strategy_state, encode_strategy_state


def input_prefix(legs, rank1, through):
    prefix = []
    for leg in legs:
        if leg.config.start > through:
            break
        last = min(through, next(reversed(leg.packet.days)))
        prefix.append({"contract": leg.contract, "start": leg.config.start.isoformat(),
                       "warmup": leg.config.warmup_start.isoformat(),
                       "market": leg.packet.prefix_by_day[last], "costs": cost_prefix(leg.costs, last),
                       "signals": [proof for proof in leg.config.signal_publications
                                   if proof["bar"]["trading_day"] <= through.isoformat()]})
    return digest({"legs": prefix, "mapping": [row for row in rank1 if row["trading_day"] <= through.isoformat()]})


def capture(run):
    leg = run.legs[run.active]
    through = next(reversed(run.days))
    if any(item.outstanding is not None or item.awaiting_submission is not None or item.rows
           for item in run.legs) or run.before_settlement is not None:
        raise BacktestError("BACKTEST_INCREMENTAL_ENGINE_STATE_INVALID")
    entry = leg.witness.open_fill
    return {
        "version": TIMELINE_VERSION, "through": through.isoformat(), "settled_at": run.settlements[-1]["at"],
        "prefix": input_prefix(run.legs, run.rank1, through), "active": run.active,
        "native": capture_native(run), "daily_equity": list(run.native_daily_equity.items()),
        "instruments": [item.instrument_identity for item in run.legs[:leg.index + 1]],
        "strategy": encode_strategy_state(leg.state), "fills_hash": leg.fills_hash,
        "account_as_of": leg.account_as_of.isoformat(), "cash_basis": str(leg.witness.cash_basis),
        "open_fill": entry["native_trade_id"] if entry else None,
        "open_price": str(entry["economic_price"]) if entry else None,
        "open_fee": str(entry["economic_fee"]) if entry else None,
        "settlement_basis": str(leg.witness.settlement_basis) if entry else None,
        "warmup_seeded": not leg.signal_warmup,
        "late_publications": [[leg.contract, queued.bar.bar.bar_end.isoformat()] for queued in leg.pending_publications],
    }


def verify(run, source):
    try:
        state, result = source["checkpoint"], source["result"]
        through = date.fromisoformat(state["through"])
        settlement = result["report"]["native_settlements"][-1]
        active = run.days[through]
        settled_at = datetime.fromisoformat(state["settled_at"])
        if (state["version"] != TIMELINE_VERSION or settled_at.utcoffset() is None
                or state["through"] != settlement["trading_day"] or state["settled_at"] != settlement["at"]
                or state["through"] != result["equity"][-1]["trading_day"] or active.index != state["active"]):
            raise ValueError
        if input_prefix(run.legs, run.rank1, through) != state["prefix"]:
            raise BacktestError("BACKTEST_INCREMENTAL_PREFIX_CHANGED")
        following = next((day for day in run.execution_days if day > through), None)
        if following is None:
            raise BacktestError("BACKTEST_INCREMENTAL_NO_NEW_TRADING_DAY")
        if next(session.start for session in run.days[following].packet.sessions if session.day == following) <= settled_at:
            raise ValueError
        return through, following
    except BacktestError:
        raise
    except (KeyError, TypeError, ValueError, IndexError, StopIteration):
        raise BacktestError("BACKTEST_CHECKPOINT_INVALID") from None


def restore(run, source, through):
    from rqalpha.model.order import Order
    from rqalpha.model.trade import Trade

    from .native_plus import _published_payload

    state, result = source["checkpoint"], source["result"]
    report = result["report"]
    leg = run.legs[state["active"]]
    try:
        if [item.instrument_identity for item in run.legs[:leg.index + 1]] != state["instruments"]:
            raise BacktestError("BACKTEST_INCREMENTAL_PREFIX_CHANGED")
        _restore_native(run, state["native"], datetime.fromisoformat(state["settled_at"]))
        run.active = leg.index
        run.fills = list(report["native_fills"])
        run.settlements = list(report["native_settlements"])
        run.equity = list(result["equity"])
        run.peak = max(run.config.initial_capital, *(Decimal(row["equity"]) for row in run.equity))
        run.native_daily_equity = dict(state["daily_equity"])
        prior_rolls = report["rollovers"]
        if len(prior_rolls) != run.active:
            raise ValueError
        run.rollovers[:run.active] = [dict(roll) for roll in prior_rolls]
        run.legs[0].first_evaluation_state = report["first_evaluation_state"]
        late = {(contract, datetime.fromisoformat(stamp)) for contract, stamp in state["late_publications"]}
        def projected(row, clock):
            return clock in row and (row.get("contract"), datetime.fromisoformat(row[clock])) in late

        attempts = [row for row in report["attempts"] if not projected(row, "signal_bar_end")]
        run.previous = {
            "trades": [row for row in result["trades"] if row["status"] == "CLOSED"],
            "bars": [row for row in result["bars"] if not projected(row, "at")],
            "markers": [row for row in result["markers"] if not projected(row, "at")],
            "attempts": attempts,
            "strategy_hints": [row for row in report["strategy_hints"] if not projected(row, "bar_end")],
        }
        leg.state = decode_strategy_state(state["strategy"])
        leg.fills_hash = state["fills_hash"]
        leg.account_as_of = datetime.fromisoformat(state["account_as_of"])
        leg.witness.cash_basis = Decimal(state["cash_basis"])
        position = {}
        if (entry := state["open_fill"]) is not None:
            old = next(row for row in run.fills if row["native_trade_id"] == entry and row["contract"] == leg.contract)
            leg.witness.open_fill = {**old, "economic_price": Decimal(state["open_price"]),
                                     "economic_fee": Decimal(state["open_fee"]), "day": date.fromisoformat(old["trading_day"])}
            leg.witness.settlement_basis = Decimal(state["settlement_basis"])
            position[leg.contract] = old["quantity"]
        original = run.settlements[-1]
        prior = leg.packet.days[through]
        if run.positions() != position or original["positions"] != position:
            raise ValueError
        for native in run.account.get_positions():
            if native.quantity:
                native.update_last_price(float(prior.settlement))
        run.router.routes[leg.contract].begin_settlement(through, leg.instrument)
        restored, equity = leg.witness.account(run.account, through, prior.settlement,
                                               leg.costs.settlement_long_margin(through), settled=True)
        if restored != original["after"] or equity != Decimal(run.equity[-1]["equity"]):
            raise BacktestError("BACKTEST_INCREMENTAL_ENGINE_STATE_INVALID")
        max_order = max((int(row["native_order_id"]) for row in attempts if row.get("native_order_id")), default=0)
        max_trade = max((int(row["native_trade_id"]) for row in run.fills), default=0)
        Order.order_id_gen = count(max(next(Order.order_id_gen), max_order + 1))
        Trade.trade_id_gen = count(max(next(Trade.trade_id_gen), max_trade + 1))
        if leg.publication_signals:
            if state["warmup_seeded"]:
                leg.signal_warmup = ()
            pending = [leg.published[datetime.fromisoformat(stamp)] for _, stamp in state["late_publications"]]
            if len(late) != len(pending) or any((leg.contract, pub.bar.bar_end) not in late for pub in pending):
                raise ValueError
            leg.pending_publications.extend(
                _published_payload(pub, leg.packet.minutes[pub.bar.bar_end].session,
                                   leg.execution_identity, leg.config, leg.owner) for pub in pending
            )
    except BacktestError:
        raise
    except (KeyError, TypeError, ValueError, ArithmeticError, StopIteration):
        raise BacktestError("BACKTEST_CHECKPOINT_INVALID") from None
