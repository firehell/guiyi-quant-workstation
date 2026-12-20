from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_opening70 as s


AT = datetime.fromisoformat('2026-02-13T01:45:00+00:00')


def opinions():
    row = dict(at=AT, confirmed_at=AT+s.rule.TICK, frequency='15m', contract='JM2605', side='LONG',
               range_reason='P18_UNPROVEN', aligned=True, geometry='NEAR', evidence='reference',
               before_range='OPEN_LONG', action='WAIT_OPENING_RANGE')
    proof = dict(at=AT, known_at=AT+s.rule.TICK, contract='JM2605', side='LONG', p17_reason='P18_UNPROVEN',
                 price_delta=s.D(4), vwap_delta=s.D('0.02'), source='prefix', first_exit_at=None,
                 checked=(AT-timedelta(minutes=15), AT), reason='STILL_IN_RANGE_WITHOUT_STRENGTH', allow=False)
    return row, proof


def test_both_rechecks_agree_on_common_proof_and_only_one_relaxes_price_only():
    row, fact = opinions()
    assert s.promote_review(row, fact, 'strength') is row
    wide = s.promote_review(row, fact, 'price')
    assert wide['action'] == 'OPEN_LONG' and wide['range_reason'] == s.PRICE
    strong = dict(fact, reason=s.STRONG, allow=True)
    a, b = [s.promote_review(row, strong, policy) for policy in s.POLICIES]
    assert a == b and a['evidence'] != wide['evidence']
    assert row['action'] == 'WAIT_OPENING_RANGE'


def test_ineligible_missing_or_misaligned_review_is_never_an_opening():
    row, fact = opinions()
    for action in ('DO_NOT_OPEN', 'WAIT_EVIDENCE', 'CLEAR'):
        assert s.promote_review(dict(row, action=action), fact, 'price')['action'] == action
    for change in (dict(vwap_delta=None), dict(at=AT+s.rule.TICK), dict(contract='JM2405'),
                   dict(known_at=AT), dict(first_exit_at=AT), dict(allow=True)):
        with pytest.raises(ValueError):
            s.promote_review(row, dict(fact, **change), 'price')
    assert s.promote_review(row, dict(fact,price_delta=0), 'price') == row


def test_independent_market_witness_must_bind_side_contract_day_and_recheck():
    row, fact = opinions()
    signal = dict(s.promote_review(row, fact, 'price'), at=AT.isoformat(), source='bar')
    point = dict(at=signal['at'], source='bar', contract='JM2605', day='2026-02-13', p17='P18_UNPROVEN',
                 price=True, double=False, before_range='OPEN_LONG')
    market = SimpleNamespace(execution=SimpleNamespace(bar=SimpleNamespace(
        bar_end=AT, trading_day=AT.date(), physical_contract='JM2605')))
    def valid(p, mode='price'):
        return s.evidence_check({signal['at']:p}, mode, signal, market)
    assert valid(point) and not valid(point,'strength')
    for change in (dict(price=False),dict(day='2026-02-12'),dict(contract='JM2609'),dict(double=True),
                   dict(source='other'),dict(at=(AT+s.rule.TICK).isoformat())):
        assert not valid(dict(point,**change))


def test_position_is_a_receipt_prefix_not_a_signal_or_future_clear():
    def fill(at, action, qty):
        return dict(fill_id='F'+str(at),fill_at=(AT+timedelta(minutes=at)).isoformat(),
                    contract='JM2605',side='SHORT',action=action,quantity=qty)
    report = dict(fills=[fill(-2,'OPEN',4),fill(0,'REDUCE',1),fill(1,'CLEAR',3)])
    assert s.occupied(report,AT-timedelta(minutes=1))['lots'] == 4
    assert s.occupied(report,AT)['lots'] == 3
    assert s.occupied(report,AT+timedelta(minutes=1)) is None
    with pytest.raises(ValueError,match='POSITION'):
        s.occupied(dict(fills=[fill(-2,'OPEN',4),fill(0,'REDUCE',5)]),AT)


def test_local_pairwise_audit_includes_unexecuted_signals_and_indirect_changes():
    digest = 'e10209560a8a009d70e1fcac0cf82fc67434cc6049106b218fcb4b95b0c7ce0b'
    if not (s.OUTPUT/(digest+'.json')).is_file():
        pytest.skip('Local batch 70 full replay unavailable')
    result = s.p.read(s.OUTPUT,digest)
    assert result['original_score'] is None and result['proof'] == s.SEAL
    assert len(result['results']) == 4
    for key, table in result['results'].items():
        delta = table['changes']['strength_price']
        assert s.D(delta['other']) == 0 and s.D(delta['net']) < 0
        assert len(table['rechecks']['price']) == 17
        disputed = [x for x in table['rechecks']['price'] if x['range_review']==s.PRICE]
        assert len(disputed) == 4
        assert disputed[0]['status'] == ('FILLED' if key.endswith('_1') else 'SLIPPAGE_OUTSIDE_BAR')
        assert [x['quantity'] for x in disputed[1]['legs']] == [4,1,1,2]
        assert disputed[2]['status'] == ('FILLED' if key.startswith('base') else 'PRIOR_RESTRICTION')
        assert not disputed[3]['legs'] and disputed[3]['position_at_signal']['side']=='SHORT'
        assert disputed[3]['position_at_signal']['lots'] == 4
