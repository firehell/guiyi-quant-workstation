from datetime import datetime

from scripts.research import subing_original_daily27 as study


def test_existing_protection_censors_daily_p8_before_conditional_next_execution():
    report = study.replay()
    assert report['verified_daily'] == 43 and report['verified_physical_minutes'] == 14715
    assert report['autonomous_entries'] == 0 and report['independent_score'] is None
    assert report['summary']['outcomes'] == {
        'THREE_DAYS_AUDITABLE': 16, 'PROTECTION_SETTLED': 15, 'WAIT_TICK_OR_DAILY_LIMIT_EVIDENCE': 8,
        'OPEN_NOT_FILLED': 1, 'OPEN_PENDING_AT_ARCHIVE_END': 1, 'FEWER_THAN_THREE_DAYS_AT_ARCHIVE_END': 2,
    }
    assert report['summary']['protected'] == {
        'ACTIVE_BASIS_EMA21': 4, study.rules.REASON: 11,
    }
    eligible = [row for row in report['cases'] if row['status'] == 'THREE_DAYS_AUDITABLE']
    for row in eligible:
        assert row['protection'] is None and len(row['marks']) == 3
        assert len({mark['trading_day'] for mark in row['marks']}) == 3
        assert datetime.fromisoformat(row['fills'][0]['fill_at']) < datetime.fromisoformat(row['marks'][0]['end'])
        branches = row['branch']['branches']
        assert branches['gross_remaining'] == branches['net_round_mark']
    assert sum(row['branch']['branches']['gross_remaining']['every'] for row in eligible) == 5
    receipts = [row['conditional_receipt'] for row in eligible if row['conditional_receipt']]
    assert len(receipts) == 10
    for receipt in receipts:
        assert receipt['status'] == 'SETTLED' and receipt['remaining'] == 0
        fill, = receipt['fills']
        assert fill['action'] == 'CLEAR' and fill['quantity'] == 4
        assert datetime.fromisoformat(fill['fill_at']) > datetime.fromisoformat(receipt['submitted_at'])
    assert all(not row.get('conditional_receipt') for row in report['cases'] if row.get('protection'))
    sensitivity = report['short_ema_sensitivity']
    assert all(row['side'] == 'SHORT' and row['mirror_short_ema'] for row in sensitivity['cases'])
    assert sensitivity['summary']['outcomes']['THREE_DAYS_AUDITABLE'] == 5
