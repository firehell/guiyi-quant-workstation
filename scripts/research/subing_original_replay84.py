"""Offline JM replay with calendar-proven admission and receipt-bound management."""
from collections import Counter
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_original_chain71 as chain
from scripts.research import subing_original_discipline83 as discipline
from scripts.research import subing_adaptive_episodes82 as episodes

PLAN = 'fbcd68890cf227d3cd76d50d87365daa98a06b55ca0df0d7f4b9314b041c4f99'
VERSION = 'subing_original84_physical_review_v1'
OUTPUT = chain.ROOT/'output/subing-original-84/replay'
read,store,wire,digest,AT = chain.read,chain.store,chain.wire,chain.digest,chain.timing.AT
RUNS = chain.RUNS


def check(ok, tag):
    if not ok:
        raise ValueError('REPLAY84_'+tag)


def protocol():
    doc = (chain.ROOT/'docs/research/subing-original-replay84.md').read_bytes()
    head, sep, _ = doc.partition('\n## 结果\n'.encode())
    check(sep and sha256(head).hexdigest()==PLAN,'PROTOCOL')
    chain.check_plan()


def signal_inputs(prepared,arm):
    protocol()
    frozen = chain.signals(prepared,arm)
    tapes,raw,windows = discipline.market_context(prepared)
    rows = frozen[0]
    check(len(rows)==len(raw)==1379 and arm in (chain.PROBE,chain.STRICT),'SCOPE')
    for at,r in rows.items():
        contract = r['contract']
        source = raw[contract,at]
        day = discipline.DAY(source['trading_day'])
        check((source['source'],source['direction'],AT(source['confirmed_at']))==
              (r['source'],r['side'],r['confirmed_at']) and at<r['confirmed_at'] and
              prepared[0].rank1_by_day[day]==contract,'CLOCK')
        opening = discipline.opening.strict_opening(tapes[contract],source,windows[contract,day])
        check((opening.reason,opening.first_exit_at)==(r['range_reason'],r['range_exit'])
              and opening!=discipline.opening.UNPROVEN,'OPENING_PREFIX')
        if r['action'].startswith('OPEN_'):
            check(arm==chain.PROBE and opening.reason==discipline.P17 and
                  r['aligned'] and r['geometry']=='NEAR','QUALIFICATION')
    return frozen


def authorize(review,attempt,confirmed_recovery,source):
    verdict = review['verdict']
    check(review['contract']==attempt['contract'] and review['known_at']==attempt['known_at']
          and review['side']==attempt['side'] and review['at']==attempt['at'],'ATTEMPT_CLOCK')
    check(review['opening']['reason']==discipline.P17,'RANGE')
    if verdict=='OCCUPIED_OR_SAME_CLOCK':
        expected = chain.pause.OCCUPIED
    elif verdict in ('P7_SAME_TRADING_DAY','P7_PAUSE_CURRENT_COMPLETION_REQUIRED'):
        expected = chain.base.p7.STREAK
    else:
        check(verdict in ('RECHECK_ORDER_PRECONDITIONS','P7_REVIEW_RECOVERY_OPPORTUNITY'),'VERDICT')
        expected = 'QUEUED'
    check(attempt['status']==expected,'ADMISSION')
    if verdict=='P7_REVIEW_RECOVERY_OPPORTUNITY':
        check(confirmed_recovery is not None and confirmed_recovery[1] is True and
              confirmed_recovery[0].source_identity==source and
              asdict(confirmed_recovery[0])==review['p7']['candidate'],'P7_RECEIPT')
    else:
        check(confirmed_recovery is None and review['p7']['candidate'] is None,'EXTRA_REVIEW')


class Replay(chain.Chain):
    def __init__(self,prepared,arm,ticks,bundle):
        from scripts.research import subing_original_management84 as management
        super().__init__(prepared,arm,ticks,bundle)
        self.managers = {k:management.ManagementReplay('jm',k,m.sessions,require_p9_handover=True)
                         for k,m in self.managers.items()}
        self.reviews = []
        self.mode = VERSION
        self.policy = ':'.join((VERSION,PLAN,discipline.PLAN,management.POLICY,self.policy))
        original = self.book
        self.book = type(original)(digest((original.run_id,self.policy)),original.policy,calendar=original.calendar)

    def _preflight(self,minute,row,changed):
        b = self.book
        key,at,known = row['contract'],row['at'],row['confirmed_at']
        tape = self.segments[key][0]
        cross = self.opening_cross(at)
        bar = minute.execution.bar
        source = digest((chain.base.entry.POLICY,row,bar.source_identity))
        occupied = bool(changed or b.positions or b.pending_opens or b.pending_exits)
        plan = None
        if not occupied:
            _,current = tape.pair('15m',at)
            basis = chain.base.p9.Basis(key,row['side'],'15m',at,D(current['ema']),source)
            plan = b.estimate(basis)
        review = discipline.review_opening(tape,cross,self.managers[key].days[bar.trading_day],
                b.risk,b._frame(known),technical_action=row['action'],qualification_source=source,
                sized=plan is not None and plan.status=='P6_RISK_ESTIMATED',same_clock_change=bool(changed))
        return source,plan,review

    def attempt(self,minute,row,changed):
        source,_,review = self._preflight(minute,row,changed)
        self._reviewed_attempt(minute,row,changed,source,review)

    def _reviewed_attempt(self,minute,row,changed,source,review):
        b, key, at = self.book, row['contract'], row['at']
        check(review['verdict'] in ('OCCUPIED_OR_SAME_CLOCK','P7_SAME_TRADING_DAY',
            'P7_PAUSE_CURRENT_COMPLETION_REQUIRED','RECHECK_ORDER_PRECONDITIONS',
            'P7_REVIEW_RECOVERY_OPPORTUNITY'),'PREFLIGHT_'+review['verdict'])
        super().attempt(minute,row,changed)
        authorize(review,self.attempts[-1],b.reviews.get((key,at,source)),source)
        self.reviews.append(review)


def record(run,ticks):
    from scripts.research import subing_original_management84 as management
    check(len(run.reviews)==len(run.attempts),'REVIEW_COUNT')
    result = chain.h.c.audited_report(run)
    result.update(protocol=PLAN,proof=run.proof,management_policy=management.POLICY,
                  discipline=discipline.PLAN,preflight=run.reviews,fee_factor=D(1),slippage_ticks=ticks)
    return store(OUTPUT/'accounts',result).stem


def build(prepared,arm,ticks,bundle):
    check((arm,ticks) in RUNS,'RUN')
    return record(Replay(prepared,arm,ticks,bundle).drive(),ticks)


# Every independent episode with a qualifying S1 last-lot proof in the 83 audit.
# The archived actions and old account states do not enter the new run.
ANCHORS = tuple(AT(v+'+00:00') for v in ('2024-06-21T02:00:00','2024-12-03T05:45:00','2025-04-10T06:30:00'))


def independent(prepared, ticks, bundle):
    from itertools import groupby
    factory = episodes.Factory(prepared,bundle,ticks)
    factory.template = Replay(prepared,chain.PROBE,ticks,bundle)
    result = {}
    for at in ANCHORS:
        run = factory.fresh(at)
        run.reviews = []
        first = factory.start[factory.day[at]]
        clock = lambda minute:minute.execution.bar.bar_end
        end = first
        for stamp,group in groupby((run.minutes[i] for i in range(first,len(run.minutes))),key=clock):
            batch = tuple(group)
            end += len(batch)
            run.advance(batch)
            b = run.book
            if (stamp>=at and run.daily and run.daily[-1]['at']==stamp and not b.positions
                    and not b.pending_opens and not b.pending_exits):
                break
        run.minutes = run.minutes[first:end]
        check(run.daily and not (b.positions or b.pending_opens or b.pending_exits or run.withheld)
              and run.daily[0]['day']==factory.day[at] and run.daily[-1]['at']==clock(run.minutes[-1])>=at
              and len(run.attempts)==1 and run.book.fills[0].action=='OPEN','EPISODE_SCOPE')
        run.window='JM15_SINGLE_FROM_DAY_OPEN'
        result[at.isoformat()] = record(run,ticks)
    return result

PINS = {(chain.STRICT,1):'22012f0efb09b3555666a8ecd4c578263460c7bab44e01eb698a009ed0b3c6f2',
        (chain.PROBE,1):'ad40bc800c8b939b7271668d187448092e78fd84a60cd89c63622d09114a67d3',
        (chain.PROBE,2):'2ad0b1641bb84dd9815fdc9f9fdd947a5fb56854ba189949d3f36b4bfa9b4ee7'}
SINGLES = {1:dict(zip(ANCHORS,(
    '07b0f564d18450fd2be273dd23f301512aae19041ca65897be09c175a5bb3456',
    'd4b9cd7bfafb963eabe6ae9e900ce0ae2b0aab41707e529b38355d27c2010a21',
    'e58d934441e8454c2fe6ebbef83a64406552bebc79033c469421afc251ececca'),strict=True)),
    2:dict(zip(ANCHORS,(
    '03759b230da6e5a70ae69606a6d32a07853aa56af88e375093d87cfadd10ddb7',
    'da12678164dc66b29c4b7a937e1d72391a50b894a463d62e7d6e9e10ddfc28fa',
    'c2f5f25bfba8b456c66711a9ef0c7b714e4fe3bbdb6b53626e54b142f72231db'),strict=True))}
SHARED = '25bb0328d3486afc776a6ccc431c71b56c2ad23902e9a7d41893308f74486e73'
PORTFOLIO = 'efe29d6b5bd451c9dcc70c869b30a5d8ae520605a7c62762713c0245e34d9723'


def paired(arm,t):
    from scripts.research import subing_original_management84 as management
    prior = read(chain.OUTPUT/'accounts',chain.PINS[arm,t])
    fact = chain.verify(arm,t,prior)
    new = read(OUTPUT/'accounts',PINS[arm,t])
    check((new['mode'],new['protocol'],new['management_policy'],new['discipline'])==
          (VERSION,PLAN,management.POLICY,discipline.PLAN) and new['run_id']!=prior['run_id']
          and not new['withheld'],'POLICY')
    check(all(new[k]==prior[k] for k in ('arm','terms','factors','signals','signal_decisions','proof',
          'scale','costs','slippage_ticks','fee_factor','minute_count','window','switches')),'PARITY')
    check(len(new['preflight'])==len(new['attempts'])==sum(
        n for a,n in fact['actions'].items() if a.startswith('OPEN_')),'COUNT')
    if arm==chain.STRICT:
        check(all(new[k]==prior[k] for k in ('ledger_commands','fills','order_events','attempts',
              'positions','pending','management','closed','ending_lots','pending_orders','daily')),'FLAT')
    return prior,new


def overlap(strict,rows,days):
    key = lambda r:r['contract']=='JM2605' and r['frequency']=='15m'
    physical = [r for r in strict['signal_decisions'] if key(r) and r['day'] in days]
    shared = [r for r in rows if key(r)]
    check(len(physical)==len(shared)==2,'OVERLAP')
    for x,y in zip(physical,shared,strict=True):
        check((x['at'],x['day'])==(y['bar_end'],y['trading_day']) and
              all(x[k]==y[k] for k in ('confirmed_at','height','side','range_reason',
                  'range_exit','action','reason')),'JM_CLOCK')
        check(x['higher']==[[f,y['upper'][f]['end'],y['upper'][f]['slope'],
              y['upper'][f]['close_minus_average']] for f in ('30m','60m')],'JM_HIGHER')
    return physical


def shared_evidence(strict,rebuild):
    from scripts.research import subing_original_portfolio84 as portfolio, subing_original_shared84 as shared
    if rebuild:
        check(portfolio.study()==PORTFOLIO,'SHARED_REPLAY')
    book = read(portfolio.OUTPUT,PORTFOLIO)
    data = read(shared.OUTPUT,SHARED)
    check(book['signal_sha256']==SHARED and book['restart']['suffix_matches']
          and book['actions']=={'WAIT_EVIDENCE':79,'DO_NOT_OPEN':4},'SHARED_BIND')
    return dict(book=PORTFOLIO,proof=SHARED,actions=book['actions'],e8=book['e8'],
                common=overlap(strict,data['rows'],set(book['days'])))


def continuous(q,market,arm,t,old,new):
    from scripts.research import subing_adaptive_verify81 as verifier
    proof = verifier.restore_native(new,q[0],t)
    result = dict(account=PINS[arm,t],restored=proof,signals=new['signals'],
                  actions=Counter(r['action'] for r in new['signal_decisions']),
                  verdicts=Counter(r['verdict'] for r in new['preflight']))
    if arm==chain.STRICT:
        return result
    rounds = chain.grid.audit_rounds(new,market,D(1),t)
    risk = chain.pause.legs.frag.recognize_risk(new,rounds)
    checks = chain.pause.audit(new,chain.pause.s57.Market(q[0]),coords=(t,t))
    check(len(risk['halts'])==len(checks['halts']) and
          len(risk['recoveries'])==len(checks['reviews'])==
          result['verdicts']['P7_REVIEW_RECOVERY_OPPORTUNITY'],'PAUSE')
    result.update(clocks=chain.check_clocks(new,market,rounds),
                  p6=chain.pause.legs.check_plans(new,market,(t,t)),pauses=len(risk['halts']),
                  pause_proof=digest(checks),coverage=chain.coverage(new,rounds),
                  metrics=chain.timing.metrics(new,q[0],market),
                  delta=D(new['settled_net'])-D(old['settled_net']))
    return result


def check_single(new,old,at,t):
    check(new['signal_decisions']==old['signal_decisions'] and new['mode']==VERSION
          and new['protocol']==PLAN and new['run_id']!=old['run_id']
          and new['proof']==episodes.BASE and new['signals']==digest(new['signal_decisions'])
          and new['slippage_ticks']==t and D(new['fee_factor'])==1
          and new['window']=='JM15_SINGLE_FROM_DAY_OPEN'
          and len(new['preflight'])==len(new['signal_decisions'])==1
          and AT(new['signal_decisions'][0]['at'])==at==AT(new['preflight'][0]['at'])
          and new['daily'][0]['day']==old['daily'][0]['day']
          and AT(new['daily'][-1]['at'])>=at,'SINGLE_ORIGIN')
    check(not any(new[k] for k in ('positions','pending','pending_orders','ending_lots','withheld'))
          and new['daily'][-1]['open_quantity']==0,'SINGLE_FLAT')


def examples(market,t):
    from scripts.research import subing_adaptive_exits71 as exits
    results = []
    for at,pin in SINGLES[t].items():
        old = episodes.episode(t,at)
        new = read(OUTPUT/'accounts',pin)
        check_single(new,old,at,t)
        left,right = (exits.group_book(x,market,(D(1),t,t)) for x in (old,new))
        key, = left['rounds']
        check(tuple(right['rounds'])==(key,) and key[-1]==at,'SINGLE_ANCHOR')
        diff = exits.common_trace(left,right,left['rounds'][key],right['rounds'][key],market)
        results.append(dict(at=at,account=pin,delta=D(new['settled_net'])-D(old['settled_net']),**diff))
    return results


def study(rebuild=False):
    from scripts.research import subing_adaptive_exits71 as exits
    protocol()
    q = chain.h.prepare(market_only=True)
    if rebuild:
        for arm in (chain.STRICT,chain.PROBE):
            bundle = signal_inputs(q,arm)
            for a,t in RUNS:
                if a==arm:
                    check(build(q,a,t,bundle)==PINS[a,t],'REBUILD')
                    if a==chain.PROBE:
                        check(independent(q,t,bundle)=={at.isoformat():pin for at,pin in SINGLES[t].items()},
                              'SINGLE_REBUILD')
    market = chain.grid.retry.Market(q[0])
    old,new,stats,bridges,singles = {},{},{},{},{}
    for arm,t in RUNS:
        before,after = paired(arm,t)
        if arm==chain.STRICT:
            shared = shared_evidence(after,rebuild)
        else:
            old[t],new[t] = before,after
            singles[str(t)] = examples(market,t)
            bridges[str(t)] = exits.attribute(before,after,market)
        stats[arm+str(t)] = continuous(q,market,arm,t,before,after)
    bridges['old_cost'] = exits.attribute(old[1],old[2],market)
    bridges['new_cost'] = exits.attribute(new[1],new[2],market)
    check(D(bridges['1']['net'])+D(bridges['new_cost']['net'])==
          D(bridges['old_cost']['net'])+D(bridges['2']['net']),'BRIDGE')
    return store(OUTPUT,dict(protocol=PLAN,stats=stats,shared=shared,bridges=bridges,singles=singles)).stem


if __name__=='__main__':
    print(study(True))
