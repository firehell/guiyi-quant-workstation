"""Reconcile the fixed March JM position exposure under the reviewed dated rules."""
import json
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import ResearchPolicy, _quote
from scripts.research import subing_adaptive_episodes82 as episodes
from scripts.research.subing_adaptive_verify81 import restore_account
from scripts.research import subing_original_cost99 as cost
from scripts.research import subing_original_execution94 as execution
from scripts.research import subing_original_replay84 as archived
from scripts.research import subing_original_terms99 as terms

PLAN = 'f07f10d88ebf7f2dacf0bcff7a252eed96d4e6e5e5e10fd434b3e8f8de21dfed'
POLICY = 'subing_original_research_march_exposure100_v1'
DOC = cost.ROOT/'docs/research/subing-original-exposure100.md'
COST_PIN = '2f30fd1bc458f742e2cc8ec21c4f47d5b71908d6ddf8bdcf9ee8f2b9a52ac534'
DAYS, CONTRACT = cost.DAYS, cost.CONTRACT
HEAD = date(2026,3,13)
TICKS = (1,2)
PINS = {1:'ad40bc800c8b939b7271668d187448092e78fd84a60cd89c63622d09114a67d3',
        2:'2ad0b1641bb84dd9815fdc9f9fdd947a5fb56854ba189949d3f36b4bfa9b4ee7'}
Account = archived.chain.base.p9.Account


def require(ok, code):
    if not ok:
        raise ValueError('EXPOSURE100_'+code)


def check_plan():
    require(sha256(DOC.read_bytes().partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PLAN')


def check_cost_proof(march, costs):
    review = archived.read(cost.OUTPUT,COST_PIN)
    require(review['source94']==march.sources['snapshot'] and review['contract']==CONTRACT and
            [r['cost'] for r in review['rows']]==[_wire(asdict(c)) for c in costs.values()],
            'COST99_PROOF_DRIFT')


def bind(full, march, costs):
    """Retain P9 physical fact identities while using exact-day market order bounds."""
    require(tuple(costs)==tuple(march.rank1_by_day)==DAYS and
            all(full.rank1_by_day[d]==march.rank1_by_day[d]==CONTRACT and
                full.physical_settlement[CONTRACT,d]==march.physical_settlement[CONTRACT,d] for d in DAYS),
            'MARKET_DAYS_AND_SETTLEMENTS')
    relevant = tuple(m for m in full.minutes if m.execution.bar.trading_day in costs)
    require(relevant==march.minutes,'FIXED_MARKET_MINUTES')
    require(tuple(row for row in full.calendar if row.sessions[0].trading_day in costs)==march.calendar,
            'FIXED_SESSIONS')
    comparison = cost.compare(costs,march)
    require(not comparison['counts']['trading_value_differences'],'ARCHIVED_TRADING_TERMS')
    require(all(c.rank1 and c.contract==CONTRACT and c.trading_day==d and c.order_terms_sha256 and
                c.market_order_status=='EXACT_DAY_REVIEWED_MARKET_ORDER_RULE' and
                all(type(n) is int and n>0 for n in (c.market_minimum_order,c.market_maximum_order,c.daily_opening_cap))
                and c.market_minimum_order<=c.market_maximum_order for d,c in costs.items()),'DATED_MARKET_TERMS')
    revised = {m:replace(m,minimum_order=costs[m.execution.bar.trading_day].market_minimum_order,
                         maximum_order=costs[m.execution.bar.trading_day].market_maximum_order) for m in relevant}
    full = replace(full,minutes=tuple(revised[m] if m.execution.bar.trading_day in costs else m for m in full.minutes))
    return full, replace(march,minutes=tuple(revised.values()),
                         sources=march.sources | {'witnesses':tuple(dict(contract=CONTRACT,day=d,cost=asdict(c))
                                                                    for d,c in costs.items())})


class MarketBoundsAccount(Account):
    """Replay original receipts and fail closed on newly audited execution constraints."""
    def __init__(self, run_id, policy, *, calendar, costs):
        super().__init__(run_id,policy,calendar=calendar)
        self.costs = costs
        self.opened = Counter()
        self.head = None

    def _minute_batch(self, rows):
        if self.head is None and rows[0].execution.bar.trading_day in self.costs:
            self.head = dict(day=self.day,at=self.last_at,cash=self.cash,quantity=sum(p.quantity for p in self.positions.values()),
                             pending_opens=len(self.pending_opens),pending_exits=len(self.pending_exits),
                             p7=dict(counters=self.risk.counters,halted_products=self.risk.halted_products,
                                     daily_halt=self.risk.daily_halt,clear_required=self.risk.clear_required))
        super()._minute_batch(rows)

    def _append_fill(self, decision, row, received, side, action, quantity, price, fee_kind, gross):
        day = row.execution.bar.trading_day
        c = self.costs.get(day)
        counted = c is not None and action=='OPEN'
        if counted:
            require(self.opened[day]+quantity<=c.daily_opening_cap,'NATIVE_DAILY_OPENING_CAP')
        super()._append_fill(decision,row,received,side,action,quantity,price,fee_kind,gross)
        if counted:
            self.opened[day] += quantity


def amount(position, mark, multiplier):
    if position is None:
        return D(0)
    side,_,price,_,quantity = position
    return (1 if side=='LONG' else -1)*(mark-price)*multiplier*quantity


def apply_leg(position, leg, multiplier=None):
    """Project inventory using receipts, then optionally verify gross and fee classification."""
    q = leg.quantity
    require(type(q) is int and q>0 and leg.side in ('LONG','SHORT'),'LEG_IDENTITY')
    if leg.action=='OPEN':
        require(position is None and leg.gross==0 and leg.fee_kind=='open','OPEN_INVENTORY')
        return leg.side,leg.contract,leg.price,leg.trading_day,q
    require(leg.action in ('REDUCE','CLEAR') and position is not None,'EXIT_INVENTORY')
    side,contract,price,day,qty = position
    require((side,contract)==(leg.side,leg.contract) and q<=qty and leg.trading_day>=day and
            leg.fee_kind==('close_today' if leg.trading_day==day else 'close'),'EXIT_SIDE_OR_FEE_KIND')
    if multiplier is not None:
        require(leg.gross==amount((side,contract,price,day,q),leg.price,multiplier),'EXIT_GROSS')
    return (side,contract,price,day,qty-q) if q<qty else None


def market_leg(leg, minute, c, ticks):
    bar,f = minute.execution.bar,minute.execution.facts
    require((leg.contract,leg.trading_day,leg.bar_end,leg.fill_at,leg.bar_source,leg.execution_source,leg.fee_source)==
            (bar.physical_contract,bar.trading_day,bar.bar_end,minute.received_at,bar.source_identity,f.source_id,
             f.fees.source_id),'FILL_MARKET_IDENTITY')
    require(0<leg.quantity<=bar.volume and c.market_minimum_order<=leg.quantity<=c.market_maximum_order,
            'FILL_VOLUME_OR_MARKET_BOUNDS')
    price,reason = _quote(minute,leg.side,leg.action=='OPEN',ticks)
    require(reason is None and leg.price==price,'FILL_QUOTE')
    fee = c.fees.amount(leg.fee_kind,price,f.multiplier)*leg.quantity
    require(leg.fee==fee,'FILL_FEE')
    return asdict(leg) | dict(minute_volume=bar.volume,market_min=c.market_minimum_order,
                              market_max=c.market_maximum_order,market_terms=c.order_terms_sha256,
                              dated_cost=c.row_sha256,fee_recomputed=fee)


def clock_status(c, at, phase):
    try:
        c.require_as_of(at,trading_day=c.trading_day,phase=phase)
    except cost.CostBlocked as exc:
        return exc.code
    return 'CLOCK_PROVEN'


def audit(report, full, march, costs, ticks):
    """Reconstruct the unchanged full P9 tape and reconcile the requested daily exposure."""
    require(ticks in TICKS and report['terms']==full.sources['snapshot'],'ACCOUNT_TERMS')
    policy = ResearchPolicy(('jm',),slippage_ticks=ticks)
    book = MarketBoundsAccount(report['run_id'],policy,calendar=full.calendar,costs=costs)
    restoration = restore_account(report,full,book,expected_ticks=(ticks,ticks))
    observed = {date.fromisoformat(r['day']):r for r in report['daily'] if r['day']>=str(HEAD)}
    require(tuple(observed)==(HEAD,*DAYS) and book.head is not None,'ACCOUNT_DAILY_WINDOW')
    inventory = None
    cash = policy.initial_cash
    by_day = defaultdict(list)
    for leg in book.fills:
        if leg.trading_day<=HEAD:
            inventory = apply_leg(inventory,leg)
            cash += leg.gross-leg.fee
        else:
            require(leg.trading_day in costs,'FILL_AFTER_HEAD_SCOPE')
            by_day[leg.trading_day].append(leg)
    head = observed[HEAD]
    starting_inventory = inventory
    start_lots = starting_inventory[-1] if starting_inventory else 0
    require((book.head['day'],book.head['at'],book.head['cash'],book.head['quantity'])==
            (HEAD,archived.AT(head['at']),D(head['cash']),head['open_quantity']) and
            (cash,start_lots)==(book.head['cash'],book.head['quantity']),'REPLAYED_OPENING_INVENTORY')
    minute_at = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m for m in march.minutes}
    closes = {m.execution.bar.trading_day:m for m in march.minutes if m.active_rank1}
    days,legs = [],[]
    volume_used = Counter()
    for day,c in costs.items():
        opened, fees, gross = 0,D(0),D(0)
        for leg in by_day[day]:
            key = leg.contract,leg.bar_end
            require(key in minute_at,'FILL_MISSING_MINUTE')
            minute = minute_at[key]
            proof = market_leg(leg,minute,c,ticks)
            volume_used[key] += leg.quantity
            require(volume_used[key]<=proof['minute_volume'],'TOTAL_MINUTE_EXECUTION_VOLUME')
            if leg.action=='OPEN':
                require(leg.quantity==4*c.market_minimum_order and minute.active_rank1,'OPEN_SIZE_OR_ROLE')
                opened += leg.quantity
            inventory = apply_leg(inventory,leg,minute.execution.facts.multiplier)
            fees += leg.fee
            gross += leg.gross
            legs.append(proof | dict(opened_day_to_fill=opened,volume_used_minute=volume_used[key]))
        require(opened==book.opened[day] and opened<=c.daily_opening_cap,'DAILY_OPENING_CAP')
        cash += gross-fees
        m = closes[day]
        bar,f = m.execution.bar,m.execution.facts
        mark = march.physical_settlement[CONTRACT,day]
        qty = inventory[-1] if inventory else 0
        side = inventory[0] if inventory else None
        require(not qty or inventory[1]==CONTRACT,'PHYSICAL_SETTLEMENT_OWNER')
        equity = cash + amount(inventory,mark,f.multiplier)
        mark_equity = cash + amount(inventory,bar.close,f.multiplier)
        old = observed[day]
        require((bar.bar_end,bar.session_close_at,cash,qty,mark,equity,mark_equity)==
                (archived.AT(old['at']),archived.AT(old['at']),D(old['cash']),old['open_quantity'],D(old['settlement']),
                 D(old['equity']),D(old['close_equity'])),'DAILY_CASH_MARK_AND_EQUITY')
        require(cash==book.daily[day]['cash'] and mark_equity==book.daily[day]['equity'],'NATIVE_DAILY_PROJECTION')
        trading_ratio = getattr(c,side.lower()+'_margin_ratio') if qty else None
        settle_ratio = getattr(c,'settlement_'+side.lower()+'_margin_ratio') if qty else None
        margin = mark*f.multiplier*qty*settle_ratio if qty else D(0)
        trading_margin = mark*f.multiplier*qty*trading_ratio if qty else D(0)
        require(not qty or margin<=equity,'INSUFFICIENT_SETTLEMENT_EQUITY')
        days.append(dict(day=day,contract=CONTRACT,at=bar.bar_end,cash=cash,close_equity=mark_equity,
                         settlement=mark,equity=equity,open_quantity=qty,side=side,opened=opened,
                         daily_opening_cap=c.daily_opening_cap,fees=fees,gross=gross,settlement_ratio=settle_ratio,
                         settlement_margin=margin,trading_ratio_at_settlement=trading_ratio,
                         trading_margin_at_settlement=trading_margin,free_settlement_equity=equity-margin,
                         published_trading=clock_status(c,bar.bar_end,'trading'),
                         published_settlement=clock_status(c,bar.bar_end,'settlement'),
                         has_settlement_rate_change=bool(c.settlement_changes)))
    if not start_lots:
        check = terms.audit_settlement(march,dict(daily=days,fills=legs))
        require(all((a['day'],a['lots'],a['opened'],a['settlement_margin'],a['equity'])==
                    (b['day'],b['open_quantity'],b['opened'],b['settlement_margin'],b['equity'])
                    for a,b in zip(check,days,strict=True)),'TERMS99_SETTLEMENT_PARITY')
    return dict(restoration=restoration,head=book.head,starting_inventory=starting_inventory,
                terms99_settlement_checked=not start_lots,days=days,legs=legs)


def supplemental_inventory():
    """Inventory fixed independent episodes for actual exposure on the two rate-change dates."""
    days = {date(2026,3,23),date(2026,3,24)}
    result = []
    for ticks in TICKS:
        for at,pin in sorted(episodes.index(ticks).items()):
            if not DAYS[0]<=at.date()<=max(days):
                continue
            report = episodes.read(episodes.OUTPUT/'accounts',pin)
            exposure = [r for r in report['daily'] if date.fromisoformat(r['day']) in days and r['open_quantity']]
            result.append(dict(ticks=ticks,signal=at,account=pin,exposure=exposure))
    return result


def study():
    check_plan()
    costs = cost.cost_days(cost.default_index(),CONTRACT,DAYS)
    exercise = execution.archived(dict.fromkeys(DAYS,CONTRACT))
    check_cost_proof(exercise,costs)
    full,march = bind(archived.chain.h.prepare(market_only=True)[0],exercise,costs)
    accounts = {}
    for ticks,pin in PINS.items():
        require(pin==archived.PINS[archived.chain.PROBE,ticks],'FROZEN_ACCOUNT_PIN')
        report = archived.read(archived.OUTPUT/'accounts',pin)
        accounts[ticks] = audit(report,full,march,costs,ticks) | dict(account=pin)
    return _wire(dict(policy=POLICY,plan=PLAN,contract=CONTRACT,source=exercise.sources['snapshot'],
                      dated_costs=[dict(day=d,row=c.row_sha256,rules=c.order_terms_sha256) for d,c in costs.items()],
                      accounts=accounts,episodes82=supplemental_inventory()))


if __name__=='__main__':
    report = study()
    print(json.dumps(report | {'sha256':payload_hash(report)},ensure_ascii=False,indent=2))
