from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction

import pytest

from scripts.research import subing_adaptive_tapes50 as tapes


AT = datetime(2024, 3, 31, 13, 15, tzinfo=timezone.utc)
STEP = timedelta(microseconds=1)


def test_folds_preserve_only_the_eight_opened_tests_and_full_prior_year():
    assert tuple(tapes.WINDOWS) == tuple(range(2, 10))
    assert tapes.WINDOWS[2] == (date(2023, 4, 1), date(2024, 4, 1), date(2024, 6, 30))
    assert tapes.WINDOWS[9] == (date(2025, 1, 1), date(2026, 1, 1), date(2026, 3, 31))
    with pytest.raises(ValueError, match='FOLD_SELECTION'):
        tapes.load_fold(10)


def test_half_reference_uses_exact_edges_and_strict_confirmed_history():
    known = [ (Fraction(2), AT-timedelta(minutes=i+1), str(i)) for i in range(20, 0, -1) ]
    cross = dict(at=AT, height=Decimal(1), values={'price': Fraction(1)})
    assert tapes._half(known, cross)['verdict'] == 'NEAR'
    assert tapes._half(known, dict(cross, values={'price': Fraction(4)}))['verdict'] == 'FAR'
    assert tapes._half(known[1:], cross)['verdict'] == 'UNPROVEN'
    assert tapes._half(known, dict(cross, height=Decimal(0)))['verdict'] == 'UNPROVEN'
    known[-1] = (Fraction(2), AT, 'late-reference')
    with pytest.raises(ValueError, match='REFERENCE_CLOCK'):
        tapes._half(known, cross)


def test_rollover_night_keeps_exchange_trading_day_and_training_cut(monkeypatch):
    train, first, last = date(2023, 4, 1), date(2024, 4, 1), date(2024, 6, 30)
    warm_day = str(train-timedelta(days=1))
    test_day = str(first)
    warm = AT-timedelta(days=370)
    prior = [AT-timedelta(days=i+3) for i in range(20, 0, -1)]
    sessions = [warm, *prior, AT]
    metadata = [(warm, warm_day), *((at, str(at.date())) for at in prior), (AT, test_day)]
    def cross(rows, **_):
        return (dict(at=at, known_at=at+STEP, trading_day=date.fromisoformat(day), height=Decimal(1),
                     side='LONG', values={'price': Fraction(1)}) for at, day in metadata if any(
                         row['bar_end'] == at.isoformat() for row in rows))
    monkeypatch.setattr(tapes.learning, 'market_crosses', cross)
    rows = [dict(epoch=0, bar_end=at.isoformat(), trading_day=day, quality='VERIFIED', source=str(at))
            for at, day in metadata]
    crossings = [dict(bar_end=at.isoformat(), confirmed_at=(at+STEP).isoformat(), trading_day=day,
                      height='1', direction='LONG', source=str(at)) for at, day in metadata]
    segment = dict(physical_contract='JM2405', rank1_sha256='frozen',
                   frequencies={'15m': {'bars': rows}}, crossings={'15m': crossings})
    trained, tested = tapes._fold_crosses(segment, '15m', train=train, first=first, through=last, session=AT)
    assert len(rows) == len(sessions)
    assert len(trained) == 20 and len(tested) == 1
    assert tested[0]['trading_day'] == '2024-04-01'
    assert tested[0]['half_median']['count'] == 20
    assert tested[0]['fold_phase'] == 'TEST'


def test_candidate_reader_never_supplies_equal_or_later_confirmation(monkeypatch):
    def signal(at):
        return dict(confirmed_at=at.isoformat())
    monkeypatch.setattr(tapes, 'load_fold', lambda number: {'members': [{'frequencies': {
        '15m': {'training_crossings': [signal(AT-STEP)], 'test_crossings': [signal(AT), signal(AT+STEP)]}
    }}]})
    assert list(tapes.prior_rank1_crossings(2, '15m', AT, include_test=True)) == [signal(AT-STEP)]
