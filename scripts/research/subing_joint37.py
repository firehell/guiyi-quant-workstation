"""Reapply the frozen joint-account rules to the next complete, previously seen development span."""
from dataclasses import asdict
from datetime import date
from decimal import Decimal as D

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_window37 as window
from scripts.research import subing_joint36 as shared
from scripts.research import subing_candidate36 as aligned
from scripts.research import subing_original_holding17 as physical
from scripts.research import subing_original_combined31 as entries
from scripts.research import subing_original_risk31 as ranges
from scripts.research import subing_original_risk32 as opening
from scripts.research import subing_original_holding24 as calendar
from scripts.research import subing_original_training_chain as training

INPUT = '4270414937c3e30762220bd44cae28e051946e30693ffbd20b09acfba2459795'
POLICY = 'subing_joint37_frozen36_development_followup_v1'
KEYS = ('base', 'candidate', 'aligned')


class _PhysicalRange(ranges.OpeningRangeReplay):
    """No human P18 anchor is admitted to a new window."""
    def __init__(self, data):
        self._load_market(data)
        self.anchors = ()

    def review(self, at, *, side, frequency):
        span, closes, now = self._prefix(at)
        return ranges.rules.review_opening_range(span, closes, (), side=side, signal_frequency=frequency,
                                                as_of=now, calibration_at=now)


class _Gate(opening.OpeningDisciplineReplay):
    def __init__(self, data, sources):
        self.work = _PhysicalRange(data)
        self.data = data
        self._load_turnover(sources)


def _load():
    window.check_plan()
    return window.listing.prior.study._checked(window.OUTPUT / 'inputs' / (INPUT + '.json'), INPUT)


def _prepare(frozen):
    if (frozen['plan'] != window.PLAN or frozen['listing'] != shared.LISTING_ARCHIVE
            or tuple(date.fromisoformat(day) for day, _ in frozen['calendar'])
            != training._date_range(window.START, window.END)):
        raise ValueError('JOINT37_SCOPE')
    days = [day for day, opened in frozen['calendar'] if opened]
    proofs, rows = frozen['proofs'], frozen['frames']
    window.check_listing(rows['15m'])
    if ([p['day'] for p in proofs] != days or len(days) != 21 or len(frozen['commands']) != 7125
            or any(p['status'] != 'VERIFIED' or p['contract'] != shared.CONTRACT or p['rank1'] is not True
                   or None in p['order_bounds'] for p in proofs)):
        raise ValueError('JOINT37_MARKET_DAY')
    _, good, sessions = training._scope(rows, window.START, window.END, proofs)
    if len(good) != len(days):
        raise ValueError('JOINT37_DAY_GAP')
    hashes = {f + '.json': payload_hash(bars) for f, bars in rows.items()}
    hashes['window37'] = INPUT
    data = physical._physical_archive(rows, window.START, window.END, hashes, frozen['commands'], proofs)
    minutes, clocks, _, _, _ = data
    by_day = {p['day']: p for p in proofs}
    for minute in minutes:
        bar = minute.execution.bar
        proof = by_day[str(bar.trading_day)]
        facts = minute.execution.facts
        if (not minute.active_rank1 or bar.physical_contract != shared.CONTRACT
                or facts.physical_contract != shared.CONTRACT or facts.trading_day != bar.trading_day
                or bar.source_identity != proof['source_sha256'] + ':' + bar.bar_end.isoformat()):
            raise ValueError('JOINT37_EXECUTION_IDENTITY')
    events, golden, structures = training._decision_rows(rows, window.START, hashes)
    verified = training._validate_overlapping_bars(events, minutes, sessions)
    setup = dict(research_account_policy=_wire(asdict(calendar.POLICY)))
    prepared = (setup, hashes, minutes, events, structures, verified, calendar._calendar(clocks), golden)
    return prepared, _Gate(data, frozen['turnover'])


def decisions(frozen, gate):
    frames = tuple(entries._market_inputs(gate.work, frozen['frames'], window.START, gate.data[-1]))
    source = aligned.history._signal_rows(frozen['frames']['15m'], gate, frames)
    result = []
    for row, (facts, _) in zip(source, frames, strict=True):
        revised, check = aligned.align(row, facts)
        if revised['candidate'] not in shared.NO_OPEN | {row['candidate']}:
            raise ValueError('JOINT37_ALIGNMENT_CREATED_OPEN')
        result.append(dict(row, aligned=revised['candidate'], proof=check))
    return result


class _Joint(shared._Joint):
    def __init__(self, prepared, gate, decisions, key):
        if key not in KEYS:
            raise ValueError('JOINT37_POLICY')
        actions = tuple(dict(at=r['at'], side=r['side'], action=r[key], range_reason=r['range_reason'],
                             source=r['source'], last_reference=r['last_reference']) for r in decisions)
        self._initialize(prepared, gate.data, actions, key, shared.longs._physical_crosses(prepared),
                         gate, POLICY)


def replay():
    frozen = _load()
    prepared, gate = _prepare(frozen)
    signals = decisions(frozen, gate)
    accounts = {}
    for key in KEYS:
        run = _Joint(prepared, gate, signals, key).drive()
        report = shared._account_report(run, policy=POLICY, scope='JM2605_DEVELOPMENT_20260206_20260316',
                                        input_hash=payload_hash(signals), applied_hash=run.digest)
        report['long_b19'] = _wire(run.long.b19)
        summary = report['summary']
        if (summary['physical_minutes'] != len(frozen['commands']) or D(summary['initial_equity']) != D(1000000)
                or len(report['candidates']) != len(signals) or not report['restart_reconciled']):
            raise ValueError('JOINT37_COVERAGE')
        accounts[key] = report
    return _wire(dict(policy=POLICY, input_sha256=INPUT, plan=window.PLAN, signals=signals, accounts=accounts,
                      development_only=True, independent_score=None))


if __name__ == '__main__':
    result = replay()
    print(window.store(result, 'joint'))
    for key, report in result['accounts'].items():
        print(key, report['summary'])
