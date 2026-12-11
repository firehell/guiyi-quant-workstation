from datetime import UTC, date, datetime
from types import SimpleNamespace

from app.market_data.domain import BarFrequency
from scripts.research import subing_phase2_coverage as coverage
from scripts.research.subing_phase2_execution_inventory import known_constraints


def test_daily_prefix_retains_only_continuous_bars_after_quality_break(monkeypatch):
    first = date(2023, 4, 14)
    prior = date(2023, 4, 13)
    earlier = date(2023, 4, 12)
    owner = SimpleNamespace(contract='JM2309', start_trading_day=first, end_trading_day=first)

    def at(day):
        return datetime(day.year, day.month, day.day, 7, tzinfo=UTC)

    def expected(**kwargs):
        if 'since' in kwargs:
            return ((at(first), first),)
        return ((at(earlier), earlier), (at(prior), prior))

    market = SimpleNamespace(
        contract_source_evidence=lambda **kwargs: {'partitions': []},
        expected_contract_replay_endpoints=expected,
        session_windows=lambda **kwargs: [SimpleNamespace(
            start=at(kwargs['trading_day']).replace(hour=1), end=at(kwargs['trading_day']),
        )],
    )

    def priced(day):
        return SimpleNamespace(open=1, low=1, volume=1, bar_end=at(day), as_record=lambda: {'date': day})

    def read_range(_market, _product, _contract, _frequency, since, *_rest):
        if since == first:
            return (priced(first),), ()
        return (priced(prior),), (SimpleNamespace(bar_end=at(earlier), trading_day=earlier),)

    monkeypatch.setattr(coverage, 'read_range', read_range)
    result = coverage.coverage_for_owner(market, 'jm', BarFrequency.D1, owner, (first,), at(first))
    assert result['market_status'] == 'VERIFIED'
    assert result['warmup_status'] == 'WARMING'
    assert result['expected_prefix_bars'] == 2
    assert result['clean_prefix_bars'] == 1
    assert result['clean_prefix_first'] == at(prior)
    assert result['prefix_quality_breaks'] == [at(earlier)]


def test_retrospective_archive_distinguishes_unreported_maximum_from_invalid_bounds():
    row = dict(commission_type='by_money', open_commission='0.0001',
               close_commission='0.0001', close_commission_today='0',
               long_margin_ratio='0.12', short_margin_ratio='0.13',
               min_order_quantity='2', max_order_quantity=None)
    assert known_constraints(row)
    assert not known_constraints(dict(row, max_order_quantity='1'))
    assert not known_constraints(dict(row, min_order_quantity='1.5'))
    assert not known_constraints(dict(row, close_commission_today=None))
