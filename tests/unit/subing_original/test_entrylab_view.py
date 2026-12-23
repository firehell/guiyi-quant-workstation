"""Synthetic summaries only. No replay, real archives or persistent HTML."""
import pytest

from app.backtest_center.codec import digest, encode
from scripts.research import subing_entrylab_view as view


@pytest.fixture
def report(monkeypatch):
    monkeypatch.setattr(view.replay, 'identity', lambda: {'dev': 1})
    monkeypatch.setattr(view.external, 'identity', lambda: {'transfer': 1})
    missing = {'sm': {'reason': 'WARMUP_SM2603_1d'}, 'si': {'reason': '</aside><script>oops()'}}
    data = dict(development=view.replay.identity(), transfer=view.external.identity(), missing=missing, tables={})
    for window in view.WINDOWS:
        scope = view.products(window)
        absent = sorted(missing) if window == 'transfer' else []
        data['tables'][window] = {}
        for tick in view.COSTS:
            table = data['tables'][window][tick] = {}
            for arm in view.NAMES:
                accounts = {p: dict(run_id=digest([window, tick, arm, p]), closed=0, wins=0,
                                    net='0', closed_net='0', open_rounds=0, drawdown_pct='0',
                                    frequency={k: dict(closed=0, wins=0) for k in view.PERIODS})
                            for p in scope if p not in absent}
                row = accounts[scope[0]]
                row.update(closed=3, wins=1, closed_net='1234.02', net='-79.02', open_rounds=1)
                row['frequency']['30m'].update(closed=3, wins=1)
                total = dict(products=len(accounts), expected=len(scope), missing=absent,
                             closed=3, wins=1, closed_net='1234.02', net='-79.02', open_rounds=1,
                             closed_positive=1, positive=0, closed_without_best='0', median_dd='0')
                table[arm] = dict(total=total, accounts=accounts)
    return data


def test_reader(report, tmp_path, monkeypatch):
    pin = digest(report)
    monkeypatch.setattr(view.replay, 'ROOT', tmp_path)
    path = tmp_path / f'report-{pin}.json'
    path.write_text(encode(report))
    page = view.render(view.read(pin), pin)
    assert page.count('<article ') == 6 and page.count('<section data-arm=') == 48
    assert page.count('Run ID<br>') == (40 + 3) * 2 * 8
    assert '<article data-window="forward" data-cost="1">' in page
    assert all(t in page for t in ('已平净额', '含未平净额', '+1,234.02', '-79.02', '1 / 3　33.33%',
                                   '0 / 0　—', 'SM2603 日线连续预热不足', '1 / 5', pin, '独立样本外表现仍待验证'))
    assert 'oops()' in page and '<script>oops()' not in page and 'https:' not in page
    path.write_text('{}')
    with pytest.raises(ValueError, match='VIEW_DIGEST'):
        view.read(pin)


@pytest.mark.parametrize('pin', ['f' * 63, 'g' * 64, '../' + 'a' * 61, '0' * 64 + '\n'])
def test_bad_name(pin):
    with pytest.raises(ValueError, match='VIEW_PIN'):
        view.read(pin)


@pytest.mark.parametrize('damage,reason', [
    (lambda d, t: d.update(development={}), 'IDENTITY'),
    (lambda d, t: d.update(transfer={}), 'IDENTITY'),
    (lambda d, t: d['tables']['transfer'].pop('2'), 'COSTS'),
    (lambda d, t: t.pop('rules'), 'ARMS'),
    (lambda d, t: t['flow']['accounts'].pop('lc'), 'COVERAGE'),
    (lambda d, t: t['trail']['total'].update(expected=3), 'COVERAGE'),
    (lambda d, t: t['clock']['total'].update(closed_without_best='1'), 'SUM'),
    (lambda d, t: t['rules']['accounts']['ps']['frequency']['30m'].update(wins=2), 'PERIOD'),
    (lambda d, t: t['rules']['accounts']['ps'].update(run_id=t['flow']['accounts']['ps']['run_id']), 'RUN'),
    (lambda d, t: t['rules']['accounts']['ps'].update(run_id='x'), 'RUN'),
])
def test_bad_evidence(report, damage, reason):
    damage(report, report['tables']['transfer']['1'])
    with pytest.raises(ValueError, match='VIEW_' + reason):
        view.validate(report)


def test_supplement_keeps_transfer_untouched(report, tmp_path, monkeypatch):
    from copy import deepcopy
    from scripts.research import subing_entrylab_sensitivity as lab
    monkeypatch.setattr(lab, 'ROOT', tmp_path)
    monkeypatch.setattr(lab, 'identity', lambda: {'study': 'test'})
    second = dict(identity=lab.identity(), tables={})
    for w in lab.WINDOWS:
        second['tables'][w] = {}
        for tick, table in report['tables'][w].items():
            selected = second['tables'][w][tick] = {k: table[k] for k in ('impulse', 'force')}
            for key in ('wide', 'hour_rules', 'hour', 'trail'):
                selected[key] = deepcopy(table['rules'])
                for p, row in selected[key]['accounts'].items():
                    row['run_id'] = digest(['supplement', key, p, w, tick])
    pin = digest(second)
    (tmp_path / f'summary-{pin}.json').write_text(encode(second))
    view.supplement(report, lab.PARENT, pin)
    page = view.render(report, lab.PARENT, pin)
    assert page.count('<section data-arm=') == 64
    assert page.count('Run ID<br>') == 1008
    assert page.count('补充对照') == 4
    assert set(report['tables']['transfer']['1']) == set(view.NAMES)
    with pytest.raises(ValueError, match='SUPPLEMENT_PIN'):
        view.supplement(report, 'other', pin)
