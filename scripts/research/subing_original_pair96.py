"""Account for the change in the one-to-two tick net difference by actual opportunity."""
from decimal import Decimal as D

from scripts.research import subing_original_replay96 as replay

check,ref = replay.check,replay.ref
GROUPS = ('BOTH','ONLY_89','ONLY_96')
OUTPUT = replay.OUTPUT.parent/'pair'


def panel(book,rounds):
    signals = [(r['contract'],r['side'],r['at']) for r in book['signal_decisions']
               if r['action'].startswith('OPEN_')]
    check(signals==[(r['contract'],r['side'],r['at']) for r in book['attempts']]
          and len(set(signals))==len(signals),'ATTEMPT_KEYS')
    observed = {r.anchor:r.net for r in rounds}
    check(len(observed)==len(rounds) and observed.keys()<=set(signals) and
          sum(observed.values())==D(book['settled_net']),'FILLED_KEYS')
    return {key:observed.get(key) for key in signals}


def compare(before,after):
    # Missing contributions are an accounting identity, never simulated at zero profit.
    def change(key,pair):
        return (pair[1].get(key) or D(0))-(pair[0].get(key) or D(0))

    for pair in (before,after):
        check(pair[0].keys()==pair[1].keys() and pair[0],'SAME_PROPOSALS')
    rows = []
    for k in sorted(before[0].keys() | after[0].keys()):
        bucket = 'BOTH' if k in before[0] and k in after[0] else 'ONLY_89' if k in before[0] else 'ONLY_96'
        rows.append(dict(anchor=k,bucket=bucket,before=[d.get(k) for d in before],
                         after=[d.get(k) for d in after],delta89=change(k,before),delta96=change(k,after)))
    parts = {}
    for group in GROUPS:
        members = [r for r in rows if r['bucket']==group]
        left,right = (sum((r[f] for r in members),D(0)) for f in ('delta89','delta96'))
        parts[group] = dict(count=len(members),delta89=left,delta96=right,change=right-left,
                            different_net_or_fill=sum(r['before']!=r['after'] for r in members))
    return dict(parts=parts,rows=rows)


def study():
    replay.rank.protocol()
    pins = {'89':ref.PINS,'96':replay.PINS}
    books = {(name,t):ref.read(root/'accounts',pins[name][t]) for name,root in
             (('89',ref.OUTPUT),('96',replay.OUTPUT)) for t in (1,2)}
    terms = replay.concentration._market(books.values())
    panels = {}
    for key,book in books.items():
        check(book['slippage_ticks']==key[1] and book['mode']==(ref.VERSION if key[0]=='89' else replay.VERSION),
              'BOOK_IDENTITY')
        rounds,_ = replay.concentration._account(book,terms)
        panels[key] = panel(book,rounds)
    result = compare(*(tuple(panels[name,t] for t in (1,2)) for name in pins))
    for name in pins:
        total = sum(r['delta'+name] for r in result['parts'].values())
        a,b = (books[name,t] for t in (1,2))
        check(total==D(b['settled_net'])-D(a['settled_net']),'PAIR_NET')
        result[name] = dict(delta=total,proposals=len(a['attempts']),per_proposal=total/len(a['attempts']))
    return ref.store(OUTPUT,dict(protocol=replay.rank.PLAN,accounts=pins,**result))


if __name__=='__main__':
    print(study())
