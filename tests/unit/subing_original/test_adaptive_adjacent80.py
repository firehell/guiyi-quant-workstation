from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_adjacent80 as model
from tests.unit.subing_original.test_adaptive_upper64 import _fixture


def _context(reason=model.P17):
    tape, target = _fixture()
    tape.rows['30m'][0]['completed'] = False
    proof = model.quote.adjacent.evidence(tape, target)
    assert model.quote.upper.proof(tape, target)['prior']['pullback_slope'] is None
    opening = model.gate.e.opening.RangeDecision(reason, first_exit_at=target['at'] if reason == model.P17 else None)
    base = {k: proof[k] for k in ('product','frequency','side','contract','at','source')}
    base.update(confirmed_at=proof['known'], action='DO_NOT_OPEN', before_range='DO_NOT_OPEN', reason=model.VETO,
                geometry='NEAR', range_reason=opening.reason, range_exit=opening.first_exit_at, aligned=True,
                evidence='base', scale_source='rank59', volume_ratio='2')
    return base, proof, opening


@pytest.mark.parametrize(('range_reason','expected'), [
    (model.P17,'OPEN_SHORT'),
    ('P18_UNPROVEN','WAIT_OPENING_RANGE'),
    ('P18_RESEARCH_ALLOW','WAIT_OPENING_RANGE'),
])
def test_a27_recovery_keeps_rank59_and_needs_exact_p17_without_older_slope(range_reason, expected):
    base, proof, opening = _context(range_reason)
    result = model.project(base, proof, opening)
    assert result['before_range'] == 'OPEN_SHORT' and result['action'] == expected
    assert {k for k in base if result[k] != base[k]} == model.ALLOWED_DELTA


def test_boundary_and_missing_or_wrong_physical_upper_leave_the_existing_veto():
    base, proof, opening = _context()
    prior = proof['prior']
    changed = [
        dict(proof, close=prior['ema']),
        dict(proof, prior=dict(prior, close=prior['ema'])),
        dict(proof, slope=D(0)),
        dict(proof, prior=dict(prior, known=proof['at'])),
        dict(proof, prior=dict(prior, contract='JM2511')),
        dict(proof, prior=None),
    ]
    for alternate in changed:
        assert model.project(base, alternate, opening) is base
    with pytest.raises(ValueError, match='ADJACENT80_POINT_IDENTITY'):
        model.project(base, proof, model.gate.e.opening.RangeDecision('P18_UNPROVEN'))


def test_far_or_unknown_geometry_other_veto_other_scope_and_existing_orders_remain_unchanged():
    base, proof, opening = _context()
    for changes in (dict(geometry='FAR'), dict(geometry='UNPROVEN'), dict(side='LONG'),
                    dict(reason='LOCAL_AVERAGE_NOT_WITH_TRADE'), dict(frequency='30m'),
                    dict(frequency='60m'), dict(frequency='5m'),
                    dict(product='sa'), dict(action='OPEN_SHORT')):
        row = dict(base, **changes)
        assert model.project(row, proof, opening) is row


@pytest.mark.skipif(not (model.quote.OUTPUT/(model.QUOTE+'.json')).is_file(),
                    reason='Requires the fixed development-market receipts')
def test_full_rank59_and_quote66_tapes_reproduce_under_chain71_schema(tmp_path):
    prepared = model.gate.h.prepare(market_only=True)
    bundle, market_id = model.scan(prepared, tmp_path)
    rows, scale, signal_id = bundle
    assert market_id == '750cfce0ffb635dcc8d62cd84abdbc50a330e33d8ec3694ba5f55b579a271766'
    assert signal_id == 'fd3eb9776cf130c3620f067b435f9858cff4df014fa96862276b9e7c13d7c364'
    assert scale == '76138707b6bb6df5e5000a25235bfcee0515cb4297c5c9b1065499954cfc34d0'
    market = model.chain.read(tmp_path/'market', market_id)
    assert len(rows) == len(market['rows']) == 1379 and list(rows) == sorted(rows)
    assert market['summary']['transition'] == {
        'DO_NOT_OPEN/DO_NOT_OPEN': 845, 'DO_NOT_OPEN/OPEN_SHORT': 80, 'DO_NOT_OPEN/WAIT_OPENING_RANGE': 26,
        'OPEN_LONG/OPEN_LONG': 187, 'OPEN_SHORT/OPEN_SHORT': 154, 'WAIT_OPENING_RANGE/WAIT_OPENING_RANGE': 87}
    assert all(model.AT(r['confirmed_at']) >= model.AT(r['at']) >
               model.AT(r['evidence']['prior']['known']) for r in market['rows'] if r['action'] != r['baseline'])

    class SignalSchema(model.chain.Chain):
        directory = tmp_path
        protocol = model.PLAN
        probes = {model.ARM: model.POLICY}
        runs = ((model.ARM, 1),)

    account = SignalSchema(prepared, model.ARM, 1, bundle)
    assert len(account.rows) == 1379 and list(account.rows.items()) == list(rows.items())
    assert not account.book.tape and not account.attempts
