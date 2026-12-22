"""Read verified native runs and human judgements into one local offline review."""
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from app.backtest_center.codec import digest, encode
from scripts.research import subing_course_audit as audit, subing_course_verify as verify
from scripts.research.subing_atr_breadth import PRODUCTS
from scripts.research.subing_course_human import compare
from scripts.research.subing_course_market import OUTPUT, check
from scripts.research.subing_course_replay import STUDY
from scripts.research.subing_course_signals import schedule
from scripts.research.subing_jm_atr import WINDOWS as BASELINE_WINDOWS, read_account

AT = datetime.fromisoformat
WINDOWS = ('development', 'holdout', 'universe', 'forward')


def read(path):
    check(path.resolve() == path and path.is_file(), 'REPORT_FILE')
    return json.loads(path.read_bytes())


def source(mod):
    return sha256(Path(mod.__file__).read_bytes()).hexdigest()


def cohort(window, product):
    folder = OUTPUT / window / product
    manifest, = verify.current_proofs(folder, source(verify), source(audit))
    proof = read(manifest)
    check(manifest.stem == 'verified-' + digest(proof) and proof['window'] == window
          and proof['product'] == product and proof['audit_code_sha256'] == source(audit)
          and proof['verifier_sha256'] == source(verify), 'VERIFIER')
    variants = ('course', 'attention') if window in WINDOWS[2:] else ('course', 'immediate', 'fixed15', 'confirmed')
    required = {(v, t) for v in variants for t in (1, 2)}
    for row in proof['runs']:
        uid = row['run_id']
        record = read(folder / (uid + '.json'))
        stats = read(folder / (uid + '.audit'))
        snap, result = record['snapshot'], record['result']
        check(uid == record['run_id'] == stats['run_id'] == digest(snap)
              and row['result_sha256'] == stats['result_sha256'] == record['result_sha256'] == digest(result)
              and row['audit_sha256'] == digest(stats) and snap['input_sha256'] == proof['input_sha256']
              and (snap['study'], snap['window'], snap['product']) == (STUDY, window, product), 'RUN_RECORD')
        variant, ticks = snap['variant'], snap['ticks']
        required.remove((variant, ticks))
        events = result['report']['filters']
        check(snap['filters'] == digest(events) and snap['selected'] == digest(list(schedule(events, variant).values())),
              'REPRODUCE')
        yield record, stats, proof
    check(not required, 'UNPAIRED')


def trace(report, rounds):
    """Group by native opening. Pending actions and their receipts are distinct."""
    orders = {o['native_order_id']: a for a in report['attempts'] for o in a['orders'] if o['filled']}
    choices = {a['at']: a for a in report['applications']}
    by_entry = {r['entry_id']: dict(r, steps=[]) for r in rounds}
    active = None
    management = iter(report['management'])
    decision = next(management, None)

    def append_until(stamp):
        nonlocal decision
        while decision and (stamp is None or AT(decision['at']) < stamp):
            check(active and active['contract'] == decision['contract'] and active['side'] == decision['side']
                  and AT(active['steps'][0]['received']) <= AT(decision['at']), 'MANAGEMENT_ORDER')
            if decision['status'] == 'HANDOVER':
                move = decision['handover']
                check(AT(move['upper_end']) < AT(decision['at']) < AT(move['active_since'])
                      and decision['safe'] >= 6 and D(decision['gross']) > 0, 'HANDOVER')
            if decision['status'] != 'HOLD':
                active['steps'].append(dict(action=decision['status'], at=decision['at'], freq=decision['frequency'],
                                            qty=decision['quantity'], reasons=decision['reasons'],
                                            target=(decision['handover'] or {}).get('active_frequency')))
            decision = next(management, None)

    for f in report['native_fills']:
        append_until(AT(f['native_fill_at']))
        if f['role'] == 'OPEN':
            check(active is None, 'OVERLAPPING')
            active = by_entry[f['native_trade_id']]
            choice = choices[active['signal_at']]
            active.update(kind=choice['kind'], cross=choice['cross_at'])
        check(active and active['contract'] == f['contract'], 'CHAIN')
        active['steps'].append(dict(action='FILL', role=f['role'], at=f['modeled_fill_at'],
                                    received=f['native_fill_at'], price=f['price'], fee=f['fee'],
                                    qty=f['quantity'], reasons=orders[f['native_order_id']]['reasons']))
        if not f['positions_after']:
            check(active['closed'], 'NOT_CLOSED')
            active = None
    append_until(None)
    check((active is None) == (report['terminal_position'] is None), 'OPEN')
    return list(by_entry.values())


def quarter_changes(curve, expected):
    """Attribute the original daily equity differences. Do not close or restart at boundaries."""
    previous, last_day = D('1000000'), None
    result = {}
    for mark in curve:
        day = mark['trading_day']
        check(not last_day or last_day < day, 'QUARTER_DAY')
        q = day[:4] + ' Q' + str((int(day[5:7])-1)//3 + 1)
        equity = D(mark['equity'])
        result[q] = result.get(q, D(0)) + equity - previous
        previous, last_day = equity, day
    check(result and sum(result.values()) == D(expected), 'QUARTER_TOTAL')
    return {q: str(v) for q, v in result.items()}


def describe(record, stats):
    report, snap = record['result']['report'], record['snapshot']
    rounds = trace(report, stats['rounds'])
    closed = sorted(D(r['net']) for r in rounds if r['closed'])
    paired = [r for r in rounds if r['closed'] and any(s.get('role') == 'REDUCE' for s in r['steps'])]
    path = [r for r in paired if any(s['action'] == 'HANDOVER' for s in r['steps'])]
    value = {k: v for k, v in stats.items() if k != 'rounds'}
    events = [r for r in report['filters'] if snap['variant'] == 'confirmed' or not r['confirmation_only']]
    value.update({k: snap[k] for k in ('window', 'product', 'ticks', 'variant', 'start', 'end')})
    value.update(paired=len(paired), handover_and_reduced=len(path),
                 moves=dict(Counter(r['frequency'] for r in report['management'] if r['handover'])),
                 events=dict(Counter(r['kind'] + '/' + r['reason'] for r in events)),
                 delayed=sum(r['kind'] == 'BREAK' for r in rounds),
                 biggest=str(max(closed, default=D(0))), worst=str(min(closed, default=D(0))),
                 top3=str(sum(closed[-3:], D(0))))
    if snap['window'] in WINDOWS[:2] and snap['variant'] == 'course':
        value['quarters'] = quarter_changes(record['result']['equity'], stats['net'])
        value['profit'] = str(sum(x for x in closed if x > 0))
        value['loss'] = str(sum(x for x in closed if x < 0))
        value['open_marked_net'] = str(sum(D(r['net']) for r in rounds if not r['closed']))
        value['rounds'] = rounds
    return value


def compare_products(accounts, eligible):
    summary = []
    for window in WINDOWS[2:]:
        for ticks in (1, 2):
            for variant in ('course', 'attention'):
                batch = [accounts[window, p, variant, ticks] for p in eligible]
                net = [D(r['net']) for r in batch]
                closed = sum(r['closed'] for r in batch)
                wins = sum(r['wins'] for r in batch)
                zero = D(0)
                stable = [r['product'] for r in batch if all(
                    D(accounts[w, r['product'], variant, t]['net']) > 0
                    for w in WINDOWS[2:] for t in (1, 2))]
                improved = sum(D(r['net']) > D(accounts[window, r['product'], 'course', ticks]['net'])
                               for r in batch)
                periods = defaultdict(Counter)
                for r in batch:
                    for frequency, detail in r['by_frequency'].items():
                        periods[frequency].update(closed=detail['closed'], wins=detail['wins'],
                                                  positive=int(D(detail['net']) > 0), products=1)
                summary.append(dict(window=window, ticks=ticks, variant=variant, stable=stable, periods=periods,
                                    profitable=sum(x > 0 for x in net), improved=improved, wins=wins, closed=closed,
                                    median=str(median(net)), net=str(sum(net, zero))))
    return summary


def partials(report):
    return [dict(contract=a['contract'], role=a['role'], signal=a['signal_bar_end'],
                 time=o['candidate_bar_end'], requested=o['quantity'], filled=o['filled'], status=o['status'])
            for a in report['attempts'] for o in a['orders'] if 0 < o['filled'] < o['quantity']]


def baseline(window, ticks):
    """Expose the original account's own round count and win rate, without dispatching it."""
    item = read_account(window, ticks)
    directory = BASELINE_WINDOWS[window][0]
    archive = read(OUTPUT.parent / directory / (item['run_id'] + '.json'))
    result = archive['result']
    check(item['run_id'] == archive['run_id'] == digest(archive['snapshot'])
          and digest(result) == archive['result_sha256'], 'BASELINE_RUN')
    metrics = result['summary']['metrics']
    wins = D(metrics['win_rate']['value']) * item['closed']
    check(0 <= wins <= item['closed'] and abs(wins - round(wins)) < D('1e-15'), 'BASELINE_RATE')
    return dict(item, wins=round(wins), path=f"../{directory}/{item['run_id']}.json")


def chart_entries(rows, archived):
    """Link audited positions by originating application, never by proximity or PnL."""
    index = {}
    for product, stats in archived.items():
        for position in stats['rounds']:
            key = product, position['contract'], AT(position['signal_at'])
            check(key not in index, 'CHART_MULTIPLE')
            index[key] = position
    linked = []
    for row in rows:
        position = index.get((row['product'], row['contract'], AT(row['at'])))
        if not position or not row['corrected']:
            continue
        same = (row['frequency'], row['side']) == (position['frequency'], position['side'])
        if same:
            check(row['selected'] and row['status'] == 'QUEUED', 'CHART_QUEUE')
        else:
            check((row['other_frequency'], row['other_side']) == (position['frequency'], position['side']),
                  'CHART_ALTERNATE')
        linked.append(dict(case=row['case'], product=row['product'], corrected=row['corrected'],
                           chart_frequency=row['frequency'], same=same, **position))
    return linked


def collect():
    from scripts.research import subing_course_cards as cards, subing_course_lesson as lesson
    from scripts.research import subing_course_receipts, subing_course_replay, subing_course_signals, subing_course_holding

    modules = {Path(m.__file__).name: source(m) for m in (subing_course_receipts, subing_course_replay,
                                                        subing_course_signals, subing_course_holding)}
    protocol = sha256(subing_course_replay.PROTOCOL.read_bytes().split('\n## 结果'.encode(), 1)[0]).hexdigest()
    inputs, accounts, charts, chart_stats = [], {}, {}, {}
    for window in WINDOWS:
        for product in PRODUCTS if window in WINDOWS[2:] else ['jm']:
            for record, stats, proof in cohort(window, product):
                snap = record['snapshot']
                check(snap['receipt_policy'] == subing_course_receipts.RECEIPTS and snap['protocol'] == protocol
                      and snap['risk_minutes'] == proof['risk_minutes'] and snap['segments'] == proof['segments_sha256']
                      and all(snap['modules'][name] == pin for name, pin in modules.items()), 'POLICY_DRIFT')
                v, ticks = snap['variant'], snap['ticks']
                if v == 'course' and ticks == 1:
                    inputs.append(dict(path=f'{window}/{product}/verified-{digest(proof)}.json',
                                       minutes=proof['risk_minutes']['count'], prefixes=len(proof['prefixes'])))
                    if (window, product) in (('development', 'jm'), ('universe', 'sa')):
                        charts[product] = record
                        chart_stats[product] = stats
                item = describe(record, stats)
                item['partials'] = partials(record['result']['report'])
                accounts[window, product, v, ticks] = item
    check(len(accounts) == 176 and len(inputs) == 42, 'COMPLETE_COHORT')
    human = compare(charts['jm'], charts['sa'])
    human['entries'] = chart_entries(human['rows'], chart_stats)
    cross = compare_products(accounts, PRODUCTS)
    prior = [baseline(window, t) for window in WINDOWS[:2] for t in (1, 2)]
    return dict(protocol=protocol, modules=modules, accounts=list(accounts.values()), proofs=inputs, cross=cross,
                human=human, baseline=prior, lesson=json.loads(lesson.archive.encoded(lesson.review())),
                cards=cards.cards(), cards_digest=cards.CARDS_SHA256)


def render(payload):
    template = Path(__file__).with_suffix('.html').read_text()
    check(template.count('@@STUDY@@') == 1, 'TEMPLATE')
    return template.replace('@@STUDY@@', encode(payload).replace('<', r'\u003c'))


def main():
    payload = collect()
    target = OUTPUT / 'index.html'
    check(target.resolve() == target, 'OUTPUT')
    content = render(payload)
    temp = target.with_suffix('.tmp')
    with temp.open('x') as f:
        f.write(content)
    temp.replace(target)
    check(target.read_text() == content, 'HTML')
    print(encode(dict(summary=digest(payload), runs=len(payload['accounts']), cross=payload['cross'],
                      human=payload['human']['summary']['all'], checks=len(payload['proofs']))))


if __name__ == '__main__':
    main()
