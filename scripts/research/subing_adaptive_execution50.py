"""Freeze official JM execution inputs for the eight already opened event folds."""
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionBar, ExecutionFacts, StrategyBar
from guiyi_quant.subing_original.account import ExecutionMinute
from guiyi_quant.subing_original_discipline import SessionProof
from guiyi_quant.subing_original_risk23 import InstrumentDay
from scripts.research import subing_adaptive_roll47 as roll
from scripts.research import subing_adaptive_walk46 as events
from scripts.research.subing_original_account_witness import archive_days
from scripts.research.subing_phase2_execution_inventory import document

ROOT = roll.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-50/execution'
PLAN = 'fa676c176c8c3ad4bc02b2d66e991136c6d90b1174d497bb76a21906ea58b76f'
TAPE = 'ba5d4ba799f85679e1df2fd32822161ee7edb2516198f37e9f26d30b28ff01fa'
FIRST, LAST = date(2024, 4, 1), date(2026, 3, 31)
FOLDS = {number: (start, stop) for number, _, start, stop in events.periods() if 2 <= number <= 9}
DT = datetime.fromisoformat
DAY = date.fromisoformat
TICK = timedelta(microseconds=1)


@dataclass(frozen=True)
class DatedTerms:
    facts: ExecutionFacts
    settlement: D
    minimum_qty: int
    maximum_qty: int | None
    terms_source_id: str


def check_plan():
    raw = (ROOT / 'docs/research/subing-adaptive-execution50.md').read_bytes()
    plan, marker, _ = raw.partition('\n## 结果\n'.encode())
    if not marker or sha256(plan).hexdigest() != PLAN:
        raise ValueError('EXEC50_PLAN')


def _scope():
    tape = events.archive.load('walk46_inputs', TAPE)
    if tape['protocol'] != events.PLAN:
        raise ValueError('EXEC50_EVENT_PROTOCOL')
    days, factors = {}, {}
    for segment in tape['segments']:
        contract = segment['contract']
        selected = {DAY(token) for token in segment['days'] if FIRST <= DAY(token) <= LAST}
        if not selected:
            continue
        if segment['status'] != 'VERIFIED' or selected & days.keys():
            raise ValueError('EXEC50_OWNER_SCOPE')
        days.update((day, contract) for day in selected)
        for row in segment['ready']:
            day = DAY(row['trading_day'])
            if day in selected:
                factors.setdefault((contract, day), []).append(row)
    if len(days) != 483 or set(days.items()) != {(d, k) for k, d in factors}:
        raise ValueError('EXEC50_DAYS_SCOPE')
    ordered = sorted(days)
    switches = {day: days[prior] for prior, day in zip(ordered, ordered[1:]) if days[prior] != days[day]}
    if len(switches) != 6:
        raise ValueError('EXEC50_SWITCH_SCOPE')
    return days, switches, factors


def _terms(days, switches):
    outgoing = tuple((contract, day) for day, contract in switches.items())
    owners, archive, hashes = archive_days(roll.ARCHIVE, ('jm',), tuple(days), outgoing=outgoing)
    if {day: contract for (product, day), contract in owners.items() if product == 'jm'} != days:
        raise ValueError('EXEC50_ARCHIVE_RANK1')
    keys = {(contract, day) for day, contract in days.items()} | set(outgoing)
    daily_files = {}
    table = {}
    for contract, token, low, high, settlement, previous, _ in document(
            roll.ARCHIVE / 'native-daily-limits-settlement.json.gz', daily_files):
        key = contract, DAY(str(token))
        if key not in keys or key not in archive:
            continue
        if key in table:
            raise ValueError('EXEC50_DUPLICATE_DAILY_TERMS')
        facts, minimum, maximum = archive[key]
        if (D(str(low)), D(str(high)), D(str(previous))) != (facts.limit_down, facts.limit_up, facts.prev_settlement):
            raise ValueError('EXEC50_DAILY_TERM_DRIFT')
        settlement = D(str(settlement))
        if facts.limit_down <= settlement <= facts.limit_up and settlement % facts.tick_size == 0:
            table[key] = DatedTerms(facts, settlement, minimum, maximum, facts.source_id)
    if daily_files['native-daily-limits-settlement.json.gz'] != hashes['native-daily-limits-settlement.json.gz']:
        raise ValueError('EXEC50_DAILY_FILE_DRIFT')
    return SimpleNamespace(terms=table), hashes


def _check_event_basis(proof, known):
    sessions = tuple(SimpleNamespace(**row) for row in proof['sessions'])
    expected = expected_intraday_ends(sessions, '15m')
    event_clock = tuple(DT(row['bar_end']) for row in known)
    if expected != event_clock:
        raise ValueError('EXEC50_EVENT_BASIS_CLOCK')
    values = iter(proof['bars'])
    previous = sessions[0].start
    for row, end in zip(known, expected, strict=True):
        session = next(s for s in sessions if s.start < end <= s.end)
        start = max(session.start, previous)
        count = int((end - start).total_seconds()) // 60
        minutes = [next(values) for _ in range(count)]
        rolled = max(D(b['high']) for b in minutes), min(D(b['low']) for b in minutes), D(minutes[-1]['close'])
        if rolled != tuple(D(row[key]) for key in ('high', 'low', 'close')):
            raise ValueError('EXEC50_EVENT_BASIS_OHLC')
        previous = end
    if next(values, None) is not None:
        raise ValueError('EXEC50_EVENT_BASIS_MINUTE_TAIL')


def capture():
    check_plan()
    days, switches, factors = _scope()
    archive, sources = _terms(days, switches)
    outputs = {}
    with roll.readonly_market() as market:
        if {item.trade_date: item.contract for item in market.main_contracts(symbol='jm', since=FIRST, through=LAST)} != days:
            raise ValueError('EXEC50_MDS_RANK1')
        calendar = {d for d, opened in market.calendar_day_facts(symbol='jm', since=FIRST, through=LAST) if opened}
        if calendar != set(days):
            raise ValueError('EXEC50_MDS_CALENDAR')
        for number, (start, stop) in FOLDS.items():
            selected = {d: days[d] for d in sorted(days) if start <= d <= stop}
            proof_rows, missing, lineage = [], [], {}
            for day, current in selected.items():
                roles = [(current, True)]
                if day in switches:
                    roles.append((switches[day], False))
                for contract, rank1 in roles:
                    terms = archive.terms.get((contract, day))
                    if terms is None or terms.maximum_qty is None:
                        missing.append(dict(contract=contract, day=day, rank1=rank1, code='DATED_EXECUTION_TERMS_UNPROVEN'))
                        continue
                    try:
                        proof = roll._capture_jm_day(market, archive, contract, day)
                        if rank1:
                            _check_event_basis(proof, factors[contract, day])
                    except roll.coverage.DATA_ERRORS as error:
                        missing.append(dict(contract=contract, day=day, rank1=rank1, **roll.coverage.diagnostic(error)))
                        continue
                    except ValueError as error:
                        if not str(error).startswith(('ROLL47_', 'EXEC50_EVENT_BASIS_')):
                            raise
                        missing.append(dict(contract=contract, day=day, rank1=rank1, code=str(error)))
                        continue
                    proof_rows.append(dict(proof, contract=contract, rank1=rank1))
                    lineage[contract] = proof['sessions'][-1]['end']
            for contract, cutoff in lineage.items():
                lineage[contract] = market.contract_source_evidence(symbol='jm', contract=contract,
                    frequency=roll.coverage.BarFrequency.M1, before=cutoff)
            market.release_decoded_read_caches()
            status = ('RANK1_INPUT_BLOCKED' if any(r['rank1'] for r in missing) else
                      'NEEDS_POSITION_AWARE_ROLL' if missing else 'EXECUTION_INPUTS_COMPLETE')
            result = _wire(dict(plan=PLAN, event_tape=TAPE, fold=number, span=(start, stop), status=status,
                                rank1=selected, lineage=lineage, terms=sources, days=proof_rows, gaps=missing))
            path = store(result)
            outputs[number] = path.stem
            print(number, start, stop, status, sum(p['minute_count'] for p in proof_rows), missing, path, flush=True)
    return outputs


def store(body):
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    path = OUTPUT / f'{sha256(raw).hexdigest()}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as file:
            file.write(raw)
    if path.read_bytes() != raw:
        raise ValueError('EXEC50_OUTPUT_DRIFT')
    return path


def read_fold(digest):
    """Read the verified fold in the original JMExecutionInput shape, with old-leg gaps in sources."""
    check_plan()
    if len(digest) != 64 or not set(digest) <= set('0123456789abcdef'):
        raise ValueError('EXEC50_DIGEST')
    raw = (OUTPUT / f'{digest}.json').read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError('EXEC50_SNAPSHOT_DRIFT')
    body = json.loads(raw)
    fold = body['fold']
    if (body['plan'] != PLAN or body['event_tape'] != TAPE or fold not in FOLDS
            or tuple(map(DAY, body['span'])) != FOLDS[fold]
            or body['status'] not in ('EXECUTION_INPUTS_COMPLETE', 'NEEDS_POSITION_AWARE_ROLL')):
        raise ValueError('EXEC50_FOLD_INPUT_BLOCKED')
    since, through = FOLDS[fold]
    rank1 = {DAY(d): c for d, c in body['rank1'].items()}
    if not rank1 or any(not since <= day <= through for day in rank1):
        raise ValueError('EXEC50_FOLD_RANK1_SCOPE')
    calendar, tape, packets, gaps = [], [], [], []
    settlement, turnover, all_settlement, all_turnover = {}, {}, {}, {}
    for proof in body['days']:
        contract, day, active = proof['contract'], DAY(proof['day']), proof['rank1']
        rows, terms = proof['bars'], proof['terms']
        if (day not in rank1 or active != (rank1[day] == contract) or (contract, day) in all_settlement
                or len(rows) != proof['minute_count'] or payload_hash(rows) != proof['bar_sha256']):
            raise ValueError('EXEC50_DAY_SNAPSHOT')
        bounds = tuple((DT(w['start']), DT(w['end'])) for w in proof['sessions'])
        known = bounds[0][0] - TICK
        source = payload_hash((digest, contract, day, proof['query_sha256'], proof['bar_sha256']))
        calendar.append(InstrumentDay(contract, tuple(SessionProof(day, start, stop, known, source)
                                                        for start, stop in bounds)))
        f = terms['facts']
        if (f['physical_contract'], f['trading_day']) != (contract, proof['day']):
            raise ValueError('EXEC50_EXECUTION_FACT_IDENTITY')
        fee = f['fees']
        values = {k: D(v) for k, v in f.items()
                  if k not in ('fees', 'physical_contract', 'trading_day', 'source_id')}
        facts = ExecutionFacts(contract, day, **values, source_id=f['source_id'], fees=FeeSchedule(
            **{k: D(v) for k, v in fee.items() if k != 'source_id'}, source_id=fee['source_id']))
        amounts = []
        all_settlement[contract, day] = D(terms['settlement'])
        if active:
            settlement[day] = all_settlement[contract, day]
        for row in rows:
            at = DT(row['bar_end'])
            if (contract, at) in all_turnover or row['trading_day'] != proof['day']:
                raise ValueError('EXEC50_MINUTE_SNAPSHOT')
            start = next(a for a, b in bounds if a < at <= b)
            bar = StrategyBar('jm', contract, '1m', at, day, *(D(row[k]) for k in roll.FIELDS),
                              None if row['open_interest'] is None else D(row['open_interest']),
                              source+':'+at.isoformat(), at, session_open_at=start, session_close_at=bounds[-1][1])
            tape.append(ExecutionMinute(ExecutionBar(bar, facts), at, known, active,
                                        terms['minimum_qty'], terms['maximum_qty']))
            value = None if row['turnover'] is None else D(row['turnover'])
            all_turnover[contract, at] = value
            if active:
                turnover[at] = value
            amounts.append(row['turnover'])
        if active:
            packets.append(dict(day=proof['day'], query=proof['query_sha256'], amounts=amounts,
                                physical=proof['bar_sha256']))
        gaps.extend((contract, day, DT(gap['at'])) for gap in proof['gaps'])
    turnover_clock = list(turnover)
    if (set(settlement) != set(rank1) or len(packets) != len(rank1)
            or any(a >= b for a, b in zip(turnover_clock, turnover_clock[1:]))):
        raise ValueError('EXEC50_RANK1_SNAPSHOT')
    tape.sort(key=lambda item: (item.execution.bar.bar_end, not item.active_rank1))
    return roll.JMExecutionInput(tuple(tape), tuple(calendar), settlement, turnover, tuple(packets),
        dict(snapshot=digest, clock='HISTORICAL_COMPLETION_PROXY', fold=fold, span=body['span'], coverage=body['status'],
             lineage=body['lineage'], terms=body['terms'], missing_outgoing=body['gaps'], physical=payload_hash(
                 [(row['contract'], row['day'], row['bar_sha256']) for row in body['days']])),
        all_settlement, all_turnover, rank1, tuple(gaps))


if __name__ == '__main__':
    capture()
