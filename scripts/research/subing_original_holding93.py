"""Unify B17 attribution in the existing, receipt-driven Original manager."""
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from hashlib import sha256

from guiyi_quant import subing_original_holding30 as b17
from guiyi_quant import subing_original_risk27 as clock
from guiyi_quant import subing_original_risk29 as timing
from scripts.research import subing_original_management84 as previous
from scripts.research import subing_original_replay84 as replay
from scripts.research import subing_original_second92 as second
from scripts.research import subing_original_transfer79 as transfer

POLICY = 'subing_original93_active_manager_b17_v1'
LEGACY = 'A20_ACTIVE_MACD_REVERSE_REDUCE_ONE'
ROOT, AT, TICK = transfer.ROOT, transfer.AT, transfer.TICK
OUTPUT = ROOT/'output/subing-original-93/holding'
PLAN = 'b8ca1132a437cc92ea3e830f0e17305e4616c4f6bc88df1dac6b22d52cced5c8'


def require(ok, reason):
    if not ok:
        raise ValueError('HOLDING93_' + reason)


class ManagementReplay(previous.ManagementReplay):
    """Keep the 84 decision and attach B17 to the already-approved higher-period reduction."""

    def __init__(self, product, contract, sessions, *, require_p9_handover=False, allow_reviewed_b16=False):
        super().__init__(product,contract,sessions,require_p9_handover=require_p9_handover,
                         allow_reviewed_b16=allow_reviewed_b16)
        self.policy = f'{self.policy}:{POLICY}'
        self.b17_reclassification = None

    def completed(self, previous_bar, current, *, gross_floating=None, upper=None, structure=None):
        self.b17_reclassification = None
        return super().completed(previous_bar,current,gross_floating=gross_floating,upper=upper,structure=structure)

    def _decide_long(self, state, frame, cross, previous_bar, current, options, suppress_handover):
        result = super()._decide_long(state,frame,cross,previous_bar,current,options,suppress_handover)
        old = result.exit
        if (current.frequency not in ('30m','60m') or old is None or old.reasons!=(LEGACY,)
                or old.confirmed_at!=current.known_at or result.status!='EXIT_INTENT' or state.exit_state.pending is not None):
            return result
        require(cross is not None and result.handover is None and
                (old.action,old.quantity,old.remaining,old.confirmed_at)==('REDUCE',1,1,current.known_at) and
                result.state.exit_state.pending==old and
                result.state.quantity==state.quantity>1 and (state.exit_state.side,state.period.active_frequency)==
                ('LONG',current.frequency), 'LEGACY_REDUCE_SCOPE')
        revised = b17._obligation(state,frame.exit,old.action,old.quantity,b17.DEATH_REDUCE,(cross.source_identity,))
        require(replace(revised,intent_id=old.intent_id,reasons=old.reasons,evidence_ids=old.evidence_ids)==old,
                'OBLIGATION_PARITY')
        self.b17_reclassification = dict(policy=POLICY,previous=asdict(previous_bar),current=asdict(current),
                                         old_order=asdict(old),order=asdict(revised))
        final = replace(result.state,exit_state=replace(result.state.exit_state,pending=revised))
        return replace(result,state=final,reasons=revised.reasons,exit=revised)


def install(run):
    """Attach on the empty 84 replay. The caller binds POLICY into the account identity."""
    require(isinstance(run,replay.Replay) and not hasattr(run,'b17_reclassifications') and not run.book.tape
            and not run.book.fills and not run.book.positions and not run.book.pending_opens and not run.book.pending_exits
            and not run.managed and not run.reviews and not run.attempts and set(run.managers)==set(run.segments)
            and all(type(m) is previous.ManagementReplay and m.require_p9_handover and not m.allow_reviewed_b16
                    for m in run.managers.values()),'EMPTY_84_REPLAY')
    run.managers = {key:ManagementReplay(m.product,m.contract,m.sessions,require_p9_handover=True)
                    for key,m in run.managers.items()}
    run.b17_reclassifications = []
    original_manage = run.manage

    def manage(minute):
        key = minute.execution.bar.physical_contract
        owner = run.managers[key]
        try:
            result = original_manage(minute)
            if review := owner.b17_reclassification:
                pending = run.book.pending_exits.get(key)
                require(pending is not None and asdict(pending)==review['order'],'BOOK_RECEIPT')
                run.b17_reclassifications.append(review)
            return result
        finally:
            owner.b17_reclassification = None

    run.manage = manage
    return run


def open_orders(orders, ledger, path, at, known):
    live = transfer.proof.usable(orders,ledger.orders,at,known)
    result = []
    for order in live:
        settled = sum(f['quantity'] for f in path.exits if f['decision_id']==order['intent_id'] and AT(f['fill_at'])<=at)
        require(0<order['quantity']-settled<=path.quantity(at),'LIVE_QUANTITY')
        result.append(order | dict(outstanding=order['quantity']-settled))
    return result


def t5_prefix(path, ledger, market, rows):
    result = []
    for command in ledger.approvals[path.position]:
        approval,target = command['approval'],command['target']
        known,frequency = AT(approval['known_at']),approval['to_frequency']
        require(known-TICK>AT(target['confirmed_at']) and target['contract']==path.contract and
                target['frequency']==frequency and target['supports_holding'] is True,'T5_TARGET_CUT')
        observed = [r for r in rows if AT(r['at'])>known and r['frequency']==frequency and
                    ledger.period(path,AT(r['at'])).active_since==known]
        upcoming = second.short.s3.first_complete_upper(frequency,sixth_end=known-TICK,
                                                        confirmed_at=known,sessions=market.sessions[path.contract])
        if path.side=='SHORT':
            require(upcoming is not None,'SHORT_T5_BUCKET_KNOWN')
        if observed:
            first = AT(observed[0]['at'])
            period = ledger.period(path,first)
            tape = market.factors[path.contract]
            bar = tape.pair(frequency,first)[1]
            windows = market.days[path.contract,bar.trading_day]
            require(all(s.known_at<=bar.known_at for s in windows) and clock._eligible_endpoint(period,windows,first)
                    and (upcoming is None or upcoming.end==first), 'T5_FIRST_ACTUAL')
            earlier = [end for end in tape.ends[frequency] if known<end<first]
            require(not any(clock._eligible_endpoint(period,market.days[path.contract,p[1].trading_day],p[1].end)
                            for end in earlier if (p:=tape.pair(frequency,end)) is not None), 'T5_NO_MISSING_EARLIER')
        else:
            first = None
        result.append(dict(command=command,known_schedule=bool(upcoming),first=first))
    return result


def audit_account(prepared,ticks):
    execution,tapes,_ = prepared
    market = transfer.proof.replay.Market(execution,tapes)
    pin = replay.PINS[replay.chain.PROBE,ticks]
    report,ledger,by_position,paths,_ = transfer.read_book(replay.OUTPUT/'accounts',pin)
    require(report['protocol']==replay.PLAN and report['management_policy']==previous.POLICY and
            report['slippage_ticks']==ticks,'84_ACCOUNT')
    physical_minutes = {(m.execution.bar.physical_contract,m.received_at):m for m in execution.minutes}
    all_orders = {o['intent_id']:o for one in by_position.values() for o in one}
    technical = second.management_index(report,ledger)
    t6_marks = {(r['contract'],AT(r['at'])) for r in report['management'] if r['status']=='TIME_CLEAR'
                and timing.HANDOVER_REASON in r['reasons']}
    counts, revisions, unresolved_short, transfers, t6, seconds = Counter(), [], [], [], [], []
    for path in paths.values():
        rows,orders = technical[path.position],by_position[path.position]
        transfer.proof.audit_receipts(path,all_orders,ledger,physical_minutes,report)
        transfers.extend(t5_prefix(path,ledger,market,rows))
        full_hours = defaultdict(int)
        for row in rows:
            at = AT(row['at'])
            qty = path.quantity(at)
            prior,mark,gross,cross,_,period = market.proof(row | dict(quantity=qty),ledger.closes[path.contract,at],ledger,path)
            live = open_orders(orders,ledger,path,at,mark.known_at)
            strict = mark.close<mark.ema if path.side=='LONG' else mark.close>mark.ema
            clears = [o for o in live if o['action']=='CLEAR']
            if strict:
                require(any(o['outstanding']==qty for o in clears),'STRICT_B19_MISSING_CLEAR')
                counts['strict_b19'] += 1
            if mark.frequency=='60m' and period.handover_evidence_id:
                if row['status']!='ACCOUNT_CLEAR':
                    session, = [s for s in market.days[path.contract,mark.trading_day] if s.start<at<=s.end]
                    full_hours[period.active_since] += timing.full_hour_after_handover(
                        bar_end=at,session_open=session.start,session_close=session.end,handover_at=period.active_since)
                ours = [o for o in clears if timing.HANDOVER_REASON in o['reasons'] and AT(o['confirmed_at'])==mark.known_at]
                other_clear = [o for o in clears if o not in ours]
                due = full_hours[period.active_since]>=6 and gross<0 and not other_clear
                require(bool(ours)==due and bool(ours)==((path.contract,at) in t6_marks),'T6_TIME_OR_PRIORITY')
                if ours:
                    t6.append(dict(anchor=(path.contract,path.side,path.signal_at),at=at,gross=gross,
                                   hours=full_hours[period.active_since],order=ours[0]))
            if cross!=('DEATH' if path.side=='LONG' else 'GOLDEN'):
                continue
            if clears:
                counts[f'{path.side.lower()}_cross_clear_priority'] += 1
            elif qty==1:
                require(not live,'LAST_LOT_REDUCTION')
                counts[f'{path.side.lower()}_cross_last_lot'] += 1
            elif not live:
                require(path.side=='SHORT' and 'A20_REDUCTION_REQUIRES_RECONCILIATION' in row['reasons'],
                        'INDEPENDENT_REVERSE_EXIT_MISSING')
                unresolved_short.append(dict(anchor=(path.contract,path.side,path.signal_at),at=at,quantity=qty,
                                             frequency=mark.frequency,reasons=row['reasons']))
            else:
                for o in live:
                    reason = tuple(o['reasons'])
                    if reason not in ((LEGACY,),(b17.DEATH_REDUCE,)):
                        counts[f'{path.side.lower()}_cross_preserve_existing_reduce'] += 1
                        continue
                    require(path.side=='LONG' and o['outstanding']==1 and AT(o['confirmed_at'])==mark.known_at,
                            'B17_ORDER_SCOPE')
                    if reason==(LEGACY,):
                        require(mark.frequency in ('30m','60m'),'B17_LEGACY_PERIOD')
                        revisions.append(dict(anchor=(path.contract,path.side,path.signal_at),at=at,known=mark.known_at,
                                              frequency=mark.frequency,source=mark.source,previous=prior.source,old=o,
                                              fills=[f for f in path.exits if f['decision_id']==o['intent_id']]))
                    else:
                        counts['b17_already_canonical'] += 1
        if path.side=='SHORT':
            seconds.extend(second.audit_path(path,ledger,market,rows,orders))
    require(len(t6)==len(t6_marks),'ALL_T6')
    return dict(account=pin,count=counts,b17_legacy=revisions,unresolved_short=unresolved_short,t5=transfers,t6=t6,
                short_second=Counter(x['result']['reason'] for x in seconds))


def report(prepared):
    raw = (ROOT/'docs/research/subing-original-holding93.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    phrase = (ROOT/f'output/subing-original-owner-review/{b17.OWNER_SHA}.txt').read_bytes()
    require(sha256(raw).hexdigest()==PLAN and sha256(phrase).hexdigest()==b17.OWNER_SHA and
            '其实只要持仓多头，出现死叉就可以减1手' in phrase.decode(), 'PROTOCOL_OWNER')
    return dict(protocol=PLAN,policy=POLICY,owner=b17.OWNER_SHA,results={t:audit_account(prepared,t) for t in (1,2)})


def replay_fixed_candidate(prepared, before, ticks):
    """From the original first minute, prove the B17 source change keeps all economic receipts."""
    frozen = before['results'][ticks]
    pin = replay.PINS[replay.chain.PROBE,ticks]
    require(pin==frozen['account'], 'FIXED_CANDIDATE_SOURCE')
    old = replay.read(replay.OUTPUT/'accounts',pin)
    run = replay.Replay(prepared,replay.chain.PROBE,ticks,replay.signal_inputs(prepared,replay.chain.PROBE))
    run.policy = f'{run.policy}:{POLICY}'
    book = run.book
    run.book = type(book)(replay.digest((book.run_id,run.policy)),book.policy,calendar=book.calendar)
    install(run)
    new = replay.wire(replay.chain.h.c.audited_report(run.drive()))
    require(tuple(map(transfer.fill_facts,new['fills']))==tuple(map(transfer.fill_facts,old['fills'])) and
            old['daily']==new['daily'] and all(old[k]==new[k] for k in ('settled_net','fees','gross',
                                            'minute_drawdown','ending_lots','minute_count','pending_orders')), 'ECONOMIC_PARITY')
    def compare_mark(row):
        return row | dict(reasons=[b17.DEATH_REDUCE if r==LEGACY else r for r in row['reasons']])
    require(list(map(compare_mark,old['management']))==new['management'], 'MANAGER_SEMANTICS_PARITY')
    revisions = replay.wire(run.b17_reclassifications)
    expected = {(x['anchor'][0],x['at'].isoformat(),x['source'],x['previous']) for x in frozen['b17_legacy']}
    got = {(x['current']['contract'],x['current']['end'],x['current']['source'],x['previous']['source']) for x in revisions}
    require(expected==got and len(expected)==len(revisions),'ALL_CHANGED_PROVENANCE')
    fills = {f['decision_id']:f for f in new['fills'] if f['action']=='REDUCE'}
    require(all(x['order']['intent_id'] in fills and
                AT(fills[x['order']['intent_id']]['fill_at'])>AT(x['order']['confirmed_at']) for x in revisions),'NEW_RECEIPTS')
    return dict(source=pin,run_id=new['run_id'],candidate_entry_tape=run.proof,fees=new['fees'],gross=new['gross'],
                net=new['settled_net'],ending_lots=new['ending_lots'],minute_count=new['minute_count'],
                fills=len(new['fills']),reclassified=revisions)


if __name__=='__main__':
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--replay',action='store_true',help='rerun both fixed-entry accounts with the B17 change')
    args = cli.parse_args()
    prepared = replay.chain.h.prepare(market_only=True)
    result = report(prepared)
    print(replay.store(OUTPUT,result),flush=True)
    if args.replay:
        cases = {}
        for ticks in (1,2):
            cases[ticks] = replay_fixed_candidate(prepared,result,ticks)
            print(ticks,cases[ticks]['net'],len(cases[ticks]['reclassified']),flush=True)
        print(replay.store(OUTPUT,dict(protocol=PLAN,policy=POLICY,replay=cases)),flush=True)
