from datetime import datetime
from decimal import Decimal
from hashlib import sha256

import pytest

from scripts.research import subing_original_shared84 as shared


FIRST = datetime.fromisoformat('2026-02-03T13:15:00+00:00')
FOLLOWING = datetime.fromisoformat('2026-02-04T15:00:00+00:00')


@pytest.fixture(scope='module')
def frozen():
    if not (shared.inputs.OUTPUT/shared.inputs.SEAL_NAME).is_file():
        pytest.skip('Original shared market receipt is required')
    data = shared.load_market()
    return data, shared.build(data)


def test_shared_market_scope_and_current_rule_have_no_orders(frozen):
    data, report = frozen
    stats = report['summary']
    assert shared.payload_hash(data)==report['market_prefix']==shared.PAYLOAD
    assert report['input']==shared.MARKET
    assert (stats['products'],stats['minutes'],stats['minute_rows'],stats['cross_clocks'],stats['crosses'])==(
        15,1110,9810,29,83)
    assert stats['frequencies']=={'15m':30,'30m':28,'60m':23,'1d':2}
    assert {r['product'] for r in report['rows']}==set(shared.PRODUCTS)
    assert stats['actions']=={'WAIT_EVIDENCE':79,'DO_NOT_OPEN':4}
    assert stats['opening']=={'P17_RANGE_EXIT_CONFIRMED':46,
                             'P17_WAIT_FIRST_CLOSE_AFTER_OPENING_RANGE':9,'P18_SCOPE_UNPROVEN':28}
    assert all(r['intent'] is None and r['geometry']=='UNPROVEN' for r in report['rows'])
    assert report['executable'] is False
    assert all(shared.DT(r['previous_confirmed_at'])<shared.DT(r['bar_end'])<shared.DT(r['confirmed_at'])
               for r in report['rows'])
    assert all(shared.DT(w['previous_known'])<shared.DT(w['end'])<=shared.DT(w['known'])<shared.DT(r['bar_end'])
               for r in report['rows'] for w in r['upper'].values())


def test_reviewed_scope_prevents_false_sa_veto_and_preserves_jm15(frozen):
    _, report = frozen
    scope_mismatches = [r for r in report['rows'] if r['reason']!=r['kernel_reason']]
    assert {(r['product'],r['frequency'],r['side']) for r in scope_mismatches} == {
        ('sa','15m','SHORT'),('sa','60m','SHORT')}
    assert all((r['action'],r['reason'],r['kernel_action'],r['kernel_reason']) ==
               ('WAIT_EVIDENCE','REVIEWED_SCOPE_REQUIRED','DO_NOT_OPEN','A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE')
               for r in scope_mismatches)
    long, short = [r for r in report['rows'] if (r['product'],r['frequency'])==('jm','15m')]
    assert long['action']=='WAIT_EVIDENCE' and long['reason']=='A24_SIGNED_GEOMETRY_UNPROVEN'
    assert Decimal(long['height'])==Decimal('-2.8673265065497104') and Decimal(long['ema'])==Decimal('1165.08603')
    assert long['range_reason']=='P17_WAIT_FIRST_CLOSE_AFTER_OPENING_RANGE'
    assert short['action']=='DO_NOT_OPEN' and short['reason']=='A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE'
    assert long['bar_end']==FIRST.isoformat() and short['bar_end']=='2026-02-04T13:15:00+00:00'


@pytest.mark.parametrize('until', [FIRST, FIRST+shared.TICK, FOLLOWING+shared.TICK])
def test_exact_physical_prefix_keeps_confirmed_projection_identical(frozen, until):
    data, full = frozen
    source = shared.clock.prefix(data,until)
    result = shared.build(source,until=until)
    assert result['rows']==[r for r in full['rows'] if shared.DT(r['confirmed_at'])<=until]
    assert result['timeline']==[r for r in full['timeline'] if shared.DT(r)<=until]
    altered = dict(source,minutes=source['minutes'][:-1])
    with pytest.raises(ValueError,match='FIXED_MARKET_OR_EXACT_PREFIX_REQUIRED'):
        shared.build(altered,until=until)


def test_artifact_reproducible_in_content_addressing(frozen, tmp_path):
    _, report = frozen
    path = shared.gate.e.store(tmp_path,report)
    expected = '25bb0328d3486afc776a6ccc431c71b56c2ad23902e9a7d41893308f74486e73'
    assert sha256(path.read_bytes()).hexdigest() == path.stem == expected
