import json

import pytest

from scripts.research import subing_breakout_report as report, subing_breakout_view as view
from tests.unit.subing_original.test_breakout_signals import candidate


def application():
    e, p = candidate(swing=False)
    e.update(cross_at=e['at'], kind='CROSS')
    keys = ('source', 'contract', 'side', 'frequency', 'at', 'cross_at', 'kind', 'light')
    app = dict({k: e[k] for k in keys}, high='15', day=e['trading_day'])
    return e, p, {report.AT(e['at']): app}


def test_a_reroute_never_changes_contract_or_price():
    e, p, apps = application()
    revised = report.run.signals.revise(e, p['facts'], 'route')
    result, counts = report.decisions([revised], [e], apps)
    assert result == {k: dict(v, light=True) for k, v in apps.items()}
    assert counts == dict(approved=1, rejected=0, rerouted=1)
    with pytest.raises(ValueError, match='ENTRY_KEY'):
        report.decisions([dict(revised, contract='J2701')], [e], apps)
    with pytest.raises(ValueError, match='REVIVED'):
        report.decisions([revised], [dict(e, action='SKIP')], apps)


def test_optional_flags_and_ineligible_route_are_counted_separately():
    e, p = candidate('199', 'TREND', inner=None, swing=False, interest=False)
    labels = set(report.labels(e, p['facts']))
    assert {'small', 'TREND_small', 'inner_unknown', 'interest_no', 'no_route', 'nonstart'} <= labels
    assert not {'interest_unknown', 'inner_no', 'can_route', 'start'} & labels
    e, p, apps = application()
    rejected = report.run.signals.revise(e, p['facts'], 'start')
    assert report.decisions([rejected], [e], apps) == ({}, dict(approved=0, rejected=1, rerouted=0, NO_TREND_START=1))


def test_attribution_reconciles_unknown_and_held_and_concentration():
    rows = dict(i=[dict(groups=['three'], state='held', net='2.87'),
                   dict(groups=['three'], state='unknown', net='-0.99')],
                j=[dict(groups=['small'], state='returned', net='-1.95')])
    total = dict(closed=3, wins=1, closed_net='-0.07', net='20')
    held = dict(closed=1, wins=1, net='2.87')
    group = report.aggregate(rows, total, held)
    assert group['all']['positive'] == 1 and group['all']['active'] == 2
    assert group['all']['without_trade'] == '-2.94' and group['all']['without_best'] == '-1.95'
    assert group['three']['unknown'] == 1 and group['three']['held']['count'] == 1
    assert group['all']['net'] == '-0.07'
    assert '守住组' in view.slices(dict(slices=group))
    with pytest.raises(ValueError, match='BREAKOUT_SUM'):
        report.aggregate(rows, total, dict(held, closed=2))
    with pytest.raises(ValueError, match='BREAKOUT_SUM'):
        report.aggregate(rows, dict(total, closed_net='20'), held)


def test_stability_intersects_products_over_both_costs_and_periods():
    def cell(t):
        products = ['c', 'j'] if t == 1 else ['c']
        return dict(positive=products, paths={p: dict(positive=products) for p in report.causes.PATHS},
                    total=dict(closed_net='1', closed_without_best='0'),
                    compare=dict(combined=t == 1), without_trade='1' if t == 2 else None)

    tables = {w: {str(t): {a: cell(t) for a in report.ARMS} for t in (1, 2)} for w in ('universe', 'forward')}
    tables['transfer'] = {}
    stable = report.stability(tables)
    assert stable['joint']['positive'] == ['c'] and stable['joint']['path_positive']['FAR'] == ['c']
    assert stable['joint']['combined'] == 2 and stable['joint']['profitable'] == 4
    assert stable['joint']['without_trade'] == 2 and stable['joint']['without_best'] == 0
    assert stable[report.CONTROL]['combined'] is None


def test_view_is_bound_to_one_report(monkeypatch, tmp_path):
    monkeypatch.setattr(report.run, 'ROOT', tmp_path)
    assert tuple(view.NAMES) == report.ARMS == tuple(view.EXPLAIN)
    with pytest.raises(ValueError, match='VIEW_PIN'):
        view.read('../a')
    pin = 'f' * 64
    (tmp_path / f'report-{pin}.json').write_text(json.dumps({'identity': None}))
    with pytest.raises(ValueError, match='VIEW_ID'):
        view.read(pin)
    monkeypatch.setattr(view, 'read', lambda pin: {})
    monkeypatch.setattr(view, 'render', lambda data, pin: 'first')
    view.main(pin)
    view.main(pin)
    monkeypatch.setattr(view, 'render', lambda data, pin: 'other')
    with pytest.raises(ValueError, match='VIEW_DRIFT'):
        view.main(pin)
