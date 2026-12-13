"""Exact A24 distances. The research explanations never create execution requests."""
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256

from guiyi_quant import subing_original_entry28 as bounds
from guiyi_quant import subing_original_entry31 as entry
from scripts.research import subing_original_admission82 as admission
from scripts.research import subing_original_replay84 as replay

PLAN = '3918289040e42c3bb6a07bb5a5a2dddaa87f452c1ae5fc23368f738c86399592'
VERSION = 'subing_original86_a24_continuous_v1'
OUTPUT = replay.chain.ROOT/'output/subing-original-86/distance'
AT, wire, digest, store, read = replay.AT, replay.wire, replay.digest, replay.store, replay.read
LIVE = 'POINT_IN_TIME'
EARLY = 'EARLIER_DAYS'
OTHER = 'OTHER_MONTH'
BOTH = 'EARLIER_OTHER_MONTH'
DAY = 'EXCLUDE_DAY'
MATERIAL = (EARLY,OTHER,BOTH)
REPORTS = (DAY,*MATERIAL)


def check(ok, name):
    if not ok:
        raise ValueError('DISTANCE86_'+name)


def protocol():
    head,sep,_ = (replay.chain.ROOT/'docs/research/subing-original-distance86.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    check(sep and sha256(head).hexdigest()==PLAN,'PLAN')
    admission.check_plan()
    replay.protocol()


def group(market, side):
    return market.product,market.frequency,side,(market.height>0)-(market.height<0)


def selection(facts, library, mode):
    """Select eligible physical examples before evaluating either continuous distance."""
    m = facts.market
    check(mode in (LIVE,*REPORTS) and m.product in bounds._CONTRACTS and bounds._completed(m,m.confirmed_at)
          and m.bar_end<m.confirmed_at and facts.side in ('LONG','SHORT'),'DECISION')
    out = []
    for review in library:
        a = review.anchor
        d = a.market
        if (group(d,a.side)!=group(m,facts.side) or d.height==0
                or d.source==m.source or d.trading_day==m.trading_day
                or bounds._physical(d)==bounds._physical(m)):
            continue
        if mode in (OTHER,BOTH) and d.contract.split('.')[0]==m.contract.split('.')[0]:
            continue
        if mode in (LIVE,EARLY,BOTH) and not (d.trading_day<m.trading_day and d.confirmed_at<m.bar_end):
            continue
        if mode==LIVE and not review.known_by<m.confirmed_at:
            continue
        out.append(review)
    return tuple(out)


def limit(price, donors, label):
    """Union of point/relative-distance rectangles, sliced at the target close."""
    check(price>0 and label in ('NEAR','FAR'),'BOUND')
    near = label=='NEAR'
    values = {}
    for r in donors:
        if r.anchor.geometry==label:
            h,ratio = bounds._distance(r.anchor.market)
            values[r.anchor.identity] = (min if near else max)(h,Fraction(price)*ratio)
    if not values:
        return None,()
    extreme = (max if near else min)(values.values())
    return extreme,tuple(sorted(k for k,v in values.items() if v==extreme))


def explain(facts, donors):
    m = facts.market
    near,names = limit(m.close,donors,'NEAR')
    far,others = limit(m.close,donors,'FAR')
    h,ratio = bounds._distance(m)
    inside = near is not None and h<=near
    outside = far is not None and h>=far
    classification = ('CONFLICT' if inside and outside else 'NEAR' if inside else 'FAR' if outside
                      else 'UNPROVEN')
    n,f = bounds._bounds(facts,tuple(r.anchor for r in donors),before_target_day=False)
    check(bool(n)==inside and bool(f)==outside,'KERNEL')
    return dict(geometry=classification,points=str(h),relative=str(ratio),
                near_bound=None if near is None else str(near),near_by=names,near=n,
                far_bound=None if far is None else str(far),far_by=others,far=f,
                supports_after_any_single_removal=(len(n)>1 and not f or len(f)>1 and not n),
                donors=len(donors))


def conflicts(library):
    """A far rectangle intersects a near one iff both its lower bounds fit."""
    pairs = []
    for near in library:
        a = near.anchor
        if a.geometry!='NEAR':
            continue
        for far in library:
            b = far.anchor
            if b.geometry!='FAR' or group(a.market,a.side)!=group(b.market,b.side):
                continue
            hn,rn = bounds._distance(a.market)
            hf,rf = bounds._distance(b.market)
            if hf<=hn and rf<=rn:
                pairs.append(dict(near=a.identity,far=b.identity,
                                  close_low=str(hf/rn),close_high=str(hn/rf)))
    return pairs


def calibrated(facts, adjacent, opening, chosen, mode):
    m = facts.market
    proof = explain(facts,chosen)
    # Explicit mode is retained even after exclusions. No as-of switch in the forward entry point.
    options = {} if mode==LIVE else dict(
        mode='CURRENT_RULE_EARLIER_MARKET_DAYS' if mode in (EARLY,BOTH) else 'RETROSPECTIVE_OTHER_DAYS',
        calibration_as_of=max([m.confirmed_at]+[r.known_by for r in chosen]))
    result = entry.evaluate_entry(facts,chosen,as_of=m.confirmed_at,adjacent=adjacent,**options)
    check(result.intent is None and not result.counterfactual and
          (result.geometry,result.near_donors,result.far_donors)==
          (proof['geometry'],proof['near'],proof['far']),'ENTRY')
    action = admission.gate.e.opening.qualify_entry(result.action,opening)
    check(not action.startswith('OPEN_') or (proof['geometry']=='NEAR' and
          result.action=='OPEN_'+facts.side and opening.reason==replay.discipline.P17),'DISCIPLINE')
    return dict(mode=mode,**proof,reason=result.reason,before_range=result.action,
                range_reason=opening.reason,action=action,intent=None)


def observation(facts, adjacent, opening, library, *, as_of):
    """Signal-time explanation for validated completed JM15 inputs. Never a calibration replay."""
    m = facts.market
    check((m.product,m.frequency,facts.basis)==('jm','15m','EMA21') and
          as_of.utcoffset() is not None and m.confirmed_at<=as_of,'NOT_KNOWN')
    chosen = selection(facts,library,LIVE)
    result = calibrated(facts,adjacent,opening,chosen,LIVE)
    return dict(result,policy=VERSION,source=m.source,contract=m.contract,at=m.bar_end,
                known_at=m.confirmed_at,side=facts.side)


def market(q):
    """Bind the published dates, archived physical signal and an independent cropped prefix."""
    document,events = admission._market(q)
    tapes,crosses,windows = replay.discipline.market_context(q)
    check(len(events)==len(crosses)==1379,'SCOPE')
    verified = {}
    for raw in document['rows']:
        at = raw['at']
        facts,adjacent,opening,upper = events[at]
        m = facts.market
        tape,cross = tapes[m.contract],crosses[m.contract,at]
        prefix = admission.gate.cropped(tape,cross)
        sessions = windows[m.contract,m.trading_day]
        check(admission.gate.inputs(prefix,cross)==events[at]
              and replay.discipline.opening.strict_opening(prefix,cross,sessions)==opening
              and opening!=replay.discipline.opening.UNPROVEN,'PREFIX')
        key = m.contract,facts.side,at
        check(key not in verified and m.confirmed_at==raw['confirmed_at'],'PHYSICAL')
        verified[key] = (events[at],raw['original'])
    return verified


def project(market_rows,library):
    points = []
    for key,(event,original) in market_rows.items():
        facts,adjacent,opening,upper = event
        m = facts.market
        actual = observation(facts,adjacent,opening,library,as_of=m.confirmed_at)
        check(not actual['donors'] and not actual['action'].startswith('OPEN_') and
              all(actual[k]==original[k] for k in ('action','reason','source','at','side','range_reason')),
              'HISTORICAL_BARRIER')
        results = {LIVE:actual}
        for mode in REPORTS:
            donors = selection(facts,library,mode)
            row = calibrated(facts,adjacent,opening,donors,mode)
            if original['action']=='DO_NOT_OPEN':
                check((row['action'],row['reason'])==(original['action'],original['reason']),'VETO')
            results[mode] = row
        points.append(dict(key=key,day=m.trading_day,source=m.source,height=m.height,close=m.close,
                           volume=m.volume,upper=upper,slope=m.slope,decisions=results))
    return points


def summarize(rows):
    def stats(mode):
        calls = [r['decisions'][mode] for r in rows]
        allowed = [x for x in calls if x['action'].startswith('OPEN_')]
        return dict(geometry=Counter(x['geometry'] for x in calls),actions=Counter(x['action'] for x in calls),
                    unsupported=Counter(x['side'] for x in (r['decisions'][LIVE] for r in rows
                        if r['decisions'][mode]['geometry']=='UNPROVEN')),
                    only_one=Counter(x['near'][0] for x in allowed if len(x['near'])==1),
                    stable_open=sum(x['supports_after_any_single_removal'] for x in allowed))
    return {mode:stats(mode) for mode in (LIVE,*REPORTS)}


def score(values):
    return dict(n=len(values),correct=sum(a==b for a,b in values),
                misses=sum(a!=b and a not in ('CONFLICT','UNPROVEN','WAIT_EVIDENCE','WAIT_OPENING_RANGE')
                           for a,b in values),
                wait=sum(a in ('CONFLICT','UNPROVEN','WAIT_EVIDENCE','WAIT_OPENING_RANGE') for a,b in values))


def calibrations(library):
    rows = []
    for r in library:
        a = r.anchor
        m = a.market
        facts = bounds.EntryFacts(m,a.side,'SMA21' if m.frequency=='5m' else 'EMA21')
        decisions = {}
        for mode in REPORTS:
            selected = selection(facts,library,mode)
            check(r not in selected and all(x.anchor.market.trading_day!=m.trading_day
                                           for x in selected),'LEAK')
            decisions[mode] = explain(facts,selected)
        rows.append(dict(name=a.identity,product=m.product,contract=m.contract,day=m.trading_day,
                         at=m.bar_end,frequency=m.frequency,side=a.side,source=m.source,
                         close=m.close,height=m.height,answer=a.geometry,decisions=decisions))
    return rows


def compare_answers(points,library):
    answers = admission.direct_answers()
    examples = calibrations(library)
    audited = []
    for point in points:
        key = point['key']
        if key not in answers:
            continue
        a = answers[key]
        check(a['source']==point['source'] and a['known']==wire(point['decisions'][LIVE]['known_at']) and
              a['volume']==wire(point['volume']),'ANSWER_IDENTITY')
        audited.append(dict(key=key,ids=a['names'],original=a['original'],revised=a['revised'],
                            actions={k:v['action'] for k,v in point['decisions'].items()}))
    check(len(audited)==len(answers)==14,'CHARTS')
    scores = {}
    for mode in REPORTS:
        def grade(group):
            return score([(r['decisions'][mode]['geometry'],r['answer']) for r in group])
        scores[mode] = dict(all=grade(examples),
            jm15=grade([r for r in examples if r['product']=='jm' and r['frequency']=='15m']),
            **{era:score([(r['actions'][mode],r[era]) for r in audited]) for era in ('original','revised')})
    return dict(scores=scores,geometry=examples,charts=audited,independent_score=None)


def validate(library):
    identities,sources,physical = set(),set(),set()
    check(bool(library),'EMPTY')
    for r in library:
        a = r.anchor
        m = a.market
        key = m.product,m.contract.split('.')[0],m.frequency,m.bar_end
        check(a.identity and a.identity not in identities and m.source not in sources and key not in physical,
              'DUPLICATE')
        check(a.geometry in ('NEAR','FAR') and a.side in ('LONG','SHORT') and
              m.product in bounds._CONTRACTS and bounds._completed(m,m.confirmed_at)
              and m.height!=0 and m.confirmed_at<r.known_by and r.answer_source.strip(),'INVALID')
        identities.add(a.identity)
        sources.add(m.source)
        physical.add(key)
    return tuple(library)


def catalog(library):
    groups = defaultdict(list)
    for r in validate(library):
        groups[group(r.anchor.market,r.anchor.side)].append(r)
    result = []
    for signature,images in sorted(groups.items()):
        # Only remove a rectangle from the display frontier when another covers it at every price.
        # The decision still uses the whole eligible archive because exclusions can change that set.
        current = []
        for r in images:
            a = r.anchor
            p,q = bounds._distance(a.market)
            redundant = []
            for other in images:
                if r==other or a.geometry!=other.anchor.geometry:
                    continue
                x,y = bounds._distance(other.anchor.market)
                if (p,q)==(x,y):
                    continue
                covers = (x>=p and y>=q) if a.geometry=='NEAR' else (x<=p and y<=q)
                if covers:
                    redundant.append(other.anchor.identity)
            current.append(dict(id=a.identity,label=a.geometry,contract=a.market.contract,
                                close=a.market.close,points=str(p),relative=str(q),covered_by=sorted(redundant)))
        result.append(dict(scope=signature,images=current))
    return result


def load_library(pin):
    from scripts.research import subing_original_anchors86 as anchors
    anchors.check_plan()
    check(pin==LIBRARY,'LIBRARY_VERSION')
    return validate(anchors.load(pin))


def evaluate_jm15(pin, tape, cross, sessions, *, as_of):
    """Explain a verified physical JM15 tape, using its own published cross and calendar."""
    protocol()
    at,known = AT(cross['bar_end']),AT(cross['confirmed_at'])
    check((tape.product,cross['frequency'])==('jm','15m') and as_of.utcoffset() is not None and
          at<known<=as_of and
          sessions and all(s.known_at<=s.start<s.end and s.source_identity for s in sessions) and
          all(a.end<=b.start for a,b in zip(sessions,sessions[1:])) and
          any(s.start<at<=s.end for s in sessions),'CLOCK')
    facts,adjacent,opening,upper = admission.gate.inputs(tape,cross)
    check(replay.discipline.opening.strict_opening(tape,cross,sessions)==opening and
          opening!=replay.discipline.opening.UNPROVEN,'OPENING')
    index = replay.chain.h.rank.q75.CrossTape(tape.rows['15m'],contract=tape.contract,frequency='15m')
    check(at in index.targets,'CROSS')
    _,point = index.targets[at]
    m = facts.market
    check((point['source'],point['previous_source'],point['known_at'],point['height'],point['direction'])==
          (m.source,m.previous_source,known,m.height,facts.side),'MATCH')
    result = observation(facts,adjacent,opening,load_library(pin),as_of=as_of)
    return dict(result,library=pin,upper=upper,opening_exit=opening.first_exit_at)


def study(pin):
    protocol()
    library = load_library(pin)
    q = replay.chain.h.prepare(market_only=True)
    events = market(q)
    points = project(events,library)
    strict = [r['decisions'][LIVE] for r in points]
    check(Counter(r['action'] for r in strict)==dict(DO_NOT_OPEN=726,WAIT_EVIDENCE=653),'BASELINE')
    proof = store(OUTPUT/'historical',dict(protocol=PLAN,library=pin,version=VERSION,rows=strict)).stem
    diagnostic = store(OUTPUT/'diagnostic',dict(protocol=PLAN,library=pin,historical=proof,rows=points)).stem
    return store(OUTPUT,dict(protocol=PLAN,library=pin,version=VERSION,historical=proof,diagnostic=diagnostic,
                 groups=catalog(library),overlaps=conflicts(library),summary=summarize(points),
                 assessment=compare_answers(points,library))).stem


LIBRARY = '5b568d1e66b7e9bcd9017014515aacc3784095de530b0012b6a098aa1d340096'
RESULT = 'd7db6c2037a4c4e12f78207cd43ce6be9ef2158cd9d95c5855a8e84568c30b6e'


if __name__=='__main__':
    check(study(LIBRARY)==RESULT,'REPRODUCIBILITY')
    print(RESULT)
