"""Independent fee-by-tick grid on the sealed rank59 continuous research account."""
from collections import Counter
from dataclasses import dataclass, replace
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.subing_original.account import _quote
from scripts.research import subing_adaptive_account59 as rank_account
from scripts.research import subing_adaptive_concentration59 as concentration
from scripts.research import subing_adaptive_continuous56 as continuous
from scripts.research import subing_adaptive_cost52 as cost52
from scripts.research import subing_adaptive_holding53 as holding
from scripts.research import subing_adaptive_levers52 as levers
from scripts.research import subing_adaptive_retry58 as retry

ROOT = continuous.w.f.ROOT
OUTPUT = ROOT/'output/subing-adaptive-60/friction'
PLAN = '94da080153e9eec1b6c10d2b393dd217d4c9a04f78ab9ffa8261b6c0ea8e783c'
SOURCE = 'dbbcaa7bbb33b0d85d2925fd1753c32b088ade038eab8ab1cd672629dacbc11a'
VERSION = 'subing_adaptive60_rank59_continuous_fee_tick_grid_v1'
LEVELS = ('base','medium','high')
COSTS = tuple(continuous.base.costs.PROFILES[k] for k in LEVELS)
DIAGONAL = {pair:key for pair,key in zip(COSTS,LEVELS,strict=True)}
ZERO = D(0)
AT = continuous.AT


def require(ok, reason):
    if not ok:
        raise ValueError('FRICTION60_' + reason)


def protocol():
    raw = (ROOT/'docs/research/subing-adaptive-friction60.md').read_bytes()
    locked, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(locked).hexdigest()==PLAN and COSTS==((D(1),1),(D('1.5'),2),(D(2),3)), 'PLAN')
    matrix = holding.read(rank_account.OUTPUT,SOURCE)
    require((matrix['protocol'],matrix['parent'],matrix['model'])==
            (rank_account.PLAN,rank_account.d.report.SUMMARY,rank_account.rank.PLAN),'SOURCE')
    prior = rank_account.protocol()
    references = {}
    for row in matrix['results']:
        key = row['cost']
        require(key in LEVELS and key not in references and row['parent']==prior[key]['account'],'PARENT')
        ordinary = holding.read(continuous.OUTPUT/'accounts',row['parent'])
        ranked = holding.read(rank_account.OUTPUT/'accounts',row['account'])
        require((ranked['protocol'],ranked['arm'],ranked['mode'],ranked['costs'],ranked['parent'])==
                (rank_account.PLAN,'rank59','short',key,row['parent']), 'ACCOUNT')
        references[key] = row['account'],ranked,ordinary
    require(set(references)==set(LEVELS),'DIAGONAL')
    return references


def key(factor, ticks):
    return DIAGONAL.get((factor,ticks),f'fee{str(factor).replace(".","p")}_tick{ticks}')


def start(prepared, references, factor, ticks):
    profile = key(factor,ticks)
    control = references[DIAGONAL.get((factor,ticks),'base')]
    run = continuous.Replay(prepared,'Q','short',control[1]['costs'])
    rank_account.adapt(run,control[2])
    book = run.book
    require((book.run_id,run.signal_hash,run.scale_hash,run.policy)==
            tuple(control[1][k] for k in ('run_id','signals','scale','version')) and not book.tape, 'RANK59_PREFIX')
    if (factor,ticks) not in DIAGONAL:
        run.profile = profile
        run.minutes = tuple(continuous.base.costed(prepared[0].minutes,factor))
        run.policy += ':'+VERSION+':'+PLAN
        identity = continuous.w.payload_hash((book.run_id,PLAN,SOURCE,factor,ticks,run.signal_hash,run.scale_hash))
        run.book = type(book)(identity,replace(book.policy,slippage_ticks=ticks),calendar=book.calendar)
    return run


def rerun(prepared, references, factor, ticks):
    run = start(prepared,references,factor,ticks)
    body = continuous.audited_report(run.drive())
    if (factor,ticks) in DIAGONAL:
        digest,source,ordinary = references[run.profile]
        body.update(protocol=rank_account.PLAN,parent=source['parent'],model=rank_account.rank.PLAN)
        require(continuous.w.payload_hash(body)==digest,'DIAGONAL_REPLAY')
        return digest,source
    body.update(protocol=PLAN,source=SOURCE,fee_factor=factor,slippage_ticks=ticks)
    digest = continuous.base.entry.store(OUTPUT/'accounts',body).stem
    return digest,holding.read(OUTPUT/'accounts',digest)


@dataclass(frozen=True)
class Round:
    path: object
    legs: tuple
    realized: D
    floating: D
    close_floating: D

    @property
    def shape(self):
        return tuple((x['fill_at'],x['action'],x['quantity']) for x in self.legs)

    @property
    def settled(self):
        return self.realized+self.floating


def audit_rounds(report, market, factor, ticks):
    ledger = holding.Ledger(report)
    result = {}
    positions = {x['position_id']:x for x in report['positions']}
    for path in ledger.rounds.values():
        key = (path.contract,path.side,AT(path.signal_at))
        require(key not in result,'ROUND_ID')
        opening, sign = path.opening, (1 if path.side=='LONG' else -1)
        legs = path.opening,*path.exits
        net = ZERO
        for leg in legs:
            row = market.rows[path.contract,AT(leg['fill_at'])]
            bar,terms = row.execution.bar,row.execution.facts
            opening_leg = leg is opening
            quote, reason = _quote(row,path.side,opening_leg,ticks)
            fee_kind = ('open' if opening_leg else
                        'close_today' if opening['trading_day']==leg['trading_day'] else 'close')
            n = leg['quantity']
            gross = ZERO if opening_leg else sign*n*(quote-D(opening['price']))*terms.multiplier
            fee = terms.fees.amount(fee_kind,quote,terms.multiplier)*factor*n
            pending, = [x for x in ledger.orders[leg['decision_id']] if x['status']=='PENDING']
            scaled = continuous.base.costs._scaled_schedule(terms.fees,factor)
            require(reason is None and (D(leg['price']),D(leg['gross']),D(leg['fee']),leg['fee_kind'])==
                    (quote,gross,fee,fee_kind) and (leg['bar_source'],leg['execution_source'],leg['fee_source'])==
                    (bar.source_identity,terms.source_id,scaled.source_id) and
                    AT(leg['fill_at'])>max(AT(pending['at']),row.facts_known_at) and
                    n<=bar.volume and (not opening_leg or row.active_rank1 and n==4*row.minimum_order),
                    'LEG_PROOF')
            net += gross-fee
        daily_mark, close_mark = ZERO,ZERO
        if not path.closed:
            bar,facts = market.end.execution.bar,market.end.execution.facts
            pos = positions[path.position]
            require(path.contract==pos['contract']==bar.physical_contract and path.side==pos['side'] and
                    all(D(lot['price'])==D(opening['price']) and lot['trading_day']==opening['trading_day']
                        for lot in pos['lots']), 'TERMINAL_PHYSICAL')
            settle = market.execution.physical_settlement[path.contract,bar.trading_day]
            daily_mark,close_mark = (sum((sign*lot['quantity']*(price-D(lot['price']))*facts.multiplier
                                      for lot in pos['lots']),ZERO) for price in (settle,bar.close))
        result[key] = Round(path,legs,net,daily_mark,close_mark)
    daily = report['daily'][-1]
    require((sum(x.realized for x in result.values()),sum(x.settled for x in result.values()),
             sum(x.realized+x.close_floating for x in result.values()))==
            (D(daily['cash'])-1_000_000,D(report['settled_net']),D(daily['close_equity'])-1_000_000),'BALANCES')
    return result


def attempt_key(row):
    return row['contract'],row['side'],AT(row['at'])


def snapshot(report):
    entries,events,_ = retry.attempts(report)
    return {attempt_key(row):row for row in entries.values()},events


def reduced_quote(row, side, opening, prior_ticks, ticks):
    price, issue = _quote(row,side,opening,ticks)
    prev, prior_issue = _quote(row,side,opening,prior_ticks)
    return dict(prior=prev,price=price,prior_issue=prior_issue,issue=issue,
                source=row.execution.bar.source_identity,at=row.execution.bar.bar_end,
                low=row.execution.bar.low,high=row.execution.bar.high)


def no_attempt_reason(anchor, snapshot_value, market, prior_ticks, ticks):
    attempts,events = snapshot_value
    row = attempts[anchor]
    if row['status']!='QUEUED':
        return row['status'],None
    history = events[row['request_id']]
    terminal = next((e for e in history if e['status'] in ('FILLED','REJECTED','EXPIRED','CANCELLED')),None)
    if terminal and terminal['reason']=='SLIPPAGE_OUTSIDE_BAR':
        m = market.rows[anchor[0],AT(terminal['at'])]
        evidence = reduced_quote(m,anchor[1],True,prior_ticks,ticks)
        require(evidence['issue']=='SLIPPAGE_OUTSIDE_BAR','OPEN_REJECT_QUOTE')
        return terminal['reason'],evidence
    return ':'.join((terminal['status'],terminal['reason'])) if terminal else 'OPEN_PENDING',None


def gate_changes(before, after):
    def gate(pair):
        return {(k,v['status']) for k,v in pair[0].items() if v['status'].startswith('P7')}
    b,s = gate(before),gate(after)
    return dict(removed=sorted(b-s),added=sorted(s-b))


def path_compare(old, new, b_runs, s_runs, market, prior_ticks, ticks):
    b_attempts,s_attempts = snapshot(old),snapshot(new)
    require(b_attempts[0].keys()==s_attempts[0].keys(),'SIGNAL_ATTEMPTS')
    rows = []
    for anchor in sorted(b_runs.keys()|s_runs.keys()):
        b,s = b_runs.get(anchor),s_runs.get(anchor)
        if b and s:
            component = 'SAME_LEG_PATH' if b.shape==s.shape else 'CHANGED_COMMON_PATH'
            reason,evidence = None,None
            quotes = {}
            for leg in s.legs[1:]:
                for event in s_attempts[1][leg['decision_id']]:
                    if (event['status']=='UNFILLED' and event['reason']=='SLIPPAGE_OUTSIDE_BAR'
                            and AT(event['at'])<AT(leg['fill_at'])):
                        quote = reduced_quote(market.rows[anchor[0],AT(event['at'])],anchor[1],False,prior_ticks,ticks)
                        require(quote['issue']=='SLIPPAGE_OUTSIDE_BAR','EXIT_REJECT_QUOTE')
                        if quote['prior_issue'] is None:
                            quotes[leg['decision_id'],event['at']] = quote
            delays = list(quotes.values())
        else:
            component = 'BASE_ONLY' if b else 'NEW_ONLY'
            delays = []
            # Price both quote schedules on the actual missing account's event.
            first,second = (prior_ticks,ticks) if b else (ticks,prior_ticks)
            reason,evidence = no_attempt_reason(anchor,s_attempts if b else b_attempts,market,first,second)
            if evidence is not None:
                survivor = b if b else s
                evidence['other_fill_same_minute'] = AT(survivor.legs[0]['fill_at'])==evidence['at']
        actual = (s.settled if s else ZERO)-(b.settled if b else ZERO)
        rows.append(dict(anchor=anchor,component=component,reason=reason,open_quote=evidence,exit_delays=delays,
                         realized=(s.realized if s else ZERO)-(b.realized if b else ZERO),delta=actual,
                         before_legs=b.legs if b else (),after_legs=s.legs if s else ()))
    require(sum(x['delta'] for x in rows)==D(new['settled_net'])-D(old['settled_net']),'PATH_BRIDGE')
    def recovery(report):
        return {(v['evidence']['contract'],v['evidence']['known_at'],v['allowed'])
                for v in report['projections']['recoveries']}
    old_recovery,new_recovery = recovery(old),recovery(new)
    return dict(paths=rows, counts=Counter(x['component'] for x in rows), p7=gate_changes(b_attempts,s_attempts),
                recoveries=dict(removed=sorted(old_recovery-new_recovery),added=sorted(new_recovery-old_recovery)),
                same_price_boundary_losses=sum(r['component']=='BASE_ONLY' and r['open_quote'] is not None and
                    r['open_quote']['prior_issue'] is None and r['open_quote']['other_fill_same_minute'] for r in rows))


def inspect(prepared, references, accounts):
    market = retry.Market(prepared[0])
    receipts, standards, metrics = {},{},{}
    for (factor,ticks),(identity,report) in accounts.items():
        source = references['base'][1]
        require(all(report[k]==source[k] for k in ('signal_decisions','factors','scale','terms','minute_count','mode','arm'))
                and [d['day'] for d in report['daily']]==list(map(str,sorted(prepared[0].settlement))), 'GRID_INPUT')
        name = key(factor,ticks)
        rounds = audit_rounds(report,market,factor,ticks)
        stats = continuous.w.inspect(report,market.end)
        receipts[factor,ticks] = rounds
        standards[factor,ticks] = report
        metrics[name] = dict(account=identity,fee_factor=factor,ticks=ticks,
                            relative_dd=continuous.equity_path(report,prepared[0]),**stats)
    reference_rounds = receipts[COSTS[0]]
    leaders = sorted((k for k,r in reference_rounds.items() if r.path.closed),
                     key=lambda k:(-reference_rounds[k].realized,k[2],k[0],k[1]))[:2]
    require(len(leaders)==2 and all(reference_rounds[a].realized>0 for a in leaders),'TWO_WINNERS')
    for coords,rows in receipts.items():
        report = standards[coords]
        winners = []
        for anchor in leaders:
            pat = rows.get(anchor)
            if pat:
                winners.append(dict(anchor=anchor,filled=True,closed=bool(pat.path.closed),cash=pat.realized,
                                    settlement=pat.settled,legs=pat.legs))
            else:
                reason,quoted = no_attempt_reason(anchor,snapshot(report),market,1,coords[1])
                winners.append(dict(anchor=anchor,filled=False,reason=reason,quote=quoted))
        metrics[key(*coords)]['winners'] = winners
    rectangles = {}
    for low, high in ((0,1),(0,2),(1,2)):
        rate0,ticks0 = COSTS[low]
        rate1,ticks1 = COSTS[high]
        configs = ((rate0,ticks0),(rate1,ticks0),(rate0,ticks1),(rate1,ticks1))
        names = [key(*cfg) for cfg in configs]
        components = {field:levers.split(*(metrics[name][field] for name in names))
                      for field in ('net','realized','floating','close')}
        # Store all four sides so fee effects can be read at either tick scale.
        edges = {}
        for a,b in ((0,1),(0,2),(1,3),(2,3),(0,3)):
            left,right = configs[a],configs[b]
            edge = path_compare(standards[left],standards[right],receipts[left],receipts[right],market,left[1],right[1])
            edges[f'{names[a]}:{names[b]}'] = edge
        rectangles[f'{LEVELS[low]}:{LEVELS[high]}'] = dict(corners=names,contributions=components,edges=edges)
    return dict(protocol=PLAN,source=SOURCE,leaders=leaders,cells=metrics,rectangles=rectangles)


def study():
    references = protocol()
    prepared = continuous.prepare()
    pairs = (*COSTS, *((factor,tick) for factor,_ in COSTS for _,tick in COSTS if (factor,tick) not in DIAGONAL))
    accounts = {}
    for factor,tick in pairs:
        digest,report = rerun(prepared,references,factor,tick)
        accounts[factor,tick] = digest,report
        print(key(factor,tick),digest,report['settled_net'],flush=True)
    require(len({digest for digest,_ in accounts.values()})==len(accounts)==9,'GRID')
    return continuous.base.entry.store(OUTPUT,inspect(prepared,references,accounts))


if __name__=='__main__':
    print(study())
