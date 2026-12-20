"""Causal classification of the existing S2 six-safe-bar short handover check."""
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from hashlib import sha256
import json

from guiyi_quant import subing_original_holding27 as t5
from scripts.research import subing_original_obligations76 as ob
from scripts.research import subing_original_replay84 as replay84

AT, TICK = ob.AT, ob.TICK
ROOT = ob.ROOT
OUTPUT = ROOT/'output/subing-original-85/handover'
PLAN = '3ef61da74c3aab44e2a14bbb869d88b321f4b5292fa33d9875f37a5067f23312'
SOURCE = '628c0648bd9980919998d36896da676b659061dae7a7df3420a1d2e09deee1b9'
S2 = 'S2_SIX_SHORT_BARS_CHECK_HIGHER_HANDOVER_CLOCK'
T2_OWNER = '29238d4138f7d81d39dc8389636533552ed9269df0bdb93a43b68b37b5a1eb3b'
NONPOSITIVE = 'P9_NONPOSITIVE_FLOATING'
UNSUPPORTED = 'UPPER_DIRECTION_UNSUPPORTIVE'
CONFIRMED_KEEP = frozenset((NONPOSITIVE,UNSUPPORTED))


def require(ok, reason):
    if not ok:
        raise ValueError('HANDOVER85_' + reason)


@dataclass(frozen=True, slots=True)
class Finding:
    disposition: str
    reason: str
    next_bucket: t5.UpperBucket | None = None


def judge(period, mark, upper, gross, sessions, *, safe, outstanding=(), approved=False):
    """Classify the frozen research gates. An absent approval never creates a handover."""
    require(mark.frequency==period.active_frequency and period.active_since<mark.end<mark.known_at,
            'ACTIVE_CHRONOLOGY')
    if outstanding:
        require(not approved,'APPROVED_WITH_EXIT')
        return Finding('KEEP_EXISTING_EXIT','PRIOR_OR_SAME_CLOCK_ORDER')
    if not safe:
        require(not approved,'APPROVED_WITHOUT_SIX')
        return Finding('WAIT_EVIDENCE','SAFE_PREFIX_UNPROVEN')
    target = t5.HIGHER.get(period.active_frequency)
    if target is None:
        require(not approved,'UNREGISTERED_TRANSFER')
        return Finding('WAIT_EVIDENCE','NO_REGISTERED_NEXT_PERIOD')
    if upper is not None:
        require((upper.product,upper.contract,upper.frequency)==(mark.product,mark.contract,target),'UPPER_IDENTITY')
    next_bucket = t5.first_complete_upper(target,sixth_end=mark.end,confirmed_at=mark.known_at,sessions=sessions)
    if upper is not None and upper.confirmed_at>=mark.end:
        require(not approved,'APPROVED_WITHOUT_STRICT_UPPER')
        if gross is not None and gross<=0:
            return Finding('KEEP_CURRENT',NONPOSITIVE,next_bucket)
        return Finding('WAIT_EVIDENCE','UPPER_NOT_STRICTLY_PRIOR',next_bucket)
    if gross is None:
        require(not approved,'APPROVED_WITHOUT_FLOATING')
        return Finding('WAIT_EVIDENCE','FLOATING_UNPROVEN',next_bucket)
    if gross<=0:
        require(not approved,'APPROVED_WITHOUT_POSITIVE_FLOATING')
        return Finding('KEEP_CURRENT',NONPOSITIVE,next_bucket)
    if upper is None or upper.supports_holding is None:
        require(not approved,'APPROVED_WITHOUT_UPPER')
        return Finding('WAIT_EVIDENCE','UPPER_INPUT_UNPROVEN',next_bucket)
    if upper.bar_end<=period.active_since:
        require(not approved,'APPROVED_BEFORE_CURRENT_BASIS')
        return Finding('WAIT_EVIDENCE','UPPER_NOT_AFTER_CURRENT_BASIS',next_bucket)
    if not upper.supports_holding:
        require(not approved,'APPROVED_WITH_UNSUPPORTIVE_UPPER')
        return Finding('KEEP_CURRENT',UNSUPPORTED,next_bucket)
    if next_bucket is None:
        require(not approved,'APPROVED_WITHOUT_NEXT_BUCKET')
        return Finding('WAIT_EVIDENCE','NEXT_FULL_UPPER_CLOCK_UNPROVEN')
    return Finding('TRANSFERRED' if approved else 'WAIT_EVIDENCE',
                   'P9_APPROVED' if approved else 'P9_APPROVAL_UNPROVEN',next_bucket)


def upper_input(tape, mark, upper):
    target = t5.HIGHER.get(mark.frequency)
    if target is None or target not in tape.data:
        require(upper is None,'UPPER_ABSENCE')
        return None
    ends = tape.ends[target]
    i = bisect_left(ends,mark.end)
    same_clock = i<len(ends) and ends[i]==mark.end
    if upper is None:
        return dict(expected_prior=ends[i-1] if i else None, same_clock_excluded=same_clock, witness=None)
    require(i>=2 and ends[i-1]==upper.bar_end,'NEAREST_UPPER')
    previous, current = tape.pair(target,upper.bar_end,owned=False)
    require(previous.known_at < current.end <= current.known_at == upper.confirmed_at < mark.end,
            'UPPER_PREDECESSOR_CLOCK')
    tests = dict(price_below_ema=current.close<current.ema, ema_falling=current.ema<previous.ema,
                 macd_bearish=current.dif<current.dea)
    require(upper.supports_holding==all(tests.values()),'UPPER_SIGN')
    return dict(expected_prior=ends[i-1],same_clock_excluded=same_clock,witness=dict(
        at=current.end,known=current.known_at,source=current.source,previous=previous.source,
        previous_known=previous.known_at,close=current.close,ema=current.ema,previous_ema=previous.ema,
        dif=current.dif,dea=current.dea,tests=tests))


def eligible_six(rows, path, ledger, market, orders, basis):
    if len(rows)!=6:
        return False,[]
    evidence = []
    for r in rows:
        at = AT(r['at'])
        prior,mark,_,cross,_,period = market.proof(r,ledger.closes[path.contract,at],ledger,path)
        live = ob.usable(orders,ledger.orders,at,mark.known_at)
        evidence.append(dict(at=at, known=mark.known_at, close=mark.close, previous_high=prior.high, ema=mark.ema,
                             source=mark.source, predecessor=prior.end, quantity=path.quantity(at),
                             cross=cross, basis=period.active_since, prior=prior.source,
                             orders=[x['intent_id'] for x in live], status=r['status']))
    # Same-root exits have priority at evaluation. Prior roots must already be safe.
    safe = all(x['basis']==basis and x['close']<=min(x['previous_high'],x['ema']) and x['cross']!='GOLDEN'
               and (i==5 or not x['orders'] and x['status']=='HOLD') for i,x in enumerate(evidence))
    safe &= all(before['at']==after['predecessor'] for before,after in zip(evidence,evidence[1:]))
    return safe,evidence


def handover_row(row, path, ledger, market, orders, recent):
    at = AT(row['at'])
    prior,mark,gross,_,upper,period = market.proof(row,ledger.closes[path.contract,at],ledger,path)
    safe, evidence = eligible_six(recent, path, ledger, market, orders, period.active_since)
    live = ob.usable(orders,ledger.orders,at,mark.known_at)
    actual = [item for item in ledger.approvals[path.position] if AT(item['approval']['known_at'])==mark.known_at]
    require(len(actual)==bool(row['handover']), 'APPROVAL_LEDGER')
    sessions = market.sessions[path.contract]
    finding = judge(period,mark,upper,gross,sessions,safe=safe,outstanding=live,approved=bool(actual))
    require(judge(period,mark,upper,gross,tuple(s for s in sessions if s.known_at<=mark.known_at),
                  safe=safe,outstanding=live,approved=bool(actual))==finding,'SCHEDULE_PREFIX')
    if actual:
        p = actual[0]
        require(ob.replay.handover_reason(row,p,mark,upper,gross,period,sessions)=='TRANSFERRED'
                and p['target']==ob._wire(asdict(upper)), 'ACTUAL_HANDOVER')
    next_s = min((s for s in sessions if s.start>=at),key=lambda s:s.start,default=None)
    vetoes = []
    if finding.disposition=='KEEP_CURRENT':
        if (upper is not None and period.active_since<upper.bar_end<=upper.confirmed_at<mark.end
                and upper.supports_holding is False):
            vetoes.append(UNSUPPORTED)
        if gross is not None and gross<=0:
            vetoes.append(NONPOSITIVE)
        require(finding.reason in vetoes,'PRIMARY_VETO')
    active = [ob.settled_order(x,path,at=at,outstanding=x['quantity']-
                  sum(f['quantity'] for f in path.exits if f['decision_id']==x['intent_id'] and AT(f['fill_at'])<=at))
              for x in live]
    prior_reductions = [f for f in path.exits if f['action']=='REDUCE' and AT(f['fill_at'])<=at]
    return dict(at=at, known=mark.known_at, frequency=mark.frequency, basis_since=period.active_since,
                proof=asdict(finding), independent_research_vetoes=vetoes, gross=gross,
                upper=upper_input(market.factors[path.contract],mark,upper),
                six=evidence, next_session_known=next_s.known_at if next_s else None,
                next_session_start=next_s.start if next_s else None,
                position_id=path.position, quantity=path.quantity(at), pending=active, receipt=actual,
                filled_reductions_at_cut=prior_reductions, old_reasons=row['reasons'])


def coverage(path, marks, ledger, market, orders):
    technical, reviews = [], {}
    for row in marks:
        if row['status']=='TIME_CLEAR':
            continue
        technical.append(row)
        if S2 in row['reasons']:
            require(path.side=='SHORT','S2_SIDE')
            item = handover_row(row,path,ledger,market,orders,technical[-6:])
            reviews[row['at']] = item
    ends = [AT(r['at']) for r in technical]
    for key, review in reviews.items():
        if not review['receipt']:
            continue
        i = bisect_left(ends, AT(key))+1
        next_mark = technical[i] if i<len(technical) else None
        target = review['receipt'][0]['target']
        require(next_mark is not None and next_mark['frequency']==target['frequency'] and
                AT(next_mark['at'])==review['proof']['next_bucket']['end'],'FIRST_APPROVED_UPPER_MARK')
        review['first_observed_upper'] = next_mark
    old = [r for r in marks if r['status']=='WAIT_EVIDENCE' and not r.get('handover')]
    new = [r for r in old if not (r['reasons']==[S2] and
                                 reviews[r['at']]['proof']['reason'] in CONFIRMED_KEEP)]
    first_review = reviews.get(old[0]['at']) if old and old[0]['reasons'][0]==S2 else None
    return dict(anchor=(path.contract,path.side,path.signal_at),closed=path.closed is not None,
                first=old[0] if old else None, revised=new[0] if new else None, remaining=new,
                reclassified=[dict(row=r,reason=reviews[r['at']]['proof']['reason'],
                                   vetoes=reviews[r['at']]['independent_research_vetoes']) for r in old if r not in new],
                first_s2=first_review, reviewed=list(reviews.values()), previous_count=len(old), revised_count=len(new))


def policy_coverage(paths, accepted):
    """Count only cases without further unresolved markings after the named classification."""
    count = Counter()
    for p in paths:
        remaining = p['remaining'] + [x['row'] for x in p['reclassified'] if accepted.isdisjoint(x['vetoes'])]
        first = min(remaining,key=lambda r:r['at'],default=None)
        count['closed_clean' if p['closed'] and first is None else
              'open_clean' if first is None else 'closed_wait' if p['closed'] else 'open_wait'] += 1
        count['first_s2'] += bool(first and first['reasons'][0]==S2)
    return count


def owner_evidence():
    directory = ROOT/'output/subing-original-owner-review'
    raw_t2 = (directory/'owner-review-01.json').read_bytes()
    raw_t5 = (directory/(t5.OWNER_SHA+'.txt')).read_bytes()
    require(sha256(raw_t2).hexdigest()==T2_OWNER and sha256(raw_t5).hexdigest()==t5.OWNER_SHA,'OWNER_SHA')
    t2 = json.loads(raw_t2)['answers']['T2']
    lines = raw_t5.decode().splitlines()
    require(t2['status']=='APPROVED' and '首根完整 30 分钟线' in t2['response']
            and '[P9] 等当前管理周期收盘确认' in lines
            and '[T5] 第六根后交接，只看之后首根完整上级线' in lines,'OWNER_WORDING')
    return dict(t2=T2_OWNER,t2_scenario=t2['scenario'],t2_response=t2['response'],p9_and_t5=t5.OWNER_SHA,
                owner_scope='T2_POSITIVE_FLOATING_AND_NO_PENDING_ARE_GIVEN_P9_CONFIRMS_CURRENT_CLOSE',
                research_scope='EXISTING_84_T5_RESEARCH_GATE_INCLUDES_POSITIVE_FLOATING_AND_UPPER_DIRECTION')


def report(prepared):
    raw = (ROOT/'docs/research/subing-original-handover85.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    require(sha256(raw).hexdigest()==PLAN,'PROTOCOL')
    source = replay84.read(replay84.OUTPUT,SOURCE)
    require(source['protocol']==replay84.PLAN,'84_REPORT')
    owner = owner_evidence()
    ex,tapes,_ = prepared
    market = ob.replay.Market(ex,tapes)
    physical_minutes = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m for m in ex.minutes}
    result = {}
    for ticks in (1,2):
        _,book = replay84.paired(replay84.chain.PROBE,ticks)
        ledger = ob.replay.Ledger(book)
        marks, by_owner = defaultdict(list), defaultdict(list)
        orders = ob.legs.obligation(ledger,book)
        for order in orders.values():
            by_owner[order['position_id']].append(order)
        for row in book['management']:
            marks[row['contract']].append(row)
        paths, n = [], 0
        for path in ledger.rounds.values():
            ob.audit_receipts(path,orders,ledger,physical_minutes,book)
            end = AT(path.closed['exit']) if path.closed else AT(book['daily'][-1]['at'])+TICK
            rows = [r for r in marks[path.contract] if path.entered<=AT(r['at'])<end]
            n += len(rows)
            paths.append(coverage(path,rows,ledger,market,by_owner[path.position]))
        require(n==len(book['management']),'ALL_MARKS')
        before = Counter(x['first']['reasons'][0] if x['first'] else 'NONE' for x in paths)
        after = Counter(x['revised']['reasons'][0] if x['revised'] else 'NONE' for x in paths)
        frozen = source['stats'][f'{replay84.chain.PROBE}{ticks}']
        require(frozen['account']==replay84.PINS[replay84.chain.PROBE,ticks]
                and {k:v for k,v in before.items() if k!='NONE'}==frozen['coverage']['first_wait'],'84_FIRST_SCOPE')
        result[ticks] = dict(account=replay84.PINS[replay84.chain.PROBE,ticks],
                             first_before=before, first_after=after, all_roots=Counter(
                                 r['proof']['reason'] for x in paths for r in x['reviewed']),
                             coverage=dict(original84=policy_coverage(paths,frozenset()),
                                           only_upper_direction=policy_coverage(paths,{UNSUPPORTED}),
                                           only_nonpositive_float=policy_coverage(paths,{NONPOSITIVE}),
                                           both=policy_coverage(paths,CONFIRMED_KEEP)),
                             first_s2=Counter(r['first_s2']['proof']['reason'] for r in paths if r['first_s2']),
                             changed=[x for x in paths if x['first']!=x['revised']],
                             out_of_gap_closed=sum(x['closed'] and x['first'] is not None and x['revised'] is None for x in paths),
                             paths=paths)
    points = [{(*p['anchor'],r['basis_since'],r['at']):r['proof']['reason']
               for p in v['paths'] for r in p['reviewed']} for v in result.values()]
    one,two = points
    overlap = one.keys() & two.keys()
    return dict(protocol=PLAN,source=SOURCE,owner=owner,results=result,
                across_cost=dict(unique=len(one.keys()|two.keys()), shared=len(overlap),
                                 matched=Counter((one[key]+'/'+two[key]) for key in overlap)))


if __name__=='__main__':
    print(replay84.store(OUTPUT,report(replay84.chain.h.prepare(market_only=True))))
