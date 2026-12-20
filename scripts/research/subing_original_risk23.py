"""Verify P7 against the already-opened shared account and minute inputs."""

from dataclasses import asdict
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import sys

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk22 as rules
from guiyi_quant import subing_original_risk23 as account
from guiyi_quant.subing_original.account import MinuteBatch, ResearchPolicy, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_original_allocation as allocation


ALLOCATION_SHA = 'c2e568509617cb46a40a12515baf74c3424444df85ed63e95974c6beb93d71a0'
P7_CLARIFICATION_SHA = '44cff6dea2d889ab52dcfddb57a8bd2aa1e0bf4c2fd5899ca5e3eabcd4431705'
journal = allocation.journal
DT, DAY = datetime.fromisoformat, date.fromisoformat


def checked_inputs():
    read = allocation.joint.clock.inputs.old.read
    raw = read(allocation.OUTPUT / 'report.json', ALLOCATION_SHA)
    owner_response = read(allocation.ROOT / 'output/subing-original-owner-review' / (P7_CLARIFICATION_SHA + '.txt'),
                          P7_CLARIFICATION_SHA)
    if owner_response.decode().strip() != '浮亏到 5 万，只看未平仓浮亏，这两点都对':
        raise ValueError('RISK23_P7_CLARIFICATION_IDENTITY')
    report = json.loads(raw)
    source = allocation.inputs.load(expected_sha256=allocation.inputs.MARKET_SHA)
    previous = allocation.restore(report['journal'], allocation.OUTPUT / 'ledger')
    if (report['market'] != allocation.inputs.MARKET_SHA or journal.projection(previous) != report['account']
            or len(previous.policy.products) != 15):
        raise ValueError('RISK23_OLD_SHARED_ACCOUNT_IDENTITY')
    expected = (allocation.baseline._market(record, at, owners) for (at, owners), record in
                zip(allocation.baseline._calendar(source['days']), source['minutes'], strict=True))
    observed = (batch for batch in previous.tape if isinstance(batch, MinuteBatch))
    if any(a != b for a, b in zip(expected, observed, strict=True)):
        raise ValueError('RISK23_IMMUTABLE_SHARED_MARKET_DRIFT')
    calendar = tuple(account.InstrumentDay(day['contract'], tuple(
        SessionProof(DAY(day['day']), DT(session['start']), DT(session['end']),
                     DT(day['sessions'][0]['start']) - timedelta(microseconds=1), day['source_sha256'])
        for session in day['sessions'])) for days in source['days'].values() for day in days)
    return report, previous, calendar


def record(command):
    return journal._record(command)


def _proof(session):
    return SessionProof(DAY(session['trading_day']), DT(session['start']), DT(session['end']),
                        DT(session['known_at']), session['source_identity'])


def _command(raw):
    if raw['kind'] != 'ReviewOpportunity':
        return journal._command(raw)
    value = raw['value']['evidence']
    completion = value['completion']
    proof = _proof(completion['session'])
    clock = rules.Completion(completion['contract'], completion['frequency'], DT(completion['expected_end']),
                             DT(completion['observed_at']), proof, completion['final_session'])
    evidence = rules.Opportunity(value['contract'], DAY(value['day']), DT(value['bar_end']), DT(value['known_at']),
                                 value['source_identity'], value['independently_qualified'], clock)
    return account.ReviewOpportunity(evidence)


def projection(ledger):
    return _wire(dict(account=journal.projection(ledger), day=ledger.day, day_start=ledger.day_start,
                      day_start_known_at=ledger.day_start_known_at, clear_pending=ledger.clear_pending,
                      calendar_sha256=payload_hash([asdict(x) for x in ledger.calendar]),
                      day_loss_triggers=ledger.day_loss_triggers, largest_floating_loss=ledger.largest_floating_loss,
                      daily_floating_losses=ledger.daily_floating_losses,
                      counters=ledger.risk.counters, halted_products=ledger.risk.halted_products,
                      round_ids=sorted(ledger.risk.round_ids), fill_ids=sorted(ledger.risk.fill_ids),
                      closed_rounds=[asdict(item) for item in ledger.closed_rounds],
                      open_round_fills={key: [f.fill_id for f in legs] for key, legs in ledger.round_legs.items()},
                      recoveries=[dict(evidence=asdict(ev), allowed=allowed) for ev, allowed in ledger.reviews.values()]))


def restore(run_id, policy, records, *, calendar=()):
    ledger = account.Account(run_id, policy, calendar=calendar)
    for envelope in records:
        ledger.apply(_command(envelope))
    return ledger


def replay():
    report, previous, calendar = checked_inputs()
    new = account.Account(previous.run_id, previous.policy, calendar=calendar)
    checkpoints, sessions = [], {}
    for index, command in enumerate(previous.tape, 1):
        new.apply(command)
        if isinstance(command, MinuteBatch):
            day = new.day.isoformat()
            row = sessions.setdefault(day, dict(start_equity=new.day_start, threshold=new.day_start / 20, clocks=0,
                                                minute_rows=0, max_floating_loss=Decimal(0)))
            row['clocks'] += 1
            row['minute_rows'] += len(command.rows)
            row['max_floating_loss'] = new.daily_floating_losses.get(new.day, Decimal(0))
        if isinstance(command, (SubmitExit, SubmitOpenings)):
            checkpoints.append((index, payload_hash(projection(new))))
    verified = []
    for count, checkpoint in checkpoints:
        prefix = restore(new.run_id, new.policy, (record(c) for c in previous.tape[:count]), calendar=calendar)
        if payload_hash(projection(prefix)) != checkpoint:
            raise ValueError('RISK23_RESTART_PREFIX')
        for command in previous.tape[count:]:
            prefix.apply(_command(record(command)))
        if projection(prefix) != projection(new):
            raise ValueError('RISK23_RESTART_SUFFIX')
        verified.append(count)
    if (journal.projection(new) != report['account'] or len(new.closed_rounds) != 1
            or new.day_loss_triggers or new.risk.halted_products or new.clear_pending):
        raise ValueError('RISK23_SHARED_NATURAL_OUTCOME_DRIFT')
    return _wire(dict(version=account.VERSION, comparison_source=ALLOCATION_SHA,
                      market=allocation.inputs.MARKET_SHA, p7_clarification=P7_CLARIFICATION_SHA,
                      products=new.policy.products, daily=sessions,
                      original_fills=len(previous.fills), p7_fills=len(new.fills), snapshot=projection(new),
                      restart_commands=verified, natural_p7_daily_or_product_halt=False,
                      source='OPENED_SHARED_JOURNAL_AUTONOMOUS_COMMANDS_ONLY', independent_score=None))


if __name__ == '__main__':
    if sys.argv[1:] == ['--restore']:
        data = json.load(sys.stdin)
        policy = ResearchPolicy(**{key: tuple(value) if key == 'products' else int(value) if key == 'slippage_ticks'
                                   else Decimal(value) for key, value in data['policy'].items()})
        calendar = tuple(account.InstrumentDay(item['contract'], tuple(_proof(s) for s in item['sessions']))
                         for item in data.get('calendar', ()))
        result = projection(restore(data['run_id'], policy, data['commands'], calendar=calendar))
    elif not sys.argv[1:]:
        result = replay()
    else:
        raise SystemExit('expected no arguments or --restore')
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True))
