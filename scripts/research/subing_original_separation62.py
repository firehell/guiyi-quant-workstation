"""Separate point-in-time Original evidence from later Candidate account attribution."""
from bisect import bisect_left, bisect_right
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256
from fractions import Fraction

from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_adaptive_history60 as h
from scripts.research import subing_adaptive_box61 as validation
from scripts.research import subing_adaptive_friction60 as grid
from scripts.research.subing_adaptive_report60 import STRESS

e = h.base.entry
PLAN = '2fefa31bd153f26ecf90fde0eca51b273dfde6fd965e5ec095c02b9e41a59053'
OUTPUT = grid.ROOT/'output/subing-original-62/separation'
REVIEW = 'aa87927137beee02e8dfacddbbf55965d51750d58a42288ef2dd2648e07a14ce'
PERIODS = ('15m','30m','60m')


def require(value, reason):
    if not value:
        raise ValueError('SEPARATION62_'+reason)


def prefix(tape, at):
    streams = {}
    for f in PERIODS:
        cut = bisect_right if f=='15m' else bisect_left
        streams[f] = dict(bars=tape.rows[f][:cut(tape.ends[f], at)])
    return e.Tape(dict(product=tape.product,physical_contract=tape.contract,frequencies=streams))


def original(tape, at):
    pair = tape.pair('15m',at)
    require(pair and tape.product=='jm' and pair[1]['phase']=='OWNED' and
            all(r['factor_ready'] for r in pair), 'LOCAL')
    prev, row = pair
    point = cross_point((float(prev['dif']),float(prev['dea'])),float(row['dif']),float(row['dea']))
    require(point.cross in ('GOLDEN','DEATH'), 'CROSS')
    side = 'LONG' if point.cross=='GOLDEN' else 'SHORT'
    known = e.AT(row['confirmed_at'])
    market = e.entry.ShortFacts('jm',tape.contract,'15m',e.DAY(row['trading_day']),at,known,
        e.AT(prev['bar_end']),e.AT(prev['confirmed_at']),row['source'],prev['source'],D(str(point.height)),
        D(row['close']),D(row['ema']),D(prev['ema']),'UNKNOWN',D(row['volume']),D(prev['volume']))
    higher, priors, adjacent = [], [], None
    for freq in PERIODS[1:]:
        pair = tape.pair(freq,at,earlier=True)
        if not pair:
            continue
        a,b = pair
        fact = e.PeriodFact('jm',tape.contract,freq,e.AT(b['bar_end']),e.AT(b['confirmed_at']),
                            b['source'],None,'EMA_SIDE')
        prior = e.PriorAverage(fact,D(b['ema'])-D(a['ema']),D(b['close'])-D(b['ema']))
        priors.append(prior)
        higher.append((freq,fact.bar_end,prior.slope,prior.close_minus_average))
        if freq=='30m':
            adjacent = e.entry.AdjacentAverage(fact.bar_end,prior)
    facts = e.entry.EntryFacts(market,side,'EMA21',tuple(priors))
    real, equal = [e.entry.evaluate_entry(facts,(),as_of=known,adjacent=adjacent,hypothetical_volume=v)
                   for v in (None,market.previous_volume)]
    require(not real.counterfactual and equal.counterfactual and
            all(x.intent is None and x.geometry=='UNPROVEN' and x.action in ('DO_NOT_OPEN','WAIT_EVIDENCE')
                for x in (real,equal)) and (real.action,real.reason)==(equal.action,equal.reason), 'UNEXPECTED_RULE')
    discipline = tape.opening(dict(trading_day=row['trading_day'],bar_end=row['bar_end'],
                                  confirmed_at=row['confirmed_at'],frequency='15m',direction=side))
    gap = real.reason
    if gap=='A24_SIGNED_GEOMETRY_UNPROVEN':
        gap = 'D3' if discipline.reason=='P17_RANGE_EXIT_CONFIRMED' else 'D3_AND_OPENING'
    return dict(contract=tape.contract,side=side,at=at,confirmed_at=known,day=row['trading_day'],
                source=row['source'],height=market.height,higher=higher,
                opposite=priors[0].slope*priors[1].slope<0 if len(priors)==2 else None,
                action=e.opening.qualify_entry(real.action,discipline),reason=real.reason,
                equal_volume_check=equal.action,range_reason=discipline.reason,range_exit=discipline.first_exit_at,
                gap=gap)


def seal(prepared):
    raw = (grid.ROOT/'docs/research/subing-original-separation62.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    expected = validation._coverage(prepared)
    ex, physical, seam = prepared
    require(h.w.payload_hash({k:t.identity for k,t in physical.items()})==validation.PHYSICAL,'ARCHIVES')
    rows = {}
    for contract, physical_tape in physical.items():
        validation._rows(physical_tape,contract,expected)
        tape = e.Tape(physical_tape.item)
        heights = {e.AT(c['bar_end']):D(c['height']) for c in physical_tape.item['crossings']['15m']}
        for at, raw, side in validation._targets(physical_tape):
            record = original(tape,at)
            require(record==original(prefix(tape,at),at),'PREFIX')
            require(at not in rows and (record['side'],record['source'])==(side,raw['source']) and
                    record['height'].quantize(D('0.000001'))==heights[at].quantize(D('0.000001')),'IDENTITY')
            rows[at] = record
    require(len(rows)==1379 and sum(at<seam for at in rows)==573,'SCOPE')
    return e.store(OUTPUT,dict(protocol=PLAN,entry=e.entry.POLICY,opening=e.opening.POLICY,
                   snapshot=ex.sources,archives=validation.PHYSICAL,rows=[rows[t] for t in sorted(rows)])).stem


def compare(rows, account, market, ticks):
    decisions = account['signal_decisions']
    require(len(rows)==len(decisions),'COUNT')
    snapshot = grid.snapshot(account)
    rounds = grid.audit_rounds(account,market,D(1),ticks)
    result = []
    for actual, after in zip(rows,decisions,strict=True):
        require(all(actual[k]==after[k] for k in ('contract','at','side','source','confirmed_at','higher',
                                                'range_reason','range_exit')),'PAIR')
        if actual['action']=='DO_NOT_OPEN':
            require(all(actual[k]==after[k] for k in ('reason','action')),'VETO')
        else:
            require(actual['gap'] in ('D3','D3_AND_OPENING') and
                    after['reason'] in ('RANK59_AT_OR_BELOW_MEDIAN','RANK59_ABOVE_MEDIAN'),'GEOMETRY')
        key = grid.attempt_key(after)
        opened = after['action']=='OPEN_'+actual['side']
        require(opened==(key in snapshot[0]) and (not opened or actual['gap']=='D3'),'ATTEMPT')
        if not opened:
            continue
        trade = rounds.get(key)
        reason = 'FILLED' if trade else grid.no_attempt_reason(key,snapshot,market,ticks,ticks)[0]
        result.append(dict(contract=actual['contract'],side=actual['side'],at=actual['at'],opposite=actual['opposite'],
                    original=actual['reason'],opening=actual['range_reason'],candidate=after['reason'],
                    attempt=snapshot[0][key]['evidence'],request=snapshot[0][key].get('request_id'),
                    status=reason,position=trade.path.position if trade else None,
                    realized=trade.realized if trade else None,terminal=trade.floating if trade else None,
                    settled=trade.settled if trade else None))
    require(len(result)==len(snapshot[0])==341 and rounds.keys()<=snapshot[0].keys(),'COVERAGE')
    totals = amounts(result)
    require(totals['filled']==len(rounds) and totals['settled']==D(account['settled_net']) and
            totals['realized']==D(account['daily'][-1]['cash'])-1_000_000,'TOTAL')
    return dict(total=totals,short_opposite=amounts([x for x in result if x['side']=='SHORT' and x['opposite']]),
                by_side=split(result,'side',amounts),by_contract=split(result,'contract',amounts),requests=result)


def amounts(items):
    fills = [x for x in items if x['position'] is not None]
    return dict(attempts=len(items),filled=len(fills),status=Counter(x['status'] for x in items),
                **{key:sum((x[key] for x in fills),D(0)) for key in ('realized','terminal','settled')})


def split(rows, field, aggregate):
    return {k:aggregate([r for r in rows if r[field]==k]) for k in sorted({r[field] for r in rows})}


def review(rows):
    cases = {}
    for item in h.d.read(grid.ROOT/'output/subing-adaptive-61/volume',REVIEW)['rows']:
        if item['cases'] not in (['A30'],['A31']):
            continue
        product,contract,frequency,day,stamp,side = item['key']
        require((product,frequency,side)==('jm','15m','SHORT'),'REVIEW_SCOPE')
        row, = [x for x in rows if (x['contract'],x['day'],x['at'],x['side'])==(contract,day,stamp,side)]
        cases[item['cases'][0]] = dict(at=stamp,actual=item['actual'],opposite=row['opposite'],
                                       higher=row['higher'],reason=row['reason'])
    require(set(cases)=={'A30','A31'},'REVIEW')
    return cases


def study():
    prepared = h.prepare(market_only=True)
    digest = seal(prepared)
    rows = h.d.read(OUTPUT,digest)['rows']
    main = h.d.read(h.OUTPUT,h.SUMMARY)
    stress = h.d.read(h.OUTPUT,STRESS)
    require(main['protocol']==h.PLAN and stress['protocol']==h.ADDITION and stress['source']==h.SUMMARY,'PARENTS')
    base, = [g for g in main['groups'] if g['arm']=='rank59' and g['cost']=='base']
    market = grid.retry.Market(prepared[0])
    accounts, previous = {}, None
    for ticks, ref in enumerate((base,stress),1):
        account = h.d.read(h.OUTPUT/'accounts',ref['account'])
        require(previous is None or previous==account['signal_decisions'],'COST_SIGNALS')
        previous = account['signal_decisions']
        accounts[str(ticks)] = dict(account=ref['account'],**compare(rows,account,market,ticks))
    def counts(group):
        return dict(actions=Counter(r['action'] for r in group),reasons=Counter(r['gap'] for r in group))
    return e.store(OUTPUT,dict(protocol=PLAN,seal=digest,review=REVIEW,examples=review(rows),
                   overall=counts(rows),by_side=split(rows,'side',counts),by_contract=split(rows,'contract',counts),
                   comparison=Counter(a['gap']+'/'+b['action'] for a,b in zip(rows,previous,strict=True)),
                   accounts=accounts,original_net=None))


EXTENSION = '429912ac93ec01a090a01417f89b6b26678a3d8c0663a12546f3f69b4a076dcf'
SEALED = '4a040118c3262f63850fb32470e591c379fe140b6ad95de55241f9f1cbf05544'
SUMMARY = 'f35d81a0f9e54ac29bea159fcd29efae95d43ff740bf38bf1e83e0b86d4d9f5a'
RANK = '36091d65a88694004b486c23b800b93507c145e5d98f7f2b831ae719e4cd3233'


def consensus(target, answers, days, earlier):
    contract = target['contract']
    pool = [x for x in answers if x['contract']!=contract and x['side']==target['side']
            and x['sign']==target['sign'] and x['ratio'] is not None and
            (not earlier or days[x['contract']][1]<days[contract][0])]
    near = max((Fraction(x['ratio']) for x in pool if x['human']=='NEAR'),default=None)
    far = min((Fraction(x['ratio']) for x in pool if x['human']=='FAR'),default=None)
    value = Fraction(target['ratio']) if target['ratio'] is not None else None
    if value is None or not target['sign']:
        verdict = 'UNSCALED'
    elif not pool:
        verdict = 'NO_DONOR'
    elif near is not None and far is not None and near>=far:
        verdict = 'CONFLICT'
    elif near is not None and value<=near:
        verdict = 'NEAR'
    elif far is not None and value>=far:
        verdict = 'FAR'
    else:
        verdict = 'UNDECIDED'
    return dict(verdict=verdict,donors=[x['at'] for x in pool],near=str(near) if near is not None else None,
                far=str(far) if far is not None else None)


def transfer():
    """Retrospective partial identification only. No path into a trading action."""
    raw = (grid.ROOT/'docs/research/subing-original-separation62.md').read_bytes()
    require(sha256(raw.split('\n### 追加诊断结果\n'.encode(),1)[0]).hexdigest()==EXTENSION,'EXTENSION')
    rows = h.d.read(OUTPUT,SEALED)['rows']
    ledger = h.d.read(OUTPUT,SUMMARY)
    require(ledger['seal']==SEALED,'PARENT')
    attempts = {x['at'] for x in ledger['accounts']['1']['requests']}
    ex, physical, _ = h.prepare(market_only=True)
    require(h.w.payload_hash({k:t.identity for k,t in physical.items()})==validation.PHYSICAL,'PHYSICAL')
    days, models = {}, {}
    for k,t in physical.items():
        span = sorted(day for day,owner in ex.rank1_by_day.items() if owner==k)
        days[k] = (str(span[0]),str(span[-1]))
        models[k] = h.rank.RankTape(t.data['15m'],contract=k,frequency='15m')
    indexed = {}
    for row in rows:
        k,at = row['contract'],row['at']
        result = models[k].evaluate(dict(physical_contract=k,frequency='15m',bar_end=at,
            confirmed_at=row['confirmed_at'],direction=row['side'],source=row['source'],height=row['height']))
        require((at in attempts)==(row['gap']=='D3' and result['verdict']=='NEAR'),'ATTEMPT_PARITY')
        indexed[at] = dict(at=at,contract=k,side=row['side'],ratio=result['ratio'],source=row['source'],
                           sign=int(D(row['height']).compare(D(0))),attempt=at in attempts)
    labels = h.d.read(h.rank.OUTPUT,RANK)
    require(labels['protocol']==h.rank.PLAN,'RANK')
    answers = []
    for x in labels['cases']:
        product,k,f,_,at,side = x['key']
        if (product,f)!=('jm','15m'):
            continue
        r = indexed[at]
        require((k,side,x['view']['ratio'],x['view']['target_source'])==(r['contract'],r['side'],r['ratio'],r['source'])
                and x['human'] in ('NEAR','FAR'),'ANSWER')
        answers.append(dict(r,human=x['human'],ids=x['case_ids']))
    eligible = [indexed[x['at']] for x in rows if x['gap']=='D3']
    require(len(eligible)==518 and len({x['at'] for x in answers})==len(answers)==27,'TRANSFER_SCOPE')
    tables = {}
    for name, earlier in [('other',False),('earlier',True)]:
        def score(x):
            return dict(x,**consensus(x,answers,days,earlier))
        checks, events = list(map(score,answers)),list(map(score,eligible))
        def counts(group):
            return Counter(x['verdict'] for x in group)
        tables[name] = dict(review=Counter(x['human']+'/'+x['verdict'] for x in checks),summary=counts(events),
                            attempted=counts([x for x in events if x['attempt']]),by_side=split(events,'side',counts),
                            by_contract=split(events,'contract',counts),checks=checks,events=events)
    return e.store(OUTPUT,dict(protocol=EXTENSION,parent=SUMMARY,rank=RANK,days=days,tables=tables))


if __name__=='__main__':
    print(study())
    print(transfer())
