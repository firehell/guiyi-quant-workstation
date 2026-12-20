"""Descriptive paired diagnostics for verified, zero-external-flow SuBing research accounts."""
from datetime import date, datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_review37 as review

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'output/subing-adaptive-40/evaluation'
PLAN = 'd812824c0422062bdf7417448686980f20d74c9d07b8e9f1f33e04e308fc814e'
THIRD = '5dc1c33d033ec2956a58baa03c8175930bd9d021ead097b9111802146078c845'
PHYSICAL = 'a70fe015aaf68c1d6c712d860042afd7f4c95e06813aa7192479dcf64859db57'
PLUS = '283a1888ccd4937480aa995728f036a61b8a0f444ef76a0c0ff48b0d1464688c'
ARCHIVES = {
    36: (review.first.JOINT, review.first.AUDIT, 'fb6de9c928885ec50d5d94ab14d0b66b6a294742b9b342309a98fab47aedd4d4'),
    37: (review.second.JOINT, review.AUDIT, 'c3055db7f1d5f803937567ea7e5edb4d3a965596703d049cbbff2f8f692f8169'),
}


def _ratio(value, denominator):
    return D(value) / denominator if denominator else None


def _quality(nets):
    wins, losses = [x for x in nets if x > 0], [-x for x in nets if x < 0]
    worst = streak = 0
    for amount in nets:
        streak = streak + 1 if amount < 0 else 0
        worst = max(worst, streak)
    return dict(closed=len(nets), wins=len(wins), losses=len(losses), flat=nets.count(0),
                total=sum(nets, D(0)), win_rate=_ratio(len(wins), len(nets)),
                average_win=_ratio(sum(wins), len(wins)), average_loss=_ratio(sum(losses), len(losses)),
                expected_net=_ratio(sum(nets), len(nets)), profit_factor=_ratio(sum(wins), sum(losses)),
                maximum_loss=max(losses, default=D(0)) if nets else None, longest_losing_run=worst if nets else None)


def trades(rounds):
    by_id = {}
    for row in sorted(rounds, key=lambda r: (datetime.fromisoformat(r['closed_at']), r['round_id'])):
        key = row['round_id']
        if key in by_id or not key:
            raise ValueError('ADAPTIVE_DUPLICATE_ROUND')
        gross, fees = D(row['gross']), D(row['fees'])
        if not gross.is_finite() or not fees.is_finite() or fees < 0:
            raise ValueError('ADAPTIVE_TRADE_AMOUNT')
        by_id[key] = gross - fees
    summary = _quality(list(by_id.values()))
    number = min(3, (len(by_id) + 19) // 20, summary['wins'])
    removed = sorted(by_id, key=lambda k: (-by_id[k], k))[:number]
    residual = _quality([v for k, v in by_id.items() if k not in removed])
    return dict(**summary, removed_winners=removed, removed_count=number,
                removed_share=_ratio(sum(by_id[k] for k in removed), sum(x for x in by_id.values() if x > 0)),
                without_winners=residual,
                depends_on_winners=summary['total'] > 0 and residual['total'] <= 0)


def curve(initial, days, field):
    """Keep observed daily marks and settlement curves distinct, including the initial peak."""
    returns = {}
    previous = peak = D(initial)
    worst, peak_day, valley_day, start_day = D(0), None, None, None
    recovery, last = None, None
    if not days or not previous.is_finite() or previous <= 0:
        raise ValueError('ADAPTIVE_INITIAL_OR_EMPTY')
    for row in days:
        day = date.fromisoformat(row['day'])
        value = D(row[field])
        if not value.is_finite() or value <= 0 or last and last >= day:
            raise ValueError('ADAPTIVE_EQUITY_CLOCK')
        returns[row['day']] = value / previous - 1
        if value >= peak:
            if valley_day and recovery is None:
                recovery = day
            peak, peak_day = value, day
        drawdown = 1 - value / peak
        if drawdown > worst:
            worst, start_day, valley_day, recovery = drawdown, peak_day, day, None
        last, previous = day, value
    return dict(daily=returns, cumulative=previous / D(initial) - 1, maximum_drawdown=worst,
                peak_day=start_day, trough=valley_day, recovered=recovery, worst_day=min(returns.values()),
                final_equity=previous)


def _check_receipts(run, proof):
    # Check the reviewed evidence on both sides, even when the aggregate net agrees.
    legs = run['fills']
    if len({x['fill_id'] for x in legs}) != len(legs):
        raise ValueError('ADAPTIVE_FILL_DUPLICATE')
    for fill, leg in zip(legs, proof['legs'], strict=True):
        if (any(fill[k] != leg[k] for k in ('action', 'side', 'decision_id', 'fill_id'))
                or any(D(fill[k]) != D(leg[k]) for k in ('price', 'fee', 'gross'))
                or fill['quantity'] != leg['size']
                or datetime.fromisoformat(fill['fill_at']) != datetime.fromisoformat(leg['at'])):
            raise ValueError('ADAPTIVE_FILL_AUDIT')
    for row, audited in zip(run['rounds'], proof['rounds'], strict=True):
        if (any(row[k] != audited[k] for k in ('round_id', 'fill_ids', 'side', 'contract'))
                or datetime.fromisoformat(row['closed_at']) != datetime.fromisoformat(audited['closed_at'])
                or D(row['gross']) != D(audited['gross']) or D(row['fees']) != D(audited['fees'])
                or D(row['gross']) - D(row['fees']) != D(audited['net'])):
            raise ValueError('ADAPTIVE_ROUND_AUDIT')


def evaluate(run, proof):
    """Accept only bound replay and reconciliation results. Never estimate missing trading days."""
    summary, account = run['summary'], run['account']['account']
    if (not run['study_only'] or not run['restart_reconciled'] or not proof['reconciled']
            or run['run_id'] != proof['run_id'] or proof['input_sha256'] != payload_hash(run)
            or run['source_policies'] != proof['source_policies'] or run['market_sha256'] != proof['market_sha256']):
        raise ValueError('ADAPTIVE_AUDIT_BINDING')
    _check_receipts(run, proof)
    marks = account['valuation_days']
    days = proof['days']
    if (len(days) != summary['trading_days'] or sorted(marks) != [row['day'] for row in days]
            or any(marks[x['day']]['valuation_unproven'] or D(marks[x['day']]['equity']) != D(x['close_equity'])
                   or D(marks[x['day']]['cash']) != D(x['cash'])
                   or (not x['quantity'] and D(x['settlement_equity']) != D(x['cash']))
                   for x in days)):
        raise ValueError('ADAPTIVE_DAY_COVERAGE')
    start = D(summary['initial_equity'])
    close = curve(start, days, 'close_equity')
    settlement = curve(start, days, 'settlement_equity')
    closed = trades(run['rounds'])
    fees = sum((D(x['fee']) for x in run['fills']), D(0))
    realized = sum((D(x['gross']) for x in run['fills']), D(0)) - fees
    net = close['final_equity'] - start
    if (fees != D(proof['fees']) or fees != D(summary['fees'])
            or D(proof['max_drawdown']) != D(summary['max_drawdown'])
            or days[-1]['quantity'] != summary['terminal_quantity']
            or D(days[-1]['cash']) != D(summary['final_cash'])
            or start + realized != D(proof['final_cash']) or start + realized != D(summary['final_cash'])
            or net != D(summary['final_equity_change']) or close['final_equity'] != D(proof['final_equity'])
            or close['final_equity'] != D(summary['final_equity']) or closed['closed'] != summary['rounds']
            or len(proof['legs']) != len(run['fills']) or summary['fills'] != len(run['fills'])
            or not summary['terminal_quantity'] and (closed['total'] != realized or realized != net)):
        raise ValueError('ADAPTIVE_ACCOUNT_IDENTITY')
    return dict(run_id=run['run_id'], proof_sha256=payload_hash(proof), account_sha256=payload_hash(run),
                scope=run['scope'], market_sha256=run['market_sha256'], calendar_sha256=run['account']['calendar_sha256'],
                execution_version=run['account']['execution_version'], policies=run['source_policies'],
                signal_input=run['input_signal_sha256'],
                crossings=payload_hash([(x['at'], x['confirmed_at'], x['side'], x['source'], x['trading_day'])
                                        for x in run['candidates']]),
                settlement_net=settlement['final_equity'] - start,
                unverified_margin_days=[x['day'] for x in days if x['quantity'] and x['settlement_margin'] is None],
                initial=start, days=len(days), entries=summary['autonomous_entries'], fees=fees,
                slippage_in_price=D(proof['embedded_slippage']), realized_net=realized,
                remaining_mark=net-realized, net=net, terminal_quantity=summary['terminal_quantity'],
                close=close, settlement=settlement, closed=closed, max_minute_drawdown=D(summary['max_drawdown']),
                small_sample=closed['closed'] < 30 or len(days) < 60)


def paired(left, right, *, changed_policies=('entry',)):
    """New minus reference on every common date. Intersecting only profitable or filled days is forbidden."""
    dates = tuple(left['settlement']['daily'])
    allowed = set(changed_policies)
    fixed = ('initial', 'scope', 'calendar_sha256', 'market_sha256', 'execution_version', 'crossings')
    if (not allowed <= {'entry', 'long', 'short'}
            or any(left[k] != right[k] for k in fixed)
            or set(left['policies']) != set(right['policies'])
            or any(left['policies'][k] != right['policies'][k] for k in set(left['policies']) - allowed)
            or ('entry' not in allowed and left['signal_input'] != right['signal_input'])
            or left['run_id'] == right['run_id']
            or not dates or dates != tuple(right['settlement']['daily'])):
        raise ValueError('ADAPTIVE_PAIR_SCOPE')
    diff = {d: right['settlement']['daily'][d] - left['settlement']['daily'][d] for d in dates}
    return dict(net_change=right['net']-left['net'], daily_settlement_difference=diff,
                settlement_change=right['settlement_net'] - left['settlement_net'],
                drawdown_change=right['settlement']['maximum_drawdown'] - left['settlement']['maximum_drawdown'],
                full_five_day_blocks=len(diff)//5, mean_daily_difference=sum(diff.values()) / len(diff),
                changed_days=sum(x != 0 for x in diff.values()), inference='DESCRIPTIVE_ALREADY_SEEN')


def archived(batch):
    joint_id, audit_id, timed_id = ARCHIVES[batch]
    old = review.checked(batch, 'joint', joint_id)
    proof = review.checked(batch, 'audit', audit_id)
    newer = review.checked(38, 'joint', timed_id)
    if (newer['prior'] != joint_id or newer['batch'] != batch or proof['input_sha256'] != joint_id
            or set(old['accounts']) != {'base', 'candidate', 'aligned'}
            or set(newer['accounts']) != {'timed', 'candidate03'}):
        raise ValueError('ADAPTIVE_ORIGIN')
    runs = {**old['accounts'], **newer['accounts']}
    proofs = {**proof['accounts'], **newer['audits']}
    if any(run['scope'] != runs['base']['scope'] or run['market_sha256'] != runs['base']['market_sha256']
           or run['account']['calendar_sha256'] != runs['base']['account']['calendar_sha256']
           or run['key'] != key for key, run in runs.items()):
        raise ValueError('ADAPTIVE_NONCOMPARABLE')
    metrics = {key: evaluate(run, proofs[key]) for key, run in runs.items()}
    comparisons = {a + '_to_' + b: paired(metrics[a], metrics[b], changed_policies=('long',) if b == 'timed' else ('entry',))
                   for a, b in [('base','candidate'), ('candidate','aligned'), ('base','timed'), ('timed','candidate03')]}
    return dict(source=(joint_id, audit_id, timed_id), metrics=metrics, comparisons=comparisons)


def third_window():
    from scripts.research import subing_adaptive_window40 as window
    window.check_plan()
    bundle = window.load('replay', THIRD)
    if (bundle['plan'] != window.PLAN or bundle['input_sha256'] != PHYSICAL or bundle['native_sha256'] != PLUS
            or not bundle['development_only'] or bundle['independent_score'] is not None
            or bundle['run']['key'] != 'timed' or bundle['run']['scope'] != window.SCOPE
            or payload_hash(bundle['signals']) != bundle['run']['input_signal_sha256']):
        raise ValueError('ADAPTIVE_THIRD_ORIGIN')
    return bundle


def report():
    if sha256((ROOT / 'docs/research/subing-adaptive-40-protocol.md').read_bytes()).hexdigest() != PLAN:
        raise ValueError('ADAPTIVE_PROTOCOL_DRIFT')
    windows = {str(b): archived(b) for b in ARCHIVES}
    last = third_window()
    windows['40'] = dict(source=(THIRD, PHYSICAL, PLUS), comparisons={},
                         metrics=dict(timed=evaluate(last['run'], last['proof'])))
    return _wire(dict(protocol=PLAN, windows=windows, independent=False))


def store(result):
    path = OUT / (payload_hash(result) + '.json')
    raw = json.dumps(_wire(result), sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as stream:
            stream.write(raw)
    if path.read_bytes() != raw:
        raise ValueError('ADAPTIVE_OUTPUT_DRIFT')
    return path


if __name__ == '__main__':
    result = report()
    print(store(result))
    for number, window in result['windows'].items():
        for key, row in window['metrics'].items():
            quality = row['closed']
            print(number, key, quality['wins'], '/', quality['closed'], row['net'], quality['expected_net'],
                  quality['without_winners']['total'], row['settlement']['maximum_drawdown'])
