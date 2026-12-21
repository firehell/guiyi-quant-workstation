"""Audit the JM2605 target against its continuous books and a distinct flat-start episode."""
from datetime import datetime
from dataclasses import asdict, replace
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_cohort74 as cohort
from scripts.research import subing_adaptive_overlap76 as overlap
from scripts.research import subing_adaptive_verify81 as previous
from scripts.research import subing_original_chain71 as chain
from scripts.research import subing_original_discipline80 as discipline

PLAN = 'edd98c8c738d7d75fecc6b233b68c5421bb7f1750ece0232e1df3807369b1c5e'
ROOT, AT, TICK = chain.ROOT, datetime.fromisoformat, chain.base.p9.TICK
OUTPUT = ROOT/'output/subing-adaptive-82/verify'
TARGET = AT('2026-03-02T11:30:00+08:00')
CONTRACT = 'JM2605'
KEY = CONTRACT,'LONG',TARGET


def require(ok,reason):
    if not ok:
        raise ValueError('VERIFY82_'+reason)


def market_signal(prepared, trace):
    """Independently bind the fixed snapshot and the already sealed Rank59 signal."""
    ex, physical, _ = prepared
    require(payload_hash({k:p.identity for k,p in physical.items()})==overlap.scope.PHYSICAL,
            'MARKET_SNAPSHOT')
    tape = overlap.ENTRY.Tape(physical[CONTRACT].item)
    cross, = (c for c in physical[CONTRACT].item['crossings']['15m'] if AT(c['bar_end'])==TARGET)
    known = AT(cross['confirmed_at'])
    day = overlap.ENTRY.DAY(cross['trading_day'])
    sessions, = (d.sessions for d in ex.calendar if d.contract==CONTRACT and d.sessions[0].trading_day==day)
    prefix = [r for r in tape.rows['15m'] if AT(r['bar_end']) <= TARGET]
    rank = overlap.short30.rank.RankTape(prefix,contract=CONTRACT,frequency='15m').evaluate(cross,as_of=known)
    row = chain.h.w.f.apply_rules(tape.judge(cross),cross,scale=rank)
    opening = discipline.strict_opening(tape,cross,sessions)
    require(_wire(row)==trace and (cross['direction'],known,day,ex.rank1_by_day[day])==
            ('LONG',TARGET+TICK,TARGET.date(),CONTRACT) and
            opening.reason==row['range_reason']==overlap.short30.P17 and rank['verdict']=='NEAR' and
            rank['last_reference']<TARGET,'SIGNAL_SOURCE')
    return dict(row=trace,cross=cross,rank=rank,opening=opening.first_exit_at,
                sessions=[asdict(session) for session in sessions])


def state_on(book, points):
    events, _ = cohort.state_events(book)
    view = cohort.View()
    stamps = iter(sorted(events))
    at = next(stamps,None)
    result = {}
    for until in sorted(points):
        while at is not None and at<=until:
            view.apply(events[at])
            at = next(stamps,None)
        result[until] = view.snapshot()
    return result


def command_slice(report, execution, first, end):
    """Include all order, risk and management commands at each physical minute in the interval."""
    rows = []
    for r in report['ledger_commands']:
        offset = r['after']
        require(0<offset<=len(execution.minutes),'COMMAND_OFFSET')
        at = execution.minutes[offset-1].execution.bar.bar_end
        if first<=at<=end:
            rows.append(dict(at=at, **r))
    return rows


def audit_continuous(prepared, book, signal, market):
    report = book['report']
    known = AT(signal['confirmed_at'])
    context = state_on(book,(TARGET,known))
    before,after = context[TARGET],context[known]
    if report['arm']==chain.STRICT:
        require(signal['action']=='WAIT_EVIDENCE' and signal['reason']=='A24_SIGNED_GEOMETRY_UNPROVEN' and
                KEY not in book['snapshot'][0] and
                not any(report[k] for k in ('attempts','ledger_commands','order_events','fills','positions')) and
                not before['inventory'] and not after['pending'],'ORIGINAL_FLAT')
        return dict(signal=signal,before=before,after=after,gate=signal['reason'],restored=book['restored'])

    require(signal['action']=='OPEN_LONG' and signal['geometry']=='NEAR' and len(before['inventory'])==1 and
            book['snapshot'][0][KEY]['status']==chain.pause.OCCUPIED,'RANK59_OPEN')
    old, qty = before['inventory'][0]
    require(old[:2]==(CONTRACT,'SHORT') and qty==4 and not before['pending'] and after['inventory']==before['inventory']
            and before['risk'][1] is None and after['risk'][1] is None,'ORIGINAL_SHORT')
    previous_round = book['rounds'][old]
    opening = previous_round.legs[0]
    native = cohort.request_at(book,old,market)
    require(native['issued'] and AT(opening['fill_at'])==native['first'] and opening['quantity']==qty and
            AT(native['request']['confirmed_at'])==old[2]+TICK,'PRECEDING_SHORT')
    approvals = book['ledger'].approvals[previous_round.path.position]
    transfer, = approvals
    transition, upper = transfer['approval'],transfer['target']
    transition_at = AT(transition['known_at'])
    require(transition['from_frequency']=='15m' and transition['to_frequency']=='30m' and
            AT(upper['bar_end'])<AT(upper['confirmed_at'])<transition_at<TARGET and
            before['managers']==((old,'30m'),),'PRIOR_MANAGER')
    end_leg, = previous_round.legs[1:]
    end = AT(end_leg['fill_at'])
    prices = market.rows[CONTRACT,end].execution.bar
    require(end_leg['action']=='CLEAR' and end_leg['quantity']==qty and prices.trading_day.isoformat()==
            opening['trading_day']==end_leg['trading_day'] and market.candidate_after(CONTRACT,known)==end,
            'NEXT_ELIGIBLE_EXIT')
    intent = book['orders'][end_leg['decision_id']]
    require(intent['position_id']==previous_round.path.position and intent['action']=='CLEAR' and
            intent['confirmed_at']==signal['confirmed_at'] and intent['quantity']==qty and
            len(after['pending'])==1 and after['pending'][0][1:3]==('CLEAR',qty),'CLEAR_PRIORITY')
    attempt = book['snapshot'][0][KEY]
    require(not attempt.get('request_id') and not any(x['confirmed_at']==signal['confirmed_at']
                           for x in book['requests'].values()),'NO_LONG_FLIP')
    events = [r for r in report['order_events'] if old[2]<=AT(r['at'])<=end]
    require({r['decision_id'] for r in events}=={opening['decision_id'],end_leg['decision_id']} and
            [r['status'] for r in events]==['PENDING','FILLED','PENDING','FILLED'],'ALL_FOUR_RECEIPTS')
    closed_state = state_on(book,(end,))[end]
    risk_at_exit = (3,end_leg['trading_day']) if report['slippage_ticks']==1 else (1,None)
    require(not closed_state['inventory'] and not closed_state['pending'] and
            closed_state['risk']==risk_at_exit,'ORIGINAL_AFTER_CLOSE')
    return dict(signal=signal,before=before,after=after,attempt=attempt,previous_anchor=old,opening=native,
                exits=[end_leg],clear=intent,transfer=transfer,events=events,
                commands=command_slice(report,prepared[0],old[2],end),
                round_net=previous_round.realized,management=list(cohort.exits.management(book,previous_round).values()),
                p7_open=previous.halt_context(book,AT(native['request']['confirmed_at'])),
                p7_target=previous.halt_context(book,known),closed_state=closed_state,
                p7_at_exit=previous.halt_context(book,end),restored=book['restored'])


def episode_input(prepared, report, day):
    """Select the full recorded trading days, keeping only the original physical-minute tape."""
    ex = prepared[0]
    ends = [overlap.ENTRY.DAY(r['day']) for r in report['daily']]
    require(ends and ends[0]==day and ends==[d for d in sorted(ex.rank1_by_day) if day<=d<=ends[-1]],
            'EPISODE_DAYS')
    selected = set(ends)
    window = tuple(m for m in ex.minutes if m.execution.bar.trading_day in selected)
    start = window[0].execution.bar
    end = window[-1].execution.bar
    begin_sessions, = (s.sessions for s in ex.calendar if s.contract==ex.rank1_by_day[day]
                       and s.sessions[0].trading_day==day)
    require(start.trading_day==day and start.bar_end==begin_sessions[0].start+chain.base.p9.MINUTE
            and report['minute_count']==len(window) and AT(report['daily'][-1]['at'])==end.bar_end,
            'EPISODE_WINDOW')
    scoped = replace(ex,minutes=window,rank1_by_day={k:v for k,v in ex.rank1_by_day.items() if k in selected})
    return (scoped,prepared[1],window[0].execution.bar.bar_end)


def audit_episode(prepared, report, reference, ticks, *, at=TARGET):
    """Check a single-opportunity frozen account from its fresh $1M model origin."""
    from scripts.research import subing_adaptive_episodes82 as episode

    require((report['protocol'],report['proof'],AT(report['episode_at']),report['slippage_ticks'],
             report['window'],report['arm'])==(episode.PLAN,episode.BASE,at,ticks,'JM15_SINGLE_FROM_DAY_OPEN',chain.PROBE)
            and report['run_id']!=reference['run_id'] and
            all(report[k]==reference[k] for k in ('terms','scale','factors','management_policy','mode','lane')),'EPISODE_ID')
    signal, = report['signal_decisions']
    original, = (r for r in reference['signal_decisions'] if AT(r['at'])==at)
    require(signal==original and AT(signal['confirmed_at'])==at+TICK,'ONLY_ORIGINAL_SIGNAL')
    contract,side = signal['contract'],signal['side']
    full = next(m.execution.bar for m in prepared[0].minutes
                if m.active_rank1 and m.execution.bar.bar_end==at)
    require(full.physical_contract==contract,'EPISODE_CONTRACT')
    local = episode_input(prepared,report,full.trading_day)
    market = chain.grid.retry.Market(local[0])
    risk_market = chain.pause.s57.Market(local[0])
    verified = previous.book_for(report,local,ticks,market,risk_market)
    snapshots = state_on(verified,(at,AT(signal['confirmed_at'])))
    empty = snapshots[at]
    require(not empty['inventory'] and not empty['pending'] and empty['risk']==(0,None) and
            empty['cash']==D(1_000_000) and not report['projections']['recoveries'],'EMPTY_ACCOUNT_AT_DECISION')
    key = contract,side,at
    if not signal['action'].startswith('OPEN_'):
        require(not report['attempts'] and not report['fills'] and not report['order_events']
                and D(report['settled_net'])==0,'NO_ADMISSIBLE_REQUEST')
        return dict(signal=signal,outcome=signal['action'],start=local[2],initial=empty,restored=verified['restored'])
    require(verified['snapshot'][0].keys()=={key} and verified['rounds'].keys()<={key},'SINGLE_OPPORTUNITY')
    native = cohort.request_at(verified,key,market)
    trade = verified['rounds'].get(key)
    require(trade is None or trade.legs[0]['action']=='OPEN' and
            AT(trade.legs[0]['fill_at'])==native['first']>at+TICK,'FIRST_EPISODE_TRADE')
    if trade and trade.path.closed:
        require(trade.legs[-1]['trading_day']==report['daily'][-1]['day'] and
                trade.legs[-1]['action']=='CLEAR' and report['ending_lots']==0 and
                report['pending_orders']==0,'FIRST_FLAT_SETTLEMENT')
    return dict(signal=signal,start=local[2],initial=empty,native=native,restored=verified['restored'],
                closed=bool(trade and trade.path.closed),legs=trade.legs if trade else (),
                commands=report['ledger_commands'],management=verified['managed'],p7=verified['risk_proof'],
                settlement=report['daily'],net=report['settled_net'])


def study(prepared=None):
    body = (ROOT/'docs/research/subing-adaptive-verify82.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    require(sha256(body).hexdigest()==PLAN,'PLAN')
    prepared = prepared or chain.h.prepare(market_only=True)
    market = chain.grid.retry.Market(prepared[0])
    risk = chain.pause.s57.Market(prepared[0])
    results = {}
    for (arm,ticks),pin in chain.PINS.items():
        report = chain.read(chain.OUTPUT/'accounts',pin)
        chain.verify(arm,ticks,report)
        row, = (r for r in report['signal_decisions'] if AT(r['at'])==TARGET)
        book = previous.book_for(report,prepared,ticks,market,risk)
        results[arm,ticks] = dict(account=pin,**audit_continuous(prepared,book,row,market))
    source = market_signal(prepared,results[chain.PROBE,1]['signal'])
    require(results[chain.PROBE,1]['signal']==results[chain.PROBE,2]['signal'],'RANK59_STREAM')
    from scripts.research import subing_adaptive_episodes82 as episode

    independent = {}
    for ticks in episode.TICKS:
        reference = chain.read(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,ticks])
        view = audit_episode(prepared,episode.episode(ticks),reference,ticks)
        require(view['closed'] and len(view['legs'])==2 and view['legs'][0]['quantity']==4 and
                view['signal']==source['row'] and
                AT(view['legs'][0]['fill_at'])==AT('2026-03-02T13:31:00+08:00'),'MARCH_EPISODE')
        independent[ticks] = dict(account=episode.FOCUS[ticks],**view)
    return chain.store(OUTPUT,_wire(dict(protocol=PLAN,source=source,
        continuous={arm+str(t):v for (arm,t),v in results.items()},independent=independent)))


def study_answered(prepared=None):
    """Check the frozen isolated books for the 14 already answered market timestamps."""
    from scripts.research import subing_adaptive_episodes82 as episode

    require(len(set(episode.QUESTIONS))==14 and TARGET in episode.QUESTIONS,'ANSWERED_CLOCKS')
    prepared = prepared or chain.h.prepare(market_only=True)
    result = []
    for ticks in episode.TICKS:
        parent = chain.read(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,ticks])
        index = episode.read(episode.OUTPUT/'index',episode.PINS[ticks])
        require((index['protocol'],index['base'],index['ticks'])==(episode.PLAN,episode.BASE,ticks),'EPISODE_INDEX')
        for at in episode.QUESTIONS:
            pin = index['episodes'][at.isoformat()]
            report = episode.episode(ticks,at)
            result.append(dict(at=at,ticks=ticks,account=pin,**audit_episode(prepared,report,parent,ticks,at=at)))
    require(len({r['account'] for r in result})==28,'DISTINCT_EPISODES')
    return chain.store(OUTPUT,_wire(dict(protocol=PLAN,panel='answered_JM15_market_times',episodes=result)))


if __name__=='__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--answered-panel',action='store_true')
    args = parser.parse_args()
    print(study_answered() if args.answered_panel else study(),flush=True)
