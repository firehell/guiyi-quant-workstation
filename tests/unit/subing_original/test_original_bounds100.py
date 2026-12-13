from datetime import date, datetime, timezone
from hashlib import sha256

import pytest

from scripts.research import subing_original_bounds100 as bounds


BASE = bounds.shared.OUTPUT / f'{bounds.BASE}.json'
LOCAL = pytest.mark.skipif(not BASE.is_file(), reason='Frozen local 99 shared execution gap report')


def test_lookup_requires_exact_physical_contract_trading_date_and_order_type():
    day = date(2023, 11, 28)
    bound = bounds.MarketBounds('LC2401', day, 1, 1000, 10000, 'pinned', 'market_terms')
    rows = {('LC2401', day, bounds.MARKET): bound}
    assert bounds.resolve('LC2401', day, bounds.MARKET, rows) is bound
    for contract, when, kind in (
        ('LC2407', day, bounds.MARKET),
        ('LC2401', date(2023, 11, 27), bounds.MARKET),
        ('LC2401', datetime(2023, 11, 28, tzinfo=timezone.utc), bounds.MARKET),
        ('LC2401', day, 'LimitOrder'),
        ('LC2401', day, None),
    ):
        assert bounds.resolve(contract, when, kind, rows) is None


@LOCAL
def test_reviews_separate_market_quantity_and_the_daily_opening_cap_at_every_boundary():
    rows = bounds.market_bounds()

    def lookup(month, day):
        return bounds.resolve('LC2401', date(2023, month, day), bounds.MARKET, rows)

    assert lookup(7, 20) is None and lookup(12, 8) is None
    assert len(rows) == 94
    assert {(r.minimum_open_lots, r.maximum_per_market_order) for r in rows.values()} == {(1, 1000)}
    assert lookup(7, 21).gross_daily_open_cap is None
    assert lookup(11, 27).gross_daily_open_cap is None
    assert lookup(11, 28).gross_daily_open_cap == lookup(12, 5).gross_daily_open_cap == 10000
    assert lookup(12, 6).gross_daily_open_cap == lookup(12, 7).gross_daily_open_cap == 2000


@LOCAL
def test_report_reconciles_all_fixed_gaps_and_keeps_both_old_leg_gates():
    original = sha256(BASE.read_bytes()).hexdigest()
    actual = bounds.report()
    assert sha256(BASE.read_bytes()).hexdigest() == original
    assert actual['account'] is None and actual['exact_reviewed_contracts'] == ['EC2404', 'LC2401']
    years = actual['windows']
    assert actual['totals'] == dict(
        original_generic_gaps=2332, market_only_proven=86, market_not_executable_or_unproven=2246,
        market_bounds_unproven=2203, limit_only_reviewed=43, remaining_outgoing_bounds=2,
    )
    assert years['2023']['summary']['other_gaps'] == {bounds.OLD_LEG: 40}
    assert years['2024q1']['summary']['other_gaps'] == {bounds.OLD_LEG: 6}
    assert years['2024q1']['summary']['remaining_rank1_by_product'] == {'sc': 58}
    assert {(r['contract'], r['day']) for r in years['2023']['remaining'] if r['role'] == 'outgoing'} == {
        ('TA2305', '2023-04-11'), ('TA2309', '2023-08-15'),
    }
    supplemental = years['2023']['market_only']
    assert (supplemental[0]['day'], supplemental[-1]['day']) == ('2023-07-21', '2023-11-27')
    assert all(r['market']['gross_daily_open_cap'] is None for r in supplemental)
    ec = [r for r in years['2023']['remaining'] if r['status'] == 'LIMIT_ONLY_REVIEWED']
    assert {r['gross_daily_open_cap'] for r in ec} == {1000}
    assert all(r['contract'] == 'EC2404' and 'market' not in r for r in ec)


@LOCAL
def test_rejects_missing_or_duplicate_frozen_gap_identity():
    frozen = bounds.shared.clock.chain.read(bounds.shared.OUTPUT, bounds.BASE)
    rows = frozen['windows']['2023']['gaps']
    rows.append(rows[0])
    with pytest.raises(ValueError, match='BOUNDS100_WINDOW'):
        bounds._check_base(frozen)
    del rows[-2:]
    with pytest.raises(ValueError, match='BOUNDS100_WINDOW'):
        bounds._check_base(frozen)
