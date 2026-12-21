from decimal import Decimal
from types import SimpleNamespace

from scripts.research import subing_original_intraday27 as intraday
from scripts.research import subing_original_review12 as review
from scripts.research import subing_original_slope27 as slope


def test_turnover_missing_or_inconsistent_keeps_later_cumulative_vwap_unproven():
    def item(session, amount):
        bar = SimpleNamespace(session_open_at=session, volume=1, high=100, low=98, close=99)
        return SimpleNamespace(execution=SimpleNamespace(bar=bar, facts=SimpleNamespace(multiplier=10))), Decimal(amount)

    sequence = [item(1, 990), item(1, 970), item(1, 990), item(2, 990)]
    assert [v for _, v in intraday._period(sequence, reset=False)] == [99, None, None, None]
    assert [v for _, v in intraday._period(sequence, reset=True)] == [99, None, None, 99]


def test_real_turnover_counts_keep_unsupported_days_visible():
    r = intraday.report()
    assert r['days'] == 43 and r['counts']['minutes'] == 14715
    assert r['unavailable'] == ['2026-01-06T07:00:00+00:00', '2026-01-07T07:00:00+00:00']
    assert r['counts']['vwap_reset_difference'] == 1009
    assert r['example']['at'] == '2025-12-10T05:40:00+00:00'
    assert r['intent'] is None


def test_a19_entire_day_held_out_never_transfers_a_hypothetical_vote_to_actual():
    report = slope.replay()
    assert report['non_monotone_across_scenarios'] and report['independent_score'] is None
    rows = report['separate_scenarios']['rows']
    assert len(rows) == 31
    assert report['separate_scenarios']['counts'] == {'MATCH': 9, 'DIFFERENCE': 6, 'ABSTAIN': 16}
    for row in rows:
        for votes in row['votes'].values():
            for name in votes:
                assert all(peer['day'] != row['day'] for peer in rows if peer['chart'] == name)
                assert any(peer['actual'] == row['actual'] and peer['chart'] == name for peer in rows)


def test_review12_contains_exact_public_image_and_no_forecast_or_answer_payload():
    raw = review.build()
    assert raw == review.PAGE.read_bytes()
    assert raw.count(b'<img ') == 11 and raw.count(b'<article ') == 20
    assert review.SEAL[:12].encode() in raw
    assert not any(x in raw for x in (b'forecast', b'OPEN_LONG', b'WAIT_EVIDENCE', b'predicted'))
    assert '界面测试'.encode() not in raw
    assert b'@NUM@' not in raw
