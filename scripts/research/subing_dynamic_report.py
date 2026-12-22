"""Verify and explain the native study. This reader has no dispatch or matching entry point."""
from collections import Counter
from decimal import Decimal as D
from pathlib import Path
from statistics import median

from app.backtest_center.codec import digest, encode
from scripts.research import subing_course_report as previous
from scripts.research import subing_dynamic_replay as replay
from scripts.research import subing_dynamic_signals as signals
from scripts.research import subing_dynamic_behavior as behavior
from scripts.research import subing_dynamic_diagnosis as diagnosis
from scripts.research import subing_dynamic_entry_check as entry
from scripts.research.subing_dynamic_chain import chains
from scripts.research.subing_course_market import check

OUT = replay.OUTPUT
AT = replay.AT


def unique_proof(directory, **pins):
    choices = []
    for path in directory.glob('verified-*.json'):
        obj = previous.read(path)
        check('verified-' + digest(obj) == path.stem, 'PROOF_DRIFT')
        if all(obj[k] == v for k, v in pins.items()):
            choices.append((path, obj))
    check(len(choices) == 1, 'AMBIGUOUS_OR_MISSING_' + directory.parent.name + '_' + directory.name)
    return choices[0]


def read(directory, item, shared=False):
    uid, pin = item['run_id'], item['audit_sha256']
    check(all(len(x) == 64 and set(x) <= set('0123456789abcdef') for x in (uid, pin)), 'EVIDENCE_ID')
    record = previous.read(directory / (uid + '.json'))
    stats = previous.read(directory / ((uid if shared else uid + '-' + pin) + '.audit'))
    check(record['run_id'] == uid == stats['run_id'] == digest(record['snapshot'])
          and digest(record['result']) == record['result_sha256'] == item['result_sha256'] == stats['result_sha256']
          and digest(stats) == pin, 'DRIFT')
    return record, stats


def validate_cuts(cuts, events, anchor_cuts):
    check(cuts and [(c.get('contract'), c.get('through')) for c in cuts] ==
          [(c.get('contract'), c.get('through')) for c in anchor_cuts], 'CONTROL_CUT_SCOPE')
    for c in cuts:
        key, last = c.get('contract'), c.get('through')
        check(key and last, 'CONTROL_CUT_ID')
        rows = [e for e in events if e['contract'] == key and e['trading_day'] <= last]
        check(c.get('events') == len(rows) and c.get('sha256') == digest(rows), 'CONTROL_CUT_FILTERS')


def common_input(snap):
    # Single-account and portfolio research use different sizing. Everything
    # on the decision tape and all source data must still match.
    excluded = {'variant', 'decision_policy', 'receipt_policy', 'position_policy', 'input_sha256'}
    return digest({k: v for k, v in snap.items() if k not in excluded})


def shared_matches(snap, accounts):
    check(set(snap['sleeves']) == set(previous.PRODUCTS), 'SHARED_SLEEVES')
    staged = snap['variant'] == 'portfolio_staged'
    check(snap['entry_budget'] == ('0.005' if staged else None), 'SHARED_BUDGET')
    singles = {r['product']: r for r in accounts if r['window'] == 'forward'
               and r['variant'] == 'focus' and r['ticks'] == snap['slip']}
    for key, sleeve in snap['sleeves'].items():
        check(sleeve['variant'] == ('focus' if staged else 'portfolio')
              and common_input(sleeve) == singles[key]['common_input']
              and (not staged or digest(sleeve) == singles[key]['run_id']), 'SHARED_TAPE')


def portfolio(variant, accounts):
    from scripts.research import subing_dynamic_portfolio as shared
    from scripts.research import subing_dynamic_portfolio_checks as risk
    directory = OUT / variant
    pins = shared.source_pins()
    path, proof = unique_proof(directory, protocol=replay.protocol(), modules=pins)
    results = []
    for item in proof['runs']:
        record, stats = read(directory, item, shared=True)
        snap = record['snapshot']
        check(snap['modules'] == pins and snap['slip'] == stats['ticks'] == item['ticks']
              and snap['protocol'] == replay.protocol() and snap['study'] == replay.STUDY
              and snap['capital'] == 1000000 and set(snap['products']) == set(previous.PRODUCTS)
              and snap['window'] == 'forward' and snap['max_positions'] == 5 and snap['max_margin'] == '0.70'
              and snap['day_loss'] == '0.05' and snap['variant'] == variant, 'PORTFOLIO')
        shared_matches(snap, accounts)
        results.append(dict({k: v for k, v in stats.items() if k != 'rounds'}, checks=risk.verify(record),
                            path=variant + '/' + record['run_id'] + '.json', proof=str(path.relative_to(OUT))))
    check([r['ticks'] for r in results] == [1, 2], 'PORTFOLIO_PAIR')
    return results


def matched(previous_runs, snap):
    variant = 'attention' if snap['variant'] == 'focus' else 'course'
    old, stats = previous_runs[variant, snap['ticks']]
    check(all(old[k] == snap[k] for k in (
        'window', 'product', 'start', 'end', 'rank', 'segments', 'factors', 'files', 'physical_contracts',
        'risk_minutes', 'engine', 'execution', 'rollover', 'money_policy', 'availability_policy')), 'BASELINE_INPUT')
    return {k: stats[k] for k in ('run_id', 'net', 'closed', 'wins', 'drawdown_pct')}


def describe(record, stats, prior):
    report = record['result']['report']
    snap = record['snapshot']
    decisions = (diagnosis.select(report['filters'], snap['control']) if 'control' in snap
                 else signals.schedule(report['filters'], snap['variant']))
    selected = list(decisions.values())
    check(digest(report['filters']) == snap['filters'] and digest(selected) == snap['selected']
          and selected == [{k: v for k, v in a.items() if k != 'status'} for a in report['applications']],
          'DECISION_READBACK')
    moves = Counter()
    daily_closes = 0
    for m in report['management']:
        if m['status'] == 'HANDOVER':
            transfer = m['handover']
            check(AT(transfer['upper_end']) < AT(m['at']) < AT(transfer['active_since'])
                  and D(m['gross']) > 0 and m['safe'] >= 6
                  and transfer['active_frequency'] == signals.base.UPPER[m['frequency']], 'HANDOVER')
            moves[m['frequency']] += 1
        daily_closes += int(m['frequency'] == '1d')
    closed = sorted(D(r['net']) for r in stats['rounds'] if r['closed'])
    joined = chains(report, stats['rounds'])
    multi = sum(any(s['action'] == 'HANDOVER' for s in r['steps']) and
                any(s['action'] == 'EXIT' and s['left'] for s in r['steps']) and r['closed'] for r in joined)
    return dict({k: v for k, v in stats.items() if k != 'rounds'},
                **{k: snap[k] for k in ('window', 'product', 'ticks', 'variant', 'start', 'end')},
                prior=prior, moves=dict(moves), daily_closes=daily_closes, reduced_and_transferred=multi,
                input_sha256=snap['input_sha256'], common_input=common_input(snap),
                chains=joined if snap['window'] in previous.WINDOWS[:2] else [],
                filters=dict(Counter(e['reason'] for e in report['filters'])),
                actions=dict(Counter(e['action'] for e in report['filters'] if e['kind'] == 'CROSS')),
                top3=str(sum(closed[-3:], D(0))), partials=previous.partials(report))


def validate_snapshot(snap, window, product, pins):
    metadata = {'variant', 'ticks', 'selected', 'decision_policy', 'slippage_ticks', 'money_policy',
                'availability_policy', 'position_policy', 'input_sha256'}
    variant = snap['variant']
    check(snap['study'] == replay.STUDY and (snap['window'], snap['product']) == (window, product)
          and snap['protocol'] == replay.protocol() and snap['holding'] == replay.VERSION
          and all(snap['modules'][k] == v for k, v in pins.items())
          and snap['slippage_ticks'] == snap['ticks'] in (1, 2)
          and snap['decision_policy'] == f'{replay.STUDY}_{variant}'
          and snap['position_policy'] == ('same_day_probe_v1' if variant in ('stage', 'daily', 'focus')
                                          else 'p6_minimum_four')
          and digest({k: v for k, v in snap.items() if k not in metadata}) == snap['input_sha256'],
          'SNAPSHOT_SCOPE')


def cohort(window, product):
    folder = OUT / window / product
    pins, audit = replay.pins(), replay.audit_pins()
    path, proof = unique_proof(folder, window=window, product=product, pins=pins, audit=audit,
                               protocol=replay.protocol())
    prior = {}
    for record, stats, _ in previous.cohort(window, product):
        old = record['snapshot']
        if old['variant'] in ('course', 'attention'):
            prior[old['variant'], old['ticks']] = old, stats
    required = {(v, t) for v in replay.variants(window) for t in (1, 2)}
    frozen = {}
    for item in proof['runs']:
        record, stats = read(folder, item)
        snap = record['snapshot']
        validate_snapshot(snap, window, product, pins)
        validate_cuts(snap['prefixes'], record['result']['report']['filters'], snap['prefixes'])
        variant = snap['variant']
        required.remove((variant, snap['ticks']))
        check(stats['audit_pins'] == audit and snap['prefixes'] and
              frozen.setdefault(variant, snap['input_sha256']) == snap['input_sha256'], 'PAIR_DRIFT')
        trace = dict(window=window, product=product, path=str(path.relative_to(OUT)), runs=len(proof['runs']),
                     prefixes=len(snap['prefixes']), minutes=snap['risk_minutes']['count'])
        yield describe(record, stats, matched(prior, snap)), trace, record, stats
    check(not required, 'MISSING_RUN')


def summarize(accounts):
    index = {(a['window'], a['product'], a['variant'], a['ticks']): a for a in accounts}
    check(len(index) == len(accounts) == 184, 'MATRIX')
    result = []
    for variant in ('daily', 'focus'):
        def series(p, interval):
            return [index[w, p, variant, t] for w in previous.WINDOWS[2:] for t in (1, 2)
                    if interval is None or interval == (w, t)]
        for w in previous.WINDOWS[2:]:
            for t in (1, 2):
                rows = [series(p, (w, t))[0] for p in previous.PRODUCTS]
                nets = [D(r['net']) for r in rows]
                diff = [D(r['net']) - D(r['prior']['net']) for r in rows]
                gain = [D(r['net']) - D(index[w, r['product'], 'daily', t]['net']) for r in rows]
                result.append(dict(window=w, variant=variant, ticks=t, positive=sum(n > 0 for n in nets),
                                   improved=sum(n > 0 for n in diff), paired_median=str(median(diff)),
                                   net_median=str(median(nets)), better_than_daily=sum(n > 0 for n in gain),
                                   wins=sum(r['wins'] for r in rows), closed=sum(r['closed'] for r in rows)))
        for freq in (None, '15m', '30m', '60m'):
            stable = {}
            for p in previous.PRODUCTS:
                parts = [row if not freq else row['by_frequency'].get(freq) for row in series(p, None)]
                if all(part and D(part['net']) > 0 for part in parts):
                    stable[p] = [[part['net'], part['closed']] for part in parts]
            result.append(dict(variant=variant, period=freq, positive_in_each_cell=stable))
    return result


def validate_control(snap, anchor, pins, events, shared):
    fields = {'variant', 'ticks', 'selected', 'decision_policy', 'slippage_ticks', 'money_policy',
              'availability_policy', 'position_policy', 'input_sha256'}
    step, ticks = snap['control'], snap['ticks']
    check(anchor['variant'] == 'daily' and anchor['ticks'] == ticks and anchor['holding'] == replay.VERSION
          and step in diagnosis.STEPS and snap['prefixes'] and snap['post_review'] == diagnosis.proposal()
          and all(anchor['modules'].get(k, v) == v for k, v in pins.items()), 'CONTROL_ANCHOR')
    frozen = {k: v for k, v in anchor.items() if k not in fields}
    check(digest(frozen) == anchor['input_sha256'], 'CONTROL_INPUT_HASH')
    frozen.update(modules=dict(anchor['modules'], **pins), filters=digest(events), prefixes=snap['prefixes'],
                  post_review=snap['post_review'], reference_input=anchor['input_sha256'])
    frozen['input_sha256'] = digest(frozen)
    check(shared.setdefault('input', frozen['input_sha256']) == frozen['input_sha256'], 'CONTROL_PAIR')
    expected, _ = diagnosis.snapshot(frozen, events, step, ticks)
    check(snap == expected, 'CONTROL_IDENTITY')


def after_review(accounts):
    base = {(a['window'], a['product'], a['ticks']): a for a in accounts if a['variant'] == 'daily'}
    all_rows, charts = [], {}
    pins, audit = diagnosis.sources(), replay.audit_pins()
    for w, p in diagnosis.SCOPE:
        folder = diagnosis.ROOT / w / p
        manifest, proof = unique_proof(folder, window=w, product=p, pins=pins,
                                       post_review=diagnosis.proposal(), audit=audit)
        required = {(s, t) for s in diagnosis.STEPS for t in (1, 2)}
        shared, anchors = {}, {}
        for t in (1, 2):
            uid = base[w, p, t]['run_id']
            anchor = previous.read(OUT / w / p / (uid + '.json'))['snapshot']
            check(digest(anchor) == uid, 'CONTROL_ANCHOR_DRIFT')
            anchors[t] = anchor
        for item in proof['runs']:
            record, stats = read(folder, item)
            snap = record['snapshot']
            step, ticks = snap['control'], snap['ticks']
            required.remove((step, ticks))
            prior = base[w, p, ticks]
            check(snap['reference_input'] == prior['input_sha256'] and snap['post_review'] == proof['post_review']
                  and snap['protocol'] == replay.protocol() and stats['audit_pins'] == audit
                  and all(snap['modules'][k] == v for k, v in pins.items()), 'CONTROL_SCOPE')
            validate_control(snap, anchors[ticks], pins, record['result']['report']['filters'], shared)
            validate_cuts(snap['prefixes'], record['result']['report']['filters'], anchors[ticks]['prefixes'])
            data = describe(record, stats, {'run_id': prior['run_id'], 'net': prior['net']})
            data.pop('chains')
            all_rows.append(dict(data, control=step, proof=str(manifest.relative_to(OUT))))
            if ticks == 1 and w != 'holdout':
                charts[step, p] = record
        check(not required, 'INCOMPLETE_DIAGNOSIS')
    return dict(accounts=all_rows, human={s: behavior.compare(charts[s, 'jm'], charts[s, 'sa'])['summary']['all']
                                         for s in diagnosis.STEPS})


def validate_a16(original, adjusted):
    # Only actual live watches can turn into an opening. Later rechecks of
    # that same cross expire, every other observation must be identical.
    consumed = set()
    stream = iter(adjusted)
    for e in original:
        identity = (e['contract'], e['frequency'], e['side'], AT(e['cross_at']))
        if identity in consumed:
            check(e['kind'] == 'BREAK' and AT(e['at']) > identity[-1], 'A16_WATCH')
            continue
        updated = next(stream, None)
        point = e['structure']
        permitted = (
            e['action'] == 'OBSERVE' and e['reason'] == 'UPPER_EMA' and e['near'] == 'NEAR'
            and e['kind'] == 'CROSS' and AT(e['at']) == identity[-1] and e['frequency'] == '15m'
            and e['side'] == 'LONG' and e['contract'].startswith('JM') and e['contract'][2:].isdigit()
            and len(e['contract']) == 6 and e['aligned'] and e['opening'] == 'P17_RANGE_EXIT_CONFIRMED'
            and (e['impulse'] or e['turns'] < 3) and point['ready'] and point['source'] == e['source']
            and not point['false_break'] and point['break_status'] != 'OPPOSITE'
            and (point['stage'], point['trend']) != ('LATE', 'LONG')
            and [p['frequency'] for p in e['prior']] == ['30m', '60m']
            and all(p.get('source') and p.get('slope') is not None and D(p['slope']) < 0 and p.get('known')
                    and AT(p['known']) < AT(e['at']) for p in e['prior']))
        if permitted:
            check(updated == dict(e, reason='PASS', action='OPEN', a16_same_slope=True), 'A16_DIFF')
            consumed.add(identity)
        else:
            check(updated == e, 'A16_UNEXPECTED_CHANGE')
    check(next(stream, None) is None, 'A16_EXTRA')
    return len(consumed)


def entry_controls(accounts):
    fields = {'variant', 'ticks', 'selected', 'decision_policy', 'slippage_ticks', 'money_policy',
              'availability_policy', 'position_policy'}
    base = {(r['window'], r['product'], r['ticks']): r for r in accounts if r['variant'] == 'daily'}
    pins, history, audit = entry.sources(), entry.proposal(), replay.audit_pins()
    rows, charts, matched_inputs, counts, books = [], {}, {}, {}, {}
    for w, p in diagnosis.SCOPE:
        folder = entry.ROOT / w / p
        path, proof = unique_proof(folder, window=w, product=p, pins=pins, audit=audit, entry_review=history)
        steps = entry.STEPS if p == 'jm' else entry.STEPS[:1]
        streams = {}
        required = {(s, t) for s in steps for t in (1, 2)}
        anchors = {}
        for ticks in (1, 2):
            uid = base[w, p, ticks]['run_id']
            anchor = previous.read(OUT / w / p / (uid + '.json'))['snapshot']
            check(digest(anchor) == uid, 'ENTRY_ANCHOR_DRIFT')
            anchors[ticks] = {k: v for k, v in anchor.items() if k not in fields}
        for item in proof['runs']:
            record, stats = read(folder, item)
            snap, events = record['snapshot'], record['result']['report']['filters']
            step, ticks = snap['entry_adjustment'], snap['ticks']
            required.remove((step, ticks))
            validate_cuts(snap['prefixes'], events, anchors[ticks]['prefixes'])
            expected, _ = entry.snapshot(anchors[ticks], events, snap['prefixes'], step, ticks, pins, history)
            check(snap == expected and stats['audit_pins'] == audit and
                  matched_inputs.setdefault((w, p, step), snap['input_sha256']) == snap['input_sha256'],
                  'ENTRY_READBACK')
            prior = base[w, p, ticks]
            data = describe(record, stats, {'run_id': prior['run_id'], 'net': prior['net']})
            data.pop('chains')
            rows.append(dict(data, control=step, proof=str(path.relative_to(OUT))))
            if ticks == 1:
                streams[step] = events
            if ticks == 1 and w != 'holdout':
                charts[step, p] = record
                books[step, p] = stats
        check(not required, 'MISSING_ENTRY_RUN')
        if p == 'jm':
            counts[w] = validate_a16(streams['space'], streams['a16'])
    # A16 changes only JM. Both comparisons reuse the exact same SA Run.
    human, entries = {}, {}
    for s in entry.STEPS:
        answers = behavior.compare(charts[s, 'jm'], charts['space', 'sa'])
        human[s] = answers['summary']['all']
        entries[s] = previous.chart_entries(answers['rows'], {'jm': books[s, 'jm'], 'sa': books['space', 'sa']})
    return dict(accounts=rows, changes=counts, human=human, entries=entries)


def collect():
    from scripts.research import subing_dynamic_cards as lessons
    from scripts.research import subing_dynamic_holding_review as holding

    accounts, proofs = [], []
    charts, observed, blind, first = {}, {}, {}, {}
    for window in previous.WINDOWS:
        for product in (previous.PRODUCTS if window in previous.WINDOWS[2:] else ('jm',)):
            for account, trace, record, stats in cohort(window, product):
                accounts.append(account)
                if account['variant'] != 'daily' or account['ticks'] != 1:
                    continue
                proofs.append(trace)
                if (window, product) in (('development', 'jm'), ('universe', 'sa')):
                    charts[product], observed[product] = record, stats
                if window == 'forward':
                    if product in {slot[1] for slot in behavior.SLOTS}:
                        blind[product] = record
                    if product in ('jm', 'sa'):
                        first[product] = record
            print('READ', window, product, len(accounts), flush=True)
    check(len(proofs) == 42, 'GROUPS')
    human = behavior.compare(charts['jm'], charts['sa'])
    human['entries'] = previous.chart_entries(human['rows'], observed)
    prior = [previous.baseline(window, t) for window in previous.WINDOWS[:2] for t in (1, 2)]
    return dict(protocol=replay.protocol(), modules=replay.pins(), accounts=accounts, proofs=proofs, human=human,
                baseline=prior,
                cross=summarize(accounts), portfolio=portfolio('portfolio', accounts),
                portfolio_staged=portfolio('portfolio_staged', accounts),
                diagnosis=after_review(accounts), entry=entry_controls(accounts), blind=behavior.prepare_blind(blind),
                holding=holding.prepare(first), cards=lessons.cards())


def render(payload):
    template = Path(__file__).with_suffix('.html').read_text()
    check(template.count('@@STUDY@@') == 1, 'TEMPLATE')
    return template.replace('@@STUDY@@', encode(payload).replace('<', r'\u003c'))


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-window', nargs=2, metavar=('WINDOW', 'PRODUCT'))
    args = parser.parse_args()
    if args.verify_window:
        window, product = args.verify_window
        check(window in previous.WINDOWS and product in (previous.PRODUCTS if window in previous.WINDOWS[2:]
                                                        else ('jm',)), 'SCOPE')
        rows = [r for r, *_ in cohort(window, product)]
        print(encode([{k: r[k] for k in ('variant', 'ticks', 'closed', 'wins', 'net', 'drawdown_pct',
                                         'additions', 'moves', 'daily_closes')} for r in rows]))
        return
    payload = collect()
    target = OUT / 'index.html'
    check(target.resolve() == target, 'OUTPUT')
    content = render(payload)
    temp = target.with_suffix('.tmp')
    with temp.open('x') as f:
        f.write(content)
    temp.replace(target)
    check(target.read_text() == content, 'HTML')
    print(encode(dict(summary=digest(payload), runs=len(payload['accounts']), checks=len(payload['proofs']),
                      cross=payload['cross'], human=payload['human']['summary']['all'])))


if __name__ == '__main__':
    main()
