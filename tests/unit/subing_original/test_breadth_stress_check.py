"""Small ledger fixtures for the independently read top-three exclusion controls."""
from copy import deepcopy

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_breadth_stress_check as audit
from scripts.research.subing_course_replay import seal


def _control():
    products = sorted(audit.PRODUCTS)
    rank = {'day': {p: i for i, p in enumerate(products, start=1)}}
    sleeves, applications = {}, {}
    for p in products:
        event = dict(contract=p.upper() + '2501', side='LONG')
        applications[p] = [dict(event, status='QUEUED')]
        sleeves[p] = dict(physical_contracts=[event['contract']], decision_policy='entry',
                          filters=digest([p, 'pass']), selected=digest([event]))
    snap = dict(window='forward', study='study', variant='portfolio', rank=rank, preopen='pin', products=products,
                start='day', end='day', slip=1, capital=1000000, max_positions=5, max_margin='0.70',
                entry_budget=None, day_loss='0.05', delay=2, sleeves=sleeves)
    parent = dict(snapshot=snap, result=dict(applications=applications))
    run = deepcopy(parent)
    run['snapshot']['excluded'] = ['jm', 'pp', 'ta']
    for p in run['snapshot']['excluded']:
        s = run['snapshot']['sleeves'][p]
        s.update(parent_selected=s['selected'], selected=digest([]), decision_policy='entry_no_entry')
        run['result']['applications'][p] = []
    return parent, run


def _ledger():
    _, run = _control()
    products = run['snapshot']['products']
    empty = dict(closed=0, wins=0, open_qty=0, net='0')
    totals = {p: dict(empty) for p in products}
    totals['ap'].update(closed=1, wins=1, net='200')
    totals['c'].update(open_qty=4, net='-300')
    rounds = [dict(contract='AP2501', product='ap', closed=True, open_qty=0, net='200'),
              dict(contract='C2501', product='c', closed=False, open_qty=4, net='-300')]
    marks = {p: [dict(contract=p.upper() + '2501', quantity=v['open_qty'], previous_quantity=0,
                      net=v['net'], gross=v['net'], fees='0')] for p, v in totals.items()}
    day = dict(changes={p: v['net'] for p, v in totals.items()}, marks=marks,
               pre=dict(positions={'C2501': 4}), after=dict(positions={'C2501': 4}, equity='999900'))
    run['result'].update(management={p: [] for p in products}, stops=[], attempts=[], fills=[], trades=[],
                         rolls={p: [dict(old_close=None, new_entry=None, outcome='FLAT')] for p in products},
                         daily=[day])
    stats = dict(by_product=totals, closed=1, wins=1, net='-100', open_qty=4, rounds=rounds,
                 additions=0, drawdown_pct='0.01')
    return run, stats


def test_preserve_full_preopen_ranking_and_change_only_eligibility():
    parent, run = _control()
    run['result']['applications']['ap'][0]['status'] = 'REJECTED'
    audit._signals(parent, run)
    run['snapshot']['rank']['day']['pp'] = None
    with pytest.raises(ValueError, match='STRESS_SCOPE'):
        audit._signals(parent, run)


@pytest.mark.parametrize('product,field', [('pp', 'parent_selected'), ('ta', 'filters'), ('jm', 'selected'),
                                           ('jm', 'decision_policy'), ('ap', 'filters'), ('c', 'extra_field')])
def test_sleeve_changes_are_detected_even_if_accounts_are_flat(product, field):
    parent, run = _control()
    run['snapshot']['sleeves'][product][field] = digest(['drift'])
    with pytest.raises(ValueError, match='STRESS_SLEEVE'):
        audit._signals(parent, run)


def test_control_selection_rebuilt_from_applications_and_exclusions_have_no_requests():
    parent, run = _control()
    parent['result']['applications']['jm'][0]['side'] = 'SHORT'
    with pytest.raises(ValueError, match='STRESS_PARENT_SELECTION'):
        audit._signals(parent, run)
    parent, run = _control()
    run['result']['applications']['jm'] = [dict(status='CANCELLED')]
    with pytest.raises(ValueError, match='STRESS_APPLICATION'):
        audit._signals(parent, run)


def test_closed_profit_does_not_include_open_loss_and_empty_rolls_are_valid():
    run, stats = _ledger()
    assert audit._account(run, stats) == ('200', 1)


@pytest.mark.parametrize('section', ['attempts', 'fills', 'trades'])
def test_no_orders_or_receipts_for_blocked_contracts(section):
    run, stats = _ledger()
    run['result'][section].append(dict(contract='PP2501'))
    with pytest.raises(ValueError, match='STRESS_ORDER'):
        audit._account(run, stats)


@pytest.mark.parametrize('change', ['position', 'mark', 'fees', 'balance', 'round', 'roll', 'net'])
def test_no_hidden_exposure_or_fees(change):
    run, stats = _ledger()
    day = run['result']['daily'][0]
    if change == 'position':
        day['pre']['positions']['JM2501'] = 1
    elif change == 'mark':
        day['marks']['ta'][0]['previous_quantity'] = 1
    elif change == 'fees':
        day['marks']['pp'][0]['fees'] = '0.00000001'
    elif change == 'balance':
        day['changes']['jm'] = '1'
    elif change == 'round':
        stats['rounds'][0]['product'] = 'ta'
    elif change == 'roll':
        run['result']['rolls']['ta'][0]['new_entry'] = dict(quantity=1)
    else:
        stats['by_product']['pp']['net'] = '1'
    with pytest.raises(ValueError, match='STRESS_'):
        audit._account(run, stats)


def test_read_requires_all_parent_links_and_an_independent_risk_check(tmp_path, monkeypatch):
    from scripts.research import subing_breadth_stress as stress

    root = tmp_path.resolve()
    monkeypatch.setattr(audit, 'ROOT', root)
    monkeypatch.setattr(stress, 'ROOT', root / 'stress')
    monkeypatch.setattr(stress, 'identity', lambda arm: dict(arm=arm, excluded=list(stress.EXCLUDED)))
    parents, verified = {}, []
    monkeypatch.setattr(audit.portfolio, '_pair', lambda arm: parents[arm])
    monkeypatch.setattr(audit.checks, 'verify', lambda run: verified.append(run['run_id']))
    for arm in stress.ARMS:
        folder = stress.ROOT / arm
        folder.mkdir(parents=True)
        parents[arm] = []
        runs = []
        for ticks in (1, 2):
            parent, _ = _control()
            parent['snapshot'].update(slip=ticks, arm=arm)
            parent.update(run_id=digest(parent['snapshot']), result_sha256=digest(parent['result']))
            path = parent['run_id'] + '.json'
            seal(root / path, parent)
            totals = {p: dict(net='10' if p in stress.EXCLUDED else '1') for p in audit.PRODUCTS}
            parents[arm].append(dict(ticks=ticks, by_product=totals, path=path, run_id=parent['run_id'],
                                     result_sha256=parent['result_sha256']))
            run, stats = _ledger()
            run['snapshot'].update(slip=ticks, arm=arm)
            uid = digest(run['snapshot'])
            run.update(run_id=uid, result_sha256=digest(run['result']))
            stats.update(run_id=uid, result_sha256=run['result_sha256'], ticks=ticks)
            seal(folder / (uid + '.json'), run)
            seal(folder / (uid + '.audit'), stats)
            runs.append(dict(run_id=uid, result_sha256=run['result_sha256'], audit_sha256=digest(stats), ticks=ticks))
        group = dict(stress.identity(arm), runs=runs)
        seal(folder / ('verified-' + digest(group) + '.json'), group)
    rows = audit.read()
    assert len(rows) == 6 and [r['run_id'] for r in rows] == verified
    assert all(r['positive'] == 1 and r['closed_net'] == '200' for r in rows)
    parents['baseline'][0]['by_product']['c']['net'] = '20'
    with pytest.raises(ValueError, match='STRESS_TOP_THREE'):
        audit.read()
