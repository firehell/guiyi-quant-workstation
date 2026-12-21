from copy import deepcopy
from decimal import Decimal as D

import pytest

from scripts.research import subing_joint37 as run
from scripts.research import subing_joint_audit37 as audit
from scripts.research import subing_window37 as window


@pytest.fixture(scope='module')
def inputs():
    return run._load()


@pytest.fixture(scope='module')
def results():
    return run.replay()


def test_boundaries_require_all_days_and_exclude_later_crosses(inputs):
    days = inputs['proofs']
    with pytest.raises(ValueError, match='MARKET_DAY'):
        run._prepare(dict(inputs, proofs=days[1:]))
    with pytest.raises(ValueError, match='MARKET_DAY'):
        run._prepare(dict(inputs, proofs=[dict(days[0], rank1=False)] + days[1:]))
    rows = inputs['frames']['15m']
    with pytest.raises(ValueError, match='LISTING_CUTOFF'):
        window.check_listing(rows + [dict(rows[-1], trading_day='2026-03-17')])
    with pytest.raises(ValueError, match='LISTING_PREFIX'):
        window.check_listing(rows[:-1] + [dict(rows[-1], close='1')])


def test_actual_crosses_use_strict_prior_and_same_frozen_rules(results):
    assert window.payload_hash(results) == audit.JOINT
    assert len(results['signals']) == 42
    for row in results['signals']:
        assert audit.audit._clock(row['last_reference']) < audit.audit._clock(row['at'])
        assert all(audit.audit._clock(p['confirmed_at']) < audit.audit._clock(row['at'])
                   for p in row['proof']['upper'].values())
        if row['aligned'].startswith('OPEN_'):
            assert row['candidate'] == row['aligned']
    for key, expected in zip(run.KEYS, ('-7819.554', '-10688.094', '-7402.572'), strict=True):
        report = results['accounts'][key]
        assert report['restart_reconciled'] and report['independent_score'] is None
        assert D(report['summary']['final_equity_change']) == D(expected)
        assert report['summary']['terminal_quantity'] == 0
        assert report['scope'] == 'JM2605_DEVELOPMENT_20260206_20260316'


def test_plus_quote_and_rule_tampering_rejected(results, inputs):
    _, gate = run._prepare(inputs)
    raw = audit._read('plus', audit.PLUS)
    native = audit.market(gate.data, raw)
    witness = audit.audit._physical_witnesses(native, gate.data)
    checked = audit.verify(results, native, witness)
    assert sum(len(row['legs']) for row in checked['accounts'].values()) == 58
    assert D(checked['pairs']['candidate_to_aligned']['delta']) == D('3285.522')
    bad = deepcopy(results)
    bad['accounts']['base']['candidates'][0]['action'] = 'OPEN_FALSE'
    with pytest.raises(ValueError, match='STRATEGY'):
        audit.verify(bad, native, witness)
    raw['prices'][0][2] = '1000000'
    with pytest.raises(ValueError, match='MINUTE_TERMS'):
        audit.market(gate.data, raw)


def test_opening_disagreement_does_not_create_unsupported_decisions(inputs, results):
    from datetime import datetime

    from scripts.research.subing_original_risk34 import opening_checks

    _, gate = run._prepare(inputs)
    differing = {}
    for row in results['signals']:
        at = datetime.fromisoformat(row['at'])
        observation = gate.review(at, side=row['side'], frequency='15m')
        assert row['range_reason'] == observation.reason
        checks = opening_checks(observation)
        if len(set(checks.values())) > 1:
            assert checks == {'p17_only': False, 'rising_close': True, 'rising_close_and_vwap': False}
            differing[at] = row['base']
    assert len(differing) == 4
    assert [at for at, action in differing.items() if action == 'WAIT_OPENING_RANGE'] == [
        datetime.fromisoformat('2026-02-13T09:45:00+08:00')]
    assert list(differing.values()).count('DO_NOT_OPEN') == 3


def test_report_is_built_only_from_reconciled_rounds():
    from scripts.research import subing_review37 as review

    page = review.render()
    assert page.count('<details>') == 6 and page.count('<tr><td>') == 42
    assert page.count('<polyline') == 6 and page.count('<circle') == (21 + 43)*3
    assert 'subing-original-independent' not in page and '<script' not in page
