"""Second ablation of already-known wins, fixed by the unmodified full book."""
from hashlib import sha256

from scripts.research import subing_adaptive_account59 as a
from scripts.research import subing_adaptive_concentration59 as c

PLAN = '6107f7ccb2c5f5e74eac35b07b50cea80cd15cbbc4d830bed065b5e19c21349c'
SOURCE = '8f6c336d428b842b53c3507ed5a32351cc885905b8b041071d56cb0ce37a30a1'
OUTPUT = a.OUTPUT.parent/'pair'


def winners(full):
    legs = list(c.holding.Ledger(full).rounds.values())
    first = c.biggest_closed(legs)
    second = c.biggest_closed(x for x in legs if (x.contract,x.side,x.signal_at)!=first['anchor'])
    return first,second


def study():
    raw = (c.ROOT/'docs/research/subing-adaptive-account59.md').read_bytes()
    protocol = raw.partition('\n## 双笔事后诊断\n'.encode())[2].partition('\n## 双笔结果\n'.encode())[0]
    a.check(sha256(protocol).hexdigest()==PLAN,'PAIR_PLAN')
    folder = c.OUTPUT/'rank59'
    result = c.holding.read(folder,SOURCE)
    one = c.holding.read(folder/'accounts',result['account'])
    full = c.holding.read(a.OUTPUT/'accounts',result['parent'])
    first,second = winners(full)
    a.check(first['anchor']==c.RANK_TARGET and result['source']==c.RANK_SOURCE and
            result['protocol']==one['protocol']==c.RANK_PLAN and one['parent']==result['parent'] and
            full['protocol']==a.PLAN and full['parent']==a.protocol()['base']['account'],'FIRST')
    inputs = a.c.prepare()
    run = a.c.Replay(inputs,'Q','short','base')
    a.adapt(run,c.holding.read(a.c.OUTPUT/'accounts',full['parent']))
    a.check(run.book.run_id==full['run_id'] and run.signal_hash==full['signals'],'FULL')
    c.suppress(run.rows,first['anchor'],plan=c.RANK_PLAN)
    a.check(c.WIRE(list(run.rows.values()))==one['signal_decisions'],'ONE')
    key = second['anchor']
    original = c.suppress(run.rows,key,plan=PLAN)
    run.signal_hash = a.w.payload_hash(list(run.rows.values()))
    run.policy = one['version']+':second_omission_v1:'+PLAN
    book = run.book
    identity = a.w.payload_hash((one['run_id'],PLAN,key,run.signal_hash))
    run.book = type(book)(identity,book.policy,calendar=book.calendar)
    body = a.c.audited_report(run.drive())
    body.update(protocol=PLAN,parent=result['account'],source=SOURCE,target=key,omitted_technical_signal=original)
    saved = a.c.base.entry.store(OUTPUT/'accounts',body)
    two = c.holding.read(OUTPUT/'accounts',saved.stem)
    c.validate_signal_tape(one,two,key,plan=PLAN)
    a.check(all(one[k]==two[k]==full[k] for k in ('factors','scale','terms','minute_count','arm','mode','costs'))
            and two['run_id']==identity and not {key,first['anchor']}.intersection(a.c.rounds(two)), 'TWO')
    ex = inputs[0]
    market = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m for m in ex.minutes}
    end = next(m for m in reversed(ex.minutes) if m.active_rank1)
    details = c.reconcile(one,two,(*key[:2],c.AT(key[2])),market,end,ex.settlement[end.execution.bar.trading_day])
    return a.c.base.entry.store(OUTPUT,dict(protocol=PLAN,source=SOURCE,account=saved.stem,
                      first=first,second=second,relative_dd=a.c.equity_path(two,ex),**details))


if __name__=='__main__':
    print(study())
