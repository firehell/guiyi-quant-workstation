"""Audit thirteen frozen JM quarters and replay a fixed one-minute entry delay."""
from collections import Counter, defaultdict
from dataclasses import replace
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.subing_original.account import _direction, _known_bounds, _quote
from scripts.research import subing_adaptive_friction60 as friction
from scripts.research import subing_adaptive_grace54 as grace
from scripts.research import subing_adaptive_history60 as history

c, w, base = history.c, history.w, history.base
AT, ZERO = friction.AT, D(0)
OUTPUT = history.OUTPUT.parent.parent/'subing-adaptive-61/timing'
PLAN = 'c49d880caad7814f0e50fd8403a098d566c7a787bbc7ddb42062437f4b523b67'
MAIN, STRESS = history.SUMMARY, '4323358e8218d51e030b81ebcf8529233eb099cbc942a99a5b7534e17402ff65'
TIMING_WAIT = 'TIMING61_SKIP_FIRST_ELIGIBLE_MINUTE'
OUTSIDE = 'TIMING61_SAME_SESSION_NEXT_MINUTE_UNAVAILABLE'
OCCUPIED = 'TIMING61_OTHER_EXPOSURE_OR_EXIT_PENDING'
TERMINAL = frozenset(('REJECTED','EXPIRED','CANCELLED','FILLED'))
MINUTE = grace.MINUTE


def check(ok, detail):
    if not ok:
        raise ValueError('TIMING61_' + detail)


def protocol():
    raw = (friction.ROOT/'docs/research/subing-adaptive-timing61.md').read_bytes()
    head, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(head).hexdigest()==PLAN,'PLAN')
    parents = history.protocol()
    root, source = parents['rank59','base']
    late = friction.holding.read(root/'accounts',source)
    primary = friction.holding.read(history.OUTPUT,MAIN)
    active = friction.holding.read(history.OUTPUT,STRESS)
    check(primary['protocol']==history.PLAN and active['protocol']==history.ADDITION and
          primary['parent']==history.PARENT and active['source']==MAIN and active['grid']==history.GRID,'SOURCE')
    group, = (g for g in primary['groups'] if (g['arm'],g['cost'])==('rank59','base'))
    variants = {1:group['account'],2:active['account']}
    refs = {k:(v,friction.holding.read(history.OUTPUT/'accounts',v)) for k,v in variants.items()}
    a,b = (refs[k][1] for k in (1,2))
    check(a['parent']==source and a['protocol']==history.PLAN and b['parent']==variants[1] and
          b['protocol']==history.ADDITION and b['slippage_ticks']==2 and D(b['fee_factor'])==1 and
          len(a['signal_decisions'])==1379 and all(a[k]==b[k] for k in ('terms','factors','signals','scale',
          'signal_decisions','minute_count','arm','mode')), 'PAIR')
    return refs,late


def fits(window, signal_at, first):
    return window is not None and window.start < signal_at < first and first+MINUTE <= window.end


class Account(base.p9.Account):
    def __post_init__(self):
        super().__post_init__()
        self._timing_pending = {}

    def _expire(self, request, received):
        del self.pending_opens[request.contract]
        self._event(request.decision_id, request.contract, received, 'EXPIRED', OUTSIDE)

    def _fill_open(self, row, received):
        bar = row.execution.bar
        request = self.pending_opens[bar.physical_contract]
        identity = request.decision_id
        if grant := self._timing_pending.pop(identity,None):
            if not grant.matches(row) or not self._eligible(row, request.confirmed_at):
                self._expire(request,received)
            elif self.positions or self.pending_exits:
                del self.pending_opens[request.contract]
                self._event(identity,request.contract,received,'REJECTED',OCCUPIED)
            else:
                super()._fill_open(row,received)
            return
        if not self._eligible(row,request.confirmed_at):
            return
        if self._gate(request.product):
            super()._fill_open(row,received)
            return
        # The skipped minute has no order price. A known protection breach at
        # its close still invalidates the original intent before the delay.
        if (bar.close-request.risk_stop)*_direction(request.side) <= 0:
            super()._fill_open(row,received)
            return
        basis,_ = self.plans[identity]
        window = self._active_session(bar)
        if not (row.active_rank1 and self.rank1.get(request.product)==request.contract and fits(window,basis.bar_end,bar.bar_end)):
            self._expire(request,received)
            return
        self._timing_pending[identity] = grace.Grace(bar.bar_end+MINUTE,bar.trading_day,window.start,request)
        self._event(identity,request.contract,received,'WAITING',TIMING_WAIT)

    def _minute_batch(self, rows):
        super()._minute_batch(rows)
        for key,grant in tuple(self._timing_pending.items()):
            if self.pending_opens.get(grant.request.contract)!=grant.request:
                del self._timing_pending[key]
            elif self.last_at>=grant.due:
                raise ValueError('TIMING61_MISSING_AUTHORITATIVE_TARGET_MINUTE')


class Replay(history.Replay):
    def __init__(self, prepared, late, ticks, parent):
        super().__init__(prepared,'rank59','base',late)
        check(ticks in (1,2) and c.short._wire(list(self.rows.values()))==parent['signal_decisions'] and
              self.scale_hash==parent['scale'],'REPLAY_SIGNALS')
        book = self.book
        self.profile = friction.key(D(1),ticks)
        self.policy += ':' + PLAN
        identity = w.payload_hash((book.run_id,self.policy,parent['run_id'],self.profile))
        self.book = Account(identity,replace(book.policy,slippage_ticks=ticks),calendar=book.calendar)


def state(anchor, registry, round_, market, ticks):
    attempts, events = registry
    attempt = attempts[anchor]
    request = attempt.get('request_id')
    order = events.get(request,())
    if round_:
        leg = round_.legs[0]
        at = AT(leg['fill_at'])
        row = market.rows[anchor[0],at]
        quotes = friction.reduced_quote(row,anchor[1],True,1,2)
        return dict(status='FILLED',at=at,price=D(leg['price']),quantity=leg['quantity'],
                    quote=quotes,closed=bool(round_.path.closed),realized=round_.realized,settled=round_.settled)
    terminal = next((v for v in reversed(order) if v['status'] in TERMINAL),None)
    if terminal is None:
        return dict(status=attempt['status'],at=None,quote=None)
    at = AT(terminal['at'])
    row = market.rows.get((anchor[0],at))
    quotable = ('SLIPPAGE_OUTSIDE_BAR','ZERO_VOLUME','LOCKED_LIMIT','EXCHANGE_LIMIT')
    quote = friction.reduced_quote(row,anchor[1],True,1,2) if terminal['reason'] in quotable and row else None
    if quote:
        check(quote['prior_issue' if ticks==1 else 'issue']==terminal['reason'],'OPEN_NATIVE_QUOTE')
    return dict(status=terminal['reason'],terminal=terminal['status'],at=at,quote=quote)


def compare(before, after, rounds_before, rounds_after, market, before_ticks, after_ticks):
    registers = friction.snapshot(before),friction.snapshot(after)
    check(registers[0][0].keys()==registers[1][0].keys(),'ATTEMPT_KEYS')
    rows, counts = [], Counter()
    components = defaultdict(lambda:dict(count=0,before=ZERO,after=ZERO,delta=ZERO))
    for anchor in sorted(registers[0][0],key=lambda k:(k[2],k[0],k[1])):
        old,new = rounds_before.get(anchor),rounds_after.get(anchor)
        left = state(anchor,registers[0],old,market,before_ticks)
        right = state(anchor,registers[1],new,market,after_ticks)
        kind = ('COMMON' if old and new else 'BEFORE_ONLY' if old else 'AFTER_ONLY' if new else 'NEITHER')
        same_open = bool(old and new and (left['at'],left['quantity'])==(right['at'],right['quantity']))
        two_safe = bool(old and left['quote']['issue'] is None and
                        not _known_bounds(market.rows[anchor[0],left['at']],left['quantity']) and
                        market.rows[anchor[0],left['at']].execution.bar.volume>=left['quantity'])
        direct = bool(old and not new and right['status']=='SLIPPAGE_OUTSIDE_BAR' and right['at']==left['at']
                      and right['quote'] and right['quote']['prior_issue'] is None and before_ticks==1 and after_ticks==2)
        if direct:
            why = 'ACTUAL_SAME_MINUTE_QUOTE_BOUNDARY'
        else:
            why = right['status'] if old and not new else left['status'] if new and not old else None
        amount0,amount1 = old.settled if old else ZERO,new.settled if new else ZERO
        delta = amount1-amount0
        bucket = components[f'{kind}:{why}' if why else kind]
        bucket['count']+=1
        bucket['before']+=amount0
        bucket['after']+=amount1
        bucket['delta']+=delta
        counts[kind]+=1
        counts['COMMON_SAME_OPEN']+=int(same_open)
        counts['COMMON_SAME_LEG_SCHEDULE']+=int(bool(old and new and old.shape==new.shape))
        counts['BEFORE_TWO_TICK_MARKET_COMPATIBLE']+=int(two_safe)
        counts['BEFORE_TWO_TICK_MARKET_COMPATIBLE_BUT_ABSENT']+=int(two_safe and not new)
        counts['SAME_MINUTE_NEW_NATIVE_REJECTION']+=int(direct)
        rows.append(dict(anchor=anchor,group=kind,before=left,after=right,reason=why,
                         same_open=same_open,market_compatible_two_ticks=two_safe,delta=delta))
    check(sum(r['delta'] for r in rows)==D(after['settled_net'])-D(before['settled_net']),'ECONOMIC_BRIDGE')
    groups = {key:dict(up=sum(item['settled']>0 for item in sample),down=sum(item['settled']<0 for item in sample),
                       flat=sum(item['settled']==0 for item in sample),
                       realized=sum((item['realized'] for item in sample),ZERO),
                       settled=sum((item['settled'] for item in sample),ZERO),
                       gross_winners=sum((item['settled'] for item in sample if item['settled']>0),ZERO),
                       gross_losers=sum((item['settled'] for item in sample if item['settled']<0),ZERO))
              for key,sample in status_groups(rows).items()}
    def changes(report):
        return {(v['evidence']['contract'],v['evidence']['known_at'],v['allowed']) for v in report['projections']['recoveries']}
    a,b=changes(before),changes(after)
    return dict(rows=rows,counts=counts,components=components,groups=groups,p7=friction.gate_changes(*registers),
                recoveries=dict(removed=sorted(a-b),added=sorted(b-a)))


def status_groups(rows):
    groups = defaultdict(list)
    for row in rows:
        for column in ('before','after'):
            item = row[column]
            if item['status']=='FILLED':
                groups[row['group'],column,'CLOSED' if item['closed'] else 'OPEN'].append(item)
    return {'/'.join(key):items for key,items in groups.items()}


def exit_quotes(report, rounds, market, ticks):
    intervals, by_id = defaultdict(list), defaultdict(list)
    for anchor,item in rounds.items():
        intervals[anchor[0]].append((AT(item.legs[0]['fill_at']),
                                    AT(item.legs[-1]['fill_at']) if item.path.closed else market.end.execution.bar.bar_end,
                                    anchor))
        for leg in item.legs[1:]:
            by_id[leg['decision_id']].append(AT(leg['fill_at']))
    terminal = {r['decision_id']:r for r in report['order_events'] if r['status'] in (*TERMINAL,'SUPERSEDED')}
    evidence = []
    for e in report['order_events']:
        if (e['status'],e['reason'])!=('UNFILLED','SLIPPAGE_OUTSIDE_BAR'):
            continue
        contract,at,identity = e['contract'],AT(e['at']),e['decision_id']
        anchor, = (a for start,end,a in intervals[contract] if start<at<=end)
        m = market.rows[contract,at]
        quotes = friction.reduced_quote(m,anchor[1],False,1,2)
        check(quotes['prior_issue' if ticks==1 else 'issue']==e['reason'],'EXIT_NATIVE_QUOTE')
        next_fill = min((t for t in by_id[identity] if t>at),default=None)
        evidence.append(dict(anchor=anchor,order=identity,at=at,quote=quotes,next_fill=next_fill,
                             delay_minutes=((next_fill-at)//MINUTE if next_fill else None),terminal=terminal.get(identity)))
    return evidence


def delay_proof(report, market, ticks):
    attempts, events, requests = friction.retry.attempts(report)
    waits, receipts = {}, []
    for e in report['order_events']:
        if (e['status'],e['reason'])==('WAITING',TIMING_WAIT):
            check(e['decision_id'] not in waits,'MULTIPLE_DEFERRALS')
            waits[e['decision_id']] = e
    for attempt in attempts.values():
        ident = attempt.get('request_id')
        if attempt['status']!='QUEUED':
            check(ident not in waits,'UNSUBMITTED_DELAY')
            continue
        contract,side,at = attempt['contract'],attempt['side'],AT(attempt['at'])
        request = requests[ident]
        known = AT(request['confirmed_at'])
        initial = market.candidate_after(contract,known)
        end = next((e for e in reversed(events[ident]) if e['status'] in TERMINAL),None)
        wait = waits.pop(ident,None)
        if wait is None:
            check(not end or end['status']!='FILLED','FILL_WITHOUT_DELAY')
            receipts.append(dict(anchor=(contract,side,at),first=initial,status=end['reason'] if end else 'PENDING'))
            continue
        check(initial==AT(wait['at']) and end is not None,'FIRST_CLOCK')
        a = market.rows[contract,initial]
        due = initial+MINUTE
        b = market.rows[contract,due]
        first, target = a.execution.bar,b.execution.bar
        session_end = market.sessions[contract,first.trading_day,first.session_open_at]
        check(at<known<initial<due<=session_end and first.session_open_at<at and b.active_rank1 and
              first.trading_day==target.trading_day and first.session_open_at==target.session_open_at and
              (first.close-D(request['risk_stop']))*_direction(side)>0 and
              AT(end['at'])==due, 'DEFERRED_PHYSICAL_CLOCK')
        low = _quote(a,side,True,ticks)
        quote = _quote(b,side,True,ticks)
        if end['status']=='FILLED':
            check(quote[1] is None and not _known_bounds(b,request['quantity']) and target.volume>=request['quantity'] and
                  (target.close-D(request['risk_stop']))*_direction(side)>0,'DEFERRED_FILL')
        receipts.append(dict(anchor=(contract,side,at),first=initial,due=due,session_end=session_end,
                             stop=request['risk_stop'],first_quote=low,target_quote=quote,source=target.source_identity,
                             status=end['status'],reason=end['reason']))
    check(not waits,'UNLINKED_DELAY')
    return receipts


def quarters(execution):
    ends = {}
    for day in sorted(execution.rank1_by_day):
        ends[day.year,(day.month-1)//3] = str(day)
    check(len(ends)==13 and len(execution.rank1_by_day)==783,'TRADING_DAYS')
    return list(ends.values())


def metrics(report, execution, market):
    return dict(relative_dd=c.equity_path(report,execution),quarters=c.quarterly(report,quarters(execution)),
                **w.inspect(report,market.end))


def summarize_exit(rows1, rows2, old, new):
    two_only = [row for row in rows2 if row['quote']['prior_issue'] is None]
    common = old.keys()&new.keys()
    affected = {r['anchor'] for r in two_only if r['anchor'] in common}
    with_later_fill = {r['anchor'] for r in two_only if r['anchor'] in common and r['next_fill'] is not None}
    quote_delta = sum((new[a].settled-old[a].settled for a in affected),ZERO)
    return dict(one_tick=rows1,two_ticks=rows2,two_only_compatible_one=len(two_only),
                two_only_later_fill_minutes=[r['delay_minutes'] for r in two_only if r['next_fill'] is not None],
                common_rounds=len(affected),common_later_fill_rounds=len(with_later_fill),
                common_round_observed_net_change=quote_delta,
                common_unaffected_observed_net_change=sum((new[k].settled-old[k].settled for k in common-affected),ZERO))


def study():
    refs,late = protocol()
    prepared = history.prepare()
    execution = prepared[0]
    market = friction.retry.Market(execution)
    old_report = {k:r for k,(_,r) in refs.items()}
    old = {k:friction.audit_rounds(r,market,D(1),k) for k,r in old_report.items()}
    source = compare(old_report[1],old_report[2],old[1],old[2],market,1,2)
    source['exits'] = summarize_exit(exit_quotes(old_report[1],old[1],market,1),
                                     exit_quotes(old_report[2],old[2],market,2),old[1],old[2])
    for ticks, (digest,report) in refs.items():
        print('frozen',ticks,digest,report['settled_net'],flush=True)
    candidates = {}
    for ticks, (parent,report) in refs.items():
        run = Replay(prepared,late,ticks,report).drive()
        new = c.audited_report(run)
        new.update(protocol=PLAN,parent=parent,fee_factor=D(1),slippage_ticks=ticks)
        digest = base.entry.store(OUTPUT/'accounts',new).stem
        new = friction.holding.read(OUTPUT/'accounts',digest)
        print('delayed',ticks,digest,new['settled_net'],flush=True)
        proof = delay_proof(new,market,ticks)
        new_rounds = friction.audit_rounds(new,market,D(1),ticks)
        comparison = compare(report,new,old[ticks],new_rounds,market,ticks,ticks)
        new_stats = metrics(new,execution,market)
        reference = metrics(report,execution,market)
        quarter_changes = [b['net']-a['net'] for a,b in zip(reference['quarters'],new_stats['quarters'],strict=True)]
        check(sum(quarter_changes)==new_stats['net']-reference['net'],'QUARTER_TOTAL')
        candidates[str(ticks)] = dict(parent=parent,account=digest,receipts=proof,comparison=comparison,
                                      delta=new_stats['net']-reference['net'],quarter_changes=quarter_changes,**new_stats)
    return base.entry.store(OUTPUT,dict(protocol=PLAN,sources=[MAIN,STRESS],origin=refs[1][0],stress=refs[2][0],
                                       paired_sources=source,candidates=candidates))


if __name__=='__main__':
    print(study())
