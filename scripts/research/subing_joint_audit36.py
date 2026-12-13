"""Independent reconciliation of one supplied JM2605 research account."""

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal as D, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_center33 as center
from scripts.research import subing_original_holding17 as archived_market

POLICY = "subing_joint_audit36_physical_jm2605_v1"
OUTPUT = center.ROOT / "output/subing-original-evidence-36/audit"
CONTRACT = center.CONTRACT
TICK_CLOCK = timedelta(microseconds=1)
DIRECTIONS = {"LONG": 1, "SHORT": -1}
RATES = {"open": "open_commission", "close_today": "close_commission_today", "close": "close_commission"}
TERMINAL = {"FILLED", "REJECTED", "CANCELLED", "EXPIRED", "SUPERSEDED"}


def _clock(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError("AUDIT36_CLOCK")
    return at


def _witnesses(market):
    return _physical_witnesses(market, archived_market._archive())


def _physical_witnesses(market, archive):
    tape, clocks, _, frames, sources = archive
    if market["source"] != sources or len(market["minutes"]) != len(tape):
        raise ValueError("AUDIT36_MARKET_SCOPE")
    minutes = {}
    for minute in tape:
        bar, facts = minute.execution.bar, minute.execution.facts
        rates = market["days"][str(bar.trading_day)]["terms"]
        if (not minute.active_rank1 or bar.physical_contract != CONTRACT
                or D(rates["short_margin_ratio"]) != facts.short_margin_ratio):
            raise ValueError("AUDIT36_PHYSICAL_OR_SHORT_MARGIN")
        minutes[bar.bar_end] = (bar.source_identity, facts.source_id, facts.fees.source_id, minute.facts_known_at)
    if set(minutes) != set(market["minutes"]):
        raise ValueError("AUDIT36_WITNESS_CLOCK")
    return minutes, clocks, frames["15m"]


def _events(account):
    events = defaultdict(list)
    for event in account["order_events"]:
        identity = event["decision_id"]
        if not identity or event["contract"] != CONTRACT:
            raise ValueError("AUDIT36_ORDER_IDENTITY")
        events[identity].append(event)
    return events


def _timeline(run, events):
    fills, candidates, recoveries, pending, terminal = (defaultdict(list) for _ in range(5))
    times = [_clock(row["fill_at"]) for row in run["fills"]]
    if times != sorted(times) or len({row["fill_id"] for row in run["fills"]}) != len(times):
        raise ValueError("AUDIT36_FILL_CLOCK_OR_DUPLICATE")
    for at, row in zip(times, run["fills"], strict=True):
        fills[at].append(row)
    filled_keys = {(row["decision_id"], at) for at, rows in fills.items() for row in rows}
    for identity, lifecycle in events.items():
        if any(row["status"] in ("FILLED", "PARTIAL") and (identity, _clock(row["at"])) not in filled_keys
               for row in lifecycle):
            raise ValueError("AUDIT36_ORDER_RECEIPT_WITHOUT_FILL")
    requests = set()
    request_sides = {}
    for row in run["candidates"]:
        at = _clock(row["at"])
        candidates[at].append(row)
        identity = row.get("request_id")
        if identity is None:
            continue
        if identity in requests or not events[identity]:
            raise ValueError("AUDIT36_OPEN_REQUEST_IDENTITY")
        requests.add(identity)
        action = row.get("action", row.get("input_action"))
        if action not in ("OPEN_LONG", "OPEN_SHORT"):
            raise ValueError("AUDIT36_NON_OPEN_REQUEST")
        request_sides[identity] = action.removeprefix("OPEN_")
        submitted = [ev for ev in events[identity] if ev["status"] == "PENDING"]
        finished = [ev for ev in events[identity] if ev["status"] in TERMINAL]
        if (len(submitted) > 1 or len(finished) > 1 or not submitted and
                (len(finished) != 1 or finished[0]["status"] != "REJECTED"
                 or _clock(finished[0]["at"]) != at + TICK_CLOCK)):
            raise ValueError("AUDIT36_OPEN_REQUEST_LIFECYCLE")
        if submitted:
            if (_clock(submitted[0]["at"]) != at + TICK_CLOCK
                    or submitted[0]["reason"] != "AFTER_CONFIRMATION_ONLY"):
                raise ValueError("AUDIT36_OPEN_REQUEST_CLOCK")
            pending[at].append(identity)
            if finished:
                finish = _clock(finished[0]["at"])
                if finish <= at + TICK_CLOCK:
                    raise ValueError("AUDIT36_OPEN_TERMINAL_CLOCK")
                terminal[finish].append(identity)
    observed = {identity for identity, rows in events.items()
                if any(event["reason"] == "AFTER_CONFIRMATION_ONLY" and event["status"] == "PENDING" for event in rows)}
    if observed - requests:
        raise ValueError("AUDIT36_UNLINKED_OPEN_REQUEST")
    for row in run["account"]["recoveries"]:
        recoveries[_clock(row["evidence"]["bar_end"])].append(row)
    return fills, candidates, recoveries, pending, terminal, request_sides


def _price_fill(fill, row, terms, witness, events, inventory, opened, used, tick, multiplier):
    at = _clock(fill["fill_at"])
    side, size, action = fill["side"], fill["quantity"], fill["action"]
    opening = action == "OPEN"
    if (fill["contract"] != CONTRACT or fill["trading_day"] != row[1] or side not in DIRECTIONS
            or _clock(fill["bar_end"]) != at or type(size) is not int or size < 1
            or action not in ("OPEN", "REDUCE", "CLEAR")
            or opening and inventory is not None
            or not opening and (inventory is None or side != inventory["side"] or size > inventory["quantity"])
            or tuple(fill[key] for key in ("bar_source", "execution_source", "fee_source")) != witness[:3]
            or at <= witness[3]):
        raise ValueError("AUDIT36_FILL_SCOPE_OR_INVENTORY")
    lifecycle = events[fill["decision_id"]]
    queued = [ev for ev in lifecycle if ev["status"] == "PENDING" and _clock(ev["at"]) < at]
    receipts = [ev for ev in lifecycle if ev["status"] in ("PARTIAL", "FILLED") and _clock(ev["at"]) == at]
    if (len(queued) != 1 or len(receipts) != 1
            or any(ev["status"] in TERMINAL and _clock(ev["at"]) < at for ev in lifecycle)):
        raise ValueError("AUDIT36_FILL_ORDER_EVIDENCE")
    direction = DIRECTIONS[side]
    effect = "open" if opening else ("close_today" if inventory["day"] == row[1] else "close")
    buy = direction == (1 if opening else -1)
    price = D(row[5]) + (tick if buy else -tick)
    gross = D(0) if opening else (price - inventory["price"]) * direction * multiplier * size
    fee = price * multiplier * size * D(terms["terms"][RATES[effect]])
    minimum, maximum, cap = terms["quantity"]
    if (size > maximum or opening and (size < minimum or cap is not None and opened + size > cap)
            or used + size > D(row[6]) or not D(row[4]) <= price <= D(row[3])
            or not D(terms["lower"]) <= price <= D(terms["upper"])
            or buy and D(row[4]) == D(terms["upper"]) or not buy and D(row[3]) == D(terms["lower"])
            or (price, gross, fee, effect) != (D(fill["price"]), D(fill["gross"]), D(fill["fee"]), fill["fee_kind"])):
        raise ValueError("AUDIT36_PRICE_FEE_OFFSET_LIMIT_OR_VOLUME")
    return dict(at=at, side=side, action=action, size=size, price=price, fee=fee, gross=gross,
                effect=effect, decision_id=fill["decision_id"], fill_id=fill["fill_id"])


def _recovery(row, at, day, clocks, frame, position, working, locked_day, daily_locked):
    proof = row["evidence"]
    completion, known = proof["completion"], _clock(proof["known_at"])
    session = completion["session"]
    start, end = _clock(session["start"]), _clock(session["end"])
    endpoints = clocks[datetime.fromisoformat(day).date()]["15m"]
    if (locked_day is None or at not in frame or at not in endpoints.management_ends
            or (proof["contract"], proof["day"], completion["contract"], completion["frequency"]) !=
            (CONTRACT, day, CONTRACT, "15m")
            or proof["independently_qualified"] is not True or not proof["source_identity"]
            or known != at + TICK_CLOCK or _clock(completion["expected_end"]) != at
            or _clock(completion["observed_at"]) != known or session["trading_day"] != day
            or (start, end) not in endpoints.sessions
            or _clock(session["known_at"]) != endpoints.sessions[0][0] - TICK_CLOCK
            or not (start < at < known <= end)
            or session["source_identity"] != endpoints.session_source_sha256):
        raise ValueError("AUDIT36_P7_RECOVERY_CLOCK_OR_SCOPE")
    if row["allowed"] != (locked_day < day and position is None and working is None and not daily_locked):
        raise ValueError("AUDIT36_P7_RECOVERY_PRECONDITION")
    return dict(at=at, confirmed_at=known, day=day, previously_locked_on=locked_day, allowed=row["allowed"])


def _rejections(events, request_sides, minutes, tick):
    rows = []
    for identity, side in request_sides.items():
        for event in events[identity]:
            if event["status"] != "REJECTED":
                continue
            at, reason = _clock(event["at"]), event["reason"]
            result = dict(at=at, side=side, reason=reason, decision_id=identity, quote_check="UNPROVEN")
            if reason == "SLIPPAGE_OUTSIDE_BAR":
                bar = minutes[at]
                low, high = D(bar[4]), D(bar[3])
                price = D(bar[5]) + DIRECTIONS[side] * tick
                if low <= price <= high:
                    raise ValueError("AUDIT36_UNSUPPORTED_SLIPPAGE_REJECTION")
                result.update(quote_check="VERIFIED", low=low, high=high, price_with_slippage=price)
            rows.append(result)
    return rows


def reconcile(run, market):
    """Reprice every leg and rebuild positions, realized rounds and daily risk from the verified tape."""
    witness, clocks, frame = _witnesses(market)
    return _reconcile(run, market, witness, clocks, frame)


def _terminal_lot_matches(lots, inventory):
    # Plus quotes and the ledger serialize the same Decimal at different scales.
    if not isinstance(lots, list) or len(lots) != 1 or not isinstance(lots[0], dict):
        return False
    lot = lots[0]
    if (set(lot) != {"price", "quantity", "trading_day"} or type(lot["quantity"]) is not int
            or not isinstance(lot["price"], str)):
        return False
    try:
        price = D(lot["price"])
    except InvalidOperation:
        return False
    return (price.is_finite() and price == inventory["price"] and lot["quantity"] == inventory["quantity"]
            and lot["trading_day"] == inventory["day"])


def _reconcile(run, market, witness, clocks, frame):
    projection, summary = run["account"], run["summary"]
    account = projection["account"]
    valuations = account["valuation_days"]
    ledger_rounds = [{key: value for key, value in row.items() if key != "side"} for row in run["rounds"]]
    if (run["market_sha256"] != market["source"] or set(valuations) != set(market["days"])
            or run["study_only"] is not True or run["independent_score"] is not None
            or account["fills"] != run["fills"] or projection["closed_rounds"] != ledger_rounds):
        raise ValueError("AUDIT36_ACCOUNT_SCOPE")
    events = _events(account)
    fills, candidates, rechecks, pending, terminal, request_sides = _timeline(run, events)
    if any(set(index) - set(witness) for index in (fills, candidates, rechecks, pending, terminal)):
        raise ValueError("AUDIT36_CLOCK_OUTSIDE_MARKET")
    recorded_rounds = {row["round_id"]: row for row in run["rounds"]}
    starting = cash = equity = peak = day_start = D(summary["initial_equity"])
    fees = drawdown = slippage = D(0)
    tick, multiplier = D(market["tick"]), D(market["multiplier"])
    inventory = working = active_day = prior_settlement = prior_closed = locked_day = None
    streak = None
    opened = daily_max = 0
    days, legs, rounds, pauses, recoveries, daily_triggers, withheld = ([] for _ in range(7))
    floating_max = {}
    for at, row in sorted(market["minutes"].items()):
        day, mark = row[1], D(row[5])
        terms = market["days"][day]
        if day != active_day:
            if inventory and prior_settlement != D(terms["prev"]):
                raise ValueError("AUDIT36_SETTLEMENT_CARRY_GAP")
            active_day, day_start, opened, daily_max, daily_locked = day, equity, 0, D(0), False
        prior_side = inventory["side"] if inventory else None
        prior_pending_side = request_sides.get(working)
        used = 0
        # The first check in an execution minute sees the previously held leg at this minute's mark.
        for fill in (*fills.get(at, ()), None):
            gain = ((mark - inventory["price"]) * DIRECTIONS[inventory["side"]] * inventory["quantity"] * multiplier
                    if inventory else D(0))
            daily_max = max(daily_max, -gain)
            if not daily_locked and -gain >= day_start / 20:
                daily_locked = True
                daily_triggers.append([day, at, day_start, -gain])
            if fill is None:
                break
            leg = _price_fill(fill, row, terms, witness[at], events, inventory, opened, used, tick, multiplier)
            size = leg["size"]
            used += size
            fees += leg["fee"]
            slippage += size * tick * multiplier
            cash += leg["gross"] - leg["fee"]
            opening = leg["action"] == "OPEN"
            if opening:
                if (locked_day or daily_locked or prior_closed == at or working != leg["decision_id"]
                        or request_sides.get(working) != leg["side"]):
                    raise ValueError("AUDIT36_OPEN_WHILE_LOCKED_OR_CONFLICT")
                opened += size
                inventory = dict(side=leg["side"], price=leg["price"], day=day, quantity=size, initial=size,
                                 id=leg["decision_id"], fill_ids=[], gross=D(0), fee=D(0))
            else:
                inventory["quantity"] -= size
            inventory["fill_ids"].append(leg["fill_id"])
            inventory["gross"] += leg["gross"]
            inventory["fee"] += leg["fee"]
            if not inventory["quantity"]:
                expected = dict(round_id=inventory["id"], contract=CONTRACT, frequency="EXECUTION_ONLY",
                                quantity=inventory["initial"], fill_ids=inventory["fill_ids"], closed_at=at,
                                trading_day=day, gross=inventory["gross"], fees=inventory["fee"])
                actual = recorded_rounds.get(inventory["id"])
                if (actual is None or _clock(actual["closed_at"]) != at
                        or any(actual[key] != expected[key] for key in expected
                               if key not in ("gross", "fees", "closed_at"))
                        or actual.get("side", inventory["side"]) != inventory["side"]
                        or (D(actual["gross"]), D(actual["fees"])) != (expected["gross"], expected["fees"])):
                    raise ValueError("AUDIT36_CLOSED_ROUND")
                net = inventory["gross"] - inventory["fee"]
                if locked_day is None:
                    streak = (streak or 0) + 1 if net < 0 else 0
                    if streak == 3:
                        locked_day = day
                        pauses.append(dict(at=at, day=day, round_id=inventory["id"], net=net))
                rounds.append(dict(**expected, side=inventory["side"], net=net))
                inventory, prior_closed = None, at
            legs.append(leg)
        for identity in terminal.get(at, ()):
            if working != identity:
                raise ValueError("AUDIT36_OPEN_TERMINAL_WITHOUT_PENDING")
            working = None
        for recovery in rechecks.get(at, ()):
            receipt = _recovery(recovery, at, day, clocks, frame, inventory, working, locked_day, daily_locked)
            recoveries.append(receipt)
            if receipt["allowed"]:
                locked_day, streak = None, 0
        for entry in candidates.get(at, ()):
            action = entry.get("action", entry.get("input_action"))
            held = inventory["side"] if inventory else None
            if ("prior_side" in entry
                    and (entry["prior_side"], entry["prior_pending_side"], entry["held_side"], entry["pending_side"])
                    != (prior_side, prior_pending_side, held, request_sides.get(working))):
                raise ValueError("AUDIT36_SIGNAL_ACCOUNT_SNAPSHOT")
            if action not in ("OPEN_LONG", "OPEN_SHORT"):
                continue
            identity = entry.get("request_id")
            if identity and identity in pending.get(at, ()):
                if inventory or working or prior_closed == at or locked_day or daily_locked:
                    raise ValueError("AUDIT36_NEW_ORDER_WHILE_CONFLICTED")
                working = identity
            elif not identity:
                reason = entry["result"]
                clock = clocks[datetime.fromisoformat(day).date()]["15m"]
                if (reason == "EXISTING_POSITION_OR_OBLIGATION" and not (inventory or working)
                        or reason == "SAME_CLOCK_REENTRY_UNCONFIRMED" and prior_closed != at
                        or reason == "P7_PRODUCT_NET_LOSS_STREAK" and locked_day is None
                        or reason == "P7_RECOVERY_SESSION_END_UNPROVEN"
                        and (locked_day is None or not any(end == at for _, end in clock.sessions))):
                    raise ValueError("AUDIT36_UNSUPPORTED_WITHHELD_REASON")
                withheld.append(dict(at=at, action=action, result=entry["result"],
                                     position_side=inventory["side"] if inventory else None, pending_open=working,
                                     same_clock_closed=prior_closed == at, paused_on=locked_day, day_locked=daily_locked))
        equity = cash + gain
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
        if at != _clock(valuations[day]["at"]):
            continue
        calendar = clocks[datetime.fromisoformat(day).date()]["15m"]
        if at != calendar.minute_ends[-1]:
            raise ValueError("AUDIT36_DAY_NOT_FINAL_MINUTE")
        settlement = D(terms["settle"])
        size, side = (inventory["quantity"], inventory["side"]) if inventory else (0, None)
        margin = D(0)
        settlement_equity = cash
        settlement_margin = D(0)
        if inventory:
            ratio = D(terms["terms"][side.lower() + "_margin_ratio"])
            margin_mark = max(mark, D(terms["prev"])) if side == "SHORT" else mark
            margin = margin_mark * multiplier * size * ratio
            settlement_equity += (settlement - inventory["price"]) * DIRECTIONS[side] * multiplier * size
            settlement_margin = (None if side == "SHORT"
                                 else settlement * multiplier * size * D(terms["margin"]))
        val = valuations[day]
        if (val["valuation_unproven"] or val["day_halted"] != daily_locked
                or (cash, equity, margin) != tuple(D(val[key]) for key in ("cash", "equity", "margin"))):
            raise ValueError("AUDIT36_DAILY_MARK_OR_CASH")
        days.append(dict(day=day, side=side, quantity=size, cash=cash, close_equity=equity, close_margin=margin,
                         settlement=settlement, settlement_equity=settlement_equity,
                         settlement_margin=settlement_margin, floating_loss_peak=daily_max))
        floating_max[day], prior_settlement = daily_max, settlement
    position = account["positions"].get(CONTRACT)
    expected_counter = [] if streak is None else [["jm", streak]]
    expected_halted = [] if locked_day is None else [["jm", locked_day]]
    native_triggers = [[day, _clock(at), D(start), D(loss)]
                       for day, at, start, loss in projection["day_loss_triggers"]]
    if "pauses" in run and [(_clock(row["at"]), row["day"], row["round_id"], D(row["net"]))
                            for row in run["pauses"]] != [
                                (row["at"], row["day"], row["round_id"], row["net"]) for row in pauses]:
        raise ValueError("AUDIT36_PAUSE_PROJECTION")
    if "recoveries" in run and [dict(allowed=row["allowed"], evidence=row["evidence"]) for row in run["recoveries"]
                                ] != projection["recoveries"]:
        raise ValueError("AUDIT36_RECOVERY_PROJECTION")
    if (daily_triggers != native_triggers
            or floating_max != {day: D(value) for day, value in projection["daily_floating_losses"].items()}
            or expected_counter != projection["counters"] or expected_halted != projection["halted_products"]):
        raise ValueError("AUDIT36_P7_TERMINAL_OR_FLOATING")
    if (len(days) != len(valuations) or len(rounds) != len(recorded_rounds) or len(legs) != summary["fills"]
            or (inventory is None) != (position is None) or bool(working) != summary["terminal_pending_open"]
            or bool(account["pending_opens"]) != bool(working)
            or bool(account["pending_exits"]) != summary["terminal_pending_exit"]
            or (cash, equity, fees, equity - starting, drawdown) != tuple(D(summary[key]) for key in (
                "final_cash", "final_equity", "fees", "final_equity_change", "max_drawdown"))
            or (cash, fees) != (D(account["cash"]), D(account["fees"]))):
        raise ValueError("AUDIT36_TERMINAL")
    if position:
        if (not _terminal_lot_matches(position["lots"], inventory)
                or (position["position_id"], position["side"], summary["terminal_quantity"]) != (
                    inventory["id"], inventory["side"], inventory["quantity"])):
            raise ValueError("AUDIT36_TERMINAL_POSITION")
    elif summary["terminal_quantity"]:
        raise ValueError("AUDIT36_TERMINAL_POSITION")
    return _wire(dict(policy=POLICY, run_id=run["run_id"], market_sha256=market["source"],
                      source_policies=run.get("source_policies"),
                      input_sha256=payload_hash(run), reconciled=True, days=days, legs=legs, rounds=rounds,
                      fees=fees, embedded_slippage=slippage, final_cash=cash, final_equity=equity,
                      max_drawdown=drawdown, pauses=pauses, recoveries=recoveries, daily_loss_triggers=daily_triggers,
                      withheld_entries=withheld, rejected_orders=_rejections(events, request_sides, market["minutes"], tick),
                      terminal_halted_products=expected_halted,
                      coverage=dict(natural_daily_loss_trigger=bool(daily_triggers),
                                    natural_same_clock_reentry_block=any(row["same_clock_closed"] for row in withheld),
                                    short_settlement_margin="UNPROVEN_WHILE_SHORT_HELD"),
                      independent_score=None))


def audit_bundle(path):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != path.stem:
        raise ValueError("AUDIT36_BUNDLE_DIGEST")
    report = json.loads(raw)
    market = center.checked_market()
    return dict(input_sha256=path.stem, reference=center.REFERENCE, market_reference_sha256=center.REFERENCE_SHA,
                plus_sha256=center.NATIVE_SHA,
                accounts={label: reconcile(run, market) for label, run in report["accounts"].items()})


if __name__ == "__main__":
    from argparse import ArgumentParser

    parser = ArgumentParser()
    parser.add_argument("bundle", type=Path)
    result = audit_bundle(parser.parse_args().bundle)
    raw = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    path = OUTPUT / (sha256(raw).hexdigest() + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(raw)
    if path.read_bytes() != raw:
        raise ValueError("AUDIT36_EVIDENCE_DRIFT")
    print(path)
