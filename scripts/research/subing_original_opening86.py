"""Prove opening-range states without letting answered examples authorize trades."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_adaptive_transfer52 as transfer
from scripts.research import subing_original_ceiling79 as labels
from scripts.research import subing_original_discipline83 as old


ROOT, AT, DAY = old.ROOT, old.AT, old.DAY
TICK = old.TICK
PLAN = 'af2c41f4da71aad6f2b1420ec37b1834537680280af65302f9911a5bef6d2a7f'
CASES = '1a71942201500b83fe8ecca5d55fbcd4a6dc76ccb9ffd8a5dc419ba5af64ba5c'
OUTPUT = ROOT/'output/subing-original-86/opening'
P17 = old.P17
BEFORE = 'OPENING_RANGE_NOT_YET_KNOWN'
FIRST = 'P17_WAIT_FIRST_CLOSE_AFTER_OPENING_RANGE'
LAST = '2026-03-31'
OWNER = {
    '10': ('ef25ede081dac896f43ae0b27be71865c049da3b52725b83f8d99fb8c47376ea', ('U01','U03','U06')),
    '12': ('207f744004685dc796a3d63ef70d2bbe8395236c00b702e6a756abac198d8f40', ('P13','A25')),
    '14': ('31c88086219be58043e59651372dc751ed92f0377de3b651c43c77bad79554d6', ('A30','A31')),
    'V': ('24f1b6bb3cf19db735322514e1da89ef12a572a663b1905c895b745baec53e05', ('V05','V06')),
}


def require(ok, reason):
    if not ok:
        raise ValueError('OPENING86_' + reason)


def _phase(tape, cross, finding):
    at, known = AT(cross['bar_end']), AT(cross['confirmed_at'])
    day = cross['trading_day']
    base = dict(contract=tape.contract, day=day, at=at, known_at=known, reason=finding.reason,
                first_exit=finding.first_exit_at, intent=None)
    if finding == old.opening.UNPROVEN:
        return dict(base,state='MARKET_PREFIX_UNPROVEN', effect='WAIT_MARKET_EVIDENCE')
    if finding.reason == BEFORE:
        return dict(base,state='BEFORE_OPENING_BOX', effect='WAIT_OPENING_BOX')
    lines = [r for r in tape.days[day] if AT(r['bar_end'])<=at and AT(r['confirmed_at'])<=known]
    opening, *after = lines
    lo, hi = D(opening['low']), D(opening['high'])
    close = D(lines[-1]['close'])
    location = old.opening.area(close,lo,hi)
    first = next((r for r in after if not lo<=D(r['close'])<=hi),None)
    require((AT(first['bar_end']) if first else None)==finding.first_exit_at,'FIRST_EXIT_IDENTITY')
    if finding.reason == P17:
        state = 'AFTER_FIRST_EXIT_OUTSIDE' if location in old.opening.OUTSIDE else 'AFTER_FIRST_EXIT_BACK_INSIDE'
        effect = 'P17_SATISFIED_OTHER_GATES_REQUIRED'
    elif finding.reason == FIRST:
        require(not after and first is None,'OPENING_FIRST_LINE')
        state, effect = 'OPENING_BOX_FIRST_LINE', 'WAIT_NEXT_COMPLETED_15M'
    else:
        require(first is None and after and finding.reason.startswith('P18_'),'CONTINUOUS_INSIDE')
        state, effect = 'INSIDE_BEFORE_FIRST_EXIT', 'P18_PERMISSION_UNPROVEN'
    return dict(base,state=state,effect=effect,location=location,low=lo,high=hi,close=close,
                opening_at=AT(opening['bar_end']), opening_source=opening['source'],
                opening_known=AT(opening['confirmed_at']), last_source=lines[-1]['source'],
                last_known=AT(lines[-1]['confirmed_at']), rows_after_open=len(after),
                first_exit_source=first['source'] if first else None,
                first_exit_known=AT(first['confirmed_at']) if first else None)


def review(tape, cross, sessions):
    """Review P17/P18 market facts alone. This function accepts no human labels."""
    return _phase(tape,cross,old.opening.strict_opening(tape,cross,sessions))


def owner_sources():
    modern = old.opening.minutes70.prior.source_answers()
    sources = {}
    for number,(digest,fields) in OWNER.items():
        raw = (ROOT/'output/subing-original-owner-review'/(digest+'.txt')).read_bytes()
        require(sha256(raw).hexdigest()==digest,'OWNER_SHA')
        parsed = {}
        for field in fields:
            key = f'[{field}] '
            line, = [x.removeprefix(key) for x in raw.decode().splitlines() if x.startswith(key)]
            parsed[field] = line
        sources[number] = dict(sha256=digest, answers=parsed)
    require(sources['10']['answers']['U01']=='近零 / 开空 / 开空'
            and sources['V']['answers']['V05']=='近零 / 开空 / 开空'
            and '我就不应该开空' in sources['12']['answers']['A25']
            and 'P17' not in sources['14']['answers']
            and modern['P18']['text']=='图一开多，图二等','OWNER_SOURCE_SCOPE')
    return dict(opening=modern, comments=sources, course=old.opening.minutes70.prior.TRANSCRIPTS)


def answered_cases(tapes, windows):
    audited = old.chain.read(labels.OUTPUT,CASES)
    require((audited['protocol'],audited['review'],audited['market']) ==
            (labels.PLAN,labels.REVIEW,labels.MARKET) and len(audited['rows'])==35
            and all(r['key'][3]<=LAST for r in audited['rows']),'ANSWERED_SET')
    keys = {(p,c,period) for r in audited['rows'] for p,c,f,*_ in (r['key'],) for period in ('15m',f)}
    market = transfer._features_catalog(keys)
    proof = {}
    for item in audited['rows']:
        product,contract,freq,day,stamp,side = item['key']
        at = AT(stamp)
        streams = {}
        for period in {'15m',freq}:
            bars, = [rows for digest,rows in market[product,contract,period] if digest==item['market']]
            streams[period] = dict(bars=bars)
        tape = old.opening.ENTRY.Tape(dict(product=product,physical_contract=contract,frequencies=streams))
        previous, bar = tape.pair(freq,at)
        point = cross_point((D(previous['dif']),D(previous['dea'])),D(bar['dif']),D(bar['dea']))
        require(bar['source']==item['source'] and bar['confirmed_at']==item['known']
                and bar['trading_day']==day and point.cross==('GOLDEN' if side=='LONG' else 'DEATH')
                and at<AT(item['known']),'MARKET_AT_REAL_QUANTITY')
        cross = dict(bar,product=product,physical_contract=contract,frequency=freq,direction=side)
        if (contract,DAY(day)) in windows:
            entry = review(tape,cross,windows[contract,DAY(day)])
            other = review(tapes[contract],cross,windows[contract,DAY(day)])
            require((entry['state'],entry['reason'],entry['first_exit'],entry['low'],entry['high'],entry['close'])==
                    (other['state'],other['reason'],other['first_exit'],other['low'],other['high'],other['close']),
                    'DUAL_JM_OPENING_PREFIX')
            evidence = 'DUAL_PHYSICAL_CALENDAR_15M'
        else:
            # The frozen market 47 tape is constructed by enumerating authoritative endpoints.
            # It does not carry a separate replayable raw minute packet for these SA sessions.
            require(product=='sa' and all(r['quality']=='VERIFIED' and r['completed'] and r['source']
                    for r in tape.days[day]),'SA_COMPLETED_ENDPOINTS')
            entry = _phase(tape,cross,tape.opening(cross))
            evidence = 'ARCHIVED_CANONICAL_ENDPOINTS_NO_INDEPENDENT_1M'
        actual, = [r for r in item['lanes'] if r['group']=='actual']
        require(D(actual['quantity'])==D(bar['volume']) and entry['reason']==item['range_reason'],
                'ACTUAL_QUANTITY_OR_RANGE')
        name, = item['names']
        proof[name] = dict(entry,side=side,frequency=freq,bar_source=bar['source'],market=item['market'],
                           basis=evidence,actual=actual, volume=D(bar['volume']),previous_volume=D(previous['volume']),
                           archived_other_gate=item['first'], archived_upper=item['upper'],
                           alternate=[r for r in item['lanes'] if r['group']!='actual'],
                           answer_sources=item['answer_sources'])
    return proof


def market_panel(tapes, raw, windows):
    archived = old.chain.read(old.opening.OUTPUT,old.MARKET80)
    known_days = {d['day'] for d in archived['days'] if not any(x['event']=='FIRST_EXIT' for x in d['events'])}
    rows = []
    for r in archived['rows']:
        contract,at,day = r['contract'],AT(r['at']),DAY(r['day'])
        entry = review(tapes[contract],raw[contract,at],windows[contract,day])
        require((entry['reason'],old.chain.wire(entry['first_exit']))==(r['p17'],r['state']['first_exit']['at']
                if r['state']['first_exit'] else None),'ARCHIVED_JM_PREFIX')
        rows.append(dict(entry,side=r['side'],day_never_exited_observed_at_close=r['day'] in known_days))
    groups = Counter(r['state'] for r in rows)
    require(len(known_days)==11 and groups=={'OPENING_BOX_FIRST_LINE':111,'INSIDE_BEFORE_FIRST_EXIT':201,
            'AFTER_FIRST_EXIT_BACK_INSIDE':356,'AFTER_FIRST_EXIT_OUTSIDE':711},'MARKET_TOTALS')
    return dict(groups=groups,rows=rows,days_never_exited=sorted(known_days),
                whole_day_crosses=[r for r in rows if r['day_never_exited_observed_at_close']])


def study():
    head, mark, _ = (ROOT/'docs/research/subing-original-opening86.md').read_bytes().partition('\n## 结果\n'.encode())
    require(mark and sha256(head).hexdigest()==PLAN,'PROTOCOL')
    prepared = old.chain.h.prepare(market_only=True)
    tapes,raw,windows = old.market_context(prepared)
    market = market_panel(tapes,raw,windows)
    cases = answered_cases(tapes,windows)
    raw_answers = owner_sources()
    require({k for k,v in cases.items() if v['state']=='INSIDE_BEFORE_FIRST_EXIT' and
             v['actual']['revised'].startswith('OPEN_')}=={'V05'},'ACTUAL_IN_BOX_OPEN_CASES')
    require(cases['U01']['actual']['revised']=='DO_NOT_OPEN' and cases['V05']['actual']['revised']=='OPEN_SHORT' and
            cases['A12c']['actual']['revised']=='OBSERVE','DISTINCT_IN_BOX_ACTIONS')
    reentered = {k for k,v in cases.items() if v['state']=='AFTER_FIRST_EXIT_BACK_INSIDE'
                 and v['actual']['revised'].startswith('OPEN_')}
    require(reentered=={'A30','A5','A4','J1','K02'},'ANSWERED_REENTRY_OPEN_CASES')
    p18 = old.answered_figures(prepared,tapes,raw,windows)
    return old.chain.store(OUTPUT,dict(protocol=PLAN,market=market,owner_sources=raw_answers,cases=cases,
                                       p18=p18, general_autonomous_p18='EVIDENCE_REQUIRED',
                                       independent_score=None)).stem


if __name__=='__main__':
    print(study(),flush=True)
