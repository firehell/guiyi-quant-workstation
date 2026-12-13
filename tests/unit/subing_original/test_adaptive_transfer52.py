from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest

from scripts.research.subing_adaptive_transfer52 import _fixed_50_paths, completed_excursion, estimate, tapes


AT = datetime(2023, 8, 23, 2, 45, tzinfo=timezone.utc)
TICK = timedelta(microseconds=1)


def _bars(values):
    rows = []
    for i, value in enumerate(values):
        at = AT - timedelta(minutes=15 * (len(values)-i))
        rows.append(dict(bar_end=at, confirmed_at=at+TICK, dif=value, completed=True,
                         source=f'market:{at}', quality='VERIFIED' if value is not None else 'SOURCE_GAP'))
    return rows


def test_completed_signed_excursion_ignores_current_unfinished_peak_and_future():
    rows = _bars([-1, 2, 4, 3, 0, 5, 10])
    before = completed_excursion(rows, AT, 1)
    assert before['peak'] == '4'
    assert before['finish'] == rows[4]['bar_end']
    assert before['finish_known_at'] < AT
    rows.append(dict(bar_end=AT, confirmed_at=AT+TICK, dif=-1, completed=True, source='future', quality='VERIFIED'))
    assert completed_excursion(rows, AT, 1) == before


def test_gap_and_equal_confirmation_cannot_supply_a_completed_reference():
    bad = _bars([-1, 2, 4, 0, None, 10, 11])
    assert completed_excursion(bad, AT, 1) is None
    boundary = _bars([-1, 1, 2, 0])
    boundary[-1]['confirmed_at'] = AT
    assert completed_excursion(boundary, AT, 1) is None


def _case(code, ratio, day='2023-08-01'):
    return dict(key=('jm', code, '15m', day, day+'T02:45:00+00:00', 'LONG'),
                case_ids=[code], feature=dict(status='VERIFIED', zero_side=1, ratio=ratio,
                                             confirmed_at=day+'T02:45:00.000001+00:00'))


def test_month_holdout_requires_two_prior_months_per_class_and_does_not_take_future():
    target = _case('JM2401', '0.15', '2023-12-01')
    pool = [(_case('JM2305', '0.1'), 'NEAR'), (_case('JM2309', '0.2'), 'NEAR'),
            (_case('JM2303', '0.65'), 'FAR'), (_case('JM2307', '0.75'), 'FAR'),
            (_case('JM2401', '9'), 'NEAR'), (_case('JM2403', '9'), 'NEAR'),
            (_case('JM2306', '9', '2023-12-02'), 'NEAR')]
    result = estimate(target, pool)
    assert result['verdict'] == 'NEAR'
    assert result['near_limit'] == '3/20' and result['far_limit'] == '7/10'
    assert result['counts'] == {'NEAR': 2, 'FAR': 2}
    assert estimate(target, pool[:3])['reason'] == 'PRIOR_MONTH_CLASS_SUPPORT_INSUFFICIENT'


def test_overlap_of_earlier_classes_remains_unproven():
    pool = [(_case('JM2305', '0.1'), 'NEAR'), (_case('JM2309', '0.4'), 'NEAR'),
            (_case('JM2303', '0.3'), 'FAR'), (_case('JM2307', '0.75'), 'FAR')]
    assert estimate(_case('JM2401', '0.25', '2023-12-01'), pool)['reason'] == 'PRIOR_MONTH_CLASS_ORDER_OVERLAPS'


def test_frozen_folds_deduplicate_and_never_open_unlisted_segments(tmp_path, monkeypatch):
    monkeypatch.setattr(tapes, 'OUTPUT', tmp_path)
    relative = 'segments/JM2405-frozen/receipt.json'
    selected = tmp_path / relative
    selected.parent.mkdir(parents=True)
    selected.write_text(json.dumps({'sha256': 'a'*64}))
    unused = tmp_path / 'segments/JM2605-unlisted/receipt.json'
    unused.parent.mkdir(parents=True)
    unused.write_text('not a receipt')
    pinned = {}
    for n in (2, 3):
        manifest = dict(protocol=tapes.PLAN, fold=n, source_walk46=tapes.walk.TAPE,
                        test_through=str(tapes.WINDOWS[n][2]),
                        members=[dict(receipt=relative, sha256='a'*64)])
        raw = tapes.universe._bytes(manifest)
        pinned[n] = sha256(raw).hexdigest()
        file = tmp_path / 'folds' / str(n) / (pinned[n]+'.json')
        file.parent.mkdir(parents=True)
        file.write_bytes(raw)
    assert _fixed_50_paths(pinned) == ((selected, 'a'*64),)
    selected.write_text(json.dumps({'sha256': 'b'*64}))
    with pytest.raises(ValueError, match='BOUND_MEMBER_RECEIPT'):
        _fixed_50_paths(pinned)
