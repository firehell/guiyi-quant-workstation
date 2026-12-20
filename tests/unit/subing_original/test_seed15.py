from collections import Counter
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json

import pytest

from scripts.research import subing_original_seed15 as study
from scripts.research.subing_original_seed15_inputs import FIELDS, read_product


def block(contract, closes):
    end = datetime(2023, 1, 1, 12, tzinfo=UTC)
    days = [end + timedelta(days=n) for n in range(len(closes))]
    boundary = days[8].date().isoformat()
    rows = []
    for n, (at, price) in enumerate(zip(days, closes, strict=True)):
        rows.append(dict(bar_end=at.isoformat(), trading_day=at.date().isoformat(), open=str(price), high=str(price),
                         low=str(price), close=str(price), volume='10', owned=n >= 8, bar_index=n - 8 if n >= 8 else None))
    expected = {}
    for row, lines, point in study.seed14.events(rows, 'sma_window'):
        row.update(dif=lines[0], dea=lines[1], histogram=lines[2], cross=study._side(point), crossing_height=study._height(point))
        if row['owned'] and row['cross'] in study.CROSSES:
            expected[row['bar_end']] = {'factor_frame': row}
    source = dict(contract=contract, segment_id=f'test:{contract}:{boundary}', frequency='1d', since=boundary,
                  through=rows[-1]['trading_day'], warmup_bars=8, warmup_first=rows[0]['bar_end'],
                  warmup_last=rows[7]['bar_end'], owned_bars=len(rows)-8, owned_first=rows[8]['bar_end'],
                  owned_last=rows[-1]['bar_end'], breaks=[])
    return {'source': source, 'rows': [[r[key] for key in FIELDS] for r in rows]}, expected


def test_common_warmup_mask_preserves_baseline_and_separates_early_alternatives():
    prices = [100 + (i % 8) * (2 if i % 13 < 7 else -2) for i in range(55)]
    data, expected = block('JM2305', prices)
    result, _ = study.compare_block(data, expected, {})
    assert sum(result['crosses']['sma_window'].values()) == len(expected)
    assert result['counts']['owned_rows'] == 47
    assert result['counts']['owned_rows_sma_not_ready'] == 26
    for mode in study.MODES[1:]:
        count = result['differences'][mode]
        assert count.get('CROSS_BEFORE_COMMON_MASK', 0) > 0
        assert (sum(result['crosses'][mode].values()) == count.get('SAME_CLOCK_SAME_DIRECTION', 0)
                + count.get('DIRECTION_CHANGED', 0) + count.get('ADDED_VARIANT_ANCHOR', 0))


def test_own_contract_initialization_and_prefix_stability():
    prices = [100 + (i % 8) * (2 if i % 13 < 7 else -2) for i in range(65)]
    prior, _ = block('JM2305', [900 + 3 * i for i in range(50)])
    same, expected = block('JM2309', prices)
    shorter, _ = block('JM2309', prices[:55])
    rows = study._rows(same)
    for mode in study.MODES:
        actual = list(study.seed14.events(rows, mode))
        prefix = list(study.seed14.events(study._rows(shorter), mode))
        assert actual[:len(prefix)] == prefix
        reused = list(study.seed14.events([*study._rows(prior), *rows], mode))[-len(rows):]
        assert reused[0][1] != actual[0][1]
    assert study.compare_block(same, expected, {})[0]['first_seed_row'] == rows[0]['bar_end']
    bad = deepcopy(same)
    bad['rows'][0][FIELDS.index('close')] = '0'
    with pytest.raises(ValueError, match='PRESERVED_PREFIX_ORDER_OR_PRICE'):
        study.compare_block(bad, expected, {})
    bad = deepcopy(same)
    bad['source']['breaks'] = [[rows[0]['bar_end'], rows[0]['trading_day']]]
    with pytest.raises(ValueError, match='PREFIX_CROSSES_QUALITY_RESET'):
        study.compare_block(bad, expected, {})


def test_real_closed_artifact_covers_45_cells_and_preserves_reviewed_panel_identity():
    path = study.REPORT
    if not path.exists():
        pytest.skip('local sealed research artifact missing')
    report = json.loads(path.read_bytes())
    assert report['baseline_events_verified'] == 4692 and not report['evidence_gaps']
    assert len(report['groups']) == 45 and len(report['direction_groups']) == 90 and report['block_count'] == 183
    assert report['totals']['counts'] == dict(common_rows=61294, owned_rows=61600,
                                               owned_rows_sma_not_ready=306, warmup_rows=262606)
    assert Counter(p['case'] for p in report['reviewed_panels']) == {'C3': 2, 'C4': 2, 'C5': 2}
    assert report['review03_binding']['answers_sha256'] == study.ANSWERS_SHA256
    for panel in report['reviewed_panels']:
        assert panel['alternative_human_labels'] is panel['label_at_signal_time'] is None
        assert panel['review_source_id'] == f'{study.ANSWERS_SHA256}:{panel["case"]}:{panel["panel"]}'
        assert panel['reviewed_at'] == report['review03_binding']['reviewed_at']
        assert {row['cross'] for row in panel['modes'].values()} == {'DEATH'}
        assert panel['modes']['sma_window']['height'] == panel['modes']['first_value']['height']
    _, seal = read_product('sc')
    assert seal == report['archive_seals']['sc']


@pytest.mark.parametrize(('change', 'reason'), [('reversed_label', 'APPROVAL_LABEL_OR_CLOCK'),
                                              ('unapproved', 'APPROVAL_REQUIRED'),
                                              ('label_visible_at_original_signal', 'APPROVAL_LABEL_OR_CLOCK')])
def test_c3_c5_binding_rejects_wrong_or_unacknowledged_panel_labels(monkeypatch, change, reason):
    if not study.CHARTS.exists():
        pytest.skip('local opened review archive missing')
    approval = study.review03.replay()
    case = approval['cases']['C3']
    if change == 'reversed_label':
        case['panels']['A']['intersection_label'] = 'FAR'
    elif change == 'unapproved':
        case['status'] = 'UNREVIEWED'
    else:
        case['panels']['A']['label_at_signal_time'] = 'NEAR'
    monkeypatch.setattr(study.review03, 'replay', lambda: approval)
    with pytest.raises(ValueError, match=reason):
        study._review_panels()
