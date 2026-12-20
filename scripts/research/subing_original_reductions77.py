"""Reconcile physical previous-high/low breaks and their receipt-bound Original actions."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding27 as s3
from guiyi_quant import subing_original_holding28 as s5
from guiyi_quant import subing_original_holding29 as b16
from guiyi_quant import subing_original_holding30 as b20
from scripts.research import subing_original_holding27 as given_s3
from scripts.research import subing_original_holding28 as given_s5
from scripts.research import subing_original_holding30 as given_b16
from scripts.research import subing_original_obligations76 as account

AT, TICK, ROOT = account.AT, account.TICK, account.ROOT
PLAN = 'a205116238d83e4eadb8a1a17c9927076dfe3544146d1f0e3ad8e3936ba855b5'
FIRST_SHORT = 'S1_FIRST_CLOSE_ABOVE_PREVIOUS_HIGH'
FIRST_LONG = frozenset(('JM_15M_FIRST_PREVIOUS_LOW','JM_HANDED_30M_FIRST_PREVIOUS_LOW'))
LONG_GAP = 'B14_SEPARATED_PREVIOUS_LOW_REDUCE_ONE'
SHORT_GAP = 'S1_SECOND_PREVIOUS_HIGH_KEEP_ONE'


def check(ok, field):
    if not ok:
        raise ValueError('REDUCTIONS77_' + field)


@dataclass(frozen=True)
class Evidence:
    side: str
    period: str
    ordinal: int
    initial_lots: int
    lots: int
    close: D
    low: D
    ema: D
    between: int = 0
    pulled_back: bool = False
    first_receipted: bool = False
    waiting_order: bool = False
    clear_owned: bool = False
    second_reason: str | None = None
    immediately_after_second: bool = False
    last_lot_from_s1: bool = False


@dataclass(frozen=True)
class Finding:
    reason: str
    action: str | None = None
    lots: int | None = None


def assess(e: Evidence):
    """Scope only the audited branches; an unknown result creates no obligation."""
    if e.clear_owned:
        return Finding('ALREADY_OWED_CLEAR')
    strict = e.close<e.ema if e.side=='LONG' else e.close>e.ema
    if strict:
        return Finding('STRICT_MANAGING_EMA', 'CLEAR', e.lots)
    if e.waiting_order:
        return Finding('OUTSTANDING_OLDER_EXIT')
    if e.ordinal==1:
        if e.side=='SHORT':
            if e.lots==1 and e.last_lot_from_s1:
                return Finding('S1_RECEIPTED_LAST_LOT_WAIT_EMA','HOLD',0)
            return Finding(FIRST_SHORT,'REDUCE',1) if (e.initial_lots,e.lots)==(4,4) else Finding('S1_FIRST_SIZE_UNPROVEN')
        if e.period=='60m':
            return Finding('B14_60M_FIRST_SIZE_UNPROVEN')
        if e.period=='30m':
            whole = e.lots//4
            return (Finding('JM_HANDED_30M_FIRST_PREVIOUS_LOW','REDUCE',whole) if whole else
                    Finding('P3_ZERO_WHOLE_LOTS','HOLD',0))
        return Finding('USE_EXISTING_15M_FIRST_LOW_RULE')
    if e.ordinal==3:
        if e.side=='SHORT' and e.period=='30m' and e.initial_lots==4 and e.first_receipted:
            if e.second_reason==s5.S5_SECOND and e.lots==2:
                return Finding(s5.S5_THIRD,'CLEAR',2)
            if e.second_reason==SHORT_GAP and e.lots==1:
                return Finding(s3.S4,'CLEAR',1)
        if (e.side=='LONG' and e.period=='15m' and e.second_reason==b16.B16 and e.lots==2
                and e.immediately_after_second and e.close>e.ema):
            return Finding(b20.B20_CLEAR,'CLEAR',2)
        return Finding('THIRD_ACTION_UNPROVEN')
    if e.period=='60m' and e.side=='LONG':
        return Finding('B14_60M_SECOND_SIZE_UNPROVEN')
    if not e.first_receipted:
        return Finding('SAME_BASIS_FIRST_RECEIPT_UNPROVEN')
    if e.side=='SHORT':
        if (e.initial_lots,e.lots)!=(4,3):
            return Finding('S1_SECOND_ACTUAL_SIZE_UNPROVEN')
        if e.pulled_back:
            return Finding(SHORT_GAP,'REDUCE',2)
        if not e.between and e.period in ('30m','60m'):
            return Finding(s5.S5_SECOND if e.period=='30m' else s3.S3,'REDUCE',1)
        return Finding('S1_NO_PROVEN_PULLBACK_OR_REVIEWED_ADJACENCY')
    if e.close==e.ema:
        return Finding('B19_EQUAL_EMA_NO_STRICT_CLEAR')
    if e.between==1:
        if e.period!='15m':
            return Finding('USE_EXISTING_30M_LOW_RULE')
        if e.lots!=3:
            return Finding('B16_ACTUAL_SIZE_UNPROVEN')
        if e.low<=e.ema:
            return Finding('B16_WHOLE_BAR_ABOVE_EMA_NOT_MET')
        return Finding('B16_CLEAR_SEPARATION_SCALE_UNPROVEN')
    if e.between==3:
        if e.period!='15m':
            return Finding('USE_EXISTING_30M_LOW_RULE')
        return Finding(s5.B15_CLEAR,'CLEAR',3) if e.lots==3 else Finding('B15_ACTUAL_SIZE_UNPROVEN')
    if e.between>=4:
        return Finding(LONG_GAP,'REDUCE',1) if e.lots>=2 else Finding('B14_ACTUAL_SIZE_UNPROVEN')
    return Finding('USE_EXISTING_RECENT_LOW_RULE')


def own_receipts(path, order, *, before=None):
    if order is None:
        return ()
    return tuple(fill for fill in path.exits if fill['decision_id']==order['intent_id']
                 and (before is None or AT(fill['fill_at'])<before))


def matching_order(orders, reasons):
    selected = [o for o in orders if o['action']=='REDUCE' and set(o['reasons']) & reasons]
    check(len(selected)<=1,'UNIQUE_REDUCTION_ORDER')
    return selected[0] if selected else None


def actual_matches(finding, birth, row, qty):
    if finding.action=='HOLD':
        may_hold = ('S1_FIRST_REDUCTION_CONTEXT_OR_SIZE_UNCONFIRMED' if finding.reason=='S1_RECEIPTED_LAST_LOT_WAIT_EMA'
                    else 'FIRST_REDUCTION_RECORDED_WITHOUT_WHOLE_LOT')
        return not birth and may_hold in row['reasons']
    if finding.action=='CLEAR' and finding.reason=='STRICT_MANAGING_EMA':
        return any(o['action']=='CLEAR' and o['quantity']==qty for o in birth)
    return any((o['action'],o['quantity'])==(finding.action,finding.lots) and finding.reason in o['reasons'] for o in birth)


def inspect_round(path, timeline, orders, ledger, market):
    results = []
    basis, previous_in_basis, break_points, between = None, None, [], []
    order_index = {o['intent_id']:o for o in orders}
    for row in timeline:
        at, qty = AT(row['at']), path.quantity(AT(row['at']))
        prior, mark, _, cross, _, period = market.proof(dict(row,quantity=row.get('quantity',qty)),
                                                       ledger.closes[path.contract,at],ledger,path)
        since = period.active_since
        if since!=basis:
            basis, previous_in_basis, break_points, between = since, None, [], []
        check(previous_in_basis is None or previous_in_basis.end==prior.end,'CONTIGUOUS_MANAGING_PREFIX')
        previous_in_basis = mark
        strict_break = mark.close>prior.high if path.side=='SHORT' else mark.close<prior.low
        if not strict_break:
            if len(break_points)==1:
                between.append(dict(at=mark.end,known_at=mark.known_at,close=mark.close,source=mark.source,
                                    previous_close=prior.close,previous_extreme=prior.high if path.side=='SHORT' else prior.low,
                                    pullback=path.side=='SHORT' and mark.close<prior.close))
            continue
        if len(break_points)>=3:
            continue
        ordinal = len(break_points)+1
        live = account.usable(orders,ledger.orders,at,mark.known_at)
        earlier = [o for o in live if AT(o['confirmed_at'])<mark.known_at]
        birth = [o for o in live if AT(o['confirmed_at'])==mark.known_at]
        first_reasons = frozenset((FIRST_SHORT,)) if path.side=='SHORT' else FIRST_LONG
        first = matching_order(break_points[0]['birth'],first_reasons) if break_points else None
        first_received = own_receipts(path, first, before=mark.known_at)
        settled_first = (first is not None and first['quantity']==1 and sum(f['quantity'] for f in first_received)==1
                         and all(AT(first['confirmed_at'])<AT(f['fill_at']) for f in first_received))
        second = (matching_order(break_points[1]['birth'],frozenset((s5.S5_SECOND,SHORT_GAP,b16.B16)))
                  if ordinal==3 else None)
        second_received = own_receipts(path, second, before=mark.known_at)
        settled_second = (second is not None and sum(f['quantity'] for f in second_received)==second['quantity']
                          and all(AT(second['confirmed_at'])<AT(f['fill_at']) for f in second_received))
        if settled_second:
            second_reason, = set(second['reasons']) & {s5.S5_SECOND,SHORT_GAP,b16.B16}
        else:
            second_reason = None
        others = []
        for fill in path.exits:
            executed = AT(fill['fill_at'])
            if (fill['action']!='REDUCE' or executed>=mark.known_at or fill in first_received or fill in second_received):
                continue
            own = order_index[fill['decision_id']]
            action_period = ledger.period(path,AT(own['confirmed_at']))
            others.append(dict(fill_id=fill['fill_id'],at=executed,quantity=fill['quantity'],intent=own['intent_id'],
                               reasons=own['reasons'],frequency=action_period.active_frequency,
                               basis_since=action_period.active_since,prior_basis=action_period.active_since<since))
        owned_clear = (any(o['action']=='CLEAR' for o in earlier) or row['status']=='ACCOUNT_CLEAR'
                       or any(o['action']=='CLEAR' and any(r.startswith(('P14_','T6_')) for r in o['reasons']) for o in birth))
        kept_one = path.side=='SHORT' and qty==1 and any(
            SHORT_GAP in order['reasons'] and order['quantity']==2 and AT(order['confirmed_at'])<since
            and sum(f['quantity'] for f in own_receipts(path,order,before=since))==2 for order in orders)
        proof = Evidence(path.side,row['frequency'],ordinal,path.opening['quantity'],qty,mark.close,mark.low,mark.ema,
                         len(between),any(b['pullback'] for b in between),settled_first,bool(earlier),
                         owned_clear,second_reason,ordinal==3 and break_points[1]['at']==prior.end,kept_one)
        proposed = assess(proof)
        outside = row['status']=='ACCOUNT_CLEAR'
        matches = proposed.action is not None and actual_matches(proposed,birth,row,qty)
        results.append(dict(anchor=(path.contract,path.side,path.signal_at),at=at,known=mark.known_at,since=since,
                            handover=period.handover_evidence_id,scope=asdict(proof),previous=prior.end,
                            previous_extreme=prior.high if path.side=='SHORT' else prior.low,previous_source=prior.source,
                            source=mark.source,cross=cross,first=break_points[0]['at'] if break_points else None,
                            first_order=first,first_received=first_received,second_order=second,second_received=second_received,
                            between=tuple(between),other_reductions=others,prior_orders=earlier,
                            proposed=asdict(proposed),independent_action_matches=matches,account_native=outside,
                            observed=dict(status=row['status'],reasons=row['reasons'],orders=birth,
                                          fills=[r for o in birth for r in own_receipts(path,o)])))
        break_points.append(dict(at=at,birth=birth))
    return results


def account_report(prepared, ticks, pin):
    ex, physical, _ = prepared
    report = account.replay.read(account.receipts.SOURCE,pin)
    account.chain.verify(account.chain.PROBE,ticks,report)
    ledger = account.replay.Ledger(report)
    exits = account.legs.obligation(ledger,report)
    by_owner, views = defaultdict(list), defaultdict(list)
    for order in exits.values():
        by_owner[order['position_id']].append(order)
    for row in report['management']:
        if row['status']!='TIME_CLEAR':
            owner = ledger.closes[row['contract'],AT(row['at'])]['position_id']
            views[owner].append(row)
    market = account.replay.Market(ex,physical)
    wanted = {(path.contract,AT(fill['fill_at'])) for path in ledger.rounds.values()
              for fill in (path.opening,*path.exits)}
    minutes = {(row.execution.bar.physical_contract,row.received_at):row for row in ex.minutes
               if (row.execution.bar.physical_contract,row.received_at) in wanted}
    for path in ledger.rounds.values():
        account.audit_receipts(path,exits,ledger,minutes,report)
    result = [row for key,path in ledger.rounds.items() for row in inspect_round(path,views[key],by_owner[key],ledger,market)]
    counts = Counter((r['scope']['side'],r['scope']['period'],str(r['scope']['ordinal']),r['proposed']['reason']) for r in result)
    discrepancies = [r for r in result if r['proposed']['action'] is not None and not r['independent_action_matches']]
    return dict(ticks=ticks,account=pin,rows=result,discrepancies=discrepancies,
                counts={'/'.join(k):v for k,v in counts.items()})


def known_cases():
    data, points = given_s5.old.previous._load()
    cases = {}
    for reason, freq, origin, target, cls, lane in (
            (s3.S3,'60m','2026-01-19T22:00:00+08:00','2026-01-21T14:30:00+08:00',given_s3.Study,'S3'),
            (s5.S5_SECOND,'30m','2026-01-15T11:30:00+08:00','2026-01-15T15:00:00+08:00',given_s5.Study,'S5')):
        at, ending = AT(origin), AT(target)
        scenario = given_s5.old.Scenario(freq,at,points[freq][at].box_break if lane=='S3' else None,())
        run = cls(data,scenario) if lane=='S3' else cls(data,scenario,'reductions77')
        run.run(m for m in run.minutes if m.received_at <= ending+timedelta(hours=7))
        mark, = [r for r in run.trace if r['at']==ending]
        order = mark['exit']
        fills = [f for f in run.account.fills if f.decision_id==order['intent_id']]
        check(mark['quantity']==3 and reason in order['reasons'] and sum(f.quantity for f in fills)==1
              and all(f.fill_at>order['confirmed_at'] for f in fills),'GIVEN_SHORT_EXECUTION')
        cases[lane] = dict(opening='GIVEN',root=ending, order=order,fills=[asdict(f) for f in fills])
    long = given_s5._long()
    root = long['management'][-1]
    check(s5.B15_CLEAR in root['reasons'] and long['terminal_quantity']==0,'B15_GIVEN_OBLIGATION')
    cases['B15'] = dict(opening='GIVEN',root=given_s5.B15_TRIGGER,order=root['exit'],fills=long['fills'])
    prepared = given_b16.longs._prepared()
    origin, third = given_b16.prior.B16_OPEN,given_b16.B20_TRIGGER
    for lane, reviewed in (('B16_given',True),('B16_unlabelled',False)):
        run = given_b16.GivenLong(prepared,origin,lane,b16=reviewed).drive(through=third+timedelta(minutes=1))
        target, = [row for row in run.management if row['at']==given_b16.prior.B16_TRIGGER]
        check((b16.B16 in target['reasons'])==reviewed and (b16.B16_UNPROVEN in target['reasons'])!=reviewed,
              'B16_GIVEN_AND_UNLABELLED')
        if reviewed:
            fill_types = [(f.action,f.quantity) for f in run.account.fills]
            check(fill_types==[('OPEN',4),('REDUCE',1),('REDUCE',1),('CLEAR',2)] and
                  b20.B20_CLEAR in run.management[-1]['reasons'], 'B16_B20_EXECUTION')
        cases[lane] = dict(opening='GIVEN',root=target['at'],row=target,fills=[asdict(f) for f in run.account.fills])
    return cases


def report():
    doc = (ROOT/'docs/research/subing-original-reductions77.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    check(sha256(doc).hexdigest()==PLAN,'PROTOCOL')
    prepared = account.receipts.history.prepare(market_only=True)
    summaries = [account_report(prepared,ticks,pin) for ticks,pin in account.receipts.ACCOUNTS.items()]
    keys = [{(*r['anchor'],r['since'],r['at']) for r in summary['rows']} for summary in summaries]
    return _wire(dict(protocol=PLAN,observed=summaries,given=known_cases(),shared=len(keys[0]&keys[1]),union=len(keys[0]|keys[1])))


if __name__ == '__main__':
    result = report()
    print(json.dumps(dict(sha256=payload_hash(result),report=result),ensure_ascii=False,sort_keys=True))
