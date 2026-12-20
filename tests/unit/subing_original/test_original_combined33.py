from copy import deepcopy
from datetime import datetime
from decimal import Decimal

import pytest

from scripts.research import subing_original_center33 as center
from scripts.research import subing_original_owner33 as owner


@pytest.fixture(scope='module')
def market():
    return center.checked_market()


@pytest.fixture(scope='module')
def results():
    return center.read('be1c8a33ac33e1026a17cd3cd2828c7609161bf5b13df67af96095c599933445')


def test_exact_user_hold_is_recorded_before_the_only_new_chart():
    witness = owner.verified_answers()
    assert len(witness) == 5 and witness[:-1] == owner.previous.verified_answers()
    assert witness[-1].action == 'HOLD' and not witness[-1].seen and witness[-1].handover_to is None
    with pytest.raises(ValueError, match='INVALID_OPERATION'):
        owner.independent(render=witness[-1].seal)
    import json
    folder = owner.follow.OUTPUT / owner.opening.digest / 'public'
    proof = json.loads(owner.intake.read(folder / '0006.receipt.json', owner.NEXT_RECEIPT))
    chart = owner.intake.read(folder / '0006.html', proof['page']).decode()
    assert '2026-04-15 13:45' in chart and '多仓 4 手' in chart and '15m 管理' in chart
    assert all(x not in chart for x in ('forecast', 'given_owner_position', '2026-04-15 14:00'))
    assert proof['seal'] == owner.NEXT_SEAL and owner.RECORDED < datetime.fromisoformat(proof['rendered_at'])


def test_reference_run_supplies_only_the_dated_physical_market(market):
    assert len(market['minutes']) == 14715 and len(market['days']) == 43
    ref = center.read(center.REFERENCE_SHA)
    assert all(set(r) == {'bars', 'margin', 'settlement', 'revision', 'contract'} for r in ref['days'].values())
    assert sum(len(r['bars']) for r in ref['days'].values()) == 981
    with pytest.raises(ValueError, match='RUN_OR_DAY'):
        center._day(dict(run_id='other', result_digest=center.RESULT, trading_day='2025-12-05',
                         settlement={'trading_day': '2025-12-05'}), '2025-12-05')


def test_exact_group_reconciliation_and_separate_open_quote(market, results):
    assert results['reference']['plus_sha256'] == center.NATIVE_SHA
    assert results['reference']['center_sha256'] == center.REFERENCE_SHA
    assert results['blind']['conditional'] == {'MATCH': 5}
    assert results['blind']['independent'] == {'NO_MODEL_POSITION': 5}
    assert len(results['rows']) == 71
    for key, expected in [('entry31', '-5621.790'), ('entry32', '-7845.936'), ('entry33', '-6164.184')]:
        run = results['accounts'][key]
        assert run['restart_reconciled'] and run['independent_score'] is None
        assert run['summary']['input_actions'] == 71
        assert run['summary']['closed_rounds'] == 3
        out = center.reconcile(run, market)
        assert out == results['reconciliation'][key]
        assert Decimal(out['net']) == Decimal(expected)
        assert Decimal(out['embedded_slippage']) == 720
        assert any(Decimal(f['price']) != Decimal(f['plus_open_quote']) for f in out['legs'])
        assert all(f['intent'] is None for f in out['legs'])
        assert len(out['days']) == 43 and out['days'][-1]['quantity'] == 0


@pytest.mark.parametrize('field,bad', [('fee', '0'), ('fee_kind', 'close'), ('side', 'SHORT'), ('price', '1')])
def test_changed_leg_does_not_reconcile(field, bad, results, market):
    run = deepcopy(results['accounts']['entry33'])
    run['fills'][0][field] = bad
    with pytest.raises(ValueError, match='CENTER33'):
        center.reconcile(run, market)
