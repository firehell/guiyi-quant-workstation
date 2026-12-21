"""Paired account paths when the local close reclaims a strictly earlier upper EMA."""
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_quote66 as quote
from scripts.research import subing_adaptive_reversal64 as prior

pair = prior.pair
PLAN = 'f09b09afa909adc34df883d61db937b3d5c056d108145c0b1f3e85972765131a'
MARKET = '88cb16b0d907d2e8fe462a0da10f10f1a21677e6d3731ae36dd47436c417d982'
OUTPUT = quote.OUTPUT.parent/'reclaim'
TRIAL = pair.Trial(OUTPUT,PLAN,'reclaim66',quote.POLICY,quote.PLAN,'local')


def require(ok,why):
    if not ok:
        raise ValueError('RECLAIM66_'+why)


def eligible(old,witness):
    return (old['side']=='SHORT' and old['reason']==prior.VETO and old['action']=='DO_NOT_OPEN'
            and old['geometry']=='NEAR' and witness['local_slope']<0 and
            witness['previous_gap']>0>witness['current_gap'] and
            old['range_reason']=='P17_RANGE_EXIT_CONFIRMED')


def freeze(run,waits):
    quote._check_plan()
    raw = (quote.ROOT/'docs/research/subing-adaptive-reclaim66.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    witness = pair.read(quote.OUTPUT,MARKET)
    require((witness['protocol'],witness['policy'],witness['scale_hash'],witness['source64'])==
            (quote.PLAN,quote.POLICY,run.scale_hash,prior.MARKET),'SOURCE')
    tapes = {k:quote.rank.RankTape(t.rows['15m'],contract=k,frequency='15m') for k,(t,_) in run.segments.items()}
    decisions,added = {},[]
    for (at,old),reference in zip(run.rows.items(),witness['rows'],strict=True):
        k,cross = old['contract'],run.crosses[at]
        tape = run.segments[k][0]
        new = quote.apply_rules(old,cross,tape=tape,scale=tapes[k].evaluate(cross))
        require(pair.wire(old)==reference['baseline'] and pair.wire(new)==reference['technical'],'DECISION')
        if old['reason']==prior.VETO:
            data = prior.witness(tape,at)
            require((new['action']=='OPEN_SHORT')==eligible(old,data),'UPPER')
            was = prior.admissible(data,old)
            require(was==(reference['pullback']=='OPEN_SHORT') and
                    (not was or new['action']=='OPEN_SHORT'),'SLOPE')
            if new['action']=='OPEN_SHORT':
                added.append(dict(data,also64=was))
        else:
            require(old==new,'SCOPE')
        decisions[at] = new
    rows = dict(plain=decisions,joint=pair.joint.filt.filtered(decisions,waits))
    for mode,base in (('plain',run.rows),('joint',pair.joint.filt.filtered(run.rows,waits))):
        require(all(rows[mode][t]==r for t,r in prior.opened(base).items()),'NESTING')
    require(pair.w.payload_hash(list(decisions.values()))==witness['signal_hash'],'SIGNALS')
    proof = pair.store(OUTPUT,dict(protocol=PLAN,source=MARKET,scale=run.scale_hash,additions=added,
                                   rows={k:list(v.values()) for k,v in rows.items()})).stem
    return rows,run.scale_hash,proof


def attribution(added,changes,mode):
    groups = {(x['contract'],'SHORT',x['at']):x['also64'] for x in added}
    direct = {tuple(pair.wire(x['key'])):x for x in changes['paths'] if x['before']=='NO_SIGNAL'}
    require(len(direct)==changes['added'] and direct.keys()<=groups.keys() and
            (mode=='joint' or direct.keys()==groups.keys()),'ADDITIONS')
    def totals(was):
        rows = [v for k,v in direct.items() if groups[k]==was]
        return dict(requests=len(rows),filled=sum(x['after']=='FILLED' for x in rows),
                    net=sum((x['delta'] for x in rows),D(0)))
    result = dict(overlap=totals(True),increment=totals(False))
    require(sum(x['net'] for x in result.values())==changes['direct'],'DIRECT')
    return result


def study(ids=None):
    context = pair.setup(freeze)
    witness = pair.read(quote.OUTPUT,MARKET)
    require(witness['snapshot']==context[0][0].sources and witness['archives']==pair.original.validation.PHYSICAL,
            'SNAPSHOT')
    if ids is None:
        ids = pair.run_accounts(context,trial=TRIAL)
    results = pair.audit_pairs(context,ids,TRIAL)
    sealed = pair.read(OUTPUT,context[-1])
    for name,value in results.items():
        value['breakdown'] = attribution(sealed['additions'],value['changes'],name.split('_')[0])
    return pair.store(OUTPUT,dict(protocol=PLAN,proof=context[-1],market=MARKET,
                                  source=pair.PARENT,results=results,original_score=None))


if __name__=='__main__':
    print(study())
