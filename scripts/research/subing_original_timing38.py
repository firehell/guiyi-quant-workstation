"""Confirmed timing discipline for one held JM2605 position in offline replay."""

from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_risk28 as duration
from guiyi_quant import subing_original_risk29 as timing
from guiyi_quant.subing_original.account import SubmitExit
from guiyi_quant.subing_original.decision import apply_account_protection
from scripts.research import subing_original_discipline32 as prior
from scripts.research import subing_original_replay33 as replay33
from scripts.research import subing_original_risk28 as direct
from scripts.research import subing_original_risk29 as supported

POLICY = "subing_original_long_confirmed_timing38_v1"
CONTRACT = replay33.CONTRACT
OUT = replay33.ledger.ROOT / "output/subing-original-evidence-38/timing"
FROZEN = {
    36: "8dd32be7cf35ed6e29f475e93051e4be8818069574e680fbd88136ce27f2dfdd",
    37: "487364df028daa71fb71dc658d2aaca4f7db5e6989a6db4fa1bf1df5ed33d5ea",
}


def _counted_closes(book, position, period, current, minutes):
    """Count retained P9 observations, including after a restored account journal."""
    bars = []
    for (position_id, at), (command, _, _) in sorted(book.management_closes.items(), key=lambda row: row[0][1]):
        if (position_id != position.position_id or command.frequency != period.active_frequency
                or not period.active_since < at <= current):
            continue
        if period.active_frequency == "60m" and period.handover_evidence_id:
            physical = minutes[at].execution.bar
            session = next(window for window in book._windows[CONTRACT, physical.trading_day]
                           if window.start < at <= window.end)
            if not timing.full_hour_after_handover(bar_end=at, session_open=session.start,
                                                  session_close=session.end, handover_at=period.active_since):
                continue
        bars.append(command)
    return bars


def timing_review(book, minute, minutes, *, managed=False):
    """Apply P14 or a duration exit after account and technical protection, leaving settlement to the ledger."""
    position = book.positions.get(CONTRACT)
    if position is None:
        return None
    bar = minute.execution.bar
    at = bar.bar_end
    if (book.marks.get(CONTRACT) != minute or book.last_at != at or minute.received_at != at
            or not minute.active_rank1 or not bar.observation_eligible or CONTRACT in book.unproven_marks):
        raise ValueError("TIMING38_CURRENT_PHYSICAL_MARK")
    period = book.management_period(CONTRACT)
    frequency = period.active_frequency
    windows = book._windows[CONTRACT, bar.trading_day]
    direction = {"LONG": 1, "SHORT": -1}[position.side]
    gross = sum(((bar.close - lot.price) * direction * lot.quantity * minute.execution.facts.multiplier
                 for lot in position.lots), D(0))
    close_builder = timing
    counted = None
    if frequency in ("15m", "30m"):
        last = windows[-1]
        if at.astimezone(timing.LOCAL).time() != timing.TAIL_CLOCK or not last.start < at < last.end:
            return None
        reason = timing.tail_reason(frequency, observed_at=at, final_session_open=last.start,
                                    day_close=last.end, remaining_gross=gross)
        source = last.source_identity
    elif managed and frequency in ("60m", "1d"):
        recorded = book.management_closes.get((position.position_id, at))
        if recorded is None or recorded[0].frequency != frequency:
            return None
        counted = _counted_closes(book, position, period, at, minutes)
        if not counted or counted[-1].bar_end != at:
            return None
        source = recorded[0].source_identity
        if frequency == "60m" and period.handover_evidence_id:
            reason = timing.handover_duration_reason(completed_hours=len(counted), remaining_gross=gross)
        else:
            close_builder = duration
            reason = duration.duration_reason(frequency, completed=len(counted), remaining_gross=gross,
                                              handed_over=period.handover_evidence_id is not None)
    else:
        return None

    pending = book.pending_exits.get(CONTRACT)
    receipt = dict(at=at, side=position.side, manager=frequency, position_id=position.position_id,
                   quantity=position.quantity, remaining_gross=gross, reason=reason, source=source,
                   counted=len(counted) if counted is not None else None,
                   prior_exit=asdict(pending) if pending else None)
    if reason is None:
        return dict(receipt, status="NO_TIME_CLEAR", obligation=None)
    if pending and pending.action == "CLEAR":
        return dict(receipt, status="EARLIER_CLEAR_PRESERVED", obligation=None)
    intent = close_builder.clear_obligation(position_id=position.position_id, contract=CONTRACT,
                                            quantity=position.quantity, bar_end=at, reason=reason,
                                            evidence_ids=(bar.source_identity, source))
    book.apply(SubmitExit(intent))
    if book.pending_exits.get(CONTRACT) != intent or book.positions[CONTRACT].quantity != intent.quantity:
        raise ValueError("TIMING38_UNOWNED_CLEAR")
    return dict(receipt, status="TIME_CLEAR_QUEUED", obligation=intent)


class TimedLongReplay(replay33._ConfirmedReplay):
    """Drop-in research adapter for the joint account's existing long dispatch."""

    def __init__(self, prepared, actions, signals, run_id):
        super().__init__(prepared, actions, signals, run_id)
        self.timing = []
        self.timing_checks = []

    def _remember(self, result):
        if result is None:
            return
        saved = dict(result)
        obligation = result["obligation"]
        if obligation is not None:
            self.state = apply_account_protection(self.state, obligation)
            saved["obligation"] = asdict(obligation)
            self.timing.append(saved)
        self.timing_checks.append(saved)

    def _minute(self, minute):
        super()._minute(minute)
        if not self.state.quantity:
            return
        at = minute.execution.bar.bar_end
        active = self.state.period.active_frequency
        if (at.astimezone(timing.LOCAL).time() == timing.TAIL_CLOCK and active in ("15m", "30m")
                and active not in self.market.get(at, {})):
            self._remember(timing_review(self.account, minute, self.minute_index))

    def _manage(self, minute, frequency, at):
        super()._manage(minute, frequency, at)
        if self.state.quantity:
            self._remember(timing_review(self.account, minute, self.minute_index, managed=True))


def _existing_probes():
    old = prior.replay()
    timed = old["timing"]
    early_case = timed["b19_at_first_t6_hour"]
    p14, direct = timed["p14"]["receipt"], timed["p11"]["receipt"]
    if not (p14["status"] == direct["status"] == "SETTLED"
            and early_case["completed_hours"] == 1 and early_case["t6"] is None
            and timed["daily_p11"]["settled"] == 10):
        raise ValueError("TIMING38_EXISTING_CLOCK_PROBE")
    return timed


def p14_probe(prepared, *, entry="2026-01-23T14:45:00+08:00"):
    """Give both engines one long entry on an unchanged, fully opened physical session."""
    at = datetime.fromisoformat(entry)
    decision_at = at + timedelta(minutes=5)
    following = decision_at + timedelta(minutes=1)
    base = replay33._ConfirmedReplay(prepared, {at: "OPEN_LONG"}, {at: "GOLDEN"}, "timing38:p14-probe:old:" + entry)
    revised = TimedLongReplay(prepared, {at: "OPEN_LONG"}, {at: "GOLDEN"}, "timing38:p14-probe:timed:" + entry)
    for run in (base, revised):
        run.minutes = tuple(minute for minute in run.minutes if minute.execution.bar.trading_day == at.date())
    base.drive(through=following)
    revised.drive(through=decision_at)
    check, = revised.timing_checks
    receipt = None
    if revised.timing:
        intent = revised.account.pending_exits[CONTRACT]
        receipt = direct._receipt(revised.account, intent, (revised.minute_index[following],), replay33.ledger)
        if receipt["remaining"] or base.state.quantity != intent.quantity or base.account.pending_exits:
            raise ValueError("TIMING38_P14_NOT_ISOLATED")
    return dict(given=True, opening_signal_at=at, check=check, receipt=receipt,
                previous_terminal_quantity=base.state.quantity,
                previous_fills=[asdict(fill) for fill in base.account.fills])


def _direct_sixty(data):
    day = datetime.fromisoformat("2026-01-22T15:00:00+08:00").date()
    clock = data[1][day]["60m"]
    old = supported.holding.old
    scenario = old.Scenario("60m", clock.management_ends[0], None, ("TIMING38_P11_GIVEN",))
    study = direct.P9Study(data, scenario, namespace="timing38-p11")
    counted = []
    for offset, minute in enumerate(study.minutes):
        study.step(minute)
        review = timing_review(study.account, minute, study.index, managed=True)
        if review is None:
            continue
        intent = review.pop("obligation")
        counted.append(review)
        if intent is not None:
            receipt = direct._receipt(study.account, intent, study.minutes[offset + 1:], replay33.ledger)
            return dict(given=True, checks=counted, receipt=receipt)
    raise ValueError("TIMING38_P11_GIVEN_NOT_TRIGGERED")


def _handed_sixty(data):
    from scripts.research import subing_original_holding29 as holding

    old = supported.holding.old
    scenario = old.Scenario("15m", supported.PROBE_ORIGIN, None, ("TIMING38_T6_GIVEN",))
    study = holding.Study(data, scenario, "timing38-t6")
    counted = []
    for minute in study.minutes:
        study.step(minute)
        if study.finish is not None:
            break
        if (CONTRACT not in study.account.positions
                or study.account.management_period(CONTRACT).active_frequency != "60m"):
            continue
        review = timing_review(study.account, minute, study.index, managed=True)
        if review is not None and review["manager"] == "60m":
            counted.append(review)
            if review["counted"] == 6:
                if review["remaining_gross"] <= 0 or review["obligation"] is not None:
                    raise ValueError("TIMING38_T6_GIVEN_POSITIVE_SIXTH")
                return dict(given=True, handed_over=True, checks=counted)
    raise ValueError("TIMING38_T6_GIVEN_MISSING_SIXTH")


def _frozen_account(run, data):
    previous_fills = iter(run["fills"])
    fill = next(previous_fills, None)
    position = None
    handovers = run["account"]["management_handovers"]
    openings = {item["decision_id"]: item["side"] for item in run["fills"] if item["action"] == "OPEN"}
    clocks = [item for item in run["account"]["management_closes"]
              if openings[item["command"]["position_id"]] == "LONG"]
    managers = sorted({item["command"]["frequency"] for item in clocks})
    if set(managers) - {"15m", "30m"} or any(ho["active_frequency"] == "60m" and openings[key] == "LONG"
                                           for key, ho in handovers.items()):
        raise ValueError("TIMING38_FROZEN_MANAGER_SCOPE")
    tail = []
    for minute in data[0]:
        bar = minute.execution.bar
        at = bar.bar_end
        if at.astimezone(timing.LOCAL).time() != timing.TAIL_CLOCK:
            continue
        while fill is not None and replay33.ledger.DT(fill["fill_at"]) <= at:
            if fill["action"] == "OPEN":
                position = [fill["side"], fill["quantity"], D(fill["price"]), fill["decision_id"]]
            else:
                position[1] -= fill["quantity"]
                if not position[1]:
                    position = None
            fill = next(previous_fills, None)
        if position and position[0] == "LONG":
            handover = handovers.get(position[3])
            manager = (handover["active_frequency"]
                       if handover and replay33.ledger.DT(handover["active_since"]) <= at else "15m")
            gross = (bar.close - position[2]) * position[1] * minute.execution.facts.multiplier
            tail.append(dict(at=at, manager=manager, quantity=position[1], remaining_gross=gross))
    return dict(p9_managers=managers, p9_checks=len(clocks), p9_clears=sum(item["status"] == "CLEAR_QUEUED"
                                                                         for item in clocks), tail_long=tail)


def frozen_coverage(earlier):
    from scripts.research import subing_joint37 as later

    _, gate = later._prepare(later._load())
    reports = {}
    for batch, data in ((36, earlier), (37, gate.data)):
        digest = FROZEN[batch]
        path = OUT.parent.parent / f"subing-original-evidence-{batch}" / "joint" / (digest + ".json")
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError("TIMING38_FROZEN_REPORT_IDENTITY")
        reports[batch] = {key: _frozen_account(run, data) for key, run in json.loads(raw)["accounts"].items()}
    return reports


def probes():
    prepared = replay33.ledger.longs._prepared()
    data = supported.holding.old.previous.archive._archive()
    return _wire(dict(policy=POLICY, market_sha256=data[-1], independent_score=None,
                      p14_long_loss=p14_probe(prepared), p14_long_flat=p14_probe(prepared, entry="2026-01-22T14:45:00+08:00"),
                      direct_sixty=_direct_sixty(data), handed_sixty=_handed_sixty(data), previous=_existing_probes(),
                      frozen=frozen_coverage(data)))


def store(report):
    raw = json.dumps(_wire(report), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    path = OUT / (sha256(raw).hexdigest() + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(raw)
    if path.read_bytes() != raw:
        raise ValueError("TIMING38_REPORT_DRIFT")
    return path


if __name__ == "__main__":
    print(store(probes()))
