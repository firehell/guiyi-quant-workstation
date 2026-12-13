from datetime import datetime, timedelta, timezone

from scripts.research.subing_adaptive_view53 import evaluate_view


AT = datetime(2024, 1, 2, 1, 15, tzinfo=timezone.utc)
CLOCK = timedelta(microseconds=1)


def _rows(extreme=8):
    bars = []
    for i in range(56):
        at = AT - timedelta(minutes=15*(55-i))
        bars.append(dict(bar_end=at, confirmed_at=at+CLOCK, source=f'source:{i}', quality='VERIFIED',
                         completed=True, epoch=1, dif=0, dea=1, macd=1000))
    bars[-20].update(dif=extreme)
    bars[0].update(dea=-9)
    bars[-2].update(dif=1, dea=3)
    bars[-1].update(dif=3, dea=1)
    return bars


def _view(rows, as_of=AT+CLOCK):
    return evaluate_view(rows, target_at=AT, as_of=as_of, expected_height='2', direction='LONG')


def test_screen_uses_dif_and_dea_at_fixed_width_and_exact_ratio_edges():
    result = _view(_rows())
    assert result['height'] == '2.0'
    assert result['verdict'] == 'NEAR' and result['ratio'] == '1/4'
    assert result['sensitivity']['14']['verdict'] == 'FAR'
    assert result['sensitivity']['56']['extreme_line'] == 'DEA'
    assert _view(_rows(4))['verdict'] == 'FAR'
    assert _view(_rows(4))['ratio'] == '1/2'


def test_future_rows_and_unconfirmed_targets_do_not_change_geometry():
    rows = _rows()
    future = dict(rows[-1], bar_end=AT+timedelta(minutes=15), dif=10000)
    assert _view(rows) == _view(rows+[future])
    assert _view(rows, as_of=AT)['reason'] == 'TARGET_NOT_CONFIRMED'
    rows[-2]['confirmed_at'] = AT
    assert _view(rows)['reason'] == 'TARGET_OR_PREVIOUS_BAR_UNPROVEN'


def test_quality_break_has_no_shortening_fallback_in_primary():
    rows = _rows()
    rows[-20]['quality'] = 'SOURCE_GAP'
    result = _view(rows)
    assert result['verdict'] == 'UNPROVEN'
    assert result['reason'] == 'VIEW_GAP_OR_MACD_NOT_READY'
    assert result['sensitivity']['14']['verdict'] == 'FAR'
    assert _view(_rows()[-27:])['reason'] == 'INSUFFICIENT_VIEW_BARS'


def test_zero_and_wrong_height_are_unproven():
    rows = _rows()
    rows[-2].update(dif=-1, dea=1)
    rows[-1].update(dif=1, dea=-1)
    assert evaluate_view(rows, target_at=AT, as_of=AT+CLOCK)['reason'] == 'ZERO_TARGET_HEIGHT'
    assert _view(rows)['reason'] == 'TARGET_HEIGHT_MISMATCH'
