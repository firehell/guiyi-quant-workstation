"""Retrospective only. Leave out each independent contract that supplied A24 evidence."""
from collections import Counter,defaultdict
from hashlib import sha256

from scripts.research import subing_original_distance86 as distance
from scripts.research import subing_original_joint95 as joint

ROOT = distance.replay.chain.ROOT
OUTPUT = ROOT/'output/subing-original-95/transfer'
PLAN = '31e486c25d4900c4daf3e7aa146e7e0740ce0739e0ca6e9c61ea8a1e5f5ad00d'
ARCHIVE = 'd7db6c2037a4c4e12f78207cd43ce6be9ef2158cd9d95c5855a8e84568c30b6e'
MODES = distance.OTHER,distance.BOTH


def check(ok,reason):
    if not ok:
        raise ValueError('TRANSFER95_'+reason)


def stability(facts,donors,expected):
    point = distance.explain(facts,donors)
    check(distance.wire(point)=={k:expected[k] for k in point},'GEOMETRY')
    members = {r.anchor.identity:r.anchor.market.contract.split('.')[0] for r in donors}
    check(len(members)==len(donors) and facts.market.contract.split('.')[0] not in members.values(),'DONORS')
    support = sorted({members[k] for k in (*point['near'],*point['far'])})
    check(point['geometry']!='CONFLICT','CONFLICT')
    for contract in set(members.values()):
        kept = tuple(r for r in donors if members[r.anchor.identity]!=contract)
        verdict = distance.explain(facts,kept)['geometry']
        check(verdict==('UNPROVEN' if support==[contract] else point['geometry']),'REMOVAL')
    return dict(geometry=point['geometry'],contracts=support,
                status=('UNPROVEN' if not support else 'SINGLE' if len(support)==1 else 'MULTIPLE'))


def summarize(rows,mode):
    counts = defaultdict(Counter)
    single = Counter()
    for item in rows:
        result = item['diagnosis'][mode]
        key = result['status']+'_'+result['geometry'] if result['contracts'] else 'UNPROVEN'
        for label in ('ALL',item['stage'],item['stage']+'_'+item['group']):
            counts[label][key] += 1
        if item['stage']=='D3_ONLY' and result['status']=='SINGLE':
            single[result['contracts'][0]] += 1
    return dict(groups=dict(counts),single_contract_only_d3=single)


def study():
    raw = (ROOT/'docs/research/subing-original-transfer95.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PLAN')
    receipt = distance.read(distance.OUTPUT,ARCHIVE)
    panel = distance.read(distance.OUTPUT/'diagnostic',receipt['diagnostic'])
    check(panel['protocol']==receipt['protocol']==distance.PLAN and
          receipt['library']==panel['library']==joint.admission.LIBRARY,'ARCHIVE')
    library = distance.load_library(receipt['library'])
    q = distance.replay.chain.h.prepare(market_only=True)
    live,_,_ = joint.market(q)
    verified = distance.market(q)
    results = []
    for row in panel['rows']:
        contract,side,stamp = row['key']
        at = distance.AT(stamp)
        facts = verified.pop((contract,side,at))[0][0]
        m = facts.market
        actual = live.pop(at)
        check(actual['source']==m.source==row['source'] and actual['geometry']=='UNPROVEN'
              and not distance.selection(facts,library,distance.LIVE)
              and actual['intent'] is None and actual['action']==row['decisions'][distance.LIVE]['action'],
              'SIGNAL_CLOCK')
        metrics = {}
        for mode in MODES:
            donors = distance.selection(facts,library,mode)
            metrics[mode] = stability(facts,donors,row['decisions'][mode])
        check(set(metrics[distance.BOTH]['contracts'])<=set(metrics[distance.OTHER]['contracts']),'NESTING')
        results.append(dict(anchor=row['key'],source=m.source,stage=actual['stage'],
                            group=side+('_POS' if m.height>0 else '_NEG' if m.height<0 else '_ZERO'),
                            diagnosis=metrics))
    check(not live and not verified and len(results)==1379,'COVERAGE')
    return distance.store(OUTPUT,dict(protocol=PLAN,archive=ARCHIVE,library=receipt['library'],rows=results,
                          summaries={mode:summarize(results,mode) for mode in MODES}))


if __name__=='__main__':
    print(study())
