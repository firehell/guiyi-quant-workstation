from argparse import ArgumentParser
from contextvars import Context
from datetime import date
from types import SimpleNamespace

import pytest

from scripts.research.subing_v5_holding import jm_holding_rules, v5_holding_study
from scripts.research.subing_v5_transfer import TransferCosts


def test_holding_rule_binding_is_local_and_preserves_real_physical_identity():
    assert jm_holding_rules('jm', 'JM2405')
    assert not jm_holding_rules('fg', 'FG2405')
    with pytest.raises(RuntimeError):
        with v5_holding_study('fg', ('FG2405',)):
            assert jm_holding_rules('fg', 'FG2405')
            assert not jm_holding_rules('fg', 'FG2401')
            assert not jm_holding_rules('ma', 'FG2405')
            assert not Context().run(jm_holding_rules, 'fg', 'FG2405')
            raise RuntimeError('interrupted')
    assert not jm_holding_rules('fg', 'FG2405')


@pytest.mark.parametrize('product,contract', [('fg','MA2405'), ('ma','MA2505'), ('rb','RB2405'), ('v','V2400')])
def test_unadmitted_market_or_contract(product, contract):
    with pytest.raises(ValueError, match='SUBING_TRANSFER_SCOPE'):
        with v5_holding_study(product, [contract]):
            pytest.fail('invalid contract admitted')


def test_minimum_open_and_partial_close_have_distinct_order_bounds():
    d = date(2024, 1, 2)
    limits = SimpleNamespace(minimum_market_bounds={d:(4,1,200)}, quantity_limits={d:(4,200,1000)})
    admit = TransferCosts.order_quantity_admitted
    assert not admit(limits, d, 1, opening=True, opened_today=0)
    assert admit(limits, d, 1, opening=False, opened_today=1000)
    assert admit(limits, d, 16, opening=True, opened_today=984)
    assert not admit(limits, d, 16, opening=True, opened_today=985)
    assert not admit(limits, d, 201, opening=False, opened_today=0)


def test_roll_handoff_cancels_exact_old_open_before_clearing_native_queue():
    from datetime import datetime, timezone
    from app.backtest_center.subing_jm_native import SubingLeg, SubingRun
    from app.backtest_center.errors import BacktestError

    run, leg = object.__new__(SubingRun), object.__new__(SubingLeg)
    cancellations = []
    opens = {'SA2401': SimpleNamespace(decision_id='original')}
    run.policy = SimpleNamespace(book=SimpleNamespace(pending_opens=opens),
                                 managers={'SA2401': SimpleNamespace(cancel=cancellations.append)})
    leg.contract, leg.manager, leg.orders = 'SA2401', run, {}
    leg.witness = SimpleNamespace(realized_cash=900, quantity=lambda: 0)
    run.legs = [leg, SimpleNamespace(witness=SimpleNamespace())]
    run.active, run.rollovers, run.positions = 0, [{}], dict
    at = datetime(2023, 12, 6, 13, tzinfo=timezone.utc)
    attempt = leg.pending = dict(role='OPEN', decision='unrelated')
    with pytest.raises(BacktestError, match='ROLL_PENDING_IDENTITY'):
        run.handoff(at)
    assert not cancellations and opens and run.active == 0
    attempt['decision'] = 'original'
    run.handoff(at)
    assert not opens and leg.pending is None and run.active == 1
    assert attempt['reason'] == 'ROLLOVER' and run.legs[1].witness.realized_cash == 900
    event, = cancellations
    assert (event.decision_id, event.at, event.reason) == ('original', at, 'ROLLOVER')


def test_directional_v5_partitions_before_applications_and_keeps_yellow_longs():
    from scripts.research.subing_v5_transfer import entry_schedule
    from app.backtest_center.errors import BacktestError

    candidates = {1: dict(side='LONG', color='LONG'), 2: dict(side='LONG', color='SHORT'),
                  3: dict(side='SHORT', color='LONG'), 4: dict(side='SHORT', color='SHORT')}
    assert entry_schedule(candidates, 'V2') == candidates
    assert list(entry_schedule(candidates, 'V5')) == [1, 2, 4]
    assert list(entry_schedule(candidates, 'V5_LONG')) == [1, 2]
    assert list(entry_schedule(candidates, 'V5_SHORT')) == [4]
    with pytest.raises(BacktestError, match='ENTRY_VARIANT'):
        entry_schedule(candidates, 'unknown')


def test_one_sided_audit_rejects_other_direction_before_accounting():
    from scripts.research.subing_v5_audit import reconcile

    signal = dict(at='2024-03-01T02:15:00+00:00', known60='2024-03-01T02:00:02+00:00',
                  side='SHORT', color='SHORT', wait=0)
    report = dict(filters=[signal], applications=[dict(signal, status='QUEUED')])
    with pytest.raises(ValueError, match='V5_POLICY'):
        reconcile(dict(report=report), 'V5_LONG')


def test_independent_study_cutoff_does_not_relax_original_bar_clock():
    from datetime import timedelta
    from scripts.research.subing_adaptive_regime59 import Bar, STOP, TICK

    end = STOP + timedelta(days=2) - TICK
    row = dict(bar_end=end.isoformat(), confirmed_at=(end+TICK).isoformat(), completed=True,
               source='bar', epoch=1, high='11', low='9', close='10', volume='10', ema='10',
               factor_ready=True, quality='VERIFIED')
    with pytest.raises(ValueError, match='REGIME59_BAR_CLOCK'):
        Bar.read(row)
    assert Bar.read(row, stop=end+TICK).end == end
    with pytest.raises(ValueError, match='REGIME59_BAR_CLOCK'):
        Bar.read(dict(row, confirmed_at=end.isoformat()), stop=end+TICK)
    with pytest.raises(ValueError, match='REGIME59_BAR_CLOCK'):
        Bar.read(row, stop=end)


@pytest.mark.parametrize('product,contract,day,tick', [
    ('lc','LC2401',date(2023,12,8),50), ('p','P2305',date(2023,3,3),2),
    ('ps','PS2605',date(2025,12,12),5),
])
def test_batch_uses_execution_day_price_grid(product, contract, day, tick):
    from decimal import Decimal as D
    from scripts.research.subing_v5_batch import native_facts

    packet = SimpleNamespace(slice_hash='slice',days={day:SimpleNamespace(
        limit_up=D('11000'),limit_down=D('9000'),previous_settlement=D('10000'))})
    row = dict(commission_type='by_volume',open_commission='1', close_commission='2',
               close_commission_today='3',long_margin_ratio='.1', short_margin_ratio='.2')
    costs = SimpleNamespace(rows={day:row},rows_sha256='cost', contract=contract)
    facts = native_facts(product,day,packet,costs)
    assert facts.tick_size == tick
    assert facts.physical_contract == contract and facts.trading_day == day
    assert facts.fees.open_per_contract == 1 and facts.fees.close_today_per_contract == 3
    with pytest.raises(ValueError, match='FEE_TYPE'):
        native_facts(product,day,packet,SimpleNamespace(rows={day:dict(row,commission_type='unknown')},
                                                       rows_sha256='cost', contract=contract))


@pytest.mark.parametrize('stress,expected', [(False, (1,)), (True, (1, 2))])
def test_v5_batch_uses_primary_tick_and_separate_stress_receipts(tmp_path, monkeypatch, stress, expected):
    import json
    from scripts.research import subing_v5_batch as batch

    monkeypatch.setattr(batch, 'OUT', tmp_path)
    monkeypatch.setattr(batch.transfer, 'inputs', lambda *args, **kwargs: ([], [], []))
    monkeypatch.setattr(batch, 'attach', lambda *args, **kwargs: ({}, (), {}, {}))

    def record(*args, **kwargs):
        ticks = batch.transfer.slippage_scenarios(args[-1])
        assert ticks == expected
        return {('V5', tick): f'run-{tick}' for tick in ticks}

    monkeypatch.setattr(batch.transfer, 'dispatch', record)
    parser = ArgumentParser()
    batch.transfer.add_stress_option(parser)
    parser.set_defaults(revision=False, check=False)
    options = parser.parse_args(['--stress'] if stress else [])
    batch.execute('jm', {'status': 'PINNED'}, tmp_path, options)
    receipt, = (tmp_path/'receipts').iterdir()
    assert json.loads(receipt.read_bytes()) == {str(tick): f'run-{tick}' for tick in expected}
    assert not (tmp_path/'pairs').exists()
