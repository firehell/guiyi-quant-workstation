"""Replay the seven archived given shorts under the unresolved-size protection."""

from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding25 as rule
from guiyi_quant.subing_original.account import SubmitExit
from scripts.research import subing_original_holding24 as prior


SCOPE = 'GIVEN_SHORT_JM2605_P6_P7_UNRESOLVED_SIZE_RESEARCH_ONLY'


class Study(prior.Study):
    def __init__(self, data, scenario):
        super().__init__(data, scenario, namespace='holding25')

    def _check_handover(self, cursor, step, prior_run, minute, frame):
        if rule.has_unresolved_protection(cursor):
            return cursor, dict(at=frame.bar.bar_end, status='BLOCKED_UNRESOLVED_SHORT_PROTECTION',
                                given_approval=False)
        return super()._check_handover(cursor, step, prior_run, minute, frame)

    def _evaluate(self, minute):
        engine = self.engine
        bar = minute.execution.bar
        at, frequency = bar.bar_end, engine.frequency
        previous_at = self.predecessors[frequency].get(at)
        if not engine.state.quantity or previous_at is None:
            return
        if at not in engine.clock.management_ends or previous_at >= at or previous_at not in self.index:
            raise ValueError('HOLDING25_ACTIVE_MANAGEMENT_CLOCK')
        box = self.box if self.box is not None and self.box.frequency == frequency else None
        candles = self.factors[frequency]
        frame = prior.previous._frame(self.cursor, box, minute, self.index[previous_at],
                                      candles[at], candles[previous_at])
        previous_run = self.cursor.safe_handover_run
        step = rule.advance_short(self.cursor, frame)
        cursor = step.state
        if rule.WAIT_PRIOR_HIGH in step.reasons:
            self._checkpoint('unresolved_size_review')
        if step.status == 'EXIT_INTENT':
            self.account.apply(SubmitExit(step.exit))
            self._checkpoint('technical_exit_pending')
        if self.scenario.approval_at == at:
            cursor, self.handover = self._check_handover(cursor, step, previous_run, minute, frame)
        self.cursor = cursor
        engine.position, engine.state = cursor.position, cursor.position.decision
        owned = self.account.positions[prior.CONTRACT]
        held = engine.state.exit_state
        if ((owned.quantity, owned.position_id) != (engine.state.quantity, held.position_id)
                or self.account.pending_exits.get(prior.CONTRACT) != held.pending):
            raise ValueError('HOLDING25_ORDER_RECEIPT_PARITY')
        self.trace.append(dict(at=at, period=frequency, trading_day=bar.trading_day, close=frame.bar.close,
                               previous_high=frame.bar.previous_high, ema21=frame.bar.ema21,
                               quantity=owned.quantity, status=step.status,
                               action=step.exit.action if step.status == 'EXIT_INTENT' else None,
                               reasons=step.reasons, exit=asdict(step.exit) if step.exit else None,
                               unresolved_s1=cursor.unresolved_high_protection,
                               unresolved_reductions=tuple(asdict(review) for review in cursor.unresolved_structure),
                               consecutive=cursor.safe_handover_run, box_run=cursor.box_inside_run,
                               position_id=owned.position_id))


def _fills(account):
    return [dict(at=fill.fill_at, action=fill.action, quantity=fill.quantity, price=fill.price,
                 gross=fill.gross, fee=fill.fee) for fill in account.fills]


def _run(data, scenario):
    old = prior.Study(data, scenario)
    old.run()
    prior._reconciled(old)
    study = Study(data, scenario)
    study.run()
    budget = prior._reconciled(study)
    baseline = study.snapshot()
    records = prior._records(study.account)
    checks = {}
    for name, count in study.checkpoints.items():
        partial = Study(data, scenario)
        partial.run(study.minutes[:count])
        prefix = prior._records(partial.account)
        if prefix != records[:len(prefix)]:
            raise ValueError('HOLDING25_COMMAND_PREFIX_DRIFT')
        ready = partial.account
        restored = prior.ledger.restore(ready.run_id, ready.policy, prefix, calendar=partial.calendar)
        if prior.ledger.projection(restored) != prior.ledger.projection(ready):
            raise ValueError('HOLDING25_RESTORE_PREFIX')
        partial.engine.account = restored
        if partial.finish is None:
            partial.run(study.minutes[count:])
        if partial.snapshot() != baseline or prior._records(restored) != records:
            raise ValueError('HOLDING25_RESTORE_SUFFIX')
        checks[name] = dict(minute=count, commands=len(prefix), at=study.minutes[count-1].execution.bar.bar_end)
    old_fills, new_fills = _fills(old.account), _fills(study.account)
    return dict(**baseline, tape_sha256=payload_hash(records), old_budget_probe=budget, restart_checks=checks,
                prior_b24=dict(status=old.snapshot()['status'], fills=old_fills, handover=old.handover,
                               tape_sha256=payload_hash(prior._records(old.account))),
                fills=new_fills, fills_changed=old_fills != new_fills)


def replay():
    baseline = prior.previous.replay()
    data, points = prior.previous._load()
    cases, approvals = prior._old_cases(baseline)
    if (baseline['autonomous_entries'] or baseline['independent_score'] is not None
            or baseline['scope'] != prior.previous.SCOPE or data[-1] != baseline['sources']['market_sha256']
            or set(cases) != set(prior.STARTS) or len(approvals) != 2):
        raise ValueError('HOLDING25_FROZEN_SCOPE')
    origins = []
    for frequency, at in prior.STARTS:
        key = frequency, at
        box = points[frequency][at].box_break
        references = tuple(row['identity'] for row in cases[key])
        if (box is not None) != any(identity.startswith('box:') for identity in references):
            raise ValueError('HOLDING25_GIVEN_ORIGINAL_BOX')
        scenario = prior.Scenario(frequency, at, box, references)
        primary = _run(data, scenario)
        transfer = _run(data, replace(scenario, approval_at=approvals[key])) if key in approvals else None
        origins.append(dict(frequency=frequency, entry_at=at, given_short=True, references=cases[key],
                            candidate_box_given=asdict(box) if box else None, p6_p7=primary,
                            if_given_handover=transfer))
    sources = dict(market_sha256=data[-1], b23_report_sha256=payload_hash(baseline),
                   b24_replay_sha256=sha256(Path(prior.__file__).read_bytes()).hexdigest(),
                   p6_p7_account_sha256=sha256(Path(prior.p6.__file__).read_bytes()).hexdigest(),
                   b22_policy_sha256=sha256(Path(rule.reviewed.__file__).read_bytes()).hexdigest(),
                   policy_sha256=sha256(Path(rule.__file__).read_bytes()).hexdigest(),
                   replay_sha256=sha256(Path(__file__).read_bytes()).hexdigest())
    return _wire(dict(scope=SCOPE, policy=rule.POLICY, account_policy=prior.p6.VERSION,
                      clearance_quantity='RECONCILED_SIMULATED_ACCOUNT_QUANTITY_ONLY',
                      autonomous_entries=0, independent_score=None, origins=origins, sources=sources,
                      final_authorized_market_end=data[0][-1].execution.bar.bar_end))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, allow_nan=False))
