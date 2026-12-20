from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_evaluation as metrics


def _trade(key, gross, fee=0):
    return dict(round_id=key, closed_at='2026-01-05T09:00:00+08:00', gross=gross, fees=fee)


def test_winners_are_ranked_by_net_and_removed_only_from_closed_statistics():
    sample = [_trade('z', 11, 2), _trade('a', 10, 1), _trade('b', -15)]
    stats = metrics.trades(sample)
    assert stats['total'] == 3 and stats['profit_factor'] == D('1.2')
    assert stats['removed_winners'] == ['a'] and stats['removed_share'] == D('0.5')
    assert stats['without_winners']['total'] == -6 and stats['depends_on_winners']
    assert metrics.trades([_trade(str(i), i + 1) for i in range(21)])['removed_count'] == 2
    assert metrics.trades([_trade(str(i), i + 1) for i in range(80)])['removed_count'] == 3
    assert metrics.trades([])['expected_net'] is None
    assert metrics.trades([_trade('z', 0)])['profit_factor'] is None
    with pytest.raises(ValueError, match='DUPLICATE'):
        metrics.trades(sample + sample)
    with pytest.raises(ValueError, match='AMOUNT'):
        metrics.trades([_trade('z', 0, -1)])


def test_drawdown_includes_initial_peak_and_does_not_fake_recovery():
    days = [dict(day=f'2026-01-0{i}', mark=mark) for i, mark in enumerate((95, 90, 100, 120, 108), 1)]
    curve = metrics.curve(100, days, 'mark')
    assert curve['maximum_drawdown'] == D('0.1') and curve['peak_day'] is None
    assert curve['trough'].day == 2 and curve['recovered'].day == 3
    deeper = metrics.curve(100, days + [dict(day='2026-01-06', mark=60)], 'mark')
    assert deeper['peak_day'].day == 4 and deeper['recovered'] is None
    for rows in (days[::-1], days + days[-1:], [dict(day='2026-01-01', mark=0)]):
        with pytest.raises(ValueError, match='CLOCK'):
            metrics.curve(100, rows, 'mark')


@pytest.fixture
def window():
    joint, audit, _ = metrics.ARCHIVES[37]
    return (metrics.review.checked(37, 'joint', joint)['accounts']['base'],
            metrics.review.checked(37, 'audit', audit)['accounts']['base'])


def test_verified_account_separates_settlement_and_mark(window):
    run, proof = window
    row = metrics.evaluate(run, proof)
    assert row['closed']['wins'] == 1 and row['closed']['losses'] == 5
    assert row['net'] == row['settlement_net'] == D('-7819.554')
    assert row['closed']['without_winners']['total'] == D('-7885.302')
    assert row['unverified_margin_days'] == ['2026-02-12']
    assert row['settlement']['daily'] != row['close']['daily']
    assert row['small_sample'] and row['days'] == 21
    for key in ('scope', 'calendar_sha256', 'market_sha256', 'initial', 'execution_version', 'crossings'):
        with pytest.raises(ValueError, match='PAIR_SCOPE'):
            metrics.paired(row, dict(row, run_id='other', **{key: None}))
    changed = dict(row, run_id='other', policies=dict(row['policies'], long='alternative'))
    with pytest.raises(ValueError, match='PAIR_SCOPE'):
        metrics.paired(row, changed)
    assert metrics.paired(row, changed, changed_policies=('long',))['net_change'] == 0
    with pytest.raises(ValueError, match='PAIR_SCOPE'):
        metrics.paired(row, changed, changed_policies=('execution', 'long'))
    with pytest.raises(ValueError, match='PAIR_SCOPE'):
        metrics.paired(row, dict(row, run_id='other', settlement=dict(daily={})))


@pytest.mark.parametrize('field,error', [('hash', 'BINDING'), ('days', 'COVERAGE'), ('legs', 'FILL_AUDIT'),
                                         ('rounds', 'ROUND_AUDIT'), ('fees', 'IDENTITY')])
def test_rejects_altered_audit_even_if_cash_unchanged(window, field, error):
    run, proof = window
    if field == 'hash':
        run['key'] = 'other'
    elif field == 'days':
        proof['days'].pop()
    elif field == 'legs':
        proof['legs'][0]['price'] = '1'
    elif field == 'rounds':
        proof['rounds'][0]['net'] = '0'
    else:
        proof['fees'] = 0
    with pytest.raises(ValueError, match=error):
        metrics.evaluate(run, proof)


def test_original_pairs_and_output_identity(tmp_path, monkeypatch):
    monkeypatch.setattr(metrics, 'OUT', tmp_path)
    report = metrics.report()
    for batch, data in report['windows'].items():
        pairs = data['comparisons']
        if batch == '40':
            third = data['metrics']['timed']
            assert not pairs and third['closed']['depends_on_winners']
            assert D(third['closed']['without_winners']['total']) == D('-295.56')
            assert D(third['net']) == D('19688.34') and len(third['unverified_margin_days']) == 8
            continue
        assert pairs['base_to_timed']['changed_days'] == 0
        assert D(pairs['timed_to_candidate03']['net_change']) == (D('6584.976') if batch == '36' else 0)
    assert not report['independent']
    path = metrics.store(report)
    assert path == metrics.store(report)
    path.write_bytes(b'{}')
    with pytest.raises(ValueError, match='OUTPUT_DRIFT'):
        metrics.store(report)
