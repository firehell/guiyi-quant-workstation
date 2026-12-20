"""Describe actual candidate rounds by retrospective A24 evidence. No trade selection."""
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_original_legs95 as legs
from scripts.research import subing_original_transfer95 as transfer

PLAN = '76a3f402945849dddcec835c01f85f01609092457e13cf53ca1688d31f05f864'
EVIDENCE = '84559ac276d59e26024077fa801f37615e8f835b77fa0fff17fa66f5399f80b5'
BOOKS = '4d071584847b9f59839ab9ac820e2e457630dd32991a4a4a94f14cb4961b28c9'
OUTPUT = legs.OUTPUT.parent/'attribution'
GROUPS = ('EARLIER_GATE','OPENING_UNRESOLVED','UNPROVEN','SINGLE_NEAR','MULTIPLE_NEAR','FAR')


def check(ok,reason):
    if not ok:
        raise ValueError('ATTRIBUTION95_'+reason)


def classify(row,mode):
    stage = row['stage']
    if stage=='EARLIER_GATE':
        return stage
    if stage in ('D3_AND_FIRST_BOX_LINE','D3_AND_P18','D3_AND_P18_SCOPE_UNPROVEN','D3_AND_ZERO_WIDTH'):
        return 'OPENING_UNRESOLVED'
    check(stage=='D3_ONLY','STAGE')
    info = row['diagnosis'][mode]
    n = len(set(info['contracts']))
    label = info['geometry']
    check(label in ('NEAR','FAR','UNPROVEN') and (n==0)==(label=='UNPROVEN')
          and info['status']==('UNPROVEN' if not n else 'SINGLE' if n==1 else 'MULTIPLE'),'SUPPORT')
    return info['status']+'_NEAR' if label=='NEAR' else label


def attribute(paths,groups,summary):
    rows = []
    for key,trade in sorted(paths.items()):
        check(key in groups,'MISSING_SIGNAL')
        rows.append(dict(anchor=key,bucket=groups[key],net=trade.settled,
                         fees=sum(D(leg['fee']) for leg in trade.legs),floating=trade.floating))
    parts = {}
    for group in GROUPS:
        subset = [r for r in rows if r['bucket']==group]
        parts[group] = dict(rounds=len(subset),**{k:sum((r[k] for r in subset),D(0))
                                                  for k in ('fees','net','floating')})
    check(len(paths)==summary['rounds'] and all(sum(p[k] for p in parts.values())==D(summary[k])
          for k in ('rounds','net','fees','floating')),'TOTAL')
    return dict(parts=parts,rows=rows)


def compare(a,b):
    def by_key(report,group):
        return {r['anchor']:r['net'] for r in report['rows'] if r['bucket']==group}
    parts = {}
    for group in GROUPS:
        left,right = by_key(a,group),by_key(b,group)
        common = sum((right[k]-left[k] for k in sorted(left.keys() & right.keys())),D(0))
        lost = -sum((left[k] for k in sorted(left.keys()-right.keys())),D(0))
        new = sum((right[k] for k in sorted(right.keys()-left.keys())),D(0))
        delta = b['parts'][group]['net']-a['parts'][group]['net']
        check(common+lost+new==delta,'DIFFERENCE')
        parts[group] = dict(common=common,lost=lost,new=new,delta=delta)
    return parts


def confirm_sources(signals,sources):
    actual = {(r['contract'],r['side'],transfer.distance.AT(r['at'])):r['source'] for r in signals}
    check(len(signals)==len(actual) and actual==sources and
          all((r['product'],r['frequency'])==('jm','15m') for r in signals),'SIGNAL_SOURCE')


def study():
    legs.protocol()
    raw = (transfer.ROOT/'docs/research/subing-original-attribution95.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PLAN')
    archive = legs.ref.read(transfer.OUTPUT,EVIDENCE)
    accounts = legs.ref.read(legs.OUTPUT,BOOKS)
    check(archive['protocol']==transfer.PLAN and accounts['protocol']==legs.PLAN,'INPUTS')
    market = legs.chain.grid.retry.Market(legs.chain.h.prepare(market_only=True)[0])
    result = {mode:{} for mode in transfer.MODES}
    evidence = {}
    for row in archive['rows']:
        c,s,t = row['anchor']
        evidence[c,s,transfer.distance.AT(t)] = row
    check(len(evidence)==len(archive['rows'])==1379,'COVERAGE')
    sources = {k:r['source'] for k,r in evidence.items()}
    groups = {mode:{k:classify(r,mode) for k,r in evidence.items()} for mode in transfer.MODES}
    for name,model in legs.MODELS.items():
        source = accounts['results'][name]
        for mode in transfer.MODES:
            result[mode][name] = {}
        for pair in legs.split.SPLITS:
            key = legs.split.name(pair)
            summary = source['accounts'][key]
            mixed = pair in legs.MIXED
            pin = legs.PINS[name,pair] if mixed else model.PINS[pair[0]]
            check(pin==summary['account'],'BOOK')
            report = legs.ref.read((legs.OUTPUT if mixed else model.OUTPUT)/'accounts',pin)
            confirm_sources(report['signal_decisions'],sources)
            paths = legs.split.audit_rounds(report,market,pair)
            for mode in transfer.MODES:
                result[mode][name][key] = attribute(paths,groups[mode],summary)
        for mode in transfer.MODES:
            out = result[mode][name]
            out['difference'] = compare(out['1/1'],out['2/2'])
            check(sum(r['delta'] for r in out['difference'].values())==D(source['net']['combined']),'BRIDGE')
    return legs.ref.store(OUTPUT,dict(protocol=PLAN,books=BOOKS,evidence=EVIDENCE,results=result))


if __name__=='__main__':
    print(study())
