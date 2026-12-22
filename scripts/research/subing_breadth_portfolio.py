"""Replay three predeclared breadth controls on one native 20-product account."""
import argparse
from decimal import Context, localcontext
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import sysconfig

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from scripts.research import subing_breadth_replay as breadth
from scripts.research import subing_course_forward as loader, subing_course_shared as shared
from scripts.research import subing_dynamic_portfolio as original, subing_dynamic_portfolio_checks as checks
from scripts.research import subing_dynamic_replay as replay, subing_dynamic_report as report
from scripts.research.subing_atr_breadth import PRODUCTS
from scripts.research.subing_course_market import check
from scripts.research.subing_course_replay import seal
from scripts.research.subing_focus import focus

WINDOW, VARIANT = 'forward', 'portfolio'
ARMS = ('cash', 'width', 'adaptive')
TAPE = (*breadth.FIELDS, 'filters', 'selected')


def identity(arm):
    """Keep the shared account contract and its protocol, separately sign the new rule."""
    pins = original.source_pins()
    tag = dict(window=WINDOW, version=shared.VERSION, modules=pins, protocol=replay.protocol())
    if arm == 'baseline':
        return tag
    check(arm in ARMS, 'PORTFOLIO_ARM')
    pins.update(breadth.pins())
    for path in (Path(__file__), Path(checks.__file__)):
        pins[path.name] = sha256(path.read_bytes()).hexdigest()
    return dict(tag, arm=arm, breadth=breadth.VERSION, study_protocol=breadth.protocol())


def prepare(product, bundle):
    inputs = loader.load(product, bundle)
    ctx = replay.context(WINDOW, product, inputs)
    prepared = breadth.prepare(WINDOW, product, inputs, loader, ctx, VARIANT)
    specs, segments, rank, minutes, physical = inputs
    check(len(rank) == loader.N and all((prepared[a][0]['start'], prepared[a][0]['end'])
          == (loader.START, loader.END) for a in ARMS), 'PORTFOLIO_PERIOD')
    # All controls and their cutoffs are fixed. Keep the management tapes,
    # discard the raw crossing dictionaries and compact duplicate minutes.
    for part in physical.values():
        del part.item
    compact = specs, segments, rank, original.RiskMinutes(specs, minutes), physical
    return compact, ctx[-1], {a: prepared[a] for a in ARMS}


def execute(prepared, labels, tag, ticks, folder):
    arm = tag['arm']
    check(identity(arm) == tag and ticks in (1, 2), 'PORTFOLIO_SOURCE_DRIFT')
    books = {p: breadth.build(inputs, points, *controls[arm], arm, ticks, VARIANT, shared.SharedSleeve)
             for p, (inputs, points, controls) in prepared.items()}
    snap = original.snapshot(books, labels, tag['modules'], ticks, VARIANT)
    snap.update(tag)
    uid = digest(snap)
    path = folder / (uid + '.json')
    check(path.resolve() == path, 'PORTFOLIO_PATH')
    print('SHARED', arm, ticks, uid, flush=True)
    if not path.exists():
        result = shared.run_shared(books, snap)
        check(identity(arm) == tag and uid == digest(snap), 'PORTFOLIO_SOURCE_DRIFT')
        seal(path, dict(run_id=uid, snapshot=snap, result=result, result_sha256=digest(result)))
        del result
    record = json.loads(path.read_bytes())
    check(record['run_id'] == uid == digest(record['snapshot']) and
          record['result_sha256'] == digest(record['result']), 'PORTFOLIO_IDENTITY')
    with localcontext(MONEY_CONTEXT):
        stats = original.verify(record['result'], books, snap)
    proof = dict(run_id=uid, result_sha256=record['result_sha256'], **stats)
    seal(folder / (uid + '.audit'), proof)
    print('VERIFIED', arm, ticks, stats['closed'], stats['wins'], stats['net'], stats['drawdown_pct'], flush=True)
    return dict(run_id=uid, ticks=ticks, result_sha256=proof['result_sha256'], audit_sha256=digest(proof))


def _summary(s, applications, product, ticks, arm, variant):
    """Compare the decision tape alone. Sizing and parent identities differ by account."""
    check((s['study'], s['window'], s['product'], s['variant'], s['ticks'], s['slippage_ticks'])
          == (replay.STUDY, WINDOW, product, variant, ticks, ticks)
          and s['protocol'] == replay.protocol() and ticks in (1, 2), 'PORTFOLIO_SLEEVE')
    if arm == 'baseline':
        report.validate_snapshot(s, WINDOW, product, replay.pins())
    else:
        extra = {'variant', 'ticks', 'selected', 'decision_policy', 'slippage_ticks', 'money_policy',
                 'availability_policy', 'position_policy', 'input_sha256'}
        check(s['arm'] == arm in breadth.ARMS and s['breadth'] == breadth.VERSION
              and s['study_protocol'] == breadth.protocol() and s['holding'] == replay.VERSION + '_' + arm
              and s['decision_policy'] == '_'.join((breadth.VERSION, arm, variant))
              and s['position_policy'] == ('p6_minimum_four' if variant == VARIANT else 'same_day_probe_v1')
              and digest({k: v for k, v in s.items() if k not in extra}) == s['input_sha256']
              and all(s['modules'][k] == v for k, v in breadth.pins().items()), 'PORTFOLIO_RULE')
    selected = [{k: v for k, v in a.items() if k != 'status'} for a in applications]
    check(s['selected'] == digest(selected), 'PORTFOLIO_APPLICATIONS')
    return {k: s[k] for k in TAPE}


def _pair(arm):
    directory = replay.OUTPUT / VARIANT if arm == 'baseline' else breadth.ROOT / VARIANT / arm
    tag = identity(arm)
    path, group = report.unique_proof(directory, **tag)
    check([r['ticks'] for r in group['runs']] == [1, 2], 'PORTFOLIO_PAIR')
    rows = []
    for item in group['runs']:
        record, stats = report.read(directory, item, shared=True)
        s, result = record['snapshot'], record['result']
        ticks = item['ticks']
        check(all(s[k] == v for k, v in tag.items()) and s['variant'] == VARIANT
              and s.get('arm', 'baseline') == arm and s['slip'] == ticks == stats['ticks']
              and s['entry_budget'] is None and stats['additions'] == 0
              and set(s['sleeves']) == set(result['applications']) == set(PRODUCTS), 'PORTFOLIO_ACCOUNT')
        sleeves = {p: _summary(sub, result['applications'][p], p, ticks, arm, VARIANT)
                   for p, sub in s['sleeves'].items()}
        run = directory / (record['run_id'] + '.json')
        rows.append(dict({k: v for k, v in stats.items() if k != 'rounds'}, checks=checks.verify(record),
                         arm=arm, sleeves=sleeves, path=str(run.relative_to(replay.ROOT)),
                         proof=str(path.relative_to(replay.ROOT))))
    check(rows[0]['sleeves'] == rows[1]['sleeves'], 'PORTFOLIO_COST_TAPE')
    return rows


def _singles(product, rows):
    folder = breadth.ROOT / WINDOW / product
    audit = replay.audit_pins()
    _, group = report.unique_proof(folder, product=product, window=WINDOW, study_protocol=breadth.protocol(),
                                   pins=breadth.pins(), audit=audit)
    pending = {(arm, tick) for arm in breadth.ARMS for tick in (1, 2)}
    for item in group['runs']:
        record, stats = report.read(folder, item)
        snap, body = record['snapshot'], record['result']['report']
        key = arm, ticks = snap['arm'], snap['ticks']
        check(key in pending and stats['audit_pins'] == audit and digest(body['filters']) == snap['filters'],
              'PORTFOLIO_SINGLE')
        pending.remove(key)
        if arm in ARMS:
            summary = _summary(snap, body['applications'], product, ticks, arm, 'focus')
            check(summary == rows[key]['sleeves'][product], 'PORTFOLIO_SINGLE_TAPE')
    check(not pending, 'PORTFOLIO_SINGLE_COVERAGE')


def read():
    """Read the original and six new runs without opening a Plus execution channel."""
    with localcontext(Context(prec=28)):
        rows = {(arm, r['ticks']): r for arm in ('baseline', *ARMS) for r in _pair(arm)}
        for p in PRODUCTS:
            base, cash, width, adaptive = [rows[a, 1]['sleeves'][p] for a in ('baseline', *ARMS)]
            check(all(other[k] == base[k] for other in (cash, width, adaptive) for k in breadth.FIELDS),
                  'PORTFOLIO_MARKET_DRIFT')
            check(base['selected'] == cash['selected'] and width['selected'] == adaptive['selected'],
                  'PORTFOLIO_EXIT_ONLY')
            _singles(p, rows)
        return list(rows.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native', action='store_true')
    if not parser.parse_args().native:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        settings, _ = profile(runtime_directory() / PROFILE)
        exe = settings['GUIYI_BACKTEST_PLUS_PYTHON']
        os.execve(exe, [exe, '-B', '-u', __file__, '--native'],
                  {**os.environ, **{k: settings[k] for k in PLUS}, 'V5_API_LIB': sysconfig.get_path('purelib')})
    import hdf5plugin  # noqa: F401
    current = Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE'])
    bundles = {loader.bundle_for(p, current) for p in PRODUCTS}
    check(len(bundles) == 1, 'PORTFOLIO_BUNDLE')
    bundle, = bundles
    with bundle_access(bundle):
        tags = {a: identity(a) for a in ARMS}
        labels, prepared = focus(WINDOW), {}
        for p in PRODUCTS:
            with localcontext(Context(prec=28)):
                prepared[p] = prepare(p, bundle)
            gc.collect()
            print('INPUT', p, len(prepared), flush=True)
        for arm, tag in tags.items():
            folder = breadth.ROOT / VARIANT / arm
            check(folder.resolve() == folder, 'PORTFOLIO_OUTPUT')
            folder.mkdir(parents=True, exist_ok=True)
            runs = []
            for ticks in (1, 2):
                with localcontext(Context(prec=28)):
                    runs.append(execute(prepared, labels, tag, ticks, folder))
                gc.collect()
            check(identity(arm) == tag, 'PORTFOLIO_SOURCE_DRIFT')
            group = dict(tag, runs=runs)
            seal(folder / ('verified-' + digest(group) + '.json'), group)


if __name__ == '__main__':
    main()
