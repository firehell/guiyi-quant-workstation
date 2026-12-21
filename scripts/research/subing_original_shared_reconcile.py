"""Independently reconcile a shared Original historical simulation against its input tape."""

from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import (
    EXECUTION_VERSION, Lot, MinuteBatch, OriginalAccount, Position, SubmitExit, SubmitOpenings, replay_account,
)
from scripts.research import subing_original_account_journal as journal
from scripts.research.subing_original_training_chain import MODEL_SHA


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "output/subing-original-shared-12/reconcile"
POLICY = "subing_original_shared_reconcile_v2"
ZERO = Decimal(0)
TICK = timedelta(microseconds=1)


def _check(condition, code):
    if not condition:
        raise ValueError(f"SHARED_RECONCILE_{code}")


def _margin(price, facts, side, quantity):
    rate = facts.long_margin_ratio if side == "LONG" else facts.short_margin_ratio
    return quantity * max(price, facts.prev_settlement) * facts.multiplier * rate


def _fee(fill, facts, factor, kind):
    unit = (fill.price * facts.multiplier * getattr(facts.fees, kind + "_rate")
            + getattr(facts.fees, kind + "_per_contract"))
    return unit * factor * fill.quantity


def _direction(side):
    return 1 if side == "LONG" else -1


def _snapshot(account):
    # projection() preserves dispositions and quantities. Include the inputs
    # needed to restore subsequent admission, daily risk and rollover.
    return {
        "projection": journal.projection(account), "day": account.day, "day_start": account.day_start,
        "last_at": account.last_at, "last_received_at": account.last_received_at, "rank1": account.rank1,
        "marks": {contract: asdict(row) for contract, row in account.marks.items()},
        "seen": {key: asdict(value) for key, value in account._seen.items()},
    }


def _source(account, data):
    raw = data["minutes"]
    _check(isinstance(raw, (tuple, list)) and bool(raw), "MISSING_SOURCE")
    # No generated orders are read from this market artifact.
    _check(all(record["kind"] == "MinuteBatch" for record in raw), "SOURCE_CONTAINS_ORDER")
    expected = tuple(journal._command(record) for record in raw)
    minute_tape = tuple(command for command in account.tape if isinstance(command, MinuteBatch))
    _check(expected == minute_tape, "SOURCE_TAPE_MISMATCH")
    rows = defaultdict(list)
    latest = None
    for command in expected:
        _check(bool(command.rows), "EMPTY_SOURCE_BATCH")
        anchor = command.rows[0].execution.bar
        _check(latest is None or latest < anchor.bar_end, "SOURCE_ORDER")
        latest = anchor.bar_end
        seen = set()
        for item in command.rows:
            bar, facts = item.execution.bar, item.execution.facts
            _check((bar.bar_end, bar.trading_day) == (anchor.bar_end, anchor.trading_day)
                   and bar.physical_contract not in seen and bar.product in account.policy.products
                   and re.fullmatch(rf"{bar.product.upper()}[0-9]{{3,4}}", bar.physical_contract)
                   and facts.physical_contract == bar.physical_contract and facts.trading_day == bar.trading_day,
                   "SOURCE_PHYSICAL_IDENTITY")
            seen.add(bar.physical_contract)
            rows[bar.physical_contract].append(item)
    return expected, rows


def _bind_entry_chart(data, request, row):
    if "rows" not in data:
        return
    bars = data["rows"].get(request.product, {}).get("15m", ())
    at = row["bar_end"]
    index = next((i for i, item in enumerate(bars) if datetime.fromisoformat(item["bar_end"]) == at), None)
    _check(index is not None and index > 0, "AUTONOMOUS_CHART_CUTOFF")
    previous, current = bars[index - 1:index + 1]
    plan = row["research_plan"]
    _check(
        (previous["contract"], current["contract"], plan["contract"]) == (request.contract,) * 3
        and str(row["day"]) == current["trading_day"] and current["volume"] is not None and previous["volume"] is not None
        and Decimal(current["volume"]) == row["actual"] and Decimal(previous["volume"]) == row["previous"]
        and Decimal(current["close"]) == plan["entry_reference"]
        and plan["side"] == request.side and plan["decision_at"] == request.confirmed_at
        and plan["stop"]["price"] == request.risk_stop and plan["nominal_size"]["quantity"] >= request.quantity,
        "AUTONOMOUS_CHART_FACTS",
    )


def _source_signals(data, signal_payload):
    if signal_payload is None:
        return None
    _check(signal_payload["model_sha256"] == MODEL_SHA
           and signal_payload["market_payload_sha256"] == payload_hash(data)
           and signal_payload["executable"] is False
           and signal_payload["summary"]["orders"] == signal_payload["summary"]["fills"] == 0,
           "A_SIGNAL_PAYLOAD_PROVENANCE")
    clocks = defaultdict(list)
    for batch in signal_payload["batches"]:
        at = datetime.fromisoformat(batch["at"])
        for event in batch["events"]:
            if event["frequency"] == "15m":
                clocks[at, event["contract"], event["side"]].append(event)
    return clocks


def _requests(account, candidates, minutes, batch_receipts, data, source_signals):
    submitted = {}
    seen_rank1 = {}
    recent_batch = {}
    for command in account.tape:
        if isinstance(command, MinuteBatch):
            recent_batch = {row.execution.bar.physical_contract: row for row in command.rows}
            seen_rank1.update((row.execution.bar.product, row.execution.bar.physical_contract)
                              for row in command.rows if row.active_rank1)
        elif isinstance(command, SubmitOpenings):
            for request in command.requests:
                if request.decision_id in submitted:
                    _check(submitted[request.decision_id] == request, "OPEN_IDENTITY_CONFLICT")
                    continue
                _check(seen_rank1.get(request.product) == request.contract and request.contract in recent_batch
                       and recent_batch[request.contract].received_at <= request.confirmed_at
                       <= recent_batch[request.contract].received_at + TICK
                       and request.evidence_id == request.decision_id, "OPEN_EXECUTION_SOURCE")
                submitted[request.decision_id] = request
    identified = [candidate for candidate in candidates if "simulation_only_intent_id" in candidate]
    evidence = {candidate["simulation_only_intent_id"]: candidate for candidate in identified}
    _check(len(identified) == len(evidence) and set(evidence) == set(submitted), "NEW_SIGNAL_COVERAGE")
    orders = defaultdict(list)
    for event in account.order_events:
        orders[event.decision_id].append(event)
    for identity, request in submitted.items():
        row = evidence[identity]
        at, forecast = row["bar_end"], row["signal"]
        _check(isinstance(at, datetime) and at.utcoffset() is not None
               and identity == f"{account.run_id}:SIMULATION_ONLY:{at.isoformat()}"
               and at <= request.confirmed_at <= at + TICK
               and forecast["status"] == "OPEN" and forecast["counterfactual"] is False
               and forecast["intent"] is None and forecast["model_sha256"] == MODEL_SHA
               and row["period"] == "RECHECK_ENTRY" and row["owner_order"] is False,
               "DISCONNECTED_SIMULATION_SIGNAL")
        _bind_entry_chart(data, request, row)
        if source_signals is not None:
            matches = source_signals.get((at, request.contract, request.side), ())
            _check(len(matches) == 1, "A_SIGNAL_MATCH_COUNT")
            signal = matches[0]
            _check(
                signal["product"] == request.product and datetime.fromisoformat(signal["bar_end"]) == at
                and at <= datetime.fromisoformat(signal["confirmed_at"]) <= request.confirmed_at
                and str(signal["trading_day"]) == str(row["day"])
                and signal["status"] == "OPEN" and _wire(forecast) == signal["learned"],
                "A_SIGNAL_FORECAST_OR_CLOCK",
            )
        order = [item for item in orders[identity] if item.status != "WAITING"]
        _check(bool(order) and all(item.contract == request.contract for item in order)
               and order[0].at == request.confirmed_at, "OPEN_RECEIPT_CLOCK")
        if order[0].status != "PENDING":
            _check(order[0].status == "REJECTED" and len(order) == 1, "OPEN_INITIAL_RECEIPT")
            continue
        tape = minutes[request.contract]
        ends = tuple(item.execution.bar.bar_end for item in tape)
        first = next((item for item in tape[bisect_right(ends, request.confirmed_at):]
                      if item.execution.bar.bar_end > item.facts_known_at), None)
        last = order[-1]
        if last.status == "CANCELLED":
            _check(last.reason in ("NO_LONGER_RANK1", "RESEARCH_DAY_LOSS_LIMIT"), "OPEN_CANCEL_REASON")
        elif first is None:
            _check(last.status == "PENDING", "OPEN_WITHOUT_ELIGIBLE_MINUTE")
        else:
            # The receipt time is the shared batch clock, potentially later than
            # the individual instrument's receipt.
            _check(last.status in ("FILLED", "REJECTED")
                   and last.at == batch_receipts[first.execution.bar.bar_end],
                   "OPEN_FIRST_ELIGIBLE_RECEIPT")
    return submitted


class ReceiptAudit:
    """Value independently from marks and fill receipts, without submitting anything."""

    def __init__(self, account, requests):
        self.run_id, self.policy = account.run_id, account.policy
        self.cash = self.day_start = account.policy.initial_cash
        self.day = None
        self.day_halted = False
        self.positions = {}
        self.rank1 = {}
        self.marks = {}
        self.unproven = set()
        self.working_exit_days = {}
        self.requests = requests
        self.exits = {}
        self.receipts = []
        self.rolls = []
        self.daily = {}
        self.day_starts = {}
        self.peak_margin = ZERO

    def _valuation(self):
        floating, margin = ZERO, ZERO
        for contract, position in self.positions.items():
            mark = self.marks[contract].execution
            floating += sum((mark.bar.close - lot.price) * _direction(position.side) * mark.facts.multiplier
                            * lot.quantity for lot in position.lots)
            margin += _margin(mark.bar.close, mark.facts, position.side, position.quantity)
        return self.cash + floating, margin

    def _refresh(self, rows):
        day = rows[0].execution.bar.trading_day
        if self.day != day:
            self.day_start = self._valuation()[0]
            self.day, self.day_halted = day, False
            self.day_starts[day] = self.day_start
        arrived = {}
        products = set()
        for row in rows:
            bar = row.execution.bar
            arrived[bar.physical_contract] = row
            self.marks[bar.physical_contract] = row
            if row.active_rank1:
                products.add(bar.product)
                previous = self.rank1.get(bar.product)
                if previous is not None and previous != bar.physical_contract:
                    self.rolls.append((bar.bar_end, bar.product, previous, bar.physical_contract))
                self.rank1[bar.product] = bar.physical_contract
        for contract, position in self.positions.items():
            if contract in arrived:
                self.unproven.discard(contract)
            elif position.product in products and self.rank1[position.product] != contract:
                self.unproven.add(contract)
        return arrived

    def check_exit_command(self, obligation):
        previous = self.exits.get(obligation.intent_id)
        if previous is not None:
            _check(previous == obligation, "EXIT_IDENTITY_CONFLICT")
            return
        position = self.positions.get(obligation.contract)
        _check(position is not None and position.position_id == obligation.position_id
               and 1 <= obligation.remaining == obligation.quantity <= position.quantity
               and (obligation.action != "CLEAR" or obligation.quantity == position.quantity), "EXIT_OWNERSHIP")
        self.exits[obligation.intent_id] = obligation

    def _open(self, fill, bar, facts, row):
        request = self.requests.get(fill.decision_id)
        _check(request is not None and (request.contract, request.side, request.quantity)
               == (fill.contract, fill.side, fill.quantity) and fill.contract not in self.positions
               and self.rank1.get(request.product) == fill.contract and not self.unproven and not self.day_halted,
               "OPEN_POSITION_LINEAGE")
        _check(row.minimum_order is not None and row.maximum_order is not None
               and row.minimum_order <= fill.quantity <= row.maximum_order, "OPEN_ORDER_BOUNDS")
        equity, occupied = self._valuation()
        slippage = facts.multiplier * facts.tick_size * self.policy.slippage_ticks * fill.quantity
        reserve = _fee(fill, facts, self.policy.fee_factor, "open") + slippage
        margin = _margin(fill.price, facts, fill.side, fill.quantity)
        projected = equity - reserve
        distance = (fill.price - request.risk_stop) * _direction(fill.side)
        _check(projected > self.day_start - self.policy.day_loss_limit and distance > 0
               and distance * facts.multiplier * fill.quantity + reserve <= self.policy.trade_risk_limit
               and occupied + margin <= projected * self.policy.margin_fraction, "OPEN_SHARED_RISK_OR_MARGIN")
        self.positions[fill.contract] = Position(fill.decision_id, bar.product, fill.contract, fill.side,
                                                 [Lot(fill.quantity, fill.price, fill.trading_day)],
                                                 request.risk_stop if request.protective_stop else None)
        return request.confirmed_at, "open", ZERO, {
            "occupied_margin_before": occupied, "required_margin_at_quote": margin, "equity_before": equity,
            "open_cost_reservation": reserve, "projected_equity": projected,
            "available_margin_limit": projected * self.policy.margin_fraction,
        }

    def _close(self, fill, row, facts, pending):
        position = self.positions.get(fill.contract)
        obligation = pending.get(fill.contract)
        _check(position is not None and obligation is not None
               and (fill.decision_id, position.position_id, fill.action, fill.side)
               == (obligation.intent_id, obligation.position_id, obligation.action, position.side),
               "EXIT_RECEIPT_LINEAGE")
        if obligation.intent_id not in self.exits:
            expected = f"{position.position_id}:{obligation.reasons[0]}:{obligation.confirmed_at.isoformat()}"
            _check(expected == obligation.intent_id and obligation.action == "CLEAR"
                   and obligation.reasons[0] in ("RESEARCH_DAY_LOSS_LIMIT", "RESEARCH_EXPLICIT_PRICE_STOP")
                   and obligation.evidence_ids == (EXECUTION_VERSION,), "AUTOMATIC_EXIT_LINEAGE")
        lot = position.lots[0]
        _check(1 <= fill.quantity <= min(lot.quantity, obligation.remaining), "EXIT_FIFO_OR_REMAINDER")
        if self.working_exit_days.get(fill.decision_id) != fill.trading_day:
            _check(row.minimum_order is not None and row.maximum_order is not None
                   and row.minimum_order <= obligation.remaining <= row.maximum_order, "EXIT_ORDER_BOUNDS")
        kind = "close_today" if lot.trading_day == fill.trading_day else "close"
        gross = (fill.price - lot.price) * _direction(fill.side) * facts.multiplier * fill.quantity
        if fill.quantity == lot.quantity:
            position.lots.pop(0)
        else:
            position.lots[0] = Lot(lot.quantity - fill.quantity, lot.price, lot.trading_day)
        remaining = obligation.remaining - fill.quantity
        if remaining:
            pending[fill.contract] = replace(obligation, remaining=remaining)
            self.working_exit_days[fill.decision_id] = fill.trading_day
        else:
            pending.pop(fill.contract)
            self.working_exit_days.pop(fill.decision_id, None)
        if not position.lots:
            self.positions.pop(fill.contract)
            self.unproven.discard(fill.contract)
        return obligation.confirmed_at, kind, gross, {"lot_open_day": lot.trading_day, "remaining": remaining}

    def minute(self, rows, receipts, pending, shadow, journal_events):
        current = self._refresh(rows)
        first = rows[0].execution.bar
        received = max(item.received_at for item in rows)
        if not self.unproven and self._valuation()[0] <= self.day_start - self.policy.day_loss_limit:
            self.day_halted = True
        # New account-protection requests belong to this batch and cannot fill at its endpoint.
        # They remain in the verified account ledger for later observations.
        previous_order = None
        volume = Counter()
        for fill in receipts:
            row = current.get(fill.contract)
            _check(row is not None and fill.fill_id == f"{self.run_id}:fill:{len(self.receipts) + 1}", "FILL_PHYSICAL_IDENTITY")
            bar, facts = row.execution.bar, row.execution.facts
            opening = fill.action == "OPEN"
            priority = (opening, self.policy.products.index(bar.product))
            _check(previous_order is None or previous_order <= priority, "SHARED_EXECUTION_PRIORITY")
            previous_order = priority
            volume[fill.contract] += fill.quantity
            adverse = facts.tick_size * self.policy.slippage_ticks
            buy = (fill.side == "LONG") == opening
            expected_price = bar.close + (adverse if buy else -adverse)
            _check((fill.bar_end, fill.fill_at, fill.trading_day) == (first.bar_end, received, first.trading_day)
                   and (fill.bar_source, fill.execution_source, fill.fee_source)
                   == (bar.source_identity, facts.source_id, facts.fees.source_id)
                   and bar.low <= fill.price <= bar.high and fill.price == expected_price
                   and facts.limit_down <= fill.price <= facts.limit_up and fill.price % facts.tick_size == 0
                   and 0 < volume[fill.contract] <= bar.volume
                   and not (bar.low == facts.limit_up if buy else bar.high == facts.limit_down), "FILL_MARKET_CONSTRAINT")
            confirmed, kind, gross, details = (
                self._open(fill, bar, facts, row) if opening else self._close(fill, row, facts, pending)
            )
            fee = _fee(fill, facts, self.policy.fee_factor, kind)
            _check(bar.bar_end > max(confirmed, row.facts_known_at) and (fill.fee_kind, fill.fee, fill.gross) == (kind, fee, gross),
                   "FILL_TIME_CASH_OR_FEE")
            self.cash += gross - fee
            self.receipts.append({
                **asdict(fill), "decision_confirmed_at": confirmed, "facts_known_at": row.facts_known_at,
                "adverse_ticks": self.policy.slippage_ticks, "slippage_cost_in_fill": adverse * facts.multiplier * fill.quantity,
                **details,
            })
        terminal = {event.decision_id for event in journal_events if event.status == "SUPERSEDED"}
        for identity in terminal:
            self.working_exit_days.pop(identity, None)
        # The phase ordering means a prior exit can be replaced immediately
        # by automatic protection, but a still-admitted remainder cannot disappear.
        actual_pending = {obligation.intent_id: obligation for obligation in shadow.pending_exits.values()}
        _check(all(actual_pending.get(old.intent_id) == old or old.intent_id in terminal for old in pending.values()),
               "EXIT_OBLIGATION_DISAPPEARED")
        _check(self.working_exit_days == shadow.working_exit_days, "EXIT_WORKING_DAY")
        equity, margin = self._valuation()
        if not self.unproven and equity <= self.day_start - self.policy.day_loss_limit:
            self.day_halted = True
        observation = dict(cash=self.cash, equity=None if self.unproven else equity, margin=None if self.unproven else margin,
                           valuation_unproven=tuple(sorted(self.unproven)), day_halted=self.day_halted)
        _check(self.positions == shadow.positions and observation == shadow.valuation()
               and self.day_start == shadow.day_start and self.rank1 == shadow.rank1, "MINUTE_LEDGER_OR_VALUATION")
        if not self.unproven:
            self.peak_margin = max(self.peak_margin, margin)
        self.daily[self.day] = {"at": first.bar_end, **observation}


def reconcile(account, data, candidates, *, signal_payload=None):
    """Read a completed run and return JSON-safe execution and recovery evidence."""
    expected, minutes = _source(account, data)
    batch_receipts = {batch.rows[0].execution.bar.bar_end: max(item.received_at for item in batch.rows) for batch in expected}
    source_signals = _source_signals(data, signal_payload)
    requests = _requests(account, candidates, minutes, batch_receipts, data, source_signals)
    audit = ReceiptAudit(account, requests)
    shadow = OriginalAccount(account.run_id, account.policy)
    tape = account.tape
    checkpoints = {}
    for index, command in enumerate(tape, start=1):
        n_fills, n_events = len(shadow.fills), len(shadow.order_events)
        pending = shadow.pending_exits.copy()
        if isinstance(command, SubmitExit):
            audit.check_exit_command(command.obligation)
        shadow.apply(command)
        orders = account.order_events[n_events:len(shadow.order_events)]
        _check(orders == shadow.order_events[n_events:], "ORDER_EVENT_REPLAY")
        if isinstance(command, MinuteBatch):
            receipts = account.fills[n_fills:len(shadow.fills)]
            _check(receipts == shadow.fills[n_fills:], "FILL_REPLAY")
            audit.minute(command.rows, receipts, pending, shadow, orders)
        elif isinstance(command, SubmitExit):
            for event in orders:
                if event.status == "SUPERSEDED":
                    audit.working_exit_days.pop(event.decision_id, None)
        if shadow.pending_opens:
            checkpoints.setdefault("pending_open", index)
        if shadow.pending_exits:
            checkpoints.setdefault("pending_exit", index)
    final = payload_hash(_snapshot(account))
    _check(payload_hash(_snapshot(shadow)) == final and audit.daily == account.daily
           and len(audit.receipts) == len(account.fills), "TERMINAL_RECONCILIATION")
    serialized = json.dumps([journal._record(command) for command in tape], allow_nan=False).encode()
    restored_tape = tuple(journal._command(record) for record in json.loads(serialized))
    checkpoints["midpoint"] = len(tape) // 2 or 1
    restart = {}
    for kind, index in checkpoints.items():
        restored = replay_account(account.run_id, account.policy, restored_tape[:index])
        restart[kind] = {"commands": index, "prefix_sha256": payload_hash(_snapshot(restored))}
        for command in restored_tape[index:]:
            restored.apply(command)
        _check(payload_hash(_snapshot(restored)) == final, "RESTART_DRIFT")
    return _wire({
        "policy": POLICY, "scope": "OPENED_SHARED_HISTORICAL_SIMULATION", "run_id": account.run_id,
        "market_input_sha256": payload_hash(data["minutes"]), "command_tape_sha256": payload_hash(json.loads(serialized)),
        "model_sha256": MODEL_SHA,
        "independent_signal_payload_sha256": payload_hash(signal_payload) if signal_payload is not None else None,
        "projection_sha256": final, "initial_cash": account.policy.initial_cash, "cash": account.cash,
        "daily": {str(day): value for day, value in audit.daily.items()}, "terminal_valuation": account.valuation(),
        "day_start_equity": {str(day): value for day, value in audit.day_starts.items()}, "peak_marked_margin": audit.peak_margin,
        "minute_batches": len(expected), "minute_rows": sum(len(batch.rows) for batch in expected),
        "coverage_rows_by_contract": {contract: len(tape) for contract, tape in minutes.items()},
        "candidate_bound_open_requests": len(requests), "canonical_signal_chart_checked": "rows" in data,
        "received_fills": audit.receipts,
        "fill_types": dict(Counter(fill.action for fill in account.fills)),
        "fee_types": dict(Counter(fill.fee_kind for fill in account.fills)),
        "account_order_events": [asdict(event) for event in account.order_events],
        "pending_exits": {contract: asdict(order) for contract, order in account.pending_exits.items()},
        "pending_opens": {contract: asdict(order) for contract, order in account.pending_opens.items()},
        "remaining": {contract: position.quantity for contract, position in audit.positions.items()},
        "marked_rolls": audit.rolls, "restart_checkpoints": restart,
    })


def main():
    from scripts.research import subing_original_shared_inputs as inputs
    from scripts.research import subing_original_shared_replay as replay
    from scripts.research import subing_original_shared_signals as signals
    from scripts.research.subing_original_batch6 import publish

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT / "report-v3.json")
    args = parser.parse_args()
    data = inputs.load(expected_sha256=inputs.MARKET_SHA)
    signal_payload = signals.replay(data)
    stream = replay.run(data, signal_payload)
    report = reconcile(stream.account, data, stream.candidates, signal_payload=signal_payload)
    report["sealed_market_sha256"] = inputs.MARKET_SHA
    report["code_sha256"] = {
        str(Path(name).relative_to(ROOT)): sha256(Path(name).read_bytes()).hexdigest()
        for name in (__file__, inputs.__file__, replay.__file__, signals.__file__, journal.__file__)
    }
    raw = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False).encode() + b"\n"
    path = args.output
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        publish(path, raw)
    _check(path.read_bytes() == raw, "SEALED_REPORT_DRIFT")
    print(sha256(raw).hexdigest(), path)


if __name__ == "__main__":
    main()
