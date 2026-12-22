from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from scripts.research import subing_breadth_evidence as audit
from scripts.research import subing_breadth_losses as losses


def time(i):
    return (datetime(2025, 8, 1, 10, tzinfo=timezone.utc) + timedelta(minutes=i)).isoformat()


def sample():
    rows = [dict(source=str(i), epoch=1, bar_end=time(i), confirmed_at=time(i), quality='VERIFIED',
                 phase='OWNED', trading_day='2025-08-01', completed=True, high='19', low='11', close='12')
            for i in range(16)]
    rows[-1]['high'] = '10000'
    series = {('JM2509', '15m'): (rows, {audit.AT(r['bar_end']): i for i, r in enumerate(rows)})}
    labels = {'2025-08-01': dict(active=True, side='SHORT', efficiency='.8', known_at=time(-60))}
    event = dict(contract='JM2509', frequency='15m', trading_day='2025-08-01', at=time(15), source='15',
                 side='LONG', reason='PASS', action='OPEN', structure=dict(source='15'), attention=labels['2025-08-01'])
    return event, labels, series


def test_first_current_archived_pair_if_available():
    folder = audit.study.ROOT / 'forward/ap'
    if not any(folder.glob('verified-*.json')):
        pytest.skip('no local forward evidence')
    rows = [s for s, _, _ in audit.group('forward', 'ap')]
    assert len(rows) == 10 and len({s['run_id'] for s in rows}) == 10
    assert all(s['closed'] >= s['wins'] for s in rows)

def test_lookback_uses_fifteen_rows_and_ignores_decision_bar():
    event, labels, series = sample()
    band = audit.independent_width('jm', event, series)
    assert D(band['mean_tr']) == 8
    assert D(band['tick']) == D('0.5')
    revised = audit.study.assess(event, band, 'adaptive')
    audit.verify_opportunities('jm', 'adaptive', [revised], [event], labels, series)
    assert revised['band']['take']
    revised['band']['take'] = False
    with pytest.raises(ValueError, match='WIDTH_OR_DECISION'):
        audit.verify_opportunities('jm', 'adaptive', [revised], [event], labels, series)


def test_future_and_changed_segment_are_not_silently_used():
    event, _, series = sample()
    bars = next(iter(series.values()))[0]
    bars[14]['confirmed_at'] = time(15)
    with pytest.raises(ValueError, match='WIDTH_KNOWN'):
        audit.independent_width('jm', event, series)
    bars[14]['confirmed_at'] = time(14)
    bars[0]['epoch'] = 0
    assert audit.independent_width('jm', event, series)['mean_tr'] is None


def test_residual_quantity_changes_threshold_and_never_triggers_after_handover():
    e, _, _ = sample()
    e['band'] = dict(take=True, mean_tr='8')
    app = dict(e, status='QUEUED')
    fill = dict(native_fill_at=time(17), contract='JM2509', signal_bar_end=time(15), direction='LONG',
                role='OPEN', price='100', quantity=2)
    reduced = dict(fill, native_fill_at=time(25), role='REDUCE', quantity=1)
    trigger = dict(at=time(30), contract='JM2509', reasons=[audit.study.CASH], status='CLEAR',
                   quantity=1, gross='480', side='LONG', frequency='15m')

    def validate(*rows):
        return audit.target_checks('jm', [e], [app], [fill, reduced], list(rows))

    assert validate(trigger)['take'] == 1
    with pytest.raises(ValueError, match='MISSED_CLOSE'):
        validate(dict(trigger, status='HOLD', reasons=[]))
    with pytest.raises(ValueError, match='UNEXPECTED_CLOSE'):
        validate(dict(trigger, gross='479.99'))
    with pytest.raises(ValueError, match='UNEXPECTED_CLOSE'):
        validate(dict(trigger, status='HANDOVER', reasons=[], at=time(27), gross='60'), trigger)


def test_no_rewriting_exit_attribution_for_net_loss():
    rows = [dict(exit='TRAIL', profitable=True, pnl=D('30')),
            dict(exit='TRAIL', profitable=False, pnl=D('-20'))]
    assert losses.summarize(rows)['exit=TRAIL'] == [1, 2, '10']
