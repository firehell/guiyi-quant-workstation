"""The historical answer is an exit instruction only, outside the blind denominator."""
from datetime import datetime
from decimal import Decimal

from scripts.research import subing_original_c05


def test_given_short_and_later_owner_clear_are_separate_from_autonomous_predictions():
    result = subing_original_c05.replay()
    assert result['autonomous_entries'] == 0 and result['independent_score'] is None
    assert result['pending_restart_equal']
    book = result['account']
    enter, exit_fill = book['fills']
    assert [(f['side'], f['action'], f['quantity'], f['fee_kind'], Decimal(f['price'])) for f in book['fills']] == [
        ('SHORT', 'OPEN', 1, 'open', Decimal('1043.5')),
        ('SHORT', 'CLEAR', 1, 'close_today', Decimal('1062.5')),
    ]
    assert enter['bar_end'] == '2025-12-16T02:01:00+00:00' and exit_fill['bar_end'] == '2025-12-16T03:01:00+00:00'
    assert datetime.fromisoformat(result['simulated_exit_request_at']) > datetime.fromisoformat('2025-12-16T03:00:00+00:00')
    assert [event['status'] for event in book['order_events']] == ['PENDING', 'FILLED', 'PENDING', 'FILLED']
    assert not book['positions'] and not book['working_exit_days'] and not book['pending_exits']
    assert Decimal(exit_fill['gross']) == -1140 and Decimal(book['fees']) == Decimal('12.636')
    assert Decimal(book['cash']) == Decimal(book['valuation']['equity']) == Decimal('998847.364')
