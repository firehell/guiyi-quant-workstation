"""Test whether a one-tick change crosses P14 at the first management disagreement."""
from dataclasses import asdict
from decimal import Decimal as D

from scripts.research import subing_adaptive_friction78 as f
from scripts.research import subing_adaptive_clock77 as clock

stress, AT, law = f.stress, f.AT, clock.TIMING
SOURCE = '79675df0afe4ab6d6a0f3d6af612799372ae72049a9d5de7c747d29a31750b10'
OUTPUT = f.OUTPUT.parent/'mark'
PIN = '559b35050b1ae27edefa74badffb5b9794137fdfb5c908f36d56e403ad3cebbc'


def require(ok,reason):
    if not ok:
        raise ValueError('MARK78_'+reason)


def mark(side,entry,close,quantity,multiplier):
    require(side in ('LONG','SHORT') and 0<quantity and multiplier>0,'POSITION')
    return (1 if side=='LONG' else -1)*(close-entry)*quantity*multiplier


def trace(row,books,market,sessions):
    contract,side,stamp = row['anchor']
    key = contract,side,AT(stamp)
    paths = [b['rounds'][key] for b in books]
    management = [f.exits.management(b,p) for b,p in zip(books,paths,strict=True)]
    change = f.exits.first_map_change(*management,lambda obj:obj['key'])
    require(change and row['direct_open']['observed'],'FIRST_DIFFERENCE')
    obligations = [f.exits.order_receipts(b,p,market) for b,p in zip(books,paths,strict=True)]
    first = f.exits.first_map_change(*obligations,lambda obj:obj['key'])
    require(first and first['at']==change['at'],'FIRST_OBLIGATION')
    known = AT(change['at'])
    at = known-clock.TICK
    require(at.astimezone(law.LOCAL).time()==law.TAIL_CLOCK,'TAIL_CLOCK')
    minute = market.rows[contract,at]
    bar,terms = minute.execution.bar,minute.execution.facts
    close = sessions[contract,bar.trading_day][-1]
    require(minute.active_rank1 and minute.received_at==at and minute.facts_known_at<at
            and close.known_at<=at and close.start<at<close.end,'MINUTE')
    results = []
    for path,book,steps,leg in zip(paths,books,management,('low','high'),strict=True):
        opening = path.legs[0]
        require(list(path.legs)==row['legs'][leg] and AT(opening['fill_at'])<at,'FILL_LINEAGE')
        basis = book['report']['projections']['opening_plans'][opening['decision_id']][0]
        require((basis['contract'],basis['side'],basis['bar_end'],basis['frequency'])==
                (contract,side,stamp,'15m'),'BASIS')
        earlier = [(f.exits.fill_key(r),r['price'],r['fee']) for r in path.legs[1:] if AT(r['fill_at'])<=at]
        lots = opening['quantity']-sum(r['quantity'] for r in path.legs[1:] if AT(r['fill_at'])<=at)
        freq = book['ledger'].approvals.get(path.path.position,())
        require(not any(AT(p['approval']['known_at'])<=at for p in freq),'HANDOVER')
        require(not any(lo<=at and (hi is None or hi>at) for lo,hi in
                        clock.pending_clear_intervals(book,path.path.position)),'EARLIER_CLEAR')
        gross = mark(side,D(opening['price']),bar.close,lots,terms.multiplier)
        reason = law.tail_reason(basis['frequency'],observed_at=at,final_session_open=close.start,
                                 day_close=close.end,remaining_gross=gross)
        actual = [o for o in book['orders'].values() if o['position_id']==path.path.position
                  and AT(o['confirmed_at'])==known]
        observed = [obj['key'] for obj in steps.get(change['at'],())]
        if reason:
            order = law.clear_obligation(position_id=path.path.position,contract=contract,quantity=lots,bar_end=at,
                reason=reason,evidence_ids=(bar.source_identity,close.source_identity))
            require(actual==[stress.wire(asdict(order))] and observed==[('TIME_CLEAR','15m',reason)],'P14_ORDER')
            fills = [r for r in path.legs if r['decision_id']==order.intent_id]
            require(sum(r['quantity'] for r in fills)==lots and all(AT(r['fill_at'])>known for r in fills),'P14_FILL')
        else:
            require(not actual and not observed,'P14_HOLD')
        results.append(dict(price=D(opening['price']),gross=gross,remaining=lots,prior_exits=earlier,
                            decision=reason,orders=actual))
    low,high = results
    require(low['prior_exits']==high['prior_exits'] and low['remaining']==high['remaining']
            and low['gross']==0>high['gross'] and low['gross']-high['gross']==
            terms.tick_size*terms.multiplier*low['remaining'],'BRIDGE')
    return dict(key=key,known=known,close=bar.close,source=bar.source_identity,multiplier=terms.multiplier,
                low=low,high=high,residual=row['residual_net'])


def study():
    report = stress.read(f.OUTPUT,SOURCE)
    require(report['protocol']==f.PLAN and report['source']==stress.SUMMARY,'SOURCE')
    prepared = stress.chain.h.prepare(market_only=True)
    market,books = f.load_cases(prepared,stress.read(stress.OUTPUT,stress.SUMMARY))
    sessions = stress.chain.pause.s57.Market(prepared[0]).sessions
    output = []
    for arm in stress.ARMS:
        for tick in (1,2):
            edge = report['edges'][arm][str(tick)]
            pair = [books[arm,(entry,tick)] for entry in (1,2)]
            require([b['pin'] for b in pair]==edge['accounts'],'IDENTITY')
            changes = [r for r in edge['rows'] if r['group']=='COMMON_CHANGED_PATH']
            checks = [trace(r,pair,market,sessions) for r in changes]
            require(len(checks)==edge['groups']['COMMON_CHANGED_PATH']['count'] and
                    sum(D(r['residual']) for r in checks)==D(edge['groups']['COMMON_CHANGED_PATH']['residual']),
                    'COVERAGE')
            output.append(dict(arm=arm,exit_ticks=tick,checks=checks))
    return stress.store(OUTPUT,dict(source=SOURCE,groups=output)).stem


if __name__ == '__main__':
    require(study()==PIN,'REPLAY')
    print(PIN)
