"""Fixed-input local crossing comparison under the receipted JM management policy."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_exits71 as exits
from scripts.research import subing_adaptive_local85 as local
from scripts.research import subing_original_management84 as management
from scripts.research import subing_original_replay84 as base

chain = base.chain
OUTPUT = chain.ROOT/'output/subing-adaptive-85/local-account'
PLAN = '281cad498605cd2ebacfff4cfb91aecea78e5e6c60a1bc1afa9311972336700f'
ARM = 'candidate_prior_pair85'
VERSION = 'subing_adaptive_local_account85_v1'
AT, digest, wire, store, read = base.AT, base.digest, base.wire, base.store, base.read


def check(ok, why):
    if not ok:
        raise ValueError('LOCAL_ACCOUNT85_'+why)


def protocol():
    base.protocol()
    local.check_plan()
    head,sep,_ = (chain.ROOT/'docs/research/subing-adaptive-local-account85.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    check(sep and sha256(head).hexdigest()==PLAN,'PROTOCOL')


def local_action(strict,ref,scale):
    at = strict['at']
    check((scale['contract'],scale['direction'],scale['target_source'],scale['bar_end'],scale['known_at'])==
          (strict['contract'],strict['side'],strict['source'],at,strict['confirmed_at']) and
          scale['policy']==local.POLICY and scale['frequency']=='15m' and at<strict['confirmed_at']
          and scale['source']==digest({k:v for k,v in scale.items() if k!='source'}),'TARGET')
    refs = scale['references']
    check(len(refs)==scale['count']<=2 and all(x['at']<=x['known_at']<at for x in refs)
          and (len(refs)<2 or refs[0]['known_at']<refs[1]['at']),'CLOCK')
    check(scale['previous_source'] and D(scale['height'])==D(strict['height']) and
          scale['references_sha256']==(digest((local.POLICY,refs)) if refs else None),'WITNESSES')
    label = scale['verdict']
    if len(refs)==2:
        low,high = sorted(abs(D(r['height'])) for r in refs)
        h = abs(D(scale['height']))
        check(label==('NEAR' if h<low else 'FAR' if h>high else 'MIDDLE'),'LABEL')
    else:
        check(label=='UNPROVEN','COVERAGE')
    row = dict(ref,geometry=label,scale_source=scale['source'],
               evidence=digest((VERSION,ref['evidence'],scale['source'])))
    if strict['reason']=='A24_SIGNED_GEOMETRY_UNPROVEN':
        check(ref['aligned'] and strict['action']=='WAIT_EVIDENCE','GEOMETRY_GATE')
        action = dict(NEAR='OPEN_'+strict['side'],FAR='DO_NOT_OPEN',MIDDLE='OBSERVE',UNPROVEN='WAIT_EVIDENCE')[label]
        row.update(before_range=action,reason=scale['reason'],action=(
            'WAIT_OPENING_RANGE' if action.startswith('OPEN_') and ref['range_reason']!=base.discipline.P17 else action))
    else:
        check(ref['reason']==strict['reason'] and ref['action']==strict['action'],'OTHER_GATE')
    chain.bind_gate(strict,row,strict['day'])
    return row


def inputs(q):
    protocol()
    strict,_,_ = base.signal_inputs(q,chain.STRICT)
    rows,proofs = {},[]
    for key,part in q[1].items():
        tape = chain.base.entry.Tape(part.item)
        estimator = local.LocalTape(tape.rows['15m'],contract=key,frequency='15m')
        for cross in part.item['crossings']['15m']:
            at = AT(cross['bar_end'])
            scale = estimator.evaluate(cross)
            check(at not in rows and scale['previous_source'] is not None,'SOURCE')
            rows[at] = local_action(strict[at],tape.judge(cross),scale)
            proofs.append(scale)
    ordered = dict(sorted(rows.items()))
    check(tuple(ordered)==tuple(strict) and len(rows)==1379,'UNIVERSE')
    scales = store(OUTPUT/'geometry',sorted(proofs,key=lambda r:r['bar_end'])).stem
    seal = store(OUTPUT/'signals',dict(protocol=PLAN,arm=ARM,original=chain.original.SEALED,
                 geometry=local.POLICY,scale=scales,rows=list(ordered.values()))).stem
    return ordered,scales,seal


class Replay(base.Replay):
    runs = ((ARM,1),(ARM,2))
    directory = OUTPUT
    protocol = PLAN
    version = VERSION
    probes = {ARM:local.POLICY}


def build(q,t,bundle):
    run = Replay(q,ARM,t,bundle)
    run.mode = VERSION
    run.drive()
    check(len(run.reviews)==len(run.attempts)==sum(
        x['action'].startswith('OPEN_') for x in run.rows.values()),'ATTEMPTS')
    report = chain.h.c.audited_report(run)
    report.update(protocol=PLAN,proof=run.proof,management_policy=management.POLICY,
                  discipline=base.discipline.PLAN,preflight=run.reviews,fee_factor=D(1),slippage_ticks=t)
    return store(OUTPUT/'accounts',report).stem


SIGNALS = '0a32196dcd964969bbaf142015d4e7abd95d6b6fe9c5f6a197dba11b483ae66a'
GEOMETRY = '770bcfbf3bcb21b01cceba0f169f2d431503a491a23d7eb1ee43d2e4b1e59214'
PINS = {1:'673a98ef9d1c78e88eecaeb48c292ec20493e60792318a1287a4dceb3d7d0eb7',
        2:'072d60dd711d2f2b735d8fac46f1ea4069e809b84b7d790731cfbdf6da5eaa74'}


def verify_pair(old,new,t):
    check(new['arm']==ARM and new['mode']==VERSION and new['protocol']==PLAN
          and new['scale']==GEOMETRY and new['proof']==SIGNALS and new['run_id']!=old['run_id']
          and new['slippage_ticks']==t and not new['withheld'],'IDENTITY')
    check(all(old[k]==new[k] for k in ('management_policy','discipline','fee_factor','costs','terms',
          'factors','window','slippage_ticks','minute_count')) and
          [r['day'] for r in old['daily']]==[r['day'] for r in new['daily']] and
          [(r['at'],r['previous'],r['current']) for r in old['switches']]==
          [(r['at'],r['previous'],r['current']) for r in new['switches']],'MARKET')
    doc = read(OUTPUT/'signals',SIGNALS)
    check(doc==dict(arm=ARM,protocol=PLAN,geometry=local.POLICY,original=chain.original.SEALED,
          scale=GEOMETRY,rows=new['signal_decisions']) and new['signals']==digest(doc['rows']),'SIGNALS')
    changes = Counter()
    for a,b,g in zip(old['signal_decisions'],doc['rows'],read(OUTPUT/'geometry',GEOMETRY),strict=True):
        check(all(a[k]==b[k] for k in ('at','confirmed_at','contract','source','frequency','side','higher',
              'range_reason','range_exit','aligned','volume_ratio')) and g['source']==b['scale_source'] and
              b['geometry']==g['verdict'] and b['source']==g['target_source'],'PHYSICAL')
        changes[a['action']+' -> '+b['action']] += 1
    proposals = [r for r in doc['rows'] if r['action'].startswith('OPEN_')]
    for r,attempt,review in zip(proposals,new['attempts'],new['preflight'],strict=True):
        check(r['geometry']=='NEAR' and r['range_reason']==base.discipline.P17 and
              all(r[k]==attempt[k]==review[k] for k in ('at','contract','side')) and
              r['confirmed_at']==review['known_at']==attempt['known_at'] and
              r['evidence']==attempt['evidence'],'ATTEMPT')
    return changes


def attribution(before,after,market,t):
    books = [chain.grid.audit_rounds(b,market,D(1),t) for b in (before,after)]
    rows,groups = [],{}
    eligible = [set((x['contract'],x['side'],AT(x['at'])) for x in b['attempts']) for b in (before,after)]
    for k in sorted(set(books[0])|set(books[1]),key=lambda key:key[2]):
        a,b = (book.get(k) for book in books)
        if a and b:
            group = 'COMMON'
        elif a:
            group = 'RANK_ONLY_PATH' if k in eligible[1] else 'RANK_ONLY_SIGNAL'
        else:
            group = 'LOCAL_ONLY_PATH' if k in eligible[0] else 'LOCAL_ONLY_SIGNAL'
        old,new = (v.settled if v else D(0) for v in (a,b))
        entry = groups.setdefault(group,dict(count=0,rank=D(0),local=D(0),delta=D(0)))
        entry['count'] += 1
        entry['rank'] += old
        entry['local'] += new
        entry['delta'] += new-old
        rows.append(dict(key=k,group=group,rank=old,local=new,delta=new-old))
    check(sum(v['rank'] for v in groups.values())==D(before['settled_net']) and
          sum(v['local'] for v in groups.values())==D(after['settled_net']),'ATTRIBUTION')
    return dict(groups=groups,rows=rows)


def quarterly(metrics):
    parts = [D(v['net']) for v in metrics['quarters']]
    check(len(parts)==13 and sum(parts)==D(metrics['net']),'QUARTERS')
    return dict(positive=sum(x>0 for x in parts),excluding_best=sum(parts)-max(parts),
                excluding_worst=sum(parts)-min(parts))


def study(rebuild=False):
    protocol()
    q = chain.h.prepare(market_only=True)
    bundle = inputs(q)
    check(bundle[1:]==(GEOMETRY,SIGNALS),'TECHNICAL_REBUILD')
    market = chain.grid.retry.Market(q[0])
    summaries,models,stats = {},{},{}
    for t,pin in PINS.items():
        if rebuild:
            check(build(q,t,bundle)==pin,'REBUILD')
        old = base.paired(chain.PROBE,t)[1]
        current = models[t] = read(OUTPUT/'accounts',pin)
        changes = verify_pair(old,current,t)
        # Reuse the 84 native audit with the actual study identities supplied below.
        details = base.continuous(q,market,chain.PROBE,t,old,current)
        details['account'] = pin
        stats[str(t)] = dict(details,quarter_sensitivity=quarterly(details['metrics']))
        summaries[str(t)] = attribution(old,current,market,t)
    cost = exits.attribute(models[1],models[2],market)
    check(D(cost['net'])==D(stats['2']['metrics']['net'])-D(stats['1']['metrics']['net']),'COST')
    return store(OUTPUT,dict(protocol=PLAN,signals=SIGNALS,geometry=GEOMETRY,changes=changes,
                 stats=stats,attribution=summaries,slippage=cost)).stem


# Diagnostic only. No answer file is loaded until after both accounts are sealed.
ANSWERS = 'b74beb3b0766058eaed237736df324be02d4003c3055ce6fab6dc10c1f6f2da8'


def resolution(rows):
    """Allow even an arbitrary label per cell. Its maximum is the majority count."""
    from collections import defaultdict
    cells = defaultdict(list)
    for r in rows:
        product,contract,frequency,_,_,side = r['key']
        h = D(r['decision']['height'])
        signature = product,contract,frequency,side,(h>0)-(h<0),r['rank59'],r['verdict']
        cells[signature].append(r)
    ceiling,conflicts = 0,[]
    for key,group in sorted(cells.items()):
        counts = Counter(r['human'] for r in group)
        check(set(counts)<={'NEAR','FAR'},'LABEL_SCOPE')
        ceiling += max(counts.values())
        if len(counts)>1:
            conflicts.append(dict(signature=key,near=[r['case_ids'] for r in group if r['human']=='NEAR'],
                                  far=[r['case_ids'] for r in group if r['human']=='FAR']))
    return dict(total=len(rows),ceiling=ceiling,conflicts=conflicts)


def reviewed(report):
    """Reconcile answered JM charts with the market-only experiment after its terminal audit."""
    local.check_plan()
    source = read(local.OUTPUT,ANSWERS)
    check(source['protocol']==local.PLAN and source['policy']==local.POLICY and
          report['signals']==SIGNALS and report['geometry']==GEOMETRY,'ANSWER_SOURCE')
    physical = {r['bar_end']:r for r in read(OUTPUT/'geometry',GEOMETRY)}
    def jm(row):
        return row['key'][0]=='jm' and row['key'][2]=='15m'
    geom = list(filter(jm,source['rows']))
    check(len(geom)==len({r['key'][4] for r in geom})==27 and all(
          physical[r['key'][4]]==r['decision'] for r in geom),'ANSWER_GEOMETRY')
    paths = {}
    for t,pin in PINS.items():
        check(report['stats'][str(t)]['account']==pin,'ANSWER_ACCOUNT')
        old = base.paired(chain.PROBE,t)[1]
        new = read(OUTPUT/'accounts',pin)
        records = []
        for row in filter(jm,source['actions']['rows']):
            _,contract,_,_,at,side = row['key']
            human, = (item['revised'] for item in row['lanes'] if item['group']=='actual')
            evidence = {}
            for name,book in (('rank59',old),('local',new)):
                signal, = (r for r in book['signal_decisions'] if r['at']==at)
                check((signal['contract'],signal['side'],signal['source'],signal['action'])==
                      (contract,side,row['source'],row[name]),'ANSWER_SIGNAL')
                attempts = [a['status'] for a in book['attempts'] if a['at']==at]
                check(len(attempts)==int(row[name].startswith('OPEN_')),'ANSWER_ATTEMPT')
                evidence[name] = dict(action=row[name],attempt=attempts[0] if attempts else None)
            actual = next((r for r in report['attribution'][str(t)]['rows']
                          if r['key']==[contract,side,at]),None)
            records.append(dict(key=row['key'],cases=row['case_ids'],human=human,executed=actual,**evidence))
        check(len(records)==14,'ANSWER_COUNT')
        paths[str(t)] = records
    return dict(answers=ANSWERS,geometry=resolution(geom),paths=paths,independent_score=None)


REPORT = 'a8b05f523ee5d1589edbfe16e941d47730d77eb19a18cc1394910e1c660e5fc1'


def compare():
    report = read(OUTPUT,REPORT)
    return store(OUTPUT/'calibration',dict(report=REPORT,**reviewed(report))).stem


if __name__=='__main__':
    check(study(True)==REPORT,'STUDY')
    print(REPORT,compare())
