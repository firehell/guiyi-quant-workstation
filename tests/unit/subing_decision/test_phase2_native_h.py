from collections import Counter
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research.subing_phase2_native_h import NativeFactors, protect_native_batch


DAY = date(2023, 1, 3)
START = datetime(2023, 1, 3, 1, tzinfo=UTC)


class Recorder:
    def __init__(self, contract):
        self.contract = contract
        self.seen = []
        self.hourly = None
        self.structure_point = None
        self.frame = None

    def step(self, frequency, bar):
        self.seen.append((frequency, bar.bar_end))

    def observation(self, b, day_end_window):
        return dict(seen=tuple(self.seen), day_end_window=day_end_window)


def factor(frequency, at, *, contract='JM2305', owned=True):
    return SimpleNamespace(frequency=frequency, bar_end=at, confirmed_at=at, owned=owned,
                           trading_day=DAY, contract=contract, segment_id=contract,
                           close=D(1800), high=D(1801), low=D(1799), volume=D(9))


def minute(at, *, contract='JM2305', terms=None):
    return SimpleNamespace(bar=SimpleNamespace(bar_end=at, trading_day=DAY, product='jm',
                                              physical_contract=contract), terms=terms)


def test_native_factor_input_admits_hour_and_m30_at_equal_time_but_daily_strict_before():
    at = START+timedelta(hours=1)
    rows = [factor('1d',START,owned=False),factor('1d',at),factor('30m',at),factor('60m',at)]
    factors = NativeFactors(rows, factory=Recorder)
    technical, _ = factors.observation(minute(at).bar)
    assert technical['seen'] == (('1d', START), ('60m', at), ('30m', at))
    technical, _ = factors.observation(minute(at+timedelta(minutes=1)).bar)
    assert technical['seen'][-1] == ('1d', at)


def test_native_factor_input_rejects_unconfirmed_or_future_fact():
    item = factor('30m',START)
    item.confirmed_at = START+timedelta(seconds=1)
    with pytest.raises(ValueError, match='NATIVE_FACTOR_CONFIRMATION_UNPROVEN'):
        NativeFactors([item], factory=Recorder)


def test_native_rollover_guard_preserves_old_leg_and_missing_fact_fails_closed():
    open_account = SimpleNamespace(layers={'base': True}, model=SimpleNamespace(pending=None))
    portfolio = SimpleNamespace(active_contracts={'jm':'JM2305'}, accounts={'JM2305':open_account}, exit_owed=set())
    conflict = protect_native_batch(portfolio, [minute(START,contract='JM2309')])
    assert conflict['code']=='ROLLOVER_INTERRUPTED' and conflict['old_contract']=='JM2305'
    missing = protect_native_batch(portfolio, [minute(START)])
    assert missing['code']=='EXECUTION_FACTS_MISSING'


def test_compact_native_adapter_preserves_full_engine_paths(monkeypatch):
    from guiyi_quant.trading_universe import TRADING_PRODUCTS
    from scripts.research import subing_phase2_native_h as h
    from scripts.research.subing_phase2_replay import COST_TIERS, Minute, Terms
    from tests.unit.subing_one_lot.test_portfolio import segment

    paths = {p: segment(p, [100, 101, 130, 129, 80, 79, 81]) for p in ('jm', 'rb')}

    class FixtureFactors:
        def __init__(self, frames):
            self.path = paths.get(frames[0])

        def observation(self, bar):
            return self.path.observations[bar.bar_end], self.path.structures[bar.bar_end.isoformat()]

    monkeypatch.setattr(h, 'NativeFactors', FixtureFactors)
    prepared, tapes = [], []
    for product in TRADING_PRODUCTS:
        tape = paths.get(product)
        rows = tuple(Minute(x.bar, Terms(x.facts, x.bar.close, 1, 100, 'fixture')) for x in tape.executions) if tape else ()
        prepared.append(SimpleNamespace(product=product, rank1=rows, schedule=tape.schedule if tape else {}, status='VERIFIED'))
        tapes.append(SimpleNamespace(product=product, frames=[product], evidence=()))
    compact = h.run_native(prepared, tapes, COST_TIERS[0], run_id='same-native-fixture')
    full = h.run_native(prepared, tapes, COST_TIERS[0], run_id='same-native-fixture', compact=False)
    assert compact == full
    assert compact['policy']['version'] == 'subing_portfolio_one_lot_v3'
    assert Counter(fill['action'] for fill in compact['fills']) == {'OPEN': 2, 'CLOSE': 2}
