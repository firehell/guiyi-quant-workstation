"""In-memory synthetic account identities. Never open a research folder or write an HTML file."""
from copy import deepcopy
import re

import pytest

from app.backtest_center.codec import digest, encode
from scripts.research import subing_evolve_view as view


def fixture(stage):
    spec, count = view.STAGES[stage]
    history = stage == 'history'
    missing = ['pk'] if history else []
    data = dict(stage=stage, identity={'scope': stage}, count=count, template=digest('template'), tables={})
    if history:
        data.update(missing={'pk': dict(reason='</aside><script>alert(1)</script>&')},
                    subset=view.report.index.SUBSET)
    else:
        data['settle'] = view.report.settle.identity()

    def totals(size):
        return dict(expected=size, products=size-len(missing), missing=missing, wins=0, closed=0,
                    open_rounds=0, positive=0, closed_net='0', net='0', without_best='0', median_dd='0', worst_dd='0')

    for window in spec.WINDOWS:
        costs = data['tables'][window] = {}
        for tick in ('1', '2'):
            table = costs[tick] = {}
            for arm in (() if history else view.report.CONTROLS) + spec.ARMS:
                rows = {p: dict(run_id=digest([window, tick, arm, p]), wins=0, closed=0, open_rounds=0,
                                closed_net='0', net='0', additions=0, fees='0', drawdown_pct='0')
                        for p in view.report.PRODUCTS if p not in missing}
                item = table[arm] = dict(total=totals(20), accounts=rows, diagnostics=dict(
                    geometry={}, intervals={}, profit_floor=0, transfers=0, early=0, additions=0, add_approved=0,
                    add_loss=0))
                if history:
                    item['subset'] = totals(10)
                if arm in spec.ARMS and arm != 'rules':
                    peers = ('price', 'bounds') if arm == 'amount' else ('rules',)
                    item['changes'] = {k: {} for k in peers}
                    item['comparisons'] = {k: view.report.compare(item['total'], table[k]['total']) for k in peers}
                    if history:
                        item['subset_comparison'] = view.report.compare(item['subset'], table['rules']['subset'])
    return data


def test_pair_names_hashes_escaping_and_disjoint_views(monkeypatch, tmp_path):
    root = tmp_path.resolve()
    monkeypatch.setattr(view.report, 'ROOT', root)
    monkeypatch.setattr(view.report.settle, 'identity', lambda: {'receipt': 'residual'})
    pins = {}
    for stage, (spec, _) in view.STAGES.items():
        item = fixture(stage)
        monkeypatch.setattr(spec, 'identity', lambda s=stage: {'scope': s})
        pin = pins[stage] = digest(item)
        (root / f'{stage}-{pin}.json').write_text(encode(item))
    pair = view.read_pair(**pins)
    with monkeypatch.context() as patch:
        patch.setattr(view.report.settle, 'identity', lambda: {'receipt': 'stale'})
        with pytest.raises(ValueError, match='VIEW_SETTLE'):
            view.read_pair(**pins)
    page = view.render(pair, pins)
    assert page.count('<script>') == 1 and '<script>alert(1)' not in page and '&lt;script&gt;' in page
    assert 'http:' not in page and 'https:' not in page and 'fetch(' not in page and 'innerHTML' not in page
    assert all(pin in page for pin in pins.values())
    panels = re.findall(r'<article (.*?)</article>', page, flags=re.S)
    assert len(panels) == 26 and sum(' hidden>' not in row for row in panels) == 1
    assert '有效 19 / 20' in panels[0] and '有效 9 / 10' in panels[0] and '花生' in panels[0]
    for row in panels:
        window, tick, arm, base = re.findall(r'data-(?:window|tick|arm|base)="(\w+)"', row)
        history = window == 'history'
        assert (arm == 'resonance') is history and ('预设留出子组' in row) is history
        assert base in (('bounds', 'price') if arm == 'amount' else ('rules',))
        expected = {digest([window, tick, name, p]) for p in view.report.PRODUCTS
                    for name in (arm, base) if not (history and p == 'pk')}
        assert set(re.findall(r'<code>([0-9a-f]{64})</code>', row)) == expected
    with pytest.raises(ValueError, match='VIEW_PIN'):
        view.read_pair('../escape', pins['development'])
    with pytest.raises(ValueError, match='VIEW_PATH'):
        view.read_pair(pins['development'], pins['history'])
    (root / f'history-{pins["history"]}.json').write_text('{}')
    with pytest.raises(ValueError, match='VIEW_DIGEST'):
        view.read_pair(**pins)


@pytest.mark.parametrize('damage,reason', [
    ('stage', 'IDENTITY'), ('count', 'IDENTITY'), ('identity', 'IDENTITY'), ('tick', 'COST'), ('run', 'RUN'),
    ('missing', 'COVERAGE'), ('net', 'TOTAL'), ('subset', 'TOTAL'), ('gate', 'COMPARISON'), ('html', 'COUNTER'),
])
def test_incomplete_or_mixed_summary_fails_before_render(damage, reason):
    data = fixture('history')
    costs = data['tables']['history']
    entry = costs['1']['resonance']
    if damage in ('stage', 'identity', 'count'):
        data[damage] = None
    elif damage == 'tick':
        costs.pop('2')
    elif damage == 'run':
        costs['2']['resonance']['accounts']['ap'] = deepcopy(entry['accounts']['ap'])
    elif damage == 'missing':
        data['missing'] = {}
    elif damage == 'net':
        entry['accounts']['ap']['closed_net'] = '0.01'
    elif damage == 'subset':
        entry['subset']['expected'] = 9
    elif damage == 'gate':
        entry['comparisons']['rules']['passed'] = True
    else:
        entry['changes']['rules']['common'] = '<script>'
    with pytest.raises(ValueError, match='VIEW_' + reason):
        view._validate('history', data, {'scope': 'history'})


def test_zero_trades_differs_from_zero_wins_and_exact_signed_amounts():
    assert view.rate(dict(closed=0, wins=0)) == '—'
    assert view.rate(dict(closed=2, wins=0)) == '0.00%'
    assert view.rate(dict(closed=3, wins=1)) == '33.33%'
    assert '-1,234.56' in view.cash('-1234.56') and '+0.01' in view.cash('0.01')
