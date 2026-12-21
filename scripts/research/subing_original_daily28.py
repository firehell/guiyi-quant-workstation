"""Recompute P11 for the already opened JM2605 daily studies."""
from collections import Counter
from dataclasses import asdict
from decimal import Decimal as D
from itertools import chain
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk27 as rules27
from guiyi_quant import subing_original_risk28 as rules
from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, SubmitExit, SubmitOpenings
from scripts.research import subing_original_daily27 as prior
from scripts.research import subing_original_risk27 as ledger
from scripts.research.subing_original_risk28 import ANSWER_SHA, answers

CONTRACT, TICK = prior.CONTRACT, prior.TICK


def _settle(book, following, intent):
    before = ledger.projection(book)
    clone = ledger.restore(book.run_id, book.policy, map(ledger.record, book.tape), calendar=book.calendar)
    if ledger.projection(clone) != before or clone.pending_exits:
        raise ValueError("DAILY28_PREFIX")
    clone.apply(SubmitExit(intent))
    count = len(clone.fills)
    for minute in following:
        clone.apply(MinuteBatch((minute,)))
        if CONTRACT not in clone.positions:
            break
    position = clone.positions.get(CONTRACT)
    remaining = position.quantity if position else 0
    fills = clone.fills[count:]
    restored = ledger.restore(clone.run_id, clone.policy, map(ledger.record, clone.tape), calendar=clone.calendar)
    if (remaining + sum(fill.quantity for fill in fills) != intent.quantity
            or any(fill.fill_at <= intent.confirmed_at or fill.decision_id != intent.intent_id
                   for fill in fills)
            or ledger.projection(book) != before or ledger.projection(restored) != ledger.projection(clone)):
        raise ValueError("DAILY28_EXECUTION")
    return dict(status="PENDING" if remaining else "SETTLED", intent=asdict(intent),
                remaining=remaining, fills=list(map(asdict, fills)))


def _case(prepared, seed):
    days, daily, minutes, calendar, policy, sources = prepared
    source = daily[seed]
    at = prior.training.end(source)
    ema, close = D(str(source["ema"])), D(source["close"])
    side = "LONG" if close > ema else "SHORT" if close < ema else None
    result = dict(seed=seed, endpoint=at, side=side, marks=[], protection=None, receipt=None)
    if side is None:
        return dict(result, status="EMA_EQUAL_NO_GIVEN_DIRECTION")

    book = rules27.Account(f"daily28:{seed}", policy, calendar=calendar)
    book.apply(MinuteBatch((minutes[seed][-1],)))
    basis = rules27.Basis(CONTRACT, side, "1d", at, ema, payload_hash((sources["1d.json"], source)))
    plan = book.estimate(basis)
    if plan.status != "P6_RISK_ESTIMATED":
        return dict(result, status=plan.status)
    book.apply(basis)
    req = OpenRequest(f"{book.run_id}:GIVEN_DAILY_{side}", "jm", CONTRACT, side, plan.target_lots,
                      at + TICK, plan.formula_price, basis.source_identity, protective_stop=True)
    book.apply(SubmitOpenings(req.confirmed_at, (req,)))

    state = None
    status = "OPEN_PENDING_AT_ARCHIVE_END"
    for minute in chain.from_iterable(minutes[day] for day in days if day > seed):
        bar = minute.execution.bar
        book.apply(MinuteBatch((minute,)))
        position = book.positions.get(CONTRACT)
        if position is None:
            if book.fills:
                status = "PROTECTION_SETTLED"
                break
            if not book.pending_opens:
                status = "OPEN_NOT_FILLED"
                break
            continue

        order = book.pending_exits.get(CONTRACT)
        if order is None and book.expects_management_close(CONTRACT):
            d1 = daily[bar.trading_day]
            source_id = payload_hash((sources["1d.json"], d1))
            book.apply(rules27.ManagementClose(position.position_id, CONTRACT, "1d", bar.bar_end,
                                               bar.bar_end + TICK, D(d1["close"]), source_id))
            if not book.pending_exits:
                state = prior._ema_exit(book, state, side, minute, d1, mirror_short=False)

            order = book.pending_exits.get(CONTRACT)
            if order is None:
                marks = result["marks"]
                gross, net = prior._gross_net(book, position, minute)
                marks.append(dict(trading_day=bar.trading_day, end=bar.bar_end, quantity=position.quantity,
                                  gross_remaining=gross, net_round_mark=net, source_identity=source_id))
                if len(marks) == 3:
                    reason = rules.duration_reason("1d", completed=len(marks), remaining_gross=gross)
                    if reason:
                        following = next((day for day in days if day > bar.trading_day), None)
                        intent = rules.clear_obligation(position_id=position.position_id, contract=CONTRACT,
                                                        quantity=position.quantity, bar_end=bar.bar_end,
                                                        reason=reason, evidence_ids=(ANSWER_SHA, source_id))
                        result["receipt"] = _settle(book, minutes.get(following, ()), intent)
                    status = "THREE_DAYS_AUDITABLE"
                    break

        if order is not None and result["protection"] is None:
            result["protection"] = asdict(order)
        status = ("PROTECTION_PENDING_AT_ARCHIVE_END" if result["protection"]
                  else "FEWER_THAN_THREE_DAYS_AT_ARCHIVE_END")
    return dict(result, status=status, prior_fills=list(map(asdict, book.fills)),
                journal_sha256=payload_hash([ledger.record(command) for command in book.tape]))


def replay():
    owner = answers()["P11"]
    prepared = prior._prepared()
    days, _, minutes, _, _, hashes = prepared
    cases = [_case(prepared, day) for day in days]
    return _wire(dict(version=rules.VERSION, answer_sha256=ANSWER_SHA, owner_p11=owner,
                      window=(days[0], days[-1]), sources=hashes,
                      verified_daily=len(days), verified_physical_minutes=sum(map(len, minutes.values())),
                      outcomes=Counter(row["status"] for row in cases),
                      settled=sum(row["receipt"] is not None and row["receipt"]["status"] == "SETTLED"
                                  for row in cases),
                      cases=cases, independent_score=None, autonomous_entries=0))


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, indent=2))
