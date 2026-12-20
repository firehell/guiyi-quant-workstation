"""Observe net round paths on the two opened JM2605 development tapes."""

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire
from scripts.research import subing_joint37 as followup
from scripts.research import subing_joint_audit36 as audit36
from scripts.research import subing_joint_audit37 as audit37
from scripts.research import subing_original_exit37 as exit37


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'output/subing-adaptive-40/exit'
POLICY = 'subing_adaptive_exit40_net_completed_minute_v1'
CONTRACT = 'JM2605'
STEP = timedelta(minutes=1)
TICK_CLOCK = timedelta(microseconds=1)
SIDES = {'LONG': D(1), 'SHORT': D(-1)}
THRESHOLDS = tuple(map(D, ('0.5', '1', '1.5', '2')))
SOURCES = {
    '36': (exit37.SHA36, 'fb6de9c928885ec50d5d94ab14d0b66b6a294742b9b342309a98fab47aedd4d4'),
    '37': (audit37.JOINT, 'c3055db7f1d5f803937567ea7e5edb4d3a965596703d049cbbff2f8f692f8169'),
}


def _at(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError('EXIT40_NAIVE_CLOCK')
    return at


def _read(batch, digest):
    path = ROOT / f'output/subing-original-evidence-{batch}/joint' / (digest + '.json')
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError('EXIT40_FROZEN_SOURCE_DRIFT')
    return json.loads(raw)


class MarketWindow:
    """Read-only minute and fee evidence, keyed by physical completion clock."""

    def __init__(self, archive, verified):
        self.witnesses, self.sessions, self.frames = audit36._physical_witnesses(verified, archive)
        self.source = verified['source']
        self.rows = verified['minutes']
        self.days = verified['days']
        self.tick = D(verified['tick'])
        self.multiplier = D(verified['multiplier'])
        self.timeline = tuple(sorted(self.rows))
        self.index = {at: index for index, at in enumerate(self.timeline)}

    def between(self, opening_at, closing_at):
        return self.timeline[self.index[opening_at]:self.index[closing_at]+1]

    def fee_rate(self, at, kind):
        if self.witnesses[at][3] >= at:
            return None
        row = self.rows[at]
        key = {'open': 'open_commission', 'close_today': 'close_commission_today', 'close': 'close_commission'}
        terms = self.days[row[1]]['terms']
        if terms['commission_type'] != 'by_money' or terms['contract'] != CONTRACT:
            raise ValueError('EXIT40_UNSUPPORTED_FEE_TERMS')
        return D(terms[key[kind]])

    def verify_fill(self, fill, opened):
        at = _at(fill['fill_at'])
        row = self.rows[at]
        quantity, side = fill['quantity'], fill['side']
        open_fill = opened is None
        buy = (side == 'LONG') == open_fill
        price = D(row[5]) + (self.tick if buy else -self.tick)
        offset = 'open' if open_fill else 'close_today' if row[1] == opened['trading_day'] else 'close'
        rate = self.fee_rate(at, offset)
        if rate is None:
            raise ValueError('EXIT40_FILL_FEE_WAS_NOT_KNOWN')
        fee = price * self.multiplier * quantity * rate
        gross = D(0) if open_fill else (price - D(opened['price'])) * SIDES[side] * self.multiplier * quantity
        day = self.days[row[1]]
        if (fill['contract'] != CONTRACT or (opened and opened['side'] != side) or fill['trading_day'] != row[1]
                or _at(fill['bar_end']) != at or type(quantity) is not int or not 0 < quantity <= row[6]
                or not D(row[4]) <= price <= D(row[3]) or not D(day['lower']) <= price <= D(day['upper'])
                or (buy and D(row[4]) == D(day['upper']) or not buy and D(row[3]) == D(day['lower']))
                or fill['fee_kind'] != offset
                or (fill['bar_source'], fill['execution_source'], fill['fee_source']) != self.witnesses[at][:3]
                or (price, fee, gross) != (D(fill['price']), D(fill['fee']), D(fill['gross']))):
            raise ValueError('EXIT40_ACTUAL_FILL_PRICE_FEE_OR_SOURCE')
        return price, fee, gross


def _protection(opened, opening_plan, market):
    if opening_plan is None:
        return dict(status='INITIAL_PROTECTION_UNPROVEN', price=None, risk_unit=None, known_at=None)
    basis, plan = opening_plan
    if (plan['status'] != 'P6_RISK_ESTIMATED' or basis['side'] != opened['side'] or basis['contract'] != CONTRACT
            or basis['frequency'] != '15m' or plan['target_lots'] != opened['quantity'] or not basis['source_identity']
            or _at(basis['bar_end']) + TICK_CLOCK >= _at(opened['fill_at']) or plan['formula_price'] is None):
        return dict(status='INITIAL_PROTECTION_UNPROVEN', price=None, risk_unit=None, known_at=None)
    price = D(plan['formula_price'])
    distance = (D(opened['price']) - price) * SIDES[opened['side']]
    if price <= 0 or distance <= 0:
        return dict(status='INITIAL_PROTECTION_WRONG_SIDE', price=None, risk_unit=None, known_at=None)
    return dict(status='P6_ORIGINAL_SUBMITTED_PROTECTION', price=price, distance=distance,
                risk_unit=distance*opened['quantity']*market.multiplier, basis_source=basis['source_identity'],
                execution_protection=D(plan['execution_protection']) if plan['execution_protection'] is not None else None,
                known_at=_at(opened['fill_at']))


def _manager_marks(management, identity, mark_rows):
    taken = {}
    for command in management:
        if command['position_id'] != identity:
            continue
        at, confirmed = _at(command['bar_end']), _at(command['confirmed_at'])
        duration = {'15m': 15, '30m': 30, '60m': 60}
        if (at in taken or at not in mark_rows or mark_rows[at]['quantity'] <= 0
                or command['frequency'] not in duration or confirmed != mark_rows[at]['known_at']
                or D(command['close']) != mark_rows[at]['mark']):
            raise ValueError('EXIT40_MANAGER_MARK_SCOPE')
        taken[at] = dict(frequency=command['frequency'], confirmed_at=confirmed,
                         source_identity=command['source_identity'])
    return taken


def _metrics(rows, risk, final):
    marks = [row for row in rows if row['quantity']]
    if not marks:
        raise ValueError('EXIT40_MISSING_HELD_MINUTES')
    peak = max(marks, key=lambda row: row['net_mark'])
    trough = min(marks, key=lambda row: row['net_mark'])
    winning = [row for row in marks if row['net_mark'] > 0]
    fees_winning = [row for row in marks if row['net_after_estimated_close_fee'] is not None
                    and row['net_after_estimated_close_fee'] > 0]
    streak = longest = 0
    last = None
    for row in winning:
        streak = streak + 1 if last is not None and row['at'] - last == STEP else 1
        longest = max(longest, streak)
        last = row['at']
    managers = [row for row in marks if row['manager_observation']]
    unit = risk['risk_unit']
    touch = {}
    for level in THRESHOLDS:
        threshold = unit*level if unit is not None else None
        first = (next((row for row in marks if row['net_mark'] >= threshold), None)
                 if threshold is not None else None)
        first_manager = (next((row for row in managers if row['net_mark'] >= threshold), None)
                         if threshold is not None else None)
        touch[str(level)] = dict(threshold=threshold, at=first['at'] if first else None,
                                 known_at=first['known_at'] if first else None,
                                 net_mark=first['net_mark'] if first else None,
                                 first_manager_known_at=first_manager['known_at'] if first_manager else None,
                                 state=('UNPROVEN_PROTECTION' if threshold is None else 'TOUCHED' if first else 'NOT_TOUCHED'))
    first_manager_win = next((row for row in managers if row['net_mark'] > 0), None)
    first_residual_win = next((row for row in managers if row['remaining_net_after_estimated_close_fee'] is not None
                               and row['remaining_net_after_estimated_close_fee'] > 0), None)
    peak_net = peak['net_mark']
    gross_peak = max(marks, key=lambda row: row['gross_mark'])
    gross_trough = min(marks, key=lambda row: row['gross_mark'])
    return dict(
        held_minutes=len(marks), positive_minutes=len(winning), positive_minutes_after_estimated_close_fee=len(fees_winning),
        longest_positive_minutes=longest, first_positive_known_at=winning[0]['known_at'] if winning else None,
        last_positive_known_at=winning[-1]['known_at'] if winning else None,
        max_favorable_net_mark=peak_net, max_adverse_net_mark=trough['net_mark'],
        mfe=max(D(0), peak_net), mae=min(D(0), trough['net_mark']),
        gross_mfe=max(D(0), gross_peak['gross_mark']), gross_mae=min(D(0), gross_trough['gross_mark']),
        gross_favorable_known_at=gross_peak['known_at'], gross_adverse_known_at=gross_trough['known_at'],
        favorable_known_at=peak['known_at'], adverse_known_at=trough['known_at'],
        net_giveback=peak_net-final if winning else None,
        retained_net=final, retained_share_of_peak=final/peak_net if winning else None,
        positive_before_net_loss=bool(winning and final < 0),
        manager_completed_marks=len(managers), manager_has_positive_net_mark=bool(first_manager_win),
        manager_first_positive_known_at=first_manager_win['known_at'] if first_manager_win else None,
        manager_has_positive_remaining_net=bool(first_residual_win),
        manager_first_positive_remaining_known_at=first_residual_win['known_at'] if first_residual_win else None,
        manager_has_positive_net_after_estimated_close_fee=any(
            row['net_after_estimated_close_fee'] is not None and row['net_after_estimated_close_fee'] > 0 for row in managers),
        first_r_touch=touch,
    )


def round_path(round_record, fills, opening_plan, market, *, management=()):
    """Rebuild one known round; prefix rows use completed marks and only their own and earlier receipts."""
    if len(fills) < 2:
        raise ValueError('EXIT40_ROUND_INCOMPLETE')
    opened = fills[0]
    identity = round_record['round_id']
    if (opened['action'] != 'OPEN' or opened['decision_id'] != identity or fills[-1]['action'] != 'CLEAR'
            or [fill['fill_id'] for fill in fills] != round_record['fill_ids']
            or round_record['side'] != opened['side'] or round_record['quantity'] != opened['quantity']
            or len({fill['fill_id'] for fill in fills}) != len(fills)
            or any(fill['action'] not in ('REDUCE', 'CLEAR') for fill in fills[1:])):
        raise ValueError('EXIT40_OPEN_OR_RECEIPT_OWNERSHIP')
    opened_at, closed_at = _at(opened['fill_at']), _at(round_record['closed_at'])
    clocks = [_at(fill['fill_at']) for fill in fills]
    if clocks != sorted(clocks) or closed_at != clocks[-1] or opened_at >= closed_at:
        raise ValueError('EXIT40_ROUND_CLOCK')
    indices = defaultdict(list)
    for ordinal, (at, fill) in enumerate(zip(clocks, fills, strict=True)):
        verified = market.verify_fill(fill, opened if ordinal else None)
        indices[at].append((fill, verified))
    risk = _protection(opened, opening_plan, market)
    quantity, actual_fees, settled_gross = 0, D(0), D(0)
    sign, price = SIDES[opened['side']], D(opened['price'])
    results = {}
    for at in market.between(opened_at, closed_at):
        row = market.rows[at]
        receipts = indices.get(at, ())
        for fill, (_, fee, gross) in receipts:
            actual_fees += fee
            settled_gross += gross
            quantity += fill['quantity'] if fill['action'] == 'OPEN' else -fill['quantity']
            if quantity < 0:
                raise ValueError('EXIT40_NEGATIVE_INVENTORY')
        if not quantity and at != closed_at:
            raise ValueError('EXIT40_EARLY_FLAT_OR_UNOWNED_CLOSE')
        mark = D(row[5])
        remaining_gross = (mark-price)*sign*quantity*market.multiplier
        gross_before_fee = settled_gross+remaining_gross
        net = gross_before_fee-actual_fees
        offset = 'close_today' if row[1] == opened['trading_day'] else 'close'
        rate = market.fee_rate(at, offset) if quantity else D(0)
        quote_fee = mark*market.multiplier*quantity*rate if rate is not None else None
        prorated_open_fee = D(opened['fee'])*quantity/opened['quantity']
        results[at] = dict(at=at, known_at=at+TICK_CLOCK, trading_day=row[1], mark=mark, quantity=quantity,
                           receipts=[fill['fill_id'] for fill, _ in receipts], paid_fees=actual_fees,
                           settled_gross=settled_gross, remaining_gross=remaining_gross, gross_mark=gross_before_fee, net_mark=net,
                           estimated_close_fee=quote_fee,
                           net_after_estimated_close_fee=net-quote_fee if quote_fee is not None else None,
                           remaining_net_after_estimated_close_fee=remaining_gross-prorated_open_fee-quote_fee
                           if quote_fee is not None else None)
    if (quantity or settled_gross != D(round_record['gross']) or actual_fees != D(round_record['fees'])
            or results[closed_at]['net_mark'] != settled_gross-actual_fees):
        raise ValueError('EXIT40_ROUND_DOES_NOT_RECONCILE')
    manager = _manager_marks(management, identity, results)
    for at, row in results.items():
        row['manager_observation'] = manager.get(at)
    rows = list(results.values())
    return dict(round_id=identity, side=opened['side'], contract=CONTRACT, open_at=opened_at, close_at=closed_at,
                initial_quantity=opened['quantity'], actual_open_price=price, initial_protection=risk,
                fees=actual_fees, gross=settled_gross, final_net=settled_gross-actual_fees,
                embedded_slippage=sum(fill['quantity'] for fill in fills)*market.tick*market.multiplier,
                metrics=_metrics(rows, risk, settled_gross-actual_fees), minute_path=rows)


def summarize(rounds):
    touches = {str(level): sum(row['metrics']['first_r_touch'][str(level)]['state'] == 'TOUCHED' for row in rounds)
               for level in THRESHOLDS}
    manager_touches = {str(level): sum(row['metrics']['first_r_touch'][str(level)]['first_manager_known_at'] is not None
                                       for row in rounds) for level in THRESHOLDS}
    return dict(
        rounds=len(rounds), gross=sum((row['gross'] for row in rounds), D(0)),
        fees=sum((row['fees'] for row in rounds), D(0)), final_net=sum((row['final_net'] for row in rounds), D(0)),
        embedded_slippage=sum((row['embedded_slippage'] for row in rounds), D(0)),
        ever_positive=sum(row['metrics']['positive_minutes'] > 0 for row in rounds),
        ever_positive_after_estimated_close_fee=sum(row['metrics']['positive_minutes_after_estimated_close_fee'] > 0
                                                   for row in rounds),
        ever_positive_then_net_loss=sum(row['metrics']['positive_before_net_loss'] for row in rounds),
        final_net_losses=sum(row['final_net'] < 0 for row in rounds),
        manager_positive_net=sum(row['metrics']['manager_has_positive_net_mark'] for row in rounds),
        manager_positive_net_after_estimated_close_fee=sum(
            row['metrics']['manager_has_positive_net_after_estimated_close_fee'] for row in rounds),
        manager_positive_remaining_net=sum(row['metrics']['manager_has_positive_remaining_net'] for row in rounds),
        positive_minutes=sum(row['metrics']['positive_minutes'] for row in rounds),
        net_giveback_on_previously_positive_rounds=sum(
            (row['metrics']['net_giveback'] or D(0) for row in rounds), D(0)),
        proven_r=sum(row['initial_protection']['risk_unit'] is not None for row in rounds), thresholds_touched=touches,
        thresholds_touched_at_manager=manager_touches,
    )


def _account(run, market):
    if (run['market_sha256'] != market.source or run['study_only'] is not True
            or run['independent_score'] is not None or not run['restart_reconciled']
            or run['summary']['physical_minutes'] != len(market.timeline)
            or run['account']['account']['fills'] != run['fills']):
        raise ValueError('EXIT40_ACCOUNT_TAPE_SCOPE')
    index = {fill['fill_id']: fill for fill in run['fills']}
    opening = run['account']['opening_plans']
    consumed = set()
    traces = []
    management = tuple(v['command'] for v in run['account']['management_closes'])
    for row in run['rounds']:
        selected = set(row['fill_ids'])
        if selected & consumed:
            raise ValueError('EXIT40_REUSED_FILL')
        consumed.update(selected)
        traces.append(round_path(row, [index[key] for key in row['fill_ids']], opening.get(row['round_id']), market,
                                 management=management))
    totals = summarize(traces)
    summary = run['summary']
    if (consumed != set(index) or len(consumed) != len(run['fills']) or totals['rounds'] != summary['rounds']
            or totals['final_net'] != D(summary['final_equity_change']) or totals['fees'] != D(summary['fees'])):
        raise ValueError('EXIT40_ACCOUNT_RECEIPTS_DO_NOT_RECONCILE')
    return dict(run_id=run['run_id'], journal_sha256=run['journal_sha256'], totals=totals, rounds=traces)


def audit():
    before = exit37.joint.shorts.archive.old.previous.archive._archive()
    _, follow = followup._prepare(followup._load())
    markets = {
        '36': MarketWindow(before, audit36.center.checked_market()),
        '37': MarketWindow(follow.data, audit37.market(follow.data, audit37._read('plus', audit37.PLUS))),
    }
    windows, reference = {}, []
    for window, (original, candidate03) in SOURCES.items():
        frozen = _read(window, original)
        candidate = _read(38, candidate03)
        if (set(frozen['accounts']) != {'base', 'candidate', 'aligned'} or candidate['batch'] != int(window)
                or candidate['prior'] != original or candidate['comparisons']['base_to_timed']['delta'] != 0):
            raise ValueError('EXIT40_COMPARISON_IDENTITY')
        accounts = {key: _account(run, markets[window]) for key, run in frozen['accounts'].items()}
        accounts['candidate03'] = _account(candidate['accounts']['candidate03'], markets[window])
        windows[window] = dict(
            market_sha256=markets[window].source, minute_count=len(markets[window].timeline),
            sources=dict(original=original, candidate03=candidate03),
            accounts=accounts,
        )
        reference.extend(accounts['base']['rounds'])
    # This cross-window reference summary counts round occurrences. It is never an equity replay.
    reference_summary = summarize(reference)
    for money in ('gross', 'fees', 'final_net', 'embedded_slippage', 'net_giveback_on_previously_positive_rounds'):
        del reference_summary[money]
    return _wire(dict(policy=POLICY, scope='TWO_OPENED_DEVELOPMENT_WINDOWS', windows=windows,
                      reference_round_counts=reference_summary, independent_score=None))


def store(report):
    raw = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    output = OUTPUT / (sha256(raw).hexdigest() + '.json')
    output.parent.mkdir(parents=True, exist_ok=True)
    if not output.exists():
        with output.open('xb') as f:
            f.write(raw)
    if output.read_bytes() != raw:
        raise ValueError('EXIT40_OUTPUT_DRIFT')
    return output


if __name__ == '__main__':
    result = audit()
    print(store(result), json.dumps({window: {key: account['totals'] for key, account in sample['accounts'].items()}
                                     for window, sample in result['windows'].items()}, ensure_ascii=False))
