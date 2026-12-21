"""Independently verify a same-cost Rank59 comparison with the 87 S2 research policy."""
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal as D
from functools import lru_cache
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding27 as clock
from scripts.research import subing_adaptive_exits71 as attribution
from scripts.research import subing_adaptive_verify81 as journal
from scripts.research import subing_original_handover85 as s2
from scripts.research import subing_original_replay84 as original


AT, TICK = s2.AT, s2.TICK
ROOT = s2.ROOT
PLAN = 'ac4bf492987fc25950fd65924effae312ab307a0ccafa73028288b435d7ac0ce'
CANDIDATE_PROTOCOL = '337fc99f02e404eb0880cb14ef9f0de12d7441bcee039938101bb40726efd9b0'
CANDIDATE_POLICY = 'subing_candidate87_jm_s2_handover_without_upper_dif_v1'
CANDIDATE_MODE = 'subing_integrated87_v1'
ZERO = D(0)


def require(ok, why):
    if not ok:
        raise ValueError('VERIFY87_' + why)


def checked_scope(old, new):
    ticks = old['slippage_ticks']
    require(ticks in (1,2) and old['run_id']!=new['run_id'] and not (old['withheld'] or new['withheld']), 'ACCOUNT')
    require(payload_hash(old)==original.PINS[original.chain.PROBE,ticks] and old['mode']==original.VERSION
            and old['protocol']==original.PLAN, 'BASELINE_PIN')
    require((new['mode'],new['protocol'],new['management_policy'])==
            (CANDIDATE_MODE,CANDIDATE_PROTOCOL,CANDIDATE_POLICY),'CANDIDATE_IDENTITY')
    require(all(old[k]==new[k] for k in ('arm','signal_decisions','signals','proof','scale','terms','factors',
            'costs','fee_factor','slippage_ticks','minute_count','window','discipline')) and
            old['arm']==original.chain.PROBE and old['minute_count']==270720 and
            len(old['signal_decisions'])==1379 and D(old['fee_factor'])==1, 'PAIR_INPUTS')
    return ticks


def normal(value, run):
    """Only the run ID is account-specific on a common command prefix."""
    if isinstance(value,str):
        return value.removeprefix(run) if value.startswith(run+':') else value
    if isinstance(value,list):
        return [normal(item,run) for item in value]
    if isinstance(value,dict):
        return {k:normal(v,run) for k,v in value.items()}
    return value


def earliest_command(old,new):
    left,right = (r['ledger_commands'] for r in (old,new))
    i = 0
    for a,b in zip(left,right):
        if normal(a,old['run_id'])!=normal(b,new['run_id']):
            break
        i += 1
    require(i<len(right) and i<len(left),'NO_NEW_DIVERGENCE')
    a,b = left[i],right[i]
    command = b['command']
    require(a['after']>=b['after'] and command['kind']=='ManagementHandover','FIRST_COMMAND')
    approval = command['value']['approval']
    known = AT(approval['known_at'])
    for key,time,cutoff in (('fills','fill_at',known),('order_events','at',known),
                            ('management','at',known-TICK),('attempts','known_at',known),
                            ('preflight','known_at',known)):
        x,y = ([normal(r,report['run_id']) for r in report[key] if AT(r[time])<cutoff] for report in (old,new))
        require(x==y,'PREFIX_'+key.upper())
    return dict(offset=b['after'], prefix_commands=i, old_next=a, candidate=command['value'], known=known)


def receipt_paths(report):
    ledger = s2.ob.replay.Ledger(report)
    orders = s2.ob.legs.obligation(ledger,report)
    by_position = defaultdict(list)
    for order in orders.values():
        by_position[order['position_id']].append(order)
    by_contract = defaultdict(list)
    for row in report['management']:
        by_contract[row['contract']].append(row)
    paths, receipts = {},{}
    for path in ledger.rounds.values():
        anchor = path.contract,path.side,AT(path.signal_at)
        end = AT(path.closed['exit']) if path.closed else None
        marks = [r for r in by_contract[path.contract] if path.entered<=AT(r['at']) and
                 (end is None or AT(r['at'])<end) and r['status']!='TIME_CLEAR']
        by_mark = {AT(r['at']):r for r in marks}
        paths[anchor] = dict(path=path,marks=by_mark,orders=by_position[path.position],ledger=ledger)
        require(len(marks)==len(by_mark),'MANAGER_CLOCK')
        for approval in ledger.approvals[path.position]:
            at = AT(approval['approval']['known_at'])-TICK
            row = by_mark[at]
            hand = row['handover']
            require(hand and hand['active_since']==approval['approval']['known_at'],'MANAGER_RECEIPT')
            key = (*anchor,at)
            require(key not in receipts,'DUPLICATE_HANDOVER')
            receipts[key] = approval
    require(len(receipts)==sum(bool(r.get('handover')) for r in report['management']), 'HANDOVER_COVERAGE')
    return paths,receipts


def prestate(context, at, market):
    path,ledger,marks,orders = (context[k] for k in ('path','ledger','marks','orders'))
    row = marks[at]
    _,mark,gross,_,upper,period = market.proof(row,ledger.closes[path.contract,at],ledger,path)
    prior = [r for t,r in marks.items() if period.active_since<t<=at]
    safe,six = s2.eligible_six(prior[-6:],path,ledger,market,orders,period.active_since)
    pending = s2.ob.usable(orders,ledger.orders,at,mark.known_at)
    upper_proof = s2.upper_input(market.factors[path.contract],mark,upper)
    witness = upper_proof['witness'] if upper_proof else None
    next_bucket = None
    if upper:
        sessions = [s for s in market.sessions[path.contract] if s.known_at<=mark.known_at]
        next_bucket = clock.first_complete_upper(upper.frequency,sixth_end=at,confirmed_at=mark.known_at,
                                                 sessions=sessions)
    return dict(status=row['status'],reasons=row['reasons'],quantity=path.quantity(at),market_source=mark.source,
                known=mark.known_at,period=period.active_frequency,basis=period.active_since,six=six,safe=safe,
                pending=pending,gross=gross,upper=upper,witness=witness,next_bucket=next_bucket)


def verify_override(state, approval):
    upper,witness,bucket = (state[k] for k in ('upper','witness','next_bucket'))
    require(state['safe'] and state['quantity']>0 and not state['pending'] and state['gross']>0 and
            s2.S2 in state['reasons'] and upper is not None and witness is not None and bucket is not None,
            'S2_ELIGIBLE_PREFIX')
    require(state['basis']<upper.bar_end<=upper.confirmed_at<state['known']-TICK and
            state['known']-TICK<=bucket.start<bucket.end and state['known']<bucket.end and
            witness['close']<witness['ema']<witness['previous_ema'] and witness['dif']>=witness['dea'] and
            upper.supports_holding is False,'SOLE_MACD_VETO')
    recorded = approval['approval']
    require(approval['target']==_wire(asdict(replace(upper,supports_holding=True))) and
            AT(recorded['known_at'])==state['known'] and AT(recorded['target_bar_end'])==upper.bar_end and
            (recorded['from_frequency'],recorded['to_frequency'])==(state['period'],upper.frequency),
            'NATIVE_OVERRIDE_RECEIPT')


def extra_transfers(old_paths,old_receipts,new_paths,new_receipts,market,first):
    rows = []
    for full,approval in sorted(new_receipts.items(),key=lambda item:item[0][-1]):
        contract,side,signal,at = full
        anchor = contract,side,signal
        context = new_paths[anchor]
        target = approval['target']
        old_upper = market.factors[contract].upper(approval['approval']['from_frequency'],at,side)
        require(old_upper is not None and AT(target['bar_end'])==old_upper.bar_end,'UPPER_PHYSICAL_TARGET')
        if old_upper.supports_holding:
            continue
        require(side=='SHORT' and full not in old_receipts,'SHORT_MACD_ONLY')
        state = prestate(context,at,market)
        verify_override(state,approval)
        bucket = state['next_bucket']
        first_upper = next((r for t,r in context['marks'].items() if t>at),None)
        if first_upper is not None:
            require((first_upper['frequency'],AT(first_upper['at']))==(old_upper.frequency,bucket.end),
                    'FIRST_COMPLETE_UPPER')
        else:
            path = context['path']
            require(path.closed and AT(path.closed['exit'])<=bucket.end,'MISSING_NEXT_UPPER')
        left = old_paths.get(anchor)
        before = prestate(left,at,market) if left and at in left['marks'] else None
        same = False
        if before:
            gates = ('quantity','market_source','known','period','basis','gross','witness','next_bucket','safe')
            same = all(state[k]==before[k] for k in gates) and not before['pending'] and s2.S2 in before['reasons']
            keys = ('at','source','predecessor','quantity','close','previous_high','ema','cross')
            same &= all({k:r[k] for k in keys}=={k:t[k] for k in keys}
                        for r,t in zip(before['six'],state['six'])) and len(before['six'])==len(state['six'])
        rows.append(dict(anchor=anchor,at=at,known=state['known'],before=before,state=state,receipt=approval,
                         first_upper=first_upper,same_s2_observations=same))
    require(rows and rows[0]['known']==first['known'] and rows[0]['receipt']==first['candidate'] and
            rows[0]['same_s2_observations'] and rows[0]['before']['status']=='WAIT_EVIDENCE' and
            rows[0]['before']['upper'].supports_holding is False,'FIRST_PROVEN_S2_FORK')
    return rows


def compare_candidate_receipts(declared, rebuilt):
    require(len(declared)==len(rebuilt),'DECLARED_OVERRIDE_COUNT')
    for append, current in zip(declared,rebuilt,strict=True):
        checked = current['state']
        upper = checked['witness']
        approval = current['receipt']['approval']
        signature = payload_hash((CANDIDATE_POLICY,append['original_approval_basis'],checked['market_source'],
                                  upper['source'],upper['previous'],current['at'],append['position_id']))
        require(append['policy']==CANDIDATE_POLICY and append['p9_receipt']==current['receipt'] and
                append['candidate_approval']==approval['evidence_id']==f'{CANDIDATE_POLICY}:{signature}' and
                append['position_id']==approval['position_id'] and
                append['remaining']==checked['quantity'] and D(append['gross_floating'])==checked['gross'] and
                append['first_complete_upper']==_wire(asdict(checked['next_bucket'])) and
                append['original_upper']==_wire(asdict(checked['upper'])) and
                append['candidate_upper']==current['receipt']['target'] and
                append['manager_bar']['source']==checked['market_source'] and
                append['upper']['source']==upper['source'] and
                append['upper_predecessor']['source']==upper['previous'],'DECLARED_OVERRIDE_IDENTITY')


def quarters(old,new):
    ends = {}
    for a,b in zip(old['daily'],new['daily'],strict=True):
        require((a['day'],a['at'])==(b['day'],b['at']),'DAILY_CALENDAR')
        day = date.fromisoformat(a['day'])
        ends[(day.year,(day.month-1)//3+1)] = D(b['equity'])-D(a['equity'])
    previous, result = ZERO,{}
    for (year,q), net in ends.items():
        result[f'{year}Q{q}'] = net-previous
        previous = net
    require(sum(result.values(),ZERO)==D(new['settled_net'])-D(old['settled_net']),'QUARTER_BRIDGE')
    return result


@lru_cache(maxsize=1)
def _prepared():
    return original.chain.h.prepare(market_only=True)


def public_state(state):
    if state is None:
        return None
    return {**state, **{k:asdict(state[k]) if state[k] is not None else None
                       for k in ('upper','next_bucket')}}


def verify(old,new,*,prepared=None):
    """Return a JSON-compatible same-cost audit of two complete frozen accounts."""
    ticks = checked_scope(old,new)
    prepared = prepared if prepared is not None else _prepared()
    execution, factors, _ = prepared
    market = attribution.f.retry.Market(execution)
    causal = s2.ob.replay.Market(execution,factors)
    proof = [journal.restore_native(report,execution,ticks) for report in (old,new)]
    bridge = attribution.attribute(old,new,market)
    first = earliest_command(old,new)
    paths = [receipt_paths(report) for report in (old,new)]
    change = extra_transfers(*paths[0],*paths[1],causal,first)
    compare_candidate_receipts(new['dif_overrides'],change)
    change = [dict(r, before=public_state(r['before']), state=public_state(r['state'])) for r in change]
    risk = [original.chain.pause.audit(report,original.chain.pause.s57.Market(execution),coords=(ticks,ticks))
            for report in (old,new)]
    return _wire(dict(protocol=PLAN, ticks=ticks, accounts=[payload_hash(old),payload_hash(new)], restore=proof,
                      handovers=[len(p[1]) for p in paths], dif_overrides=change,
                      transition=first, same_s2_observations=sum(r['same_s2_observations'] for r in change),
                      quarter_delta=quarters(old,new), bridge=bridge,
                      risk=[dict(pauses=len(r['halts']),reviews=len(r['reviews']),sha256=payload_hash(r)) for r in risk],
                      net=[D(r['settled_net']) for r in (old,new)], fees=[D(r['fees']) for r in (old,new)],
                      drawdown=[r['minute_drawdown'] for r in (old,new)],
                      terminal=[dict(lots=r['ending_lots'],pending=r['pending_orders']) for r in (old,new)]))


def study():
    from scripts.research import subing_original_integrated87 as candidate

    doc = (ROOT/'docs/research/subing-original-verify87.md').read_bytes()
    head,marker,_ = doc.partition('\n## 结果\n'.encode())
    require(marker and sha256(head).hexdigest()==PLAN,'PROTOCOL')
    return {t:verify(original.read(original.OUTPUT/'accounts',original.PINS[original.chain.PROBE,t]),
                     original.read(candidate.OUTPUT/'accounts',candidate.PINS[t])) for t in (1,2)}
