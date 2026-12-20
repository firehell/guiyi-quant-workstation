"""Independently audit the JM opening-box reentry controls and their native books."""
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256
from itertools import groupby

from app.market_data.aggregation import expected_intraday_ends
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import MinuteBatch, ResearchPolicy
from scripts.research import subing_adaptive_clock77 as clock
from scripts.research import subing_adaptive_cohort74 as cohort
from scripts.research import subing_adaptive_impact69 as impact
from scripts.research import subing_adaptive_overlap76 as overlap
from scripts.research import subing_adaptive_verify79 as holding
from scripts.research import subing_adaptive_verify80 as verified
from scripts.research import subing_original_chain71 as chain

PLAN = '66174f3c8aa6676b254f79959359d0f6d8b2781821958eb7cface27886537204'
ROOT, AT, TICK = chain.ROOT, overlap.AT, chain.base.p9.TICK
OUTPUT = ROOT/'output/subing-adaptive-81/verify'
KEY_FIELDS = ('contract','side','at')
ARMS = ('all','shrink')
ZERO = D(0)


def require(ok,why):
    if not ok:
        raise ValueError('VERIFY81_'+why)


def in_box(close, low, high):
    return low<=close<=high


def reentry(prefix):
    """Use only the supplied completed prefix, with the first 15m line creating the box."""
    anchor,*following = prefix
    low,high = anchor['low'],anchor['high']
    outside = [i for i,p in enumerate(following) if not in_box(p['close'],low,high)]
    if not outside or not in_box(prefix[-1]['close'],low,high):
        return None
    first,last = following[outside[0]],following[outside[-1]]
    returned = following[outside[-1]+1]
    return dict(opening=anchor,first_out=first,last_out=last,last_return=returned,current=prefix[-1],
                previous=prefix[-2],on_edge=prefix[-1]['close'] in (low,high))


def points_from_minutes(rows, sessions):
    """Reconstruct OHLCV from rank1 minute facts on the physical session grid."""
    minute_ends = expected_intraday_ends(sessions,'1m')
    require(tuple(m.execution.bar.bar_end for m in rows)==tuple(minute_ends),'MINUTE_CLOCKS')
    fifteen = expected_intraday_ends(sessions,'15m')
    points,start = {},0
    for end in fifteen:
        stop = bisect_right(minute_ends,end,start)
        bars = tuple(row.execution.bar for row in rows[start:stop])
        require(bars and bars[-1].bar_end==end and (start>0 or len(bars)==15)
                and all(p.session_open_at==bars[0].session_open_at for p in bars),'BUCKET')
        points[end] = dict(at=end, known=end+TICK, open=bars[0].open, close=bars[-1].close,
                           high=max(b.high for b in bars),low=min(b.low for b in bars),
                           volume=sum(b.volume for b in bars),last_source=bars[-1].source_identity)
        start = stop
    require(start==len(rows),'BUCKET_COVERAGE')
    return points


def market_inputs(prepared, frozen):
    execution, physical, _ = prepared
    scope = overlap.scope
    require(payload_hash({k:t.identity for k,t in physical.items()})==scope.PHYSICAL,'MARKET_ID')
    expected = scope._coverage(prepared)
    minutes = defaultdict(list)
    for r in execution.minutes:
        bar = r.execution.bar
        if r.active_rank1:
            require(execution.rank1_by_day[bar.trading_day]==bar.physical_contract,'RANK1')
            minutes[bar.trading_day].append(r)
    sessions = {(i.contract,i.sessions[0].trading_day):i.sessions for i in execution.calendar}
    endpoints, days = set(),{}
    for contract,tape in physical.items():
        scope._rows(tape,contract,expected)
        endpoints.update((contract,at,side) for at,_,side in scope._targets(tape))
        for day,key in execution.rank1_by_day.items():
            if key==contract:
                days[contract,str(day)] = points_from_minutes(minutes[day],sessions[contract,day])
    rows = {(r['contract'],AT(r['at']),r['side']):r for r in frozen}
    require(rows.keys()==endpoints and len(rows)==1379 and len(days)==783,'CROSS_SCOPE')
    signals, targets = {},{}
    completed = 0
    for contract,archive in physical.items():
        tape = overlap.ENTRY.Tape(archive.item)
        for day, raw in tape.days.items():
            points = days[contract,day]
            require(list(points)==[AT(r['bar_end']) for r in raw],'15M_CLOCKS')
            completed += len(points)
            for r,p in zip(raw,points.values(),strict=True):
                require(p['known']==AT(r['confirmed_at']) and all(p[k]==D(r[k]) for k in (
                    'open','high','low','close','volume')),'15M_PRICE_VOLUME')
                p['canonical_source'] = r['source']
        for cross in archive.item['crossings']['15m']:
            at = AT(cross['bar_end'])
            side = cross['direction']
            baseline = rows[contract,at,side]
            key = contract,side,at
            signals[key] = baseline
            if not baseline['action'].startswith('OPEN_'):
                continue
            day = cross['trading_day']
            points = days[contract,day]
            require([cross[k] for k in ('source','confirmed_at')]==
                    [baseline[k] for k in ('source','confirmed_at')] and
                    D(cross['close'])==points[at]['close'],'MARKET_SIGNAL_JOIN')
            ends = list(points)
            prefix = [points[e] for e in ends[:bisect_right(ends,at)]]
            evidence = reentry(prefix)
            if evidence is None:
                continue
            require(baseline['range_reason']==overlap.short30.P17 and
                    AT(baseline['range_exit'])==evidence['first_out']['at'] and
                    evidence['first_out']['at']<evidence['last_return']['at']<=at and
                    evidence['previous']['known']<at<=evidence['current']['known'],'REENTRY_CLOCK')
            targets[key] = dict(evidence,contract=contract,side=side,at=at,day=day,source=baseline['source'],
                                shrinking=evidence['current']['volume']<evidence['previous']['volume'])
    require(completed==17841 and sum(x['action'].startswith('OPEN_') for x in signals.values())==341 and
            len(targets)==132 and Counter(k[1] for k in targets)=={'LONG':81,'SHORT':51} and
            sum(x['on_edge'] for x in targets.values())==6 and sum(x['shrinking'] for x in targets.values())==49,
            'MARKET_COUNTS')
    return signals,targets


def candidate_audit(control, targets, candidate, arm, policy):
    require(arm in ARMS,'ARM')
    rows = {(r['contract'],r['side'],AT(r['at'])):r for r in candidate}
    require(rows.keys()==control.keys() and len(candidate)==len(rows) and
            list(rows)==sorted(rows,key=lambda k:k[2]),'CANDIDATE_SCOPE')
    removed = {k for k,v in targets.items() if arm=='all' or v['shrinking']}
    allowed = {'action','reason','evidence'}
    for key,row in rows.items():
        orig = control[key]
        if key not in removed:
            require(row==orig,'UNRELATED_CHANGE')
        else:
            proof = targets[key]
            anchor, now, prev = proof['opening'],proof['current'],proof['previous']
            value,lo,hi = now['close'],anchor['low'],anchor['high']
            area = ('BOTH_EDGES' if lo==hi else 'LOWER_EDGE' if value==lo else
                    'UPPER_EDGE' if value==hi else 'INTERIOR')
            first = proof['first_out']
            info = dict(contract=key[0],side=key[1],at=key[2],source=now['canonical_source'],
                        prior=prev['canonical_source'],first=first['known'],last_return=proof['last_return']['known'],
                        area=area,exit_side='BELOW' if first['close']<lo else 'ABOVE',
                        quantity=now['volume'],previous=prev['volume'],
                        group='shrink' if proof['shrinking'] else 'retained')
            require(row['action']=='OBSERVE' and row['reason']=='REENTRY81_'+arm.upper() and
                    row['evidence']==payload_hash((orig['evidence'],policy,info)) and
                    {k:v for k,v in row.items() if k not in allowed}==
                    {k:v for k,v in orig.items() if k not in allowed},'FILTERED_ROW')
    return removed


def restore_native(report, execution, ticks):
    """Replay frozen offsets into the original P9 account, without regeneration of signals."""
    native = chain.base.p9.Account(report['run_id'],ResearchPolicy(('jm',),slippage_ticks=ticks),calendar=execution.calendar)
    return restore_account(report,execution,native,expected_ticks=(ticks,ticks))


def restore_account(report, execution, native, *, expected_ticks=None):
    """Read journal records into a fresh research account with its exact execution policy."""
    require(native.run_id==report['run_id'] and not native.tape,'FRESH_ACCOUNT')
    policy = native.policy
    entry = report.get('entry_ticks',report.get('slippage_ticks'))
    declared = (entry,report.get('exit_ticks',entry)) if entry is not None else expected_ticks
    actual = policy.slippage_ticks,getattr(policy,'exit_ticks',policy.slippage_ticks)
    require(declared==actual and (expected_ticks is None or expected_ticks==actual) and
            report.get('slippage_ticks',entry)==entry and
            D(report.get('fee_factor',1))==policy.fee_factor==1,'RESTORE_COST')
    journal = chain.base.journal
    records = iter(report['ledger_commands'])
    command = next(records,None)
    cursor = 0
    for _,group in groupby(execution.minutes,key=lambda r:r.execution.bar.bar_end):
        batch = tuple(group)
        native.apply(MinuteBatch(batch))
        cursor += len(batch)
        while command is not None and command['after']==cursor:
            native.apply(journal._command(command['command']))
            command = next(records,None)
        require(command is None or command['after']>cursor,'RESTORE_OFFSET')
    require(command is None and cursor==report['minute_count'] and
            journal.projection(native)==report['projections'] and
            _wire([asdict(x) for x in native.fills])==report['fills'] and
            _wire([asdict(x) for x in native.order_events])==report['order_events'],'RESTORED_ACCOUNT')
    last = next(m.execution for m in reversed(execution.minutes) if m.active_rank1)
    bar = last.bar
    close = report['daily'][-1]
    settlement = execution.settlement[bar.trading_day]
    require(set(native.positions)<={bar.physical_contract} and D(close['settlement'])==settlement and
            close['day']==str(bar.trading_day) and AT(close['at'])==bar.bar_end,'RESTORE_MARK')
    quantity = sum(p.quantity for p in native.positions.values())
    pending = len(native.pending_opens)+len(native.pending_exits)
    equity = native.cash+sum(chain.base.current_gross(p,settlement,last.facts.multiplier)
                             for p in native.positions.values())
    require(native.cash==D(close['cash']) and D(close['equity'])==equity and
            quantity==close['open_quantity']==report['ending_lots'] and pending==report['pending_orders'],
            'RESTORE_TERMINAL')
    return dict(minutes=cursor,commands=len(report['ledger_commands']),fills=len(native.fills),
                equity=equity,quantity=quantity,pending=pending)


def book_for(report, prepared, ticks, market, risk_market):
    require(report['terms']==prepared[0].sources['snapshot'] and
            D(report['fee_factor'])==1 and report['slippage_ticks']==ticks and not report['withheld'] and
            report['signals']==payload_hash(report['signal_decisions']),'ACCOUNT_BINDING')
    book = verified.make_book(report,ticks,market)
    physical = {AT(r['at']):r for r in report['signal_decisions']}
    clock.check_basis(report,prepared[1],market,physical,{},ticks)
    risk = chain.pause.audit(report,risk_market,coords=(ticks,ticks))
    managed = holding.check_management(prepared,book,market)
    require(len(risk['reviews'])==len(book['risk']['recoveries']) and
            len(risk['halts'])==len(book['risk']['halts']),'P7_PARITY')
    return dict(book,risk_proof=risk,managed=managed,restored=restore_native(report,prepared[0],ticks))


def quantity_difference(before, after):
    """Find the first actual lot-count divergence, including one-side-only minutes."""
    grouped = []
    for report in (before,after):
        buf = defaultdict(list)
        for leg in report['fills']:
            buf[AT(leg['fill_at'])].append(leg)
        grouped.append(buf)
    state = [0,0]
    for at in sorted(grouped[0].keys()|grouped[1].keys()):
        current = [g.get(at,()) for g in grouped]
        for i,legs in enumerate(current):
            state[i] += sum(r['quantity'] if r['action']=='OPEN' else -r['quantity'] for r in legs)
        require(min(state)>=0,'QUANTITY_PROJECTION')
        if state[0]!=state[1]:
            return dict(at=at,before=state[0],after=state[1],legs=current)
    return None


def halt_context(book, at):
    risk = book['risk']
    visible = [h for h in risk['halts'] if h['at']<=at]
    nearby = [x for x in risk['recoveries'] if AT(x['evidence']['known_at'])<=at]
    closed = sorted((dict(anchor=k,at=AT(r.legs[-1]['fill_at']),net=r.realized)
                     for k,r in book['rounds'].items() if r.path.closed and AT(r.legs[-1]['fill_at'])<=at),
                    key=lambda row:row['at'])[-3:]
    return dict(halt=visible[-1] if visible else None,recovery=nearby[-1] if nearby else None,last_closed=closed)


def actual_pause_difference(before, after):
    """Distinguish a changed streak counter from a changed pause that can block openings."""
    timelines = []
    for book in (before,after):
        changes = {r['at']:r['day'] for r in book['risk']['halts']}
        changes.update({AT(r['evidence']['known_at']):None for r in book['risk']['recoveries'] if r['allowed']})
        timelines.append(changes)
    active = [None,None]
    for at in sorted(timelines[0].keys()|timelines[1].keys()):
        active = [changes.get(at,old) for old,changes in zip(active,timelines,strict=True)]
        if active[0]==active[1]:
            continue
        left,right = (halt_context(b,at) for b in (before,after))
        dropped = before if active[0] is not None else after
        other = after if active[0] is not None else before
        history = left if dropped is before else right
        antecedents = []
        for loss in history['halt']['losses']:
            key = loss['contract'],loss['side'],AT(loss['signal'])
            opposite = other['rounds'].get(key)
            opened = dropped['rounds'].get(key)
            require(opened is not None and opened.realized==loss['net']<0,'PAUSE_LOSS_OWNER')
            antecedents.append(dict(anchor=key,paused_closed=loss['at'],paused_net=loss['net'],
                opposite_net_at_clock=opposite.realized if opposite and opposite.path.closed and
                     AT(opposite.legs[-1]['fill_at'])<=at else None,
                opposite_open_at=opposite.legs[0]['fill_at'] if opposite and AT(opposite.legs[0]['fill_at'])<=at else None))
        require(len(antecedents)==3,'PAUSE_ANTECEDENTS')
        return dict(at=at,before=left,after=right,active=active,antecedents=antecedents)
    return None


def explain_block(book,key,clock,reason):
    if reason==chain.pause.STREAK:
        proof = book['risk']['blocked'].get(key)
        require(proof is not None,'STREAK_BLOCK_WITNESS')
        return dict(block=proof,history=halt_context(book,proof['known_at']))
    if reason==chain.pause.OCCUPIED:
        require(clock['inventory'] or clock['pending'] or clock['events'] or clock['fills'],'OCCUPIED_WITNESS')
        return clock
    return None


def comparison(before, after, removed, market):
    """Bridge complete round changes while keeping observed blockers and first divergences."""
    old,new = before['report'],after['report']
    keys = before['snapshot'][0].keys()
    require(after['snapshot'][0].keys()==keys-removed and removed<=keys,'ATTEMPT_SET')
    old_state,new_state = (verified.same_clock(book,keys) for book in (before,after))
    grouped, rows = defaultdict(lambda:dict(count=0,net=ZERO,cash=ZERO,settlement_mark=ZERO)),[]
    economic=cohort.exits.legs.frag
    for k in sorted(keys,key=lambda x:x[2]):
        a,b = (obj['rounds'].get(k) for obj in (before,after))
        p = cohort.request_at(before,k,market)
        q = cohort.request_at(after,k,market) if k not in removed else None
        low,high = cohort.actual_result(p),cohort.actual_result(q) if q is not None else 'FILTERED'
        changed = (bool(a)!=bool(b) or (a and b and a.shape!=b.shape))
        group = ('REMOVED_FILLED' if a else 'REMOVED_UNFILLED') if k in removed else (
            'ADDED:' + low if not a and b else 'LOST:' + high if a and not b else
            'CHANGED_COMMON' if changed else 'UNCHANGED_PATH')
        d = economic.difference(economic.economics(a),economic.economics(b))
        row = dict(anchor=k,group=group,prior=low,current=high,**d)
        total = grouped[group]
        total['count'] += 1
        for field in ('net','cash','settlement_mark'):
            total[field] += d[field]
        if changed or low!=high:
            row.update(before=p,after=q,legs_before=a.legs if a else (),legs_after=b.legs if b else (),
                       prior_gate=explain_block(before,k,old_state[k[2]],low),
                       current_gate=explain_block(after,k,new_state[k[2]],high))
        rows.append(row)
    net,cash = D(new['settled_net'])-D(old['settled_net']),D(new['daily'][-1]['cash'])-D(old['daily'][-1]['cash'])
    require((sum(v['net'] for v in grouped.values()),sum(v['cash'] for v in grouped.values()),
             sum(v['settlement_mark'] for v in grouped.values()))==(net,cash,net-cash),'NET_BRIDGE')
    reconciliation = cohort.reconciliation(before,after)
    first_fill = impact.first_fill_difference(old,new)
    first_quantity = quantity_difference(old,new)
    first_risk = reconciliation['layers']['risk']['first']
    first_pause = actual_pause_difference(before,after)
    first_removed = min(k[2] for k in removed)
    require(first_fill is not None and AT(first_fill['at'])>first_removed and
            (not first_risk or first_risk['at']>first_removed) and
            (not first_quantity or first_quantity['at']>first_removed) and
            (not first_pause or first_pause['at']>first_removed),'STRICT_BEFORE_FIRST_CHANGE')
    if first_risk:
        when = first_risk['at']
        first_risk = dict(first_risk,before_events=halt_context(before,when),after_events=halt_context(after,when))
    metrics = [chain.timing.metrics(r,market.execution,market) for r in (old,new)]
    quarters = []
    for a,b in zip(metrics[0]['quarters'],metrics[1]['quarters'],strict=True):
        require(a['end']==b['end'],'QUARTER_ID')
        quarters.append(dict(end=a['end'],delta=b['net']-a['net']))
    require(sum(q['delta'] for q in quarters)==net,'QUARTER_NET')
    return dict(net=net,cash=cash,floating=net-cash,groups=grouped,rows=rows,metrics=metrics,quarters=quarters,
                first_removed=first_removed,first_fill=first_fill,first_quantity=first_quantity,first_risk=first_risk,
                first_pause=first_pause,
                reconciliation=reconciliation)


def study(prepared=None):
    from scripts.research import subing_adaptive_reentry81 as main

    proto = (ROOT/'docs/research/subing-adaptive-verify81.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    require(sha256(proto).hexdigest()==PLAN,'PLAN')
    prepared = prepared or chain.h.prepare(market_only=True)
    base = {t:chain.read(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,t]) for t in (1,2)}
    for t,r in base.items():
        chain.verify(chain.PROBE,t,r)
    require(base[1]['signal_decisions']==base[2]['signal_decisions'],'COMMON_71')
    control,targets = market_inputs(prepared,base[1]['signal_decisions'])
    market = chain.grid.retry.Market(prepared[0])
    risk_market = chain.pause.s57.Market(prepared[0])
    old = {t:book_for(base[t],prepared,t,market,risk_market) for t in (1,2)}
    results = {}
    for arm in ARMS:
        stream,scale,pin_proof = main.bundle(arm)
        for t in (1,2):
            pin = main.PINS[arm,t]
            report = chain.read(main.OUTPUT/'accounts',pin)
            require((report['protocol'],report['design'],report['arm'],report['proof'],report['scale'])==
                    (main.PLAN,main.DESIGN,arm,pin_proof,scale) and
                    report['signal_decisions']==_wire(list(stream.values())),'SIGNED_STREAM')
            require(all(report[k]==base[t][k] for k in ('scale','costs','factors','management_policy','lane','mode',
                    'terms','switches','minute_count','window')),'CONTROL_BINDING')
            removed = candidate_audit(control,targets,report['signal_decisions'],arm,main.POLICIES[arm])
            current = book_for(report,prepared,t,market,risk_market)
            proof = comparison(old[t],current,removed,market)
            results[f'{arm}{t}'] = dict(account=pin,parent=chain.PINS[chain.PROBE,t],removed=len(removed),
                                       restored=current['restored'],risk=current['risk_proof'],
                                       management=current['managed'],**proof)
    return chain.store(OUTPUT,dict(protocol=PLAN,market=[targets[k] for k in sorted(targets,key=lambda k:k[2])],
                                  baselines={str(t):b['restored'] for t,b in old.items()},cases=results))


if __name__=='__main__':
    print(study(),flush=True)
