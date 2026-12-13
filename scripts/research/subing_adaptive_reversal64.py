"""Run the adjacent-period pullback hypothesis independently of execution changes."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_width63 as pair
from scripts.research import subing_adaptive_upper64 as upper

PLAN = 'c70f63f00b5606926ce8c3792b833c0e84346286dc9b94c83ab96ae31ef3254b'
OUTPUT = pair.OUTPUT.parent.parent/'subing-adaptive-64/reversal'
TRIAL = pair.Trial(OUTPUT,PLAN,'pullback64','rank59_prior_30m_slope_v1',upper.PLAN,'pullback')
VETO = 'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE'
AT = pair.joint.AT


def require(ok, why):
    if not ok:
        raise ValueError('REVERSAL64_'+why)


def verify_plan():
    for tag,expected in [('reversal',PLAN),('upper',upper.PLAN)]:
        raw = (pair.grid.ROOT/f'docs/research/subing-adaptive-{tag}64.md').read_bytes()
        require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==expected,'PROTOCOL')


def witness(tape, at):
    local = tape.pair('15m',at)
    adjacent = tape.pair('30m',at,earlier=True)
    require(local and adjacent,'PRICE_CLOCK')
    a,b = adjacent
    older = tape.pair('30m',AT(a['bar_end']))
    require(older and older[1]==a and AT(b['confirmed_at'])<at and
            all(x['factor_ready'] for x in (*local,older[0],a,b)),'SLOPE_CLOCK')
    prior,current = local
    return dict(at=at,contract=tape.contract,upper_ends=[x['bar_end'] for x in (older[0],a,b)],
                sources=[x['source'] for x in (older[0],a,b,prior,current)],
                upper_known=b['confirmed_at'],prior_slope=D(a['ema'])-D(older[0]['ema']),
                veto_slope=D(b['ema'])-D(a['ema']),previous_gap=D(b['close'])-D(b['ema']),
                local_slope=D(current['ema'])-D(prior['ema']),current_gap=D(current['close'])-D(b['ema']))


def admissible(proof, decision):
    return (proof['prior_slope']<0 and proof['previous_gap']>0 and proof['current_gap']<0
            and proof['local_slope']<0 and decision['geometry']=='NEAR' and
            decision['range_reason']=='P17_RANGE_EXIT_CONFIRMED')


def opened(rows):
    return {t:r for t,r in rows.items() if r['action'].startswith('OPEN_')}


def freeze(run,waits):
    verify_plan()
    strict = pair.read(pair.original.OUTPUT,pair.original.SEALED)['rows']
    models = {k:pair.h.rank.RankTape(tape.rows['15m'],contract=k,frequency='15m')
              for k,(tape,_) in run.segments.items()}
    decisions,control,added = {},{},[]
    for (at,row),fact in zip(run.rows.items(),strict,strict=True):
        k = row['contract']
        tape,cross = run.segments[k][0],run.crosses[at]
        scale = models[k].evaluate(cross)
        require(row['scale_source']==scale['source'] and row['geometry']==scale['verdict'] and
                (k,at,row['source'])==(fact['contract'],AT(fact['at']),fact['source']),'MARKET_BINDING')
        current,prior = [upper.apply_rules(row,cross,tape=tape,scale=scale,mode=m)
                         for m in ('same_bar','pullback')]
        for action in (current,prior):
            require(all(row[key]==action[key] for key in ('at','confirmed_at','contract','source','side','higher',
                      'geometry','scale_source','range_exit','range_reason')),'FACT_DRIFT')
            if row!=action:
                require(fact['reason']==row['reason']==VETO and row['side']=='SHORT' and
                        row['action']=='DO_NOT_OPEN','BRANCH')
        if row['reason']==VETO:
            proof = witness(tape,at)
            require(proof['previous_gap']>0 and proof['veto_slope']>=0,'SIGN')
            require(admissible(proof,row)==(prior['action']=='OPEN_SHORT'),'RELEASE')
            if prior['action']=='OPEN_SHORT':
                added.append(dict(proof,scale=scale['scale'],height=scale['height'],range_exit=row['range_exit']))
        decisions[at],control[at] = prior,current
    require(opened(control)==opened(run.rows) and len(control)==1379,'SAME_BAR')
    rows = {'plain':decisions,'joint':pair.joint.filt.filtered(decisions,waits)}
    for mode,base in (('plain',run.rows),('joint',pair.joint.filt.filtered(run.rows,waits))):
        frozen = control if mode=='plain' else pair.joint.filt.filtered(control,waits)
        require(all(rows[mode][t]==r for t,r in opened(base).items()) and
                opened(frozen)==opened(base),'CONTROL')
    digest = pair.store(OUTPUT,dict(protocol=PLAN,model=upper.PLAN,scale=run.scale_hash,original=pair.original.SEALED,
                   changed_control=Counter(row['action'] for t,row in control.items() if row!=run.rows[t]),
                   control_hash=pair.w.payload_hash(list(control.values())),additions=added,
                   rows={name:list(x.values()) for name,x in rows.items()})).stem
    return rows,run.scale_hash,digest


MARKET = '760915b9d8e36ba81011d5da5ce78565447ca7f3ba5d886b0d3f9b78b5254fb9'


def verify_market(context):
    prepared,_,_,previous,_,scale,proof = context
    technical = pair.read(upper.OUTPUT,MARKET)
    sealed = pair.read(OUTPUT,proof)
    require(technical['protocol']==upper.PLAN and technical['policy']==upper.POLICY and
            technical['snapshot']==prepared[0].sources and technical['archives']==pair.original.validation.PHYSICAL,
            'MARKET')
    require(sealed['control_hash']==technical['signals']['same_bar'] and
            [x['pullback'] for x in technical['rows']]==sealed['rows']['plain'] and
            technical['signals']['pullback']==pair.w.payload_hash(sealed['rows']['plain']),'INDEPENDENT')
    base = [x['baseline'] for x in technical['rows']]
    require(all(previous['plain',t][1]['signal_decisions']==base for t in pair.COSTS)
            and all(account['scale']==scale for _,account in previous.values()),'UNCHANGED_RANK')
    require(technical['summary']['veto_nonpositive_same_slope']==0 and
            set(sealed['changed_control'])=={'OBSERVE'},'SIGN_OR_CONTROL')
    new = {(x['contract'],x['at']) for x in sealed['additions']}
    require(len(new)==len(sealed['additions']) and new,'NO_ADDITIONS')
    return new


def audit(context,ids):
    new = verify_market(context)
    comparisons = pair.audit_pairs(context,ids,TRIAL)
    for label,cell in comparisons.items():
        delta = cell['changes']
        direct = [row for row in delta['paths'] if row['before']=='NO_SIGNAL']
        require(all(x['key'][1]=='SHORT' for x in direct) and
                {(x['key'][0],x['key'][2].isoformat()) for x in direct}<=new,'UNREGISTERED')
        require(label.startswith('joint_') or len(direct)==len(new),'PLAIN_ADDITIONS')
        nonzero = [x['delta'] for x in direct if x['kind']=='DIRECT']
        cell['direct_without_best'] = sum(nonzero)-max(nonzero) if nonzero else None
        cell['indirect_states'] = Counter((r['before']+' → '+r['after']) for r in delta['paths']
                                          if r['kind'] in ('LOST','UNLOCKED','CHANGED'))
    return pair.store(OUTPUT,dict(protocol=PLAN,market=MARKET,source=pair.PARENT,
                      proof=context[-1],results=comparisons,original_score=None))


def study(ids=None):
    context = pair.setup(freeze)
    if ids is None:
        verify_market(context)
        ids = pair.run_accounts(context,trial=TRIAL)
    return audit(context,ids)


if __name__=='__main__':
    print(study())
