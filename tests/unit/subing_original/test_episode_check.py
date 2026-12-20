from copy import deepcopy
from decimal import Decimal

import pytest

from scripts.research import subing_original_episode_check as ep


@pytest.fixture(scope='module')
def cases():
    return ep.report()


def local(value):
    return ep.DT(value).astimezone(ep.BJ).strftime('%d %H:%M')


def fills(path):
    return [(local(f['fill_at']), f['action'], f['quantity']) for f in path['fills']]


def test_continuous_account_and_conditional_branches(cases):
    paths = cases['paths']
    assert not cases['verified_original_reentry'] and cases['independent_score'] is None
    assert cases['owner_statement']['response'] == '仍由 15m 管，13:45 是第一次'
    assert paths['BASE']['given'] is None
    assert fills(paths['BASE']) == [('03 21:16', 'OPEN', 4), ('03 21:46', 'REDUCE', 1), ('04 09:16', 'CLEAR', 3)]
    for key, path in paths.items():
        assert path['minutes'] == 345 and len(path['verified_through']) == 3
        assert fills(path)[:3] == fills(paths['BASE'])
        assert path['comparison']['consistent_with_1345_first'] is (key == 'S3')
        assert not path['comparison']['confirms_owner_entry']
        assert not path['pending_exits'] and not path['pending_opens']
        assert [v['signal'] for v in path['candidates']] == [v['signal'] for v in paths['BASE']['candidates']]
    assert len({v['account_sha256'] for v in paths.values()}) == 3


def test_one_close_changes_the_management_basis(cases):
    early, late = (cases['paths'][k] for k in ('S2', 'S3'))
    assert fills(early)[3:] == [('04 09:46', 'OPEN', 4), ('04 14:01', 'REDUCE', 1)]
    assert early['final_quantity'] == 3
    assert early['comparison']['at_1345']['active_after'] == '30m'
    assert early['comparison']['at_1345']['management'] is None
    assert not early['given']['fresh_golden_cross'] and not late['given']['fresh_golden_cross']
    assert Decimal(late['given']['previous_volume']) == 44010 and Decimal(late['given']['volume']) == 103773
    assert next(r for r in late['history'] if ep.DT(r['at']) == ep.at('11:30'))['protected_run'] == 5
    assert late['comparison']['at_1400']['management']['reasons'] == ['O3_SECOND_PREVIOUS_LOW']
    assert fills(late)[3:] == [('04 10:01', 'OPEN', 4), ('04 13:46', 'REDUCE', 1), ('04 14:01', 'CLEAR', 3)]
    assert late['final_quantity'] == 0


@pytest.mark.parametrize('key,value', [('active_after', '30m'), ('position_id', 'OTHER'), ('first_break', None)])
def test_cannot_mix_episodes_or_clocks(cases, key, value):
    copy = deepcopy(cases['paths']['S3'])
    next(r for r in copy['history'] if ep.DT(r['at']) == ep.at('14:00'))[key] = value
    assert not ep._compare(copy)['consistent_with_1345_first']


def test_rebound_and_next_session_no_virtual_clear(cases):
    b10 = cases['B10']
    assert b10['independent_score'] is None and not b10['owner_entry_proven']
    path = b10['path']
    assert path['given']['scope'] == 'GIVEN_POSITION_SETUP_NOT_OWNER_ENTRY'
    assert fills(path) == [('18 13:31', 'OPEN', 4), ('18 21:31', 'REDUCE', 1), ('19 09:02', 'CLEAR', 3)]
    rows = [r['management'] for r in path['history'] if r['management']]
    assert Decimal(rows[0]['close']) == Decimal(rows[0]['previous_low'])
    assert rows[5]['handover'] and rows[6]['reasons'] == ['JM_HANDED_30M_FIRST_PREVIOUS_LOW']
    assert rows[9]['reasons'] == ['JM_HANDED_30M_SECOND_PREVIOUS_LOW']
    missed, done = path['order_events'][-2:]
    assert local(missed['at']) == '19 09:01' and missed['status'] == 'UNFILLED'
    assert missed['reason'] == 'SLIPPAGE_OUTSIDE_BAR'
    assert done['decision_id'] == missed['decision_id'] == rows[9]['exit']['intent_id']
    assert done['status'] == 'FILLED' and not path['pending_exits'] and path['final_quantity'] == 0


def test_reentry_cannot_be_injected_in_original_account_or_repeat():
    settings, events, _, _ = ep.historical_inputs()
    stream = ep.clock.ResearchStream(dict(settings, run_id=ep._run_id('S2')))
    for event in events:
        stream.step(event)
        if stream.last == ep.at('09:45'):
            break
    with pytest.raises(ValueError, match='SCENARIO_SCOPE'):
        ep._inject(stream, 'BASE', stream.last)
    with pytest.raises(ValueError, match='SCENARIO_SCOPE'):
        ep._inject(stream, 'S3', stream.last)
    ep._inject(stream, 'S2', stream.last)
    with pytest.raises(ValueError, match='CANNOT_RESET'):
        ep._inject(stream, 'S2', stream.last)
