"""Exact-day JM cost provenance, with distinct trading and settlement margins."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, time
from decimal import Decimal as D, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import re

from app.backtest_center.errors import BacktestError
from app.backtest_center.historical_plus_costs import read_cost_slice
from app.backtest_center.plus_costs import DatedCosts, reviewed_cost_path
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.paper import FeeSchedule
from scripts.research import subing_original_execution94 as prior
from scripts.research.subing_original_settlement37 import default_index

ROOT = prior.roll.ROOT
OUTPUT = ROOT/'output/subing-original-99/cost'
POLICY = 'subing_original99_jm_exact_day_backtest_cost_v1'
DAYS = tuple(date(2026,3,d) for d in (16,17,18,19,20,23,24,25,26,27,30,31))
CONTRACT = 'JM2605'
SHA = re.compile(r'[0-9a-f]{64}')
MARGINS = ('long_margin_ratio','short_margin_ratio')
COMMISSIONS = ('open_commission','close_commission','close_commission_today')
FORWARD_END = datetime.combine(prior.FORWARD[1],time(15),prior.roll.SHANGHAI)
TIMING_WITNESS = 'bf39b07af272e28d7cad03fff52cd28bf59272673e71cbe534237466486906b6'


class CostBlocked(ValueError):
    def __init__(self, code):
        super().__init__('COST99_'+code)
        self.code = code


def require(ok, code):
    if not ok:
        raise CostBlocked(code)


def now_shanghai():
    return datetime.now(prior.roll.SHANGHAI)


def scope(contract, days):
    require(isinstance(contract,str) and prior.CONTRACT.fullmatch(contract) and days and
            all(type(day) is date for day in days) and tuple(sorted(set(days)))==days,'EXACT_CONTRACT_AND_DAYS')
    now = now_shanghai()
    if all(prior.FORWARD[0]<=day<=prior.FORWARD[1] for day in days):
        require(now>FORWARD_END,'FORWARD_WINDOW_NOT_COMPLETED')
    else:
        require(all(day<now.date() for day in days),'TRADING_DAY_NOT_COMPLETED')
        require(all(date(2023,1,1)<=day<=prior.REHEARSAL[1] for day in days),'RESEARCH_SCOPE')


def decimal(raw, *, zero=False):
    require(isinstance(raw,(str,int,D)) and type(raw) is not bool,'DECIMAL_FIELD')
    try:
        n = D(raw)
    except InvalidOperation:
        raise CostBlocked('DECIMAL_FIELD') from None
    require(n.is_finite() and (n>=0 if zero else n>0),'DECIMAL_FIELD')
    return n


def quantity(raw):
    n = decimal(raw)
    require(n==n.to_integral_value(),'ORDER_QUANTITY')
    return int(n)


@dataclass(frozen=True)
class Change:
    field: str
    phase: str
    source: str
    source_reference_sha256: str
    row: int
    successor: date | None = None
    successor_provider_sha256: str | None = None
    effective_at: datetime | None = None
    available_at: datetime | None = None


@dataclass(frozen=True)
class DatedCost:
    contract: str
    trading_day: date
    minimum_order: int
    maximum_order: int
    long_margin_ratio: D
    short_margin_ratio: D
    fees: FeeSchedule
    commission_type: str
    settlement_long_margin_ratio: D
    settlement_short_margin_ratio: D
    index_sha256: str
    member_sha256: str
    row_sha256: str
    provider_sha256: str
    rank1: bool
    switch_close_candidate: bool
    trading_changes: tuple[Change,...]
    settlement_changes: tuple[Change,...]
    market_minimum_order: int | None = None
    market_maximum_order: int | None = None
    daily_opening_cap: int | None = None
    order_terms_sha256: str | None = None
    market_order_status: str = 'MARKET_ORDER_PROOF_MISSING'
    available_at: datetime | None = None
    settlement_available_at: datetime | None = None

    def require_as_of(self, at, *, trading_day, phase='trading'):
        """Only an explicit same-day proof with a causal clock may drive research execution."""
        require(type(trading_day) is date and trading_day==self.trading_day,'DATED_COST_MISMATCH')
        require(isinstance(at,datetime) and at.utcoffset() is not None,'AWARE_CLOCK')
        require(phase in ('trading','settlement'),'COST_PHASE')
        settling = phase=='settlement'
        changes = self.settlement_changes if settling else self.trading_changes
        code = 'SETTLEMENT_CHANGE_CLOCK_UNPROVEN' if settling else 'TRADING_CHANGE_CLOCK_UNPROVEN'
        require(all(c.effective_at is not None and c.available_at is not None
                    and c.effective_at.utcoffset() is not None and c.available_at.utcoffset() is not None
                    for c in changes),code)
        require(all(c.effective_at<=at and c.available_at<=at for c in changes),'CHANGE_NOT_YET_EFFECTIVE_OR_KNOWN')
        available = self.settlement_available_at if settling else self.available_at
        require(available is not None and available.utcoffset() is not None,'TERMS_AVAILABILITY_CLOCK_UNPROVEN')
        require(available<=at,'COST_NOT_YET_KNOWN')
        return self


def change_rows(raw, day, *, settlement):
    require(isinstance(raw,dict),'CHANGE_FIELDS')
    out = []
    for field,row in sorted(raw.items()):
        allowed = MARGINS if settlement else (*MARGINS,*COMMISSIONS,'commission_type','min_order_quantity','max_order_quantity')
        require(field in allowed and isinstance(row,dict) and isinstance(row.get('source'),str)
                and bool(row['source']) and type(row.get('row')) is int and row['row']>=0
                and isinstance(row.get('phase'),str) and bool(row['phase']),'CHANGE_EVIDENCE')
        successor, provider = None,None
        if settlement:
            try:
                successor = date.fromisoformat(row.get('successor',''))
            except (TypeError,ValueError):
                raise CostBlocked('CHANGE_SUCCESSOR') from None
            provider = row.get('successor_provider_sha256')
            require(row['phase']=='preceding_close_settlement' and successor>day and
                    isinstance(provider,str) and SHA.fullmatch(provider),'CHANGE_SUCCESSOR')
        origin = Path(row['source'])
        out.append(Change(field,row['phase'],origin.name,payload_hash(row['source']),row['row'],successor,provider))
    require(len({(r.successor,r.successor_provider_sha256) for r in out})<=1,'CHANGE_SUCCESSOR_CONFLICT')
    return tuple(out)


def typed(contract, day, row, index_sha, member_sha):
    """Bind and type one exact archive row without inferring publication or exchange rules."""
    require(isinstance(row,dict) and (row.get('contract'),row.get('trading_date'))==(contract,str(day)) and
            type(row.get('rank1')) is bool and type(row.get('switch_close_candidate')) is bool,'ROW_IDENTITY')
    provider = row.get('provider_sha256')
    require(all(isinstance(s,str) and SHA.fullmatch(s) for s in (index_sha,member_sha,provider)),'COST_LINEAGE')
    lo,hi = (quantity(row.get(k)) for k in ('min_order_quantity','max_order_quantity'))
    require(lo<=hi,'ORDER_QUANTITY')
    kind = row.get('commission_type')
    require(kind in ('by_money','by_volume'),'COMMISSION_TYPE')
    unit = ((lambda amount:(amount,D(0))) if kind=='by_money' else (lambda amount:(D(0),amount)))
    fees = [n for key in COMMISSIONS for n in unit(decimal(row.get(key),zero=True))]
    daily = tuple(decimal(row.get(k)) for k in MARGINS)
    settle = row.get('settlement_margin')
    require(isinstance(settle,dict) and set(settle)==set(MARGINS),'SETTLEMENT_MARGIN_FIELDS')
    margins = tuple(decimal(settle[k]) for k in MARGINS)
    trading = change_rows(row.get('intraday_changes'),day,settlement=False)
    changing = change_rows(row.get('settlement_changes'),day,settlement=True)
    require({c.field for c in changing}=={k for k,a,b in zip(MARGINS,daily,margins,strict=True) if a!=b},
            'SETTLEMENT_CHANGE_MISMATCH')
    digest = payload_hash(row)
    fee_source = payload_hash((POLICY,index_sha,member_sha,digest))
    return DatedCost(contract,day,lo,hi,*daily,FeeSchedule(*fees,source_id=fee_source),kind,*margins,
                     index_sha,member_sha,digest,provider,row['rank1'],row['switch_close_candidate'],trading,changing)


def markets(contract, days):
    path = reviewed_cost_path(contract)
    if path is None:
        return None,'MARKET_ORDER_PROOF_MISSING'
    try:
        market = DatedCosts.load(path,contract,days,signal_frequency='15m')
        market.verify_unchanged()
    except BacktestError as exc:
        return None,exc.code
    if not market.quantity_limits:
        return None,'MARKET_ORDER_PROOF_MISSING'
    return market,'EXACT_DAY_REVIEWED_MARKET_ORDER_RULE'


def cost_days(index, contract, days):
    days = tuple(days)
    scope(contract,days)
    try:
        member = read_cost_slice(Path(index),contract,days)
        member.verify_unchanged()
    except BacktestError as exc:
        raise CostBlocked(exc.code) from None
    require(tuple(member.rows)==days,'EXACT_COST_DAYS')
    market,status = markets(contract,days)
    result = {}
    for day,row in member.rows.items():
        value = typed(contract,day,row,member.index_sha256,member.member_sha256)
        if market is not None:
            market_min,market_max,daily_cap = market.quantity_limits[day]
            reproduced = market.rows[day]
            require(quantity(reproduced['min_order_quantity'])==value.minimum_order and
                    quantity(reproduced['max_order_quantity'])==value.maximum_order and
                    value.minimum_order<=market_min<=market_max<=value.maximum_order and daily_cap>0,
                    'MARKET_ORDER_DATED_CONFLICT')
            cost_fields = (*MARGINS,*COMMISSIONS)
            require(all(decimal(row[k],zero=k in COMMISSIONS)==decimal(reproduced[k],zero=k in COMMISSIONS)
                        for k in cost_fields) and reproduced['commission_type']==value.commission_type and
                    tuple(decimal(market.margin_at_settlement[day][k]) for k in MARGINS)==
                    (value.settlement_long_margin_ratio,value.settlement_short_margin_ratio),
                    'REVIEWED_TRADING_OR_SETTLEMENT_COST_CONFLICT')
            effective = market.effective_at_settlement.get(day)
            require(effective==next((c.successor for c in value.settlement_changes),None),'SETTLEMENT_PHASE_CONFLICT')
            value = replace(value,market_minimum_order=market_min,market_maximum_order=market_max,
                            daily_opening_cap=daily_cap,order_terms_sha256=market.artifact_sha256)
        result[day] = replace(value,market_order_status=status)
    return result


def cost(index, contract, day):
    """Return retrospective typed exact-day cost; use require_as_of for point-in-time access."""
    return cost_days(index,contract,(day,))[day]


def transitions(rows):
    validated = []
    for day, a in rows.items():
        for s in a.settlement_changes:
            if s.successor not in rows:
                continue
            b = rows[s.successor]
            later = {t.field:t for t in b.trading_changes}.get(s.field)
            settle_name = 'settlement_'+s.field
            require(later and (later.phase,later.row,later.source_reference_sha256)==
                    (s.phase,s.row,s.source_reference_sha256) and
                    b.provider_sha256==s.successor_provider_sha256 and getattr(a,settle_name)==getattr(b,s.field),
                    'SUCCESSOR_TRADING_STATE_MISMATCH')
            validated.append(dict(day=day,successor=s.successor,field=s.field,reference_row=s.row,
                                  reference=s.source_reference_sha256,settlement=getattr(a,settle_name),
                                  next_trading=getattr(b,s.field),point_in_time=False))
    return validated


def compare(rows, ex):
    minutes = defaultdict(list)
    for minute in ex.minutes:
        b = minute.execution.bar
        require(b.physical_contract==CONTRACT and b.trading_day in rows and minute.active_rank1,'ARCHIVED_MINUTE_SCOPE')
        minutes[b.trading_day].append(minute)
    require(tuple(rows)==tuple(ex.rank1_by_day)==tuple(minutes)==DAYS,'REHEARSAL_COVERAGE')
    output = []
    cases = Counter()
    terms = ('minimum_order','maximum_order',*MARGINS)
    for day,costs in rows.items():
        r = minutes[day][0]
        f = r.execution.facts
        require(all((m.execution.facts,m.minimum_order,m.maximum_order,m.facts_known_at)==
                    (f,r.minimum_order,r.maximum_order,r.facts_known_at) for m in minutes[day]),'ARCHIVED_TERMS_ARE_NOT_STATIC')
        archived = dict(minimum_order=r.minimum_order, maximum_order=r.maximum_order,
                        long_margin_ratio=f.long_margin_ratio,short_margin_ratio=f.short_margin_ratio)
        paper = dict(minimum_order=costs.minimum_order, maximum_order=costs.maximum_order,
                     long_margin_ratio=costs.long_margin_ratio,short_margin_ratio=costs.short_margin_ratio)
        same_day = [k for k in terms if archived[k]!=paper[k]]
        for attr in ('open_rate','open_per_contract','close_rate','close_per_contract','close_today_rate','close_today_per_contract'):
            if getattr(f.fees,attr)!=getattr(costs.fees,attr):
                same_day.append(attr)
        cases['trading_value_differences'] += bool(same_day)
        mark = ex.physical_settlement[CONTRACT,day]
        final = (costs.settlement_long_margin_ratio,costs.settlement_short_margin_ratio)
        ongoing = (f.long_margin_ratio,f.short_margin_ratio)
        cases['settlement_ratio_differs_from_archived_trading_ratio'] += final!=ongoing
        cases['reviewed_market_max_differs_from_archived_bound'] += costs.market_maximum_order!=r.maximum_order
        cases['missing_trading_clock'] += costs.available_at is None
        cases['missing_settlement_clock'] += costs.settlement_available_at is None
        output.append(dict(day=day,cost=asdict(costs),archived_trading=archived,disagreements=same_day,
                           archived_fees=asdict(f.fees),archived_facts_source=f.source_id,
                           archived_facts_clock=r.facts_known_at,archived_clock_role=ex.sources['terms_clock'],
                           archived_minutes=len(minutes[day]),settlement=mark,settlement_price_source='EXECUTION94_ARCHIVED',
                           margin_per_lot_at_settlement=tuple(mark*f.multiplier*v for v in final),
                           archived_trading_margin_per_lot_at_same_mark=tuple(mark*f.multiplier*v for v in ongoing)))
    return dict(rows=output,counts=dict(cases),transitions=transitions(rows),source94=ex.sources['snapshot'])


def timing_inventory(rows):
    path = ROOT/'output/newow-history-followup-20261204/dce/settlement-time-witnesses.json'
    raw = path.read_bytes()
    require(sha256(raw).hexdigest()==TIMING_WITNESS,'TIMING_WITNESS_DRIFT')
    data = json.loads(raw)
    dates = {str(day) for day in rows}
    exact = [r for r in data if r.get('contract')==CONTRACT and r.get('trading_day') in dates]
    return dict(dce_witnesses=TIMING_WITNESS,exact_day_witnesses=exact,
                value_lineage='SHARED_RQDATA_VALUE_SOURCE',archive_clock='REVIEWED_PHASE_WITHOUT_WALL_CLOCK')


def study(index=None):
    index = default_index() if index is None else index
    rows = cost_days(index,CONTRACT,DAYS)
    ex = prior.archived(dict.fromkeys(DAYS,CONTRACT))
    return _wire(dict(policy=POLICY,contract=CONTRACT,timing=timing_inventory(rows),**compare(rows,ex)))


def main():
    from scripts.research.subing_adaptive_entry47 import store
    print(store(OUTPUT,study()).stem)


if __name__=='__main__':
    main()
