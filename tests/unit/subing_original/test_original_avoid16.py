from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction
import gzip
import json

import pytest

from guiyi_quant import subing_original_avoid16 as rule
from scripts.research import subing_original_avoid16 as audit
from tests.unit.subing_original.test_original_short15 import START, minute


def evidence(row, *, weak=None, stable=None):
    return rule.QualitativeEvidence(row.execution.bar.source_identity, row.received_at, 'fixture', weak, stable)


def test_one_percent_is_inclusive_but_needs_weak_average_evidence():
    start = rule.Opening(START, 'JM2605')
    first = rule.check(start, minute(1), D(9000))
    row = minute(2, close='101')
    item = rule.check(first.state, row, D(9000))
    assert item.non_rising and item.gap_pct == 1 and item.above_one_pct
    assert item.status == 'WAIT_OPENING_EVIDENCE'
    stronger = rule.check(first.state, row, D(9000), evidence=evidence(row, weak=False))
    assert stronger.status == 'NO_CHASE_RESTRICTION_OBSERVED'
    guard = rule.check(first.state, row, D(9000), evidence=evidence(row, weak=True))
    assert guard.status == 'DO_NOT_CHASE_LONG'
    for n in range(3, 21):
        new = minute(n)
        guard = rule.check(guard.state, new, D(9000), evidence=evidence(new, stable=True))
        assert guard.status == 'DO_NOT_CHASE_LONG'
    row = minute(21)
    assert rule.check(guard.state, row, D(9000)).status == 'DO_NOT_CHASE_LONG'
    checked = rule.check(guard.state, row, D(9000), evidence=evidence(row, stable=True))
    assert checked.status == 'RECHECK_ONLY' and not checked.state.waiting


def test_threshold_only_uses_initial_fifteen_and_never_automatically_shorts():
    state = rule.Opening(START, 'JM2605')
    for n in range(1, 16):
        state = rule.check(state, minute(n, close='98'), D(9000)).state
    row = minute(16, close='102')
    assert rule.check(state, row, D(9000), evidence=evidence(row, weak=True)).status == 'NO_CHASE_RESTRICTION_OBSERVED'


def test_bad_turnover_poisons_only_from_first_unproved_prefix():
    start = rule.Opening(START, 'JM2605')
    first = rule.check(start, minute(1), D(9000))
    for invalid in (None, D(0), D('NaN'), D(9361)):
        bad = rule.check(first.state, minute(2), invalid)
        assert bad.state.invalid_since == START + 2 * rule.MINUTE
        second = rule.check(bad.state, minute(3), invalid)
        assert not bad.valid_turnover and not second.valid_turnover
        assert second.state.invalid_since == bad.state.invalid_since
        later = rule.check(bad.state, minute(3), D(9000))
        assert later.valid_turnover
        assert later.vwap is None and later.above_one_pct is None and later.status == 'WAIT_OPENING_EVIDENCE'
        assert first == rule.check(start, minute(1), D(9000))
    assert rule.check(start, minute(1, volume=0), D(0)).status == 'WAIT_OPENING_EVIDENCE'


def test_verified_session_stale_input_and_source_guards():
    start = rule.Opening(START, 'JM2605')
    row = minute(1)
    for wrong in (minute(2), minute(1, active=False), minute(1, contract='JM2609')):
        with pytest.raises(ValueError):
            rule.check(start, wrong, D(9000))
    for wrong in (evidence(minute(2)), replace(evidence(row), bar_source='other')):
        with pytest.raises(ValueError):
            rule.check(start, row, D(9000), evidence=wrong)


def test_real_archive_independent_fraction_crosscheck():
    report = json.loads(audit.REPORT.read_bytes())
    _, _, _, _, _, tape, _ = audit.inputs.clock.data('training')
    source = json.loads(gzip.decompress(audit.inputs.PATH.read_bytes()))
    expected = {'by_day': [], 'by_session': []}
    missing = []
    data = iter(tape)
    for day in source:
        total = units = 0
        start = None
        for at, value in day['rows']:
            row, = next(data)['value']['rows']
            bar = row['execution']['bar']
            assert bar['bar_end'] == at
            if start != bar['session_open_at']:
                start = bar['session_open_at']
                local_total = local_units = n = 0
            n += 1
            amount = Fraction(value)
            volume = Fraction(bar['volume']) * Fraction(row['execution']['facts']['multiplier'])
            if not Fraction(bar['low']) * volume <= amount <= Fraction(bar['high']) * volume:
                missing.append(at)
                assert n > 20
            total += amount
            local_total += amount
            units += volume
            local_units += volume
            if n <= 15:
                for key, vwap in (('by_day', total / units), ('by_session', local_total / local_units)):
                    if Fraction(bar['close']) / vwap >= Fraction(101, 100):
                        expected[key].append(at)
    assert next(data, None) is None and len(missing) == 2
    for key, items in expected.items():
        assert [r['end'] for r in report[key]['first_15m_hits']] == items
        assert [r['end'] for r in report[key]['invalid']] == missing
    assert [r['end'] for r in report['differences'] if r['applied'] == 'OPEN_ORDER_PENDING_AFTER_SIGNAL'] == [
        '2026-01-09T02:45:00+00:00', '2026-01-12T06:30:00+00:00']
