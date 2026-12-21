from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest

from scripts.research import subing_original_basis86 as basis


@pytest.fixture(scope='module')
def frozen():
    local_sources = [basis.handover.OUTPUT / (basis.SOURCE + '.json'),
                     basis.ROOT / f'output/subing-original-82/march/{basis.MARCH}.json',
                     *(basis.COURSES / f'{lesson}.md' for lesson, _, _ in basis.LESSONS)]
    if not all(path.is_file() for path in local_sources):
        pytest.skip('Local frozen course and account evidence required')
    return basis.report()


def test_retraces_courses_and_distinguishes_observation_from_owner_handover(frozen):
    assert set(frozen['sources']['lessons']) == {'005', '010', '013'}
    assert frozen['sources']['pnl_formula'] == 'POSITIVE_REMAINING_GROSS_MARK_RESEARCH_ONLY'
    teaching = frozen['controls']['teaching']['frames']
    assert teaching[-2]['results']['30m']['price_below_ema']
    assert not teaching[-2]['results']['30m']['strictly_prior']
    assert not teaching[-2]['results']['60m']['price_below_ema']
    assert teaching[-1]['results']['60m']['price_below_ema']
    assert not teaching[-1]['results']['60m']['strictly_prior']
    owner = frozen['controls']['owner_given']
    assert len(owner['post_fill_15m']) == 6
    assert basis.Decimal(owner['gross']) == 1440
    assert owner['first_30m'] == '2026-03-02T13:30:00+00:00'
    assert owner['exact_profit_or_upper_sign_causal'] == 'NOT_ESTABLISHED'


def test_fixed_cost_accounts_isolate_exactly_one_gate_and_reconcile_same_quote(frozen):
    one, two = (frozen['results'][str(i)] for i in (1, 2))
    assert tuple(len(r['rows']) for r in (one, two)) == (63, 54)
    assert tuple(r['readiness']['COMPARABLE'] for r in (one, two)) == (56, 48)
    assert one['single_gate_rows'] == one['single_gate_rounds'] == {'macd_bearish': 8, 'positive_gross': 4}
    assert two['single_gate_rows'] == two['single_gate_rounds'] == {'macd_bearish': 4, 'positive_gross': 4}
    stamp = '2026-02-13T02:15:00+00:00'
    base, stress = (next(r for r in book['rows'] if r['at'] == stamp) for book in (one, two))
    assert base['upper'] == stress['upper']
    assert base['gross_sign'] == 'POSITIVE' and base['single_gate_removed'] == 'macd_bearish'
    assert stress['gross_sign'] == 'ZERO' and stress['single_gate_removed'] is None
    assert basis.Decimal(base['receipted_inventory']['open_price']) == basis.Decimal('1120.5')
    assert basis.Decimal(stress['receipted_inventory']['open_price']) == 1120


def test_missing_evidence_or_exit_never_becomes_a_sensitivity_trade():
    start = datetime(2024, 1, 2, tzinfo=timezone.utc)

    def close(minute):
        return (start+timedelta(minutes=minute)).isoformat()

    def confirmed(minute):
        return (start+timedelta(minutes=minute)+basis.handover.TICK).isoformat()

    row = dict(at=close(90), known=confirmed(90), basis_since=close(0), frequency='15m',
               quantity=4, gross='120', pending=[], receipt=[],
               six=[dict(at=close(i), known=confirmed(i), predecessor=close(i-15), basis=close(0),
                         close='100', previous_high='105', ema='102', cross=None, status='HOLD', orders=[])
                    for i in range(15, 91, 15)],
               upper=dict(witness=dict(at=close(60), known=confirmed(60), previous_known=confirmed(30),
                                       close='100', ema='102', previous_ema='103', dif='-1', dea='-2',
                                       tests=dict(price_below_ema=True, ema_falling=True, macd_bearish=False))),
               proof=dict(reason=basis.handover.UNSUPPORTED, next_bucket=dict(start=close(90), end=close(120))))
    assert basis.class_review(row)['single_gate_removed'] == 'macd_bearish'
    changed = deepcopy(row)
    changed['pending'] = ['CLEAR']
    assert basis.class_review(changed)['readiness'] == 'PRESERVE_EXISTING_EXIT'
    changed = deepcopy(row)
    changed['upper']['witness']['known'] = changed['at']
    assert basis.class_review(changed)['readiness'] == 'STRICT_UPPER_UNPROVEN'
    changed = deepcopy(row)
    changed['proof']['next_bucket'] = None
    assert basis.class_review(changed)['readiness'] == 'NEXT_FULL_BUCKET_UNPROVEN'
    changed = deepcopy(row)
    changed['six'][0]['orders'] = ['REDUCE']
    assert basis.class_review(changed)['readiness'] == 'SAFE_PREFIX_UNPROVEN'
    changed = deepcopy(row)
    changed['upper']['witness']['tests']['macd_bearish'] = True
    with pytest.raises(ValueError, match='UPPER_TEST_PARITY'):
        basis.class_review(changed)


def test_frozen_evidence_matches_fresh_reconciliation(frozen):
    pin = '81605e97bcd32544597146977b3e82ddf1bd634100bc40eaa9062839ebb1fad6'
    encoded = json.dumps(basis.handover.replay84.wire(frozen), ensure_ascii=False, sort_keys=True,
                         separators=(',', ':'), allow_nan=False).encode()
    assert sha256(encoded).hexdigest() == pin
    assert basis.checked(basis.OUTPUT / (pin + '.json'), pin) == encoded
