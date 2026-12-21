"""Exhaustive paired circular-quarter stresses of the two archived candidates."""
from collections import Counter
from datetime import date
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_original_replay92 as newer

older = newer.ref
PLAN = '99c70a2b90025ff8b7f9ccf1041e13e299da8a23392b147d462184606fa1750e'
OUTPUT = newer.chain.ROOT/'output/subing-adaptive-94/blocks'
INITIAL = D(1000000)


def check(ok,reason):
    if not ok:
        raise ValueError('BLOCKS94_'+reason)


def changes(rows,net):
    ends = {}
    previous = None
    for row in rows:
        day = date.fromisoformat(row['day'])
        check(previous is None or day>previous,'DAYS')
        previous = day
        ends[(day.year-2023)*4+(day.month-1)//3] = D(row['equity'])
    check(list(ends)==list(range(13)),'QUARTERS')
    levels = [INITIAL,*ends.values()]
    moves = tuple(b-a for a,b in zip(levels,levels[1:]))
    check(sum(moves)==net,'SETTLED_PNL')
    return moves


def distribution(moves,width):
    n = len(moves)
    check(type(width) is int and 0<width<=n,'BLOCK_WIDTH')
    frequencies = Counter({D(0):1})
    for offset in range(0,n,width):
        length = min(width,n-offset)
        chunks = Counter(sum(moves[(i+j)%n] for j in range(length)) for i in range(n))
        updated = Counter()
        for a,na in frequencies.items():
            for b,nb in chunks.items():
                updated[a+b] += na*nb
        frequencies = updated
    total = n**((n+width-1)//width)
    check(sum(frequencies.values())==total and
          sum(x*weight for x,weight in frequencies.items())==total*sum(moves),'WEIGHTS')
    return frequencies


def summary(moves,width):
    counts = distribution(moves,width)
    n = sum(counts.values())
    ranks = {}
    seen = 0
    for amount,count in sorted(counts.items()):
        seen += count
        for p in (5,50,95):
            if seen*100>=n*p:
                ranks.setdefault('p'+str(p),amount)
    below = sum(v for k,v in counts.items() if k<0)
    return dict(total=n,negative=below,zero=counts[0],positive=n-below-counts[0],**ranks)


def study():
    raw = (newer.chain.ROOT/'docs/research/subing-original-blocks94.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PLAN')
    columns,accounts = {},{}
    clock = None
    for version,src in (('89',older),('92',newer)):
        for t in (1,2):
            key = version+'_'+str(t)
            accounts[key] = src.PINS[t]
            r = older.read(src.OUTPUT/'accounts',src.PINS[t])
            check(r['protocol']==src.PLAN and r['mode']==src.VERSION and r['arm']==(newer.ARM if src is newer else newer.chain.PROBE)
                  and r['slippage_ticks']==t and D(r['fee_factor'])==1 and r['minute_count']==270720
                  and len(r['daily'])==783 and D(r['daily'][-1]['cash'])==INITIAL+sum(
                      D(f['gross'])-D(f['fee']) for f in r['fills']),'ACCOUNT')
            timeline = r['terms'],tuple((d['day'],d['at'],d['settlement']) for d in r['daily'])
            check(clock is None or clock==timeline,'PAIRING')
            clock = timeline
            columns[key] = changes(r['daily'],D(r['settled_net']))
    for x,y in (('92_1','89_1'),('92_2','89_2'),('89_2','89_1'),('92_2','92_1')):
        columns[x+'-'+y] = tuple(a-b for a,b in zip(columns[x],columns[y],strict=True))
    results = {k:dict(quarterly=v,net=sum(v),positive_quarters=sum(x>0 for x in v),
                      blocks={str(width):summary(v,width) for width in (3,4)}) for k,v in columns.items()}
    return older.store(OUTPUT,dict(protocol=PLAN,accounts=accounts,clock=older.digest(clock),results=results))


if __name__=='__main__':
    print(study())
