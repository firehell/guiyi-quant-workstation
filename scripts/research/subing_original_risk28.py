"""P11/P12 offline execution on the previously opened real-contract window."""
from collections import Counter
from dataclasses import asdict, replace
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk27 as p9
from guiyi_quant import subing_original_risk28 as rules
from guiyi_quant.subing_original.account import MinuteBatch, SubmitExit
from guiyi_quant.subing_original.decision import apply_account_protection
from scripts.research import subing_original_close24 as close
from scripts.research import subing_original_daily27 as daily
from scripts.research import subing_original_holding24 as holding
from scripts.research import subing_original_risk27 as prior

CONTRACT = holding.CONTRACT
ANSWER_SHA = "207f744004685dc796a3d63ef70d2bbe8395236c00b702e6a756abac198d8f40"
MINUTE = timedelta(minutes=1)


class P9Study(holding.Study):
    """Apply active-period close protection ahead of the same old technical path."""

    def __init__(self, data, scenario, *, namespace):
        super().__init__(data, scenario, namespace=f"{namespace}-p9")
        self.engine.account = p9.Account(self.account.run_id, self.account.policy, calendar=self.calendar)

    def _evaluate(self, minute):
        book, engine = self.account, self.engine
        if book.expects_management_close(CONTRACT):
            bar = minute.execution.bar
            at, frequency = bar.bar_end, engine.frequency
            row = self.factors[frequency][at]
            position = book.positions[CONTRACT]
            if row["trading_day"] != str(bar.trading_day) or Decimal(row["close"]) != bar.close:
                raise ValueError("RISK28_P9_PHYSICAL_CLOSE")
            source = payload_hash((self.sources[frequency + ".json"], row, bar.source_identity))
            book.apply(p9.ManagementClose(position.position_id, CONTRACT, frequency, at,
                                          minute.received_at + holding.TICK, bar.close, source))
            native = book.pending_exits.get(CONTRACT)
            if native and native.reasons == (p9.REASON,):
                engine.state = apply_account_protection(engine.state, native)
                engine.position = replace(engine.position, decision=engine.state)
                self.cursor = holding.previous._account_clear(self.cursor, engine.position)
                self._checkpoint("p9_exit_pending")
                return
        super()._evaluate(minute)


def _receipt(book, intent, suffix, ledger):
    before = ledger.projection(book)
    clone = ledger.restore(book.run_id, book.policy, map(ledger.record, book.tape), calendar=book.calendar)
    if ledger.projection(clone) != before or clone.pending_opens:
        raise ValueError("RISK28_EXECUTION_PREFIX")
    if clone.pending_exits.get(CONTRACT) != intent:
        clone.apply(SubmitExit(intent))
    for minute in suffix:
        clone.apply(MinuteBatch((minute,)))
        if CONTRACT not in clone.pending_exits:
            break
    fills = clone.fills[len(book.fills):]
    remaining = clone.positions[CONTRACT].quantity if CONTRACT in clone.positions else 0
    pending = clone.pending_exits.get(CONTRACT)
    restored = ledger.restore(clone.run_id, clone.policy, map(ledger.record, clone.tape), calendar=clone.calendar)
    if (ledger.projection(book) != before or ledger.projection(restored) != ledger.projection(clone)
            or remaining + sum(fill.quantity for fill in fills) != intent.remaining
            or (pending.remaining if pending else 0) != remaining
            or any(fill.decision_id != intent.intent_id or fill.contract != CONTRACT
                   or not intent.confirmed_at < fill.bar_end <= fill.fill_at for fill in fills)):
        raise ValueError("RISK28_EXECUTION_RECONCILIATION")
    return dict(status="PENDING" if pending else "SETTLED", obligation=asdict(intent),
                fills=list(map(asdict, fills)), remaining=remaining)


def _management_closes(book):
    if not isinstance(book, p9.Account):
        return ()
    return tuple(dict(at=command.bar_end, status=status, reasons=exit.reasons if exit else ())
                 for command, status, exit in book.management_closes.values())


def receipt_values(receipt):
    """Compare execution facts under two distinct journals."""
    if receipt is None:
        return None
    fields = ("fill_at", "trading_day", "contract", "action", "quantity", "price", "gross", "fee")
    return receipt["status"], receipt["remaining"], [tuple(fill[key] for key in fields) for fill in receipt["fills"]]


def answers():
    path = prior.ROOT / "output/subing-original-owner-review" / f"{ANSWER_SHA}.txt"
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != ANSWER_SHA:
        raise ValueError("RISK28_OWNER_SOURCE_DRIFT")
    fields = {line[1:4]: line[6:] for line in raw.decode().splitlines() if line.startswith("[P1")}
    if set(fields) != {"P11", "P12", "P13"}:
        raise ValueError("RISK28_OWNER_ANSWERS")
    return fields


def _january22(data, study_type, ledger):
    minutes, clocks, _, _, _ = data
    day = date(2026, 1, 22)
    clock = clocks[day]["60m"]
    scenario = holding.Scenario("60m", clock.management_ends[0], None, ("REVIEW11_P8_GIVEN_SHORT",))
    study = study_type(data, scenario, namespace="risk28-p11")
    endpoints = set(clock.management_ends)
    completed, marks, receipt = 0, [], None
    for at in clock.minute_ends:
        minute = study.index[at]
        study.step(minute)
        book = study.account
        position = book.positions.get(CONTRACT)
        if position is None:
            if study.finish is not None:
                break
            continue

        gross, net = daily._gross_net(book, position, minute)
        if at in endpoints and at > book.round_legs[CONTRACT][0].fill_at:
            completed += 1
        wall = at.astimezone(close.old.rule.LOCAL).strftime("%H:%M")
        if wall in (*close.CLOCKS, "15:00"):
            marks.append(dict(at=at, clock=wall, completed_held_bars=completed,
                              gross_remaining=gross, net_round_mark=net, quantity=position.quantity))

        if at not in endpoints:
            continue
        reason = rules.duration_reason("60m", completed=completed, remaining_gross=gross)
        if reason:
            existing = book.pending_exits.get(CONTRACT)
            intent = existing if existing and existing.action == "CLEAR" else rules.clear_obligation(
                position_id=position.position_id, contract=CONTRACT, quantity=position.quantity, bar_end=at,
                reason=reason, evidence_ids=(ANSWER_SHA, minute.execution.bar.source_identity),
            )
            following = tuple(row for row in minutes if row.execution.bar.bar_end > at)
            next_day = following[0].execution.bar.trading_day if following else None
            suffix = tuple(row for row in following if row.execution.bar.trading_day == next_day)
            receipt = _receipt(book, intent, suffix, ledger)
            return dict(opening_at=scenario.entry_at, marks=marks, decision_at=intent.confirmed_at,
                        next_trading_day=next_day, earlier_exit=asdict(existing) if existing else None,
                        management_closes=_management_closes(book),
                        receipt=receipt)
    return dict(opening_at=scenario.entry_at, marks=marks, management_closes=_management_closes(study.account),
                receipt=receipt)


def _tail_row(study, at, day_close, frequency, ledger):
    account, cursor = study.account, study.cursor
    unresolved = bool(account.positions and cursor and (
        cursor.unresolved_high_protection or cursor.unresolved_structure or not cursor.high_prefix))
    row, _ = close.old.rule.assess(account, end=at, day_close=day_close, unresolved=unresolved, given_short=True)
    row["entry_frequency"] = frequency
    row["active_frequency"] = study.engine.frequency
    row["branch"] = None
    if row["status"] != "LOSS":
        return row

    # Explicit selection only for this sensitivity run. The approved rule has no default check minute.
    final_open = account.marks[CONTRACT].execution.bar.session_open_at
    reason = rules.tail_reason(study.engine.frequency, observed_at=at, final_session_open=final_open,
                               day_close=day_close,
                               check_at=at, remaining_gross=row["gross"])
    if reason:
        position = account.positions[CONTRACT]
        mark = account.marks[CONTRACT].execution.bar
        intent = rules.clear_obligation(position_id=position.position_id, contract=CONTRACT,
                                        quantity=position.quantity, bar_end=at,
                                        reason=reason, evidence_ids=(ANSWER_SHA, mark.source_identity))
        suffix = tuple(study.index[at + index * MINUTE] for index in range(1, (day_close - at) // MINUTE + 1))
        if any(not minute.active_rank1 or minute.execution.bar.session_close_at != day_close
               or minute.execution.bar.trading_day != mark.trading_day
               or minute.execution.bar.physical_contract != CONTRACT for minute in suffix):
            raise ValueError("RISK28_P12_EXECUTION_SESSION")
        row["branch"] = _receipt(account, intent, suffix, ledger)
    return row


def _short_tail(data, study_type, ledger):
    minutes, clocks, _, _, _ = data
    if len(clocks) != 43 or len(minutes) != 14715:
        raise ValueError("RISK28_OPENED_WINDOW")
    rows, episodes = [], []
    for day, day_clocks in sorted(clocks.items()):
        for frequency in ("15m", "30m"):
            clock = day_clocks[frequency]
            end = clock.minute_ends[-1]
            scenario = holding.Scenario(frequency, clock.management_ends[0], None, ("CLOSE19_FIRST_COMPLETION",))
            study = study_type(data, scenario, namespace="risk28-p12")
            for at in clock.minute_ends:
                minute = study.index[at]
                if study.finish is None:
                    study.step(minute)
                else:
                    study.account.apply(MinuteBatch((minute,)))
                wall = at.astimezone(close.old.rule.LOCAL).strftime("%H:%M")
                if wall in close.CLOCKS:
                    rows.append(_tail_row(study, at, end, frequency, ledger))
            episodes.append(dict(day=day, frequency=frequency,
                                 fills=prior._fill_values(study.account),
                                 management_closes=_management_closes(study.account)))
    summary = {}
    for wall in close.CLOCKS:
        group = [row for row in rows if row["clock"] == wall]
        branches = [row["branch"] for row in group if row["branch"]]
        summary[wall] = dict(states=Counter(row["status"] for row in group), eligible=len(branches),
                             settled=sum(branch["status"] == "SETTLED" for branch in branches))
    return dict(check_clock=None, sensitivity_only=True, summary=summary, rows=rows, episodes=episodes)


def replay():
    owner = answers()
    data = close.old.old._archive()
    p9_tail = _short_tail(data, P9Study, prior)
    old_tail = _short_tail(data, holding.Study, close.ledger)
    changed = [dict(day=new["day"], clock=new["clock"], entry_frequency=new["entry_frequency"],
                    old_status=old["status"], p9_status=new["status"], old_gross=old["gross"],
                    p9_gross=new["gross"], old_receipt=old["branch"], p9_receipt=new["branch"])
               for old, new in zip(old_tail["rows"], p9_tail["rows"], strict=True)
               if (old["status"], old["gross"], old["quantity"], receipt_values(old["branch"]))
               != (new["status"], new["gross"], new["quantity"], receipt_values(new["branch"]))]
    changed_episodes = [dict(day=new["day"], frequency=new["frequency"], old_fills=old["fills"],
                             p9_fills=new["fills"])
                        for old, new in zip(old_tail["episodes"], p9_tail["episodes"], strict=True)
                        if old["fills"] != new["fills"]]
    return _wire(dict(version=rules.VERSION, answer_sha256=ANSWER_SHA, answers=owner, market_sha256=data[-1],
                      management_protection=p9.VERSION, january22=_january22(data, P9Study, prior),
                      short_tail=p9_tail, old_minute_protection=dict(
                          january22=_january22(data, holding.Study, close.ledger),
                          short_tail_summary=old_tail["summary"], changed_tail_marks=changed,
                          changed_episodes=changed_episodes),
                      post_handover_clock="OWNER_EVIDENCE_REQUIRED", independent_score=None))


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, indent=2))
