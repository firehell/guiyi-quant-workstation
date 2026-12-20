from decimal import Decimal as D

import pytest

from scripts.research import subing_original_concentration94 as research


def _round(key, gross, fee=0, floating=0):
    return research.Round(('JM2605', 'LONG', key), D(gross), D(fee), D(floating), int(bool(floating)))


def test_whole_round_net_includes_reductions_fees_and_open_mark():
    open_round = _round('a', 14, 2, -20)
    scored = research.concentration([open_round, _round('b', 25, 3), _round('c', -5, 1)])
    assert scored['net'] == D(8)
    assert scored['positive_net_pool'] == D(22)
    assert scored['negative_net_pool'] == D(14)
    assert scored['top'][3] == dict(count=1, removed=D(22), remaining=D(-14), share=D(1))
    assert scored['bottom'][1]['remaining'] == D(16)


def test_tie_breaking_and_input_identity_guard():
    a, b = _round('b', 4), _round('a', 8, 4)
    assert research.concentration([a, b])['winners'][0]['anchor'] == b.anchor
    with pytest.raises(ValueError, match='DUPLICATE_ROUND'):
        research.concentration([a, a])
    assert research.concentration([_round('c', -1)])['top'][1]['share'] is None


def test_cost_bridge_uses_common_signals_and_preserves_one_sided_fills():
    result = research.bridge([_round('a', 5), _round('b', -6)], [_round('a', 2), _round('c', -9)])
    assert result == dict(common=(1, D(-3)), left_only=(1, D(6)), right_only=(1, D(-9)))


@pytest.mark.skipif(not all((version.OUTPUT/'accounts'/f'{pin}.json').is_file()
                           for version in (research.old, research.new) for pin in version.PINS.values()),
                    reason='Fixed historical account archives are local research inputs')
def test_four_frozen_accounts_match_exact_cash_and_terminal_concentration():
    results = research.study()
    expected = {
        '89/1': ('28019.6916', '-4282.4874', '58616.0916', '23880.3084', '6300'),
        '89/2': ('-124856.8212', '-156350.9814', '-93017.6292', '20066.8212', '6210'),
        '92/1': ('-68878.4778', '-101180.6568', '-36733.7748', '28888.4778', '6300'),
        '92/2': ('-187386.6918', '-218880.8520', '-154041.9768', '24276.6918', '6210'),
    }
    assert sum(row['fill_count'] for row in results['accounts'].values()) == 2643
    for key, values in expected.items():
        actual = results['accounts'][key]
        marked, = actual['marked_rounds']
        assert marked['remainder'] == 3
        assert (actual['net'], actual['top'][1]['remaining'], actual['bottom'][5]['remaining'],
                actual['fees'], marked['floating']) == tuple(map(D, values))
