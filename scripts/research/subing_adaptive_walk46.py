"""Event-level, label-free rolling diagnostic. Never a trading account or an OOS claim."""
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, datetime, timedelta
from fractions import Fraction
from hashlib import sha256
from statistics import median
import sys

from scripts.research import subing_adaptive_learning41 as learning
from scripts.research import subing_adaptive_window40 as archive
from scripts.research import subing_phase2_coverage as market_api

PLAN = 'cbac6d1f38ddf8ffe94ddb53f3acbc0cb3c93d28855f09f346b32b5ac777e4f5'
SINCE, END = date(2023, 1, 1), date(2026, 3, 31)
FREQ = market_api.BarFrequency.M15
DT, DAY = datetime.fromisoformat, date.fromisoformat


def check():
    learning.check_plan()
    if sha256((learning.ROOT/'docs/research/subing-adaptive-walk46.md').read_bytes()).hexdigest() != PLAN:
        raise ValueError('WALK46_STUDY_DRIFT')


def periods():
    for i in range(10):
        first = date(2024+i//4, 1+3*(i%4), 1)
        following = date(2024+(i+1)//4, 1+3*((i+1)%4), 1)
        yield i+1, first.replace(year=first.year-1), first, following-timedelta(days=1)


def _segment(market, contract, days):
    start, last = days[0], days[-1]
    if start < SINCE or last > END or not contract.startswith('JM') or not contract[2:].isdigit():
        raise ValueError('WALK46_SCOPE')
    end = market.session_windows(symbol='jm', trading_day=last)[-1].end
    expected = market.expected_contract_replay_endpoints(
        symbol='jm', contract=contract, frequency=FREQ, trading_day=last, cutoff=end)
    if not expected or tuple(dict.fromkeys(day for _,day in expected if day >= start)) != days:
        raise ValueError('WALK46_RANK1_ENDPOINTS')
    bars, breaks = market_api.read_range(market,'jm',contract,FREQ,expected[0][1],last,end,expected)
    if breaks or any(b.low <= 0 or b.open <= 0 for b in bars):
        raise ValueError('WALK46_QUALITY')
    rows = []
    for b, factor in archive.bars.run_factors(FREQ, bars):
        if not factor.valid or not factor.ready:
            if rows or b.trading_day >= start:
                raise ValueError('WALK46_WARMUP')
            continue
        rows.append(dict(bar_end=b.bar_end, confirmed_at=b.bar_end+timedelta(microseconds=1),
                         trading_day=b.trading_day, high=b.high, low=b.low, close=b.close,
                         dif=factor.dif, dea=factor.dea))
    source = market.contract_source_evidence(symbol='jm', contract=contract, frequency=FREQ, before=end)
    return dict(status='VERIFIED', source=archive.payload_hash(source), bars=archive.payload_hash(
        [b.as_record() for b in bars]), observed=len(bars), ready=rows)


def capture():
    check()
    blind = archive.training.blind
    segments, sessions = [], {}
    with blind.readonly_source(blind.ARCHIVE) as source:
        market = source.market
        calendar = tuple((d, active) for d, active in market.calendar_day_facts(symbol='jm', since=SINCE, through=END))
        if [d for d, _ in calendar] != [SINCE+timedelta(days=i) for i in range((END-SINCE).days+1)]:
            raise ValueError('WALK46_CALENDAR')
        opened = [d for d, active in calendar if active]
        owners = market_api.ActualDominantResearchSegmentLoader(market).owner_segments(
            symbol='jm', since=SINCE, through=END)
        seen = []
        for number, _, start, last in periods():
            if last > END:
                continue
            initial = next(d for d in opened if d >= start)
            sessions[str(number)] = market.session_windows(symbol='jm', trading_day=initial)[0].start
        for owner in owners:
            days = tuple(day for day in opened if owner.start_trading_day <= day <= owner.end_trading_day)
            if not days:
                raise ValueError('WALK46_EMPTY_SEGMENT')
            seen.extend(days)
            try:
                facts = _segment(market,owner.contract,days)
            except market_api.DATA_ERRORS as error:
                facts = dict(status='DATA_INSUFFICIENT', diagnostic=market_api.diagnostic(error))
            except ValueError as error:
                if not str(error).startswith('WALK46_'):
                    raise
                facts = dict(status=str(error))
            segments.append(dict(owner=asdict(owner), contract=owner.contract, days=days, **facts))
            print(owner.contract, days[0], days[-1], facts['status'], facts.get('observed'), flush=True)
            market.release_decoded_read_caches()
        if seen != opened:
            raise ValueError('WALK46_CALENDAR_MAPPING')
    return archive.store(archive._wire(dict(protocol=PLAN, sessions=sessions, segments=segments, calendar=calendar)),
                         'walk46_inputs')


if __name__ == '__main__' and sys.argv[1:] == ['capture']:
    print(capture())
    sys.exit(0)


TAPE = 'ba5d4ba799f85679e1df2fd32822161ee7edb2516198f37e9f26d30b28ff01fa'


def classify(rows, contract, source, train, first, active, through, session, *, background_start=None):
    groups = defaultdict(list)
    previous, events = [], []
    indexes = {DT(r['bar_end']): i for i, r in enumerate(rows)}
    if len(rows) != len(indexes):
        raise ValueError('WALK46_DUPLICATE')
    for item in learning.market_crosses(rows, contract=contract, frequency='15m', source=source):
        d = item['trading_day']
        if d > through:
            break
        if d < train or (background_start is not None and d < background_start):
            continue
        height = item['height']
        group = groups[item['side'], (height>0)-(height<0)]
        distance = item['values']['price']
        if d < first:
            if item['known_at'] >= session:
                raise ValueError('WALK46_TRAIN_CUTOFF')
        elif item['at'] < session:
            raise ValueError('WALK46_TEST_CUTOFF')
        elif d < active:
            # Test-period observations before rank1 may warm this physical contract only.
            pass
        else:
            scale = median(previous[-20:]) if len(previous) >= 20 else None
            base = ('UNPROVEN' if not scale or not height else 'NEAR' if distance*2 <= scale else
                    'FAR' if distance >= 2*scale else 'UNPROVEN')
            votes = [learning._classify(item, group[-n:], kind, n)['verdict']
                     for n in (20,60) for kind in ('price','atr20')]
            relative = votes[0] if height and len(set(votes)) == 1 else 'UNPROVEN'
            events.append(dict(at=item['at'], known_at=item['known_at'], day=d, index=indexes[item['at']],
                               side=item['side'], contract=contract, base=base, relative04=relative,
                               prior=len(previous), same_group=len(group), votes=votes))
        previous.append(distance)
        group.append(item)
    return events


def outcomes(events, rows, through):
    """Labels are computed only after the decision tape, using a common event universe."""
    last = -1
    result = []
    for item in events:
        idx = item['index']
        if idx + 8 >= len(rows) or DAY(rows[idx+8]['trading_day']) > through:
            result.append(dict(item, state='CENSORED'))
        elif idx <= last:
            result.append(dict(item, state='OVERLAP'))
        else:
            last = idx+8
            sign = {'LONG': 1, 'SHORT': -1}[item['side']]
            moves = {}
            for offset in (3,5,8):
                future = rows[idx+offset]
                diff = (learning.D(future['close'])-learning.D(rows[idx]['close']))*sign
                moves[str(offset)] = 'WITH' if diff > 0 else 'AGAINST' if diff < 0 else 'FLAT'
            result.append(dict(item, state='KEPT', through=rows[last]['bar_end'], moves=moves))
    return result


def counts(rows):
    state = Counter(r['state'] for r in rows)
    keep = [r for r in rows if r['state'] == 'KEPT']
    summary = dict(raw=len(rows), kept=len(keep), overlap=state['OVERLAP'], censored=state['CENSORED'])
    for policy in ('base','relative04'):
        table = {}
        for group in ('NEAR','FAR','UNPROVEN'):
            selected = [r for r in keep if r[policy] == group]
            table[group] = dict(n=len(selected), moves={h: dict(Counter(r['moves'][h] for r in selected))
                                                        for h in ('3','5','8')})
        if sum(r['n'] for r in table.values()) != len(keep):
            raise ValueError('WALK46_DENOMINATOR')
        summary[policy] = table
    return summary


def report(*, rank1_only=False):
    check()
    tape = archive.load('walk46_inputs', TAPE)
    if tape['protocol'] != PLAN or tape['calendar'][-1][0] != str(END):
        raise ValueError('WALK46_BINDING')
    folds, all_rows = [], []
    for number, train, first, through in periods():
        fold = dict(number=number, train=train, first=first, through=through)
        if through > END:
            folds.append(dict(fold, status='RESERVED_BLIND_INTERSECTION'))
            continue
        session = DT(tape['sessions'][str(number)])
        rows, gaps, checks = [], [], 0
        for segment in tape['segments']:
            contract = segment['contract']
            dates = set(map(DAY, segment['days']))
            if min(dates) > through or max(dates) < train:
                continue
            if segment['status'] != 'VERIFIED':
                gaps.append(contract)
                continue
            if max(dates) < first:
                continue
            active = max(min(dates), first)
            stop = min(max(dates),through)
            physical = [r for r in segment['ready'] if DAY(r['trading_day']) <= stop]
            args = contract, segment['bars'], train, first, active, stop, session
            start = min(dates) if rank1_only else None
            decisions = classify(physical, *args, background_start=start)
            if any(r['day'] not in dates for r in decisions):
                raise ValueError('WALK46_OWNER')
            if decisions:
                halfway = len(decisions)//2
                prefix = physical[:decisions[halfway]['index']+1]
                if classify(prefix, *args, background_start=start) != decisions[:halfway+1]:
                    raise ValueError('WALK46_PREFIX')
                checks += 1
            rows.extend(outcomes(decisions, physical, stop))
        if not rows and not gaps:
            raise ValueError('WALK46_EMPTY')
        folds.append(dict(fold, status='INCOMPLETE' if gaps else 'DESCRIPTIVE', missing=gaps,
                          first_session=session, prefix_checks=checks, counts=counts(rows), events=rows))
        all_rows.extend(rows)
    result = dict(protocol=PLAN, tape=TAPE, folds=folds, counts=counts(all_rows),
                  independent_score=None, account_folds=0)
    if rank1_only:
        result['exploratory_sensitivity'] = 'RANK1_ONLY_CROSS_BACKGROUND'
    return archive._wire(result)


if __name__ == '__main__':
    if sys.argv[1:] not in ([], ['rank1-only']):
        raise SystemExit('Use capture, rank1-only or no arguments.')
    result = report(rank1_only=bool(sys.argv[1:]))
    print(archive.store(result, 'walk46'))
    for item in result['folds']:
        if 'counts' in item:
            c = item['counts']
            print(item['number'], item['status'], c['raw'],c['kept'],
                  [(c[k]['NEAR']['n'], c[k]['NEAR']['moves']['8'].get('WITH',0)) for k in ('base','relative04')])
    print(result['counts'])
