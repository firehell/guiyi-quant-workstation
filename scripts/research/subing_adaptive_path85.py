"""Audit first-minute feasibility and observed right-tail concentration on 84/85 accounts."""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal as D
from hashlib import sha256
from statistics import median

from app.market_data.research_inputs import _wire
from scripts.research import subing_adaptive_cohort74 as cohort
from scripts.research import subing_adaptive_exits71 as exits
from scripts.research import subing_adaptive_slippage75 as quotes
from scripts.research import subing_original_replay84 as parent


AT, ROOT = exits.AT, exits.ROOT
PLAN = '033925bc99ec7b13401c8ba435cf0cd83bb17596b7371ebaba01e550d16b8180'
OUTPUT = ROOT/'output/subing-adaptive-85/path'
LAST = date(2026, 3, 31)
ZERO = D(0)
DIRECT = 'DIRECT_SAME_MINUTE_QUOTE'
MATCHED = 'PAIRED_FIRST'


def require(ok, why):
    if not ok:
        raise ValueError('PATH85_' + why)


def order(item):
    contract, side, at = item['anchor']
    return at, contract, side


def quarter(day):
    return f'{day.year}Q{(day.month-1)//3+1}'


def economics(round_):
    if round_ is None:
        return None
    return dict(closed=bool(round_.path.closed), cash=round_.realized, mark=round_.floating,
                net=round_.settled, open=round_.legs[0], terminal=round_.legs[-1],
                fees=sum((D(x['fee']) for x in round_.legs), ZERO),
                fills=[x['fill_id'] for x in round_.legs])


def physical_geometry(row, market):
    if row['matched'] != MATCHED:
        return None
    left, right = row['low'], row['high']
    contract, side, signal = row['anchor']
    first = left['first']
    req = left['request']
    known = AT(req['confirmed_at'])
    minute = market.rows[contract, first]
    bar, terms = minute.execution.bar, minute.execution.facts
    require(signal<known<first and first==right['first']==bar.bar_end and
            (bar.physical_contract, bar.frequency)==(contract, '1m') and minute.active_rank1 and
            minute.facts_known_at<first and bar.confirmed_at<=minute.received_at==first and
            terms.trading_day==bar.trading_day<=LAST and bar.observation_eligible,
            'FIRST_PHYSICAL_MINUTE')
    # Native first-minute checks are already reconstructed by cohort74. Price geometry is independent.
    raw_quote = row['quote']
    if not raw_quote['size_compatible'] or bar.volume <= 0:
        return dict(at=first, known_at=known, day=bar.trading_day, market_size_compatible=False,
                    open=bar.open, high=bar.high, low=bar.low, close=bar.close, volume=bar.volume,
                    minimum=minute.minimum_order, maximum=minute.maximum_order, quantity=req['quantity'],
                    bar_source=bar.source_identity, terms_source=terms.source_id, quote=raw_quote)
    chart = quotes.close_geometry(minute, side, req['quantity'])
    require(all(g['quote']==n['price'] for g,n in zip(chart['price_quotes'],raw_quote['quotes'],strict=True)),
            'PRICE_GRID_AND_NATIVE_QUOTE')
    if row['group']==DIRECT:
        one, two = raw_quote['quotes']
        require(chart['closing_room_ticks']==1 and one['reason'] is None and two['reason']==cohort.OUTSIDE
                and left['terminal']['reason']=='OPEN' and right['terminal']['reason']==cohort.OUTSIDE
                and row['low_fill'] is not None and row['high_fill'] is None, 'DIRECT_REJECTION')
    proof = market.rows[contract, signal].execution.bar
    return dict(chart, at=first, known_at=known, day=bar.trading_day, market_size_compatible=True,
                same_session=(proof.trading_day,proof.session_open_at)==(bar.trading_day,bar.session_open_at),
                quote=raw_quote)


def pair(low, high, market):
    """Verify each actual order and terminal, then separate direct quote losses from other gates."""
    bridge = exits.attribute(low, high, market)
    books = [exits.group_book(r, market, exits.profile(r,None)) for r in (low,high)]
    for t, book in enumerate(books, 1):
        require(book['cost']==(D(1),t,t), 'COST')
        book['requests'] = exits.f.retry.attempts(book['report'])[2]
        book['risk'] = exits.legs.frag.recognize_risk(book['report'],book['rounds'])
    records, eligibility, outcomes = cohort.cohorts(bridge, *books, market)
    rows = []
    for row in records:
        key = row['anchor']
        one, two = (economics(book['rounds'].get(key)) for book in books)
        chart = physical_geometry(row,market)
        signal_day = market.rows[key[0],key[2]].execution.bar.trading_day
        entry_day = date.fromisoformat(one['open']['trading_day']) if one else signal_day
        rows.append(dict(anchor=key, match=row['matched'], group=row['group'], geometry=chart,
                         one=one,two=two,one_status=cohort.actual_result(row['low']),
                         two_status=cohort.actual_result(row['high']), signal_day=signal_day,
                         entry_quarter=quarter(entry_day), net_delta=D(row['net']),
                         quote_only=row['group']==DIRECT))
    require(sum((r['net_delta'] for r in rows),ZERO)==D(bridge['net']), 'OBSERVED_DELTA')
    return rows, dict(eligibility=eligibility,outcomes=outcomes, bridge=bridge['groups'],
                      net=bridge['net'], equity=[D(r['settled_net']) for r in (low,high)])


def population(items):
    """Cash and known marks for actual one-tick rounds. Tail uses completed rounds only."""
    closed = [r for r in items if r['one']['closed']]
    wins = sorted((r for r in closed if r['one']['net']>0), key=lambda r:(-r['one']['net'],order(r)))
    net = sum((r['one']['net'] for r in closed),ZERO)
    return dict(n=len(items), closed=len(closed), positions=len(items)-len(closed), closed_net=net,
                cash=sum((r['one']['cash'] for r in items),ZERO), mark=sum((r['one']['mark'] for r in items),ZERO),
                gain=sum((r['one']['net'] for r in wins),ZERO),
                loss=sum((r['one']['net'] for r in closed if r['one']['net']<0),ZERO),
                win=len(wins), loss_n=sum(r['one']['net']<0 for r in closed),
                flat_n=sum(r['one']['net']==0 for r in closed),
                top_wins=[(r['anchor'],r['one']['net']) for r in wins[:5]],
                closed_net_without_top={n:net-sum((r['one']['net'] for r in wins[:n]),ZERO) for n in (1,3,5)})


def ratios(n, d):
    return dict(count=n, total=d, rate=D(n)/D(d) if d else None)


def tail(rows):
    eligible = [r for r in rows if r['match']==MATCHED and r['one']]
    if not eligible:
        return dict(all=population([]), rejected=population([]), kept=population([]), upper_decile=[], strata={})
    missed = [r for r in eligible if r['quote_only']]
    kept = [r for r in eligible if not r['quote_only']]
    closed = [r for r in eligible if r['one']['closed']]
    top = sorted(closed,key=lambda r:(-r['one']['net'],order(r)))[:(len(closed)+9)//10]
    stats = {k:population(v) for k,v in (('all',eligible),('rejected',missed),('kept',kept))}
    by = {}
    for field, get in (('contract',lambda r:r['anchor'][0]), ('side',lambda r:r['anchor'][1]),
                       ('entry_quarter',lambda r:r['entry_quarter'])):
        groups = defaultdict(list)
        for row in missed:
            groups[get(row)].append(row)
        by[field] = {k:population(v) for k,v in sorted(groups.items())}
        for value in by[field].values():
            value['closed_net_without_group'] = stats['rejected']['closed_net']-value['closed_net']
        require(sum(x['closed_net'] for x in by[field].values())==stats['rejected']['closed_net'],
                'TAIL_GROUP_BRIDGE')
    n = stats['rejected']['closed']
    return dict(**stats, upper_decile=[dict(anchor=r['anchor'],net=r['one']['net'],rejected=r['quote_only']) for r in top],
                closed_rate=ratios(n,len(closed)), upper_decile_rate=ratios(sum(r['quote_only'] for r in top),len(top)),
                gross_win_rate=ratios(stats['rejected']['gain'],stats['all']['gain']),
                strata=by)


def geometry_table(items):
    measured = [r['geometry'] for r in items if r['geometry'] and r['geometry']['market_size_compatible']]
    stats = {}
    for field in ('closing_room_ticks','width_ticks','signed_body_ticks','opening_room_ticks','volume_multiple'):
        values = sorted(x[field] for x in measured)
        stats[field] = dict(min=values[0], median=median(values), max=values[-1]) if values else None
    return dict(n=len(items), measured=len(measured), price=stats,
                directions=Counter(x['directional_body'] for x in measured),
                width=Counter(x['width_bin'] for x in measured),
                volume=Counter(x['volume_bin'] for x in measured))


def scope(rows):
    quote_loss = [r for r in rows if r['quote_only']]
    both = [r for r in rows if r['match']==MATCHED and r['one'] and r['two']]
    dimensions = {'all':quote_loss, 'both_filled':both}
    for row in quote_loss:
        for k in (f"side/{row['anchor'][1]}",f"contract/{row['anchor'][0]}",f"quarter/{row['entry_quarter']}"):
            dimensions.setdefault(k,[]).append(row)
    return dict(tail=tail(rows), geometry={k:geometry_table(v) for k,v in dimensions.items()},
                outcomes=Counter(r['group'] for r in rows), matching=Counter(r['match'] for r in rows))


def cross_models(reference, local):
    """Compare anchoring and physical attempt facts without requiring identical model evidence IDs."""
    a,b = ({r['anchor']:r for r in group} for group in (reference,local))
    rows = []
    for key in sorted(a.keys()|b.keys(),key=lambda k:(k[2],k[0],k[1])):
        x,y = a.get(key),b.get(key)
        docs = [dict(one=r['one_status'],two=r['two_status'],mark=r['match'],direct=r['quote_only'],
                     open=r['one']['open']['fill_at'] if r['one'] else None,
                     net=r['one']['net'] if r['one'] else None) if r else None for r in (x,y)]
        geometry = [r['geometry'] if r else None for r in (x,y)]
        if all(geometry) and geometry[0]['at']==geometry[1]['at']:
            first,second = geometry
            require(all(first[k]==second[k] for k in ('bar_source','terms_source','day','open','high','low','close','volume')),
                    'CROSS_MODEL_SAME_MINUTE_IDENTITY')
            matched = 'SAME_MINUTE_AND_SIZE' if first['quantity']==second['quantity'] else 'SAME_MINUTE_DIFFERENT_SIZE'
        else:
            matched = 'DIFFERENT_OR_UNVERIFIED_MINUTE'
        rows.append(dict(anchor=key,reference=docs[0],local=docs[1],market=matched))
    require(len(rows)==len(a.keys()|b.keys()), 'COMPARISON_ANCHORS')
    fixed = [r for r in rows if r['reference'] and r['reference']['direct']]
    tagged = lambda d:'NO_TECHNICAL_APPLICATION' if d is None else 'SAME_DIRECT_QUOTE' if d['direct'] else d['mark']
    return dict(rows=rows, same_anchor=len(a.keys()&b.keys()), reference_only=len(a.keys()-b.keys()),
                local_only=len(b.keys()-a.keys()), ref_59=Counter(tagged(r['local']) for r in fixed),
                ref_59_rows=fixed)


def analyze(reference, local, market):
    """Return comparable native quote losses, actual PnL and strategy-path differences."""
    require(len(reference)==len(local)==2 and len(market.execution.rank1_by_day)==783 and
            max(market.execution.rank1_by_day)==LAST, 'SCOPE')
    require(all(r[k]==reference[0][k] for r in (*reference,*local)
                for k in ('minute_count','terms','factors','window')),'MARKET_BINDING')
    x,a = pair(*reference,market)
    y,b = pair(*local,market)
    require(sum(r['quote_only'] for r in x)==59,'REFERENCE_59')
    return _wire(dict(reference=dict(a,summary=scope(x),rows=x),local=dict(b,summary=scope(y),rows=y),
                      common=cross_models(x,y)))


def study():
    from scripts.research import subing_adaptive_local_account85 as local
    from scripts.research import subing_adaptive_verify81 as verifier

    head, mark, _ = (ROOT/'docs/research/subing-adaptive-path85.md').read_bytes().partition('\n## 结果\n'.encode())
    require(mark and sha256(head).hexdigest()==PLAN,'PROTOCOL')
    prepared = parent.chain.h.prepare(market_only=True)
    market = exits.f.retry.Market(prepared[0])
    ref_pins = [parent.PINS[parent.chain.PROBE,t] for t in (1,2)]
    local_pins = [local.PINS[t] for t in (1,2)]
    ref = [parent.read(parent.OUTPUT/'accounts',pin) for pin in ref_pins]
    new = [parent.read(local.OUTPUT/'accounts',pin) for pin in local_pins]
    replay = [verifier.restore_native(r,prepared[0],t) for t,r in enumerate(new,1)]
    return parent.store(OUTPUT,dict(protocol=PLAN,reference_accounts=ref_pins,local_accounts=local_pins,
                                    restore=replay,**analyze(ref,new,market))).stem


if __name__=='__main__':
    print(study(),flush=True)
