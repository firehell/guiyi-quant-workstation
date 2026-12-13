from collections import Counter
from datetime import datetime
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_close24 as study
from scripts.research import subing_original_combined24 as combined


@pytest.fixture(scope='module')
def report():
    return study.replay()


def test_no_loss_of_cases_no_implied_qty_after_an_unresolved_high(report):
    assert not report['autonomous_entries'] and report['independent_score'] is None
    assert len({(x['day'], x['scope']) for x in report['episodes']}) == 129
    assert Counter(x['status'] for x in report['episodes']) == {
        'GIVEN_ENTRY_EVIDENCE_INSUFFICIENT': 26, 'GIVEN_ENTRY_NOT_FILLED': 15,
        'FLAT_AFTER_EXECUTION': 64, 'OPEN_AT_DAY_END': 24}
    assert {x['plan'] for x in report['episodes'] if not x['events']} == {'WAIT_PROTECTION_SIDE'}
    assert len({(r['day'], r['clock'], r['scope']) for r in report['rows']}) == 387
    unknown = [r for r in report['rows'] if r['unresolved']]
    assert len(unknown) == 6 and all(r['branch'] is None for r in unknown)
    assert {(r['day'], r['scope'], r['quantity']) for r in unknown} == {
        ('2026-01-21', '30m', 1), ('2026-01-21', '60m', 3)}
    for s in report['summary'].values():
        assert s['before']['UNRESOLVED'] == 64 and s['after']['UNRESOLVED'] == 2


def test_fee_only_loss_and_partial_remaining_quantity_have_independent_clock_branches(report):
    selected = [r for r in report['rows'] if r['branch']]
    assert len(selected) == 6
    assert len({r['branch']['before_sha256'] for r in selected}) == 6
    for r in selected:
        branch = r['branch']
        assert r['day'] == '2026-01-22' and branch['left'] == 0
        if r['scope'] == '60m' and r['clock'] != '14:58':
            assert D(r['gross']) == 0 and D(r['round_net']) == D('-27.048')
            assert branch['reasons'] == ['ROUND_TO_DATE_NET']
        else:
            assert D(r['gross']) < 0 and branch['reasons'] == ['FLOATING_GROSS', 'ROUND_TO_DATE_NET']
        fill, = branch['fills']
        assert fill['quantity'] == r['quantity'] == (3 if r['scope'] == '30m' else 4)
        assert datetime.fromisoformat(fill['fill_at']) > datetime.fromisoformat(r['known_at'])


def test_wrong_ema_or_source_identity_cannot_be_certified():
    _, source, _, hashes = combined.long.training.load_inputs()
    table = combined._averages(source)
    assert len(table) == 7416
    row = source['30m'][-1]
    basis = dict(contract='JM2605', side='SHORT', frequency='30m', bar_end=row['bar_end'],
                 ema=str(row['ema']), source_identity=hashes['30m.json'])
    plan = dict(formula_price=str(D(basis['ema']) + 15), target_lots=4)
    ledger = {'opening_plans': {'id': (basis, plan)}}
    expected = {'id': hashes['30m.json']}
    combined._bind(ledger, 'SHORT', table, expected)
    with pytest.raises(ValueError, match='UNBOUND_PROTECTION'):
        combined._bind(ledger, 'SHORT', table, {'id': 'unverified'})
    basis['ema'] = str(D(basis['ema']) + 1)
    plan['formula_price'] = str(D(plan['formula_price']) + 1)
    with pytest.raises(ValueError, match='UNBOUND_PROTECTION'):
        combined._bind(ledger, 'SHORT', table, expected)
    row['ema'] = basis['ema']
    with pytest.raises(ValueError, match='PREFIX_EMA'):
        combined._averages(source)
