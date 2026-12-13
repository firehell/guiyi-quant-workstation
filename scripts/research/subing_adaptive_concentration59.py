"""Ex-post continuous reruns suppressing only each original-cost closed winner."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_continuous56 as continuous
from scripts.research import subing_adaptive_cost52 as cost52
from scripts.research import subing_adaptive_distance57 as distance
from scripts.research import subing_adaptive_holding53 as holding
from scripts.research import subing_adaptive_retry58 as retry

ROOT = continuous.w.f.ROOT
OUTPUT = ROOT/'output/subing-adaptive-59/concentration'
PLAN = 'a79426dc992112c1bba083f73173990366a3a96199c745e1ce1d6762b2f4b200'
BASE = '212cd7ca537afd5a74a10f9118878b61334d280c8b5c68b20270438988d44fb4'
CANDIDATE = '32f08b7342508fa4a820a56c990247e803c2185cdc5253350436bf2d668b12bb'
RANK_SOURCE = 'dbbcaa7bbb33b0d85d2925fd1753c32b088ade038eab8ab1cd672629dacbc11a'
RANK_PLAN = '3d37f3498c15972efe12b5514f66aee52b6a23bcf8dd331448012a277bcb47b2'
RANK_TARGET = ('JM2501','LONG','2024-09-26T06:00:00+00:00')
VERSION = 'ex_post_one_closed_winner_omitted_59_v1'
COSTS = tuple(cost52.PROFILES)
ARMS = ('ref','distance')
AT = continuous.AT
WIRE = continuous.short._wire
ZERO = D(0)


def require(ok, reason):
    if not ok:
        raise ValueError('CONCENTRATION59_' + reason)


def protocol():
    raw = (ROOT/'docs/research/subing-adaptive-concentration59.md').read_bytes()
    fixed, title, _ = raw.partition('\n## 结果\n'.encode())
    require(title and sha256(fixed).hexdigest()==PLAN,'PLAN')
    control = holding.read(continuous.OUTPUT,BASE)
    candidate = holding.read(distance.OUTPUT,CANDIDATE)
    require((control['protocol'],control['version'],candidate['protocol'],candidate['source']) ==
            (continuous.PLAN,continuous.VERSION,distance.PLAN,BASE), 'SOURCE')
    first = {r['cost']:r['account'] for r in control['groups'] if (r['arm'],r['mode'])==('Q','short')}
    second = {r['cost']:r['account'] for r in candidate['results'] if r['arm']=='Q'}
    require(set(first)==set(second)==set(COSTS) and len(set(first.values())|set(second.values()))==6,'SCOPE')
    result = {}
    for arm, directory, ids in (('ref',continuous.OUTPUT,first),('distance',distance.OUTPUT,second)):
        result[arm] = {}
        for cost,digest in ids.items():
            report = holding.read(directory/'accounts',digest)
            require((report['arm'],report['mode'],report['costs'],report['protocol']) ==
                    ('Q','short',cost,continuous.PLAN if arm=='ref' else distance.PLAN), 'ACCOUNT')
            if arm=='distance':
                require(report['parent']==first[cost],'PAIRED_REFERENCE')
            result[arm][cost] = digest,report
    return result


def biggest_closed(rounds):
    best = min((pat for pat in rounds if pat.closed is not None),default=None,
               key=lambda pat:(-D(pat.closed['net']),AT(pat.signal_at),pat.contract,pat.side))
    require(best is not None and D(best.closed['net'])>0,'NO_CLOSED_WINNER')
    legs = best.opening,*best.exits
    net = sum((D(leg['gross'])-D(leg['fee']) for leg in legs),ZERO)
    require(sum(leg['quantity'] for leg in best.exits)==best.opening['quantity']
            and net==D(best.closed['net']), 'CLOSED_WINNER')
    return dict(anchor=(best.contract,best.side,best.signal_at),
                net=net, gross=sum(D(v['gross']) for v in legs), fee=sum(D(v['fee']) for v in legs),legs=legs)


def apply_distance(run, minutes, parent):
    gates = []
    for at,row in run.rows.items():
        if row['action'].startswith('OPEN_'):
            _, candle = run.segments[row['contract']][0].pair('15m',at)
            gate = distance.examine(row,candle,minutes[at])
            gates.append(gate)
            if not gate['allowed']:
                run.rows[at] = dict(row,action='WAIT_DISTANCE57',reason=distance.VERSION,
                                    evidence=continuous.w.payload_hash((distance.PLAN,gate)))
    require(WIRE(gates)==parent['gates'],'DISTANCE_RECEIPTS')
    return continuous.w.payload_hash(list(run.rows.values()))


def native_before_omission(prepared, arm, cost, parent):
    run = continuous.Replay(prepared,'Q','short',cost)
    identity, signal, policy = run.book.run_id, run.signal_hash, run.policy
    if arm=='distance':
        minutes = {m.execution.bar.bar_end:m for m in prepared[0].minutes if m.active_rank1}
        signal = apply_distance(run,minutes,parent)
        policy += ':'+distance.VERSION+':'+distance.PLAN
        identity = continuous.w.payload_hash((identity,distance.PLAN,signal))
    require((identity,signal,policy)==(parent['run_id'],parent['signals'],parent['version']) and
            WIRE(list(run.rows.values()))==parent['signal_decisions'],'FROZEN_DECISIONS')
    return run


def suppress(rows, key, *, plan=PLAN):
    contract,side,signal = key
    at = AT(signal)
    original = rows[at]
    require((original['contract'],original['side'],original['action'])==(contract,side,'OPEN_'+side),'EXACT_SIGNAL')
    rows[at] = dict(original,action='WAIT_EX_POST59',reason=VERSION,
                    evidence=continuous.w.payload_hash((plan,key,original['evidence'])))
    return original


def validate_signal_tape(parent, new, target, *, plan=PLAN, require_open=True):
    old_rows = parent['signal_decisions']
    matches = [(i, row) for i, row in enumerate(old_rows)
               if (row['contract'],row['side'],row['at']) == target]
    require(len(matches)==1,'ONE_SIGNAL')
    index, original = matches[0]
    expected = list(old_rows)
    if original['action'].startswith('OPEN_'):
        at = AT(target[2])
        row = {at:original}
        suppress(row,target,plan=plan)
        expected[index] = row[at]
    else:
        require(not require_open,'EXACT_SIGNAL')
    require(new['omitted_technical_signal']==original and new['signal_decisions']==expected and
            new['signals']==continuous.w.payload_hash(expected),'ONE_SIGNAL')


def rerun(prepared, arm, cost, digest, parent, target):
    run = native_before_omission(prepared,arm,cost,parent)
    removed = suppress(run.rows,target)
    run.signal_hash = continuous.w.payload_hash(list(run.rows.values()))
    run.policy = parent['version']+':'+VERSION+':'+PLAN
    old = run.book
    run.book = type(old)(continuous.w.payload_hash((parent['run_id'],PLAN,target,run.signal_hash)),
                         old.policy,calendar=old.calendar)
    body = continuous.audited_report(run.drive())
    body.update(protocol=PLAN,parent=digest,source=BASE if arm=='ref' else CANDIDATE,
                concentration_arm=arm,target=target,omitted_technical_signal=removed)
    return continuous.base.entry.store(OUTPUT/'accounts',body).stem


def prior(account, key, cutoff):
    fields = {'fills':'fill_at','order_events':'at','attempts':'known_at','daily':'at','switches':'at'}
    if key in fields:
        return [r for r in account[key] if AT(r[fields[key]])<cutoff]
    if key=='management':
        return [r for r in account[key] if AT(r['at'])+continuous.base.p9.TICK<cutoff]
    if key=='recoveries':
        return [r for r in account['projections']['recoveries'] if AT(r['evidence']['known_at'])<cutoff]
    if key=='day_loss_triggers':
        return [r for r in account['projections']['day_loss_triggers'] if AT(r[1])<cutoff]
    raise ValueError('CONCENTRATION59_PREFIX_KIND')


def reconcile(old, new, key, market, end, settlement):
    before,after = (cost52.trace(run,market,end,settlement) for run in (old,new))
    check = continuous.short.neutral
    target_at = key[2]+continuous.base.p9.TICK
    for label in ('fills','order_events','attempts','daily','management','switches','recoveries','day_loss_triggers'):
        require(check(prior(old,label,target_at),old['run_id']) ==
                check(prior(new,label,target_at),new['run_id']),'PREFIX_'+label.upper())
    require(key not in after[0] and key not in after[1], 'TARGET_NOT_REMOVED')
    changes = continuous.compare_paths([old],new)
    decomposition = defaultdict(lambda: defaultdict(lambda: ZERO))
    for item in changes:
        anchor = item['contract'],item['side'],AT(item['signal'])
        b,s = before[0].get(anchor,cost52.Episode()),after[0].get(anchor,cost52.Episode())
        cash, floating, marked = s.realized-b.realized,s.settled-b.settled,s.marked-b.marked
        label = 'TARGET' if anchor==key else item['kind']
        item.update(reason=label, cash_delta=cash, daily_floating_delta=floating, close_floating_delta=marked)
        group = decomposition[label]
        group['cash'] += cash
        group['settlement'] += cash+floating
        group['close'] += cash+marked
    base,candidate = (continuous.w.inspect(run,end) for run in (old,new))
    net,cash,close = (candidate[k]-base[k] for k in ('net','realized','close'))
    require((sum(v['settlement'] for v in decomposition.values()),sum(v['cash'] for v in decomposition.values()),
             sum(v['close'] for v in decomposition.values()))==(net,cash,close),'ACCOUNT_BRIDGE')
    selected = before[0].get(key,cost52.Episode())
    standalone = selected.realized+selected.settled
    direct = decomposition.get('TARGET',{})
    require(direct.get('settlement',ZERO)==-standalone,'TARGET_BRIDGE')
    comparison = D(old['settled_net'])-standalone
    deltas = {}
    for label in ('P7','OCCUPIED'):
        def matched(rows):
            return {k:v['status'] for k,v in rows.items() if
                    (v['status'].startswith('P7') if label=='P7' else v['status']=='SAME_CLOCK_CHANGE_OR_OCCUPIED')}
        b,s = (matched(report[1]) for report in (before,after))
        deltas[label] = dict(removed=sorted(b.keys()-s.keys()), gained=sorted(s.keys()-b.keys()),
                             changed=sorted(k for k in b.keys()&s.keys() if b[k]!=s[k]))
    def recoveries(run):
        return {(v['evidence']['contract'],v['evidence']['known_at'],v['allowed'])
                for v in run['projections']['recoveries']}
    recovery_base,recovery_new = (recoveries(run) for run in (old,new))
    selected_attempt = before[1].get(key)
    selected_events = () if selected_attempt is None else before[2].get(selected_attempt.get('request_id'),())
    return dict(original=base,without=candidate,selected_realized=selected.realized,
                selected_floating=selected.settled,selected_close_floating=selected.marked,
                selected_attempt=selected_attempt,selected_events=selected_events,
                subtraction_net=comparison,replay_net=candidate['net'],difference_from_subtraction=candidate['net']-comparison,
                realized_difference=cash, settled_difference=net, close_difference=close,
                after_omission_by_path=decomposition,change_counts=Counter(v['reason'] for v in changes),
                gate_changes=deltas,recovery_changes=dict(removed=sorted(recovery_base-recovery_new),
                                                         gained=sorted(recovery_new-recovery_base)), paths=changes)


def analyze(prepared, parents, ids, targets):
    execution = prepared[0]
    market = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m for m in execution.minutes}
    end = next(m for m in reversed(execution.minutes) if m.active_rank1)
    settlement = execution.settlement[end.execution.bar.trading_day]
    result = {}
    for arm in ARMS:
        result[arm] = {}
        target = targets[arm]['anchor']
        for cost in COSTS:
            parent_id,parent = parents[arm][cost]
            new = holding.read(OUTPUT/'accounts',ids[arm,cost])
            require((new['protocol'],new['parent'],new['concentration_arm'],new['target'])==(PLAN,parent_id,arm,list(target))
                    and all(parent[k]==new[k] for k in ('terms','factors','scale','minute_count','mode','costs')) and
                    new['run_id']==continuous.w.payload_hash((parent['run_id'],PLAN,target,new['signals'])) and
                    [(d['day'],d['settlement']) for d in parent['daily']]==[(d['day'],d['settlement']) for d in new['daily']],
                    'PAIR')
            require(len(parent['signal_decisions'])==806,'INTERSECTION_COUNT')
            validate_signal_tape(parent,new,target)
            result[arm][cost] = dict(parent=parent_id,candidate=ids[arm,cost],
                    relative_drawdown=continuous.equity_path(new,execution),
                    **reconcile(parent,new,(target[0],target[1],AT(target[2])),market,end,settlement))
    return continuous.base.entry.store(OUTPUT,dict(protocol=PLAN,base=BASE,candidate=CANDIDATE,targets=targets,results=result))


def study():
    parents = protocol()
    targets = {arm:biggest_closed(holding.Ledger(parents[arm]['base'][1]).rounds.values()) for arm in ARMS}
    prepared = continuous.prepare()
    ids = {}
    for cost in COSTS:
        for arm in ARMS:
            digest,parent = parents[arm][cost]
            ids[arm,cost] = rerun(prepared,arm,cost,digest,parent,targets[arm]['anchor'])
            print(arm,cost,ids[arm,cost],flush=True)
    return analyze(prepared,parents,ids,targets)


def rank_study():
    from scripts.research import subing_adaptive_account59 as account59

    raw = (ROOT/'docs/research/subing-adaptive-concentration59.md').read_bytes()
    _, marker, appendix = raw.partition('\n## 追加问题\n'.encode())
    stable, result, _ = appendix.partition('\n## rank59 追加结果\n'.encode())
    require(marker and result and sha256(stable).hexdigest()==RANK_PLAN,'RANK_PLAN')
    matrix = holding.read(account59.OUTPUT,RANK_SOURCE)
    require((matrix['protocol'],matrix['parent'])==(account59.PLAN,BASE),'RANK_SOURCE')
    selected, = [row for row in matrix['results'] if row['cost']=='base']
    control_id, control = protocol()['ref']['base']
    require(selected['parent']==control_id,'RANK_CONTROL')
    parent_id = selected['account']
    parent = holding.read(account59.OUTPUT/'accounts',parent_id)
    prepared = continuous.prepare()
    run = continuous.Replay(prepared,'Q','short','base')
    account59.adapt(run,control)
    require((run.signal_hash,run.scale_hash,run.book.run_id,run.policy)==
            (parent['signals'],parent['scale'],parent['run_id'],parent['version'])
            and WIRE(list(run.rows.values()))==parent['signal_decisions'], 'RANK_DECISIONS')
    target = RANK_TARGET
    row = run.rows[AT(target[2])]
    offered = row['action'].startswith('OPEN_')
    if offered:
        suppress(run.rows,target,plan=RANK_PLAN)
    run.signal_hash = continuous.w.payload_hash(list(run.rows.values()))
    run.policy += ':'+VERSION+':'+RANK_PLAN
    book = run.book
    run.book = type(book)(continuous.w.payload_hash((book.run_id,RANK_PLAN,target,run.signal_hash)),
                          book.policy,calendar=book.calendar)
    body = continuous.audited_report(run.drive())
    body.update(protocol=RANK_PLAN,parent=parent_id,source=RANK_SOURCE,target=target,omitted_technical_signal=row)
    path = continuous.base.entry.store(OUTPUT/'rank59'/'accounts',body)
    new = holding.read(OUTPUT/'rank59'/'accounts',path.stem)
    require(len(parent['signal_decisions'])==806 and all(parent[k]==new[k] for k in
            ('terms','factors','scale','minute_count','arm','mode','costs')), 'RANK_ONE_SIGNAL')
    validate_signal_tape(parent,new,target,plan=RANK_PLAN,require_open=False)
    ex = prepared[0]
    market = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m for m in ex.minutes}
    end = next(m for m in reversed(ex.minutes) if m.active_rank1)
    settlement = ex.settlement[end.execution.bar.trading_day]
    proof = reconcile(parent,new,(target[0],target[1],AT(target[2])),market,end,settlement)
    return continuous.base.entry.store(OUTPUT/'rank59',dict(protocol=RANK_PLAN,source=RANK_SOURCE,parent=parent_id,
             account=path.stem,target=target,relative_drawdown=continuous.equity_path(new,ex),**proof))


if __name__=='__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--rank59',action='store_true',help='Run the predeclared rank59 appendix only.')
    print(rank_study() if parser.parse_args().rank59 else study())
