"""Register one comparison and audit two already-opened windows. No future result loader."""
import argparse
from decimal import Context, localcontext
import json
from pathlib import Path

from app.backtest_center.codec import digest
from app.backtest_center.provenance import code_digest
from app.backtest_center.rollover_identity import rollover_code_digest
from scripts.research import subing_breakout_report as prior, subing_prospective_metrics as metrics
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, pins, study
from scripts.research.subing_v5_universe import scope as historical_scope

BASE, TRIAL = metrics.ARMS
SOURCES = {BASE: prior.run.control, TRIAL: prior.surge}
VERSION = 'subing_60m_2027_q2_q3_v1'
PARENT = 'bd4241e2a9064afbe93aa1cd2a6fe673470336434431316d9afe2d89f923e724'
REPO = study.old.ROOT
REGISTER = REPO / 'data/research_protocols/subing_60m_2027.json'
OUTPUT = REPO / 'output/subing-prospective-2027'
HISTORY = {'universe': ('2023-01-03', '2024-03-29'), 'forward': ('2024-07-01', '2026-06-30')}
PRODUCTS = study.PRODUCTS
POSITION = prior.lab.VERSION + '_light_or_original'
ENGINE = dict(name='rqalpha-plus', version='4.5.0',
              modules={'rqalpha': '6.3.0', 'rqalpha-plus': '4.5.0', 'rqalpha-mod-ricequant-data': '2.6.3'})


def account_pins():
    """Include the original implementation and both archived loaders in addition to the overlays."""
    root = Path(__file__).parent
    core = REPO / 'packages/quant-core/guiyi_quant'
    paths = [root / f'subing_{name}.py' for name in (
        'course_forward', 'course_market', 'course_signals', 'course_holding', 'course_receipts',
        'adaptive_entry47', 'adaptive_management47', 'adaptive_quartile56', 'adaptive_rank59',
        'jm_v257', 'v5_transfer', 'v5_batch', 'v5_universe', 'v5_revision')]
    paths += [REPO / 'services/quant-api/app/backtest_center/subing_jm_native.py',
              *core.glob('subing_original/*.py'), *core.glob('subing_original_*.py')]
    return dict(prior.surge.identity()['pins'], **pins(paths))


def identity():
    api = REPO / 'services/quant-api/app'
    capture = [Path(__file__).with_name('subing_prospective_capture.py'), api / 'compute_runtime/owned_live.py',
               api / 'market_data/observation_stream.py', api / 'market_data/market_foundation_scope.py',
               api / 'market_data/market_data_service.py', api / 'subing_model/pipeline.py']
    evaluation = [__file__, metrics.__file__, Path(__file__).with_name('subing_prospective_pilot.py'),
                  prior.__file__, prior.audit.__file__, prior.base.__file__, prior.main.prior.__file__,
                  prior.old.__file__, REPO / 'services/research-worker/advanced.py']
    return dict(strategy=digest(prior.identity()), inputs=digest(study.old.pins()),
                accounts=digest(account_pins()), capture=digest(pins(capture)),
                audit=digest(study.old.audit_pins()), evaluation=digest(pins(evaluation)),
                execution=code_digest('signed_futures'), rollover=rollover_code_digest())


def protocol():
    return dict(study=VERSION, parent=PARENT, code=identity(), products=PRODUCTS,
                trading_days=['2027-04-01', '2027-09-30'], timezone='Asia/Shanghai',
                control=BASE, candidate=TRIAL, difference='skip TREND only when volume >= 3 * previous',
                entry=['60m'], direction=['LONG', 'SHORT'], holding=prior.run.control.VERSION,
                position=POSITION, receipt=prior.lab.first.settle.VERSION, add=study.execution.add.VERSION,
                engine=ENGINE, execution='native_plus_physical_rank1_completed_strict_before_plus_2s_next_executable_open',
                initial_per_product='1000000', start='FLAT_NO_INTENT', commission='dated',
                primary_ticks=1, stress_ticks=2, training=None, search_budget=0, seed=None,
                freeze='independent timestamp strictly before first included session including night',
                inputs='immutable live first-known minutes, rank1, calendar, sessions, same-contract warmup, dated terms',
                evidence='preserve original observations and access history, bind to inputs, both arms and 80 run IDs',
                settlement='native daily, keep open marks separate from closed rounds, include idle days',
                timing='retain actual delays without backdating, unproven action times block a forward claim',
                rollover='verify the outgoing physical leg separately, no substitution by current rank1',
                disclosure='once after last settlement and audit of complete sealed input and access history',
                missing='insufficient evidence, no substitution, date change, early stop or historical backfill',
                primary='daily equal weight of 20 candidate minus control settlement returns at 1 tick',
                inference=dict(family_size=1, method='Newey-West Bartlett lag 5 two-sided t, Holm',
                               alpha='0.05', confidence='0.95', require_positive_effect=True,
                               min_paired_days=60, min_closed_each=30, gaps_or_constant='no test',
                               unavailable='Holm placeholder 1 only, insufficient evidence'),
                both_costs=['20 paired accounts, changed closed rounds', 'higher net win rate',
                            'higher and positive marked net and closed net',
                            'both positive product counts increase and exceed 10',
                            'median drawdown does not increase', 'positive net excluding best product',
                            'positive closed net excluding best product and separately best trade'],
                subgroups='descriptive only, flag each arm below 30 closed, no promotion')


def verify():
    planned = protocol()
    check(REGISTER.resolve() == REGISTER and digest(json.loads(REGISTER.read_bytes())) == digest(planned)
          and TICKS == (1, 2) and len(set(PRODUCTS)) == len(PRODUCTS) == 20, 'PROSPECTIVE_DRIFT')
    return digest(planned)


def archive():
    data = json.loads((prior.run.ROOT / f'report-{PARENT}.json').read_bytes())
    check(digest(data) == PARENT and data['identity'] == prior.identity(), 'PROSPECTIVE_PARENT')
    return data['tables']


def scope(w, product, arm, tick):
    check(w in HISTORY and product in PRODUCTS and arm in SOURCES and type(tick) is int
          and tick in TICKS, 'REHEARSAL_ONLY')


def read(tables, w, product, arm, tick):
    scope(w, product, arm, tick)
    cell = tables[w][str(tick)][arm]
    account, info = cell['accounts'][product], cell['checks'][product]
    item = dict(run_id=account['run_id'], audit_sha256=info['audit_sha256'], result_sha256=info['result_sha256'])
    record, stats = prior.audit.read(SOURCES[arm].ROOT / w / product, item)
    snap, body = record['snapshot'], record['result']['report']
    check((snap['window'], snap['product'], snap['arm']) == (w, product, arm) and snap['engine'] == ENGINE
          and (snap['start'], snap['end']) == HISTORY[w] and snap['entry'] == ['60m']
          and snap['holding'] == prior.run.control.VERSION and snap['position_policy'] == POSITION
          and snap['ticks'] == snap['slippage_ticks'] == tick
          and snap['money_policy'] == dict(initial='1000000', commission='dated', slippage_ticks=tick)
          and snap['filters'] == digest(body['filters']) and snap['input_sha256'] == info['input']
          and stats['audit_pins'] == study.old.audit_pins(),
          'REHEARSAL_IDENTITY')
    recalculated = prior.audit.account(stats)
    check(recalculated == account, 'REHEARSAL_ACCOUNT_' + '_'.join(
        k for k in account if account[k] != recalculated.get(k)))
    return snap, body, stats


def applications(body, snap):
    rows = body['applications']
    selected = {AT(a['at']): {k: v for k, v in a.items() if k != 'status'} for a in rows}
    check(len(selected) == len(rows) and digest(list(selected.values())) == snap['selected'], 'REHEARSAL_ORDERS')
    return selected


def history_window(tables, w):
    check(w in HISTORY, 'REHEARSAL_ONLY')
    direction = prior.old.direction
    manifests = direction.market.evidence()[1] if w == 'universe' else direction.forward.manifests(PRODUCTS)
    if w == 'forward':
        check(digest(manifests) == direction.forward.FACTORS_PIN, 'REHEARSAL_FACTORS')
    original_scope = historical_scope()
    panels = {t: {arm: {} for arm in SOURCES} for t in TICKS}
    returns = {t: {arm: {} for arm in SOURCES} for t in TICKS}
    days, seen = None, set()
    for p in PRODUCTS:
        manifest = manifests[p]
        rank = (direction.market.source(p, original_scope[p]) if w == 'universe' else direction.forward.source(p))[0]
        calendar = [row['trading_day'] for row in rank]
        if days is None:
            days = calendar
        check(calendar == days and (days[0], days[-1]) == HISTORY[w]
              and digest(rank) == manifest['rank'], 'REHEARSAL_CALENDAR')
        evidence = tables[w]['1'][TRIAL]['checks'][p]['evidence']
        path = prior.run.ROOT / w / p / f'entry-{evidence}.json'
        features = json.loads(path.read_bytes())
        check(digest(features) == evidence and (features['window'], features['product']) == (w, p), 'ENTRY_PIN')
        for tick in TICKS:
            for arm in SOURCES:
                snap, body, stats = read(tables, w, p, arm, tick)
                check(stats['run_id'] not in seen and snap['rank'] == manifest['rank']
                      and snap['factors'] == manifest['pins'], 'REHEARSAL_INPUT')
                seen.add(stats['run_id'])
                panels[tick][arm][p] = stats
                returns[tick][arm][p] = metrics.daily(body, stats)
                events, chosen = body['filters'], applications(body, snap)
                if arm == BASE:
                    original, before, initial = events, snap, chosen
                    continue
                expected, cuts = prior.surge.transform(original, features['rows'], before['prefixes'], TRIAL)
                prior.verify_surge(original, events, features['rows'], TRIAL)
                wanted, counts = prior.decisions(events, original, initial)
                check(events == expected and wanted == chosen
                      and counts == tables[w][str(tick)][arm]['checks'][p]['signals']
                      and snap == prior.surge.snapshot(before, arm, events, cuts, evidence, chosen, tick),
                      'REHEARSAL_CHANGE')
    result = {}
    for tick in TICKS:
        row = metrics.compare(panels[tick], returns[tick], PRODUCTS, days, tick)
        for arm in SOURCES:
            ref = tables[w][str(tick)][arm]
            check(all(row[arm][k] == ref[k] for k in ('total', 'accounts')), 'REHEARSAL_TOTAL')
        result[str(tick)] = row
    print('RECONCILED', w, len(seen), len(days), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('fingerprint', 'check', 'history'))
    args = parser.parse_args()
    if args.mode == 'fingerprint':
        print(json.dumps(protocol(), indent=2, ensure_ascii=False))
        return
    pin = verify()
    print('RESERVED_NOT_RUN', pin, flush=True)
    if args.mode == 'history':
        with localcontext(Context(prec=28)):
            tables = archive()
            result = dict(status='HISTORICAL_REHEARSAL_ONLY', protocol=pin,
                          tables={w: history_window(tables, w) for w in HISTORY})
        check(verify() == pin and OUTPUT.resolve() == OUTPUT, 'REHEARSAL_DRIFT')
        OUTPUT.mkdir(parents=True, exist_ok=True)
        study.old.original.seal(OUTPUT / f'history-{digest(result)}.json', result)
        print(result['status'], digest(result))


if __name__ == '__main__':
    main()
