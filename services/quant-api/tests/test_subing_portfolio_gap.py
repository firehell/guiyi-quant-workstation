from datetime import timedelta
from types import SimpleNamespace
from copy import deepcopy

import pytest

from app import subing_portfolio_gap as gap
from app.api.subing_portfolio import project
from app.subing_model.store import digest
from app.subing_portfolio_journal import source_hashes
from guiyi_quant.indicators.subing_conditions import EntryWindow
from guiyi_quant.subing_demand_observer import Observer


def test_writer_pin_and_wrong_tail():
    from app.subing_paper_preflight import GAP_WRITER, NIGHT_WRITER
    # v2.0.125 excludes develop-only research. The running writer always
    # checks the complete set, including any new files in that checkout.
    current = source_hashes()
    released = {k: v for k, v in current.items()
                if not k.startswith("packages/quant-core/guiyi_quant/subing_original_")}
    assert digest(released) == NIGHT_WRITER
    if current != released:
        assert digest(current) != NIGHT_WRITER
    assert GAP_WRITER == '5436c9eab0ea772267609b5bbbfd003d623bffe2fbaf022495074095f5b6eb1d'
    assert GAP_WRITER != NIGHT_WRITER
    with pytest.raises(ValueError, match='PREFIX_DRIFT'):
        gap.verify_prefix(gap.RUN, [])
    assert not gap.approved_upgrade('another-run', {}, source_hashes())


@pytest.mark.parametrize('waiting', [None, {'day': '2026-12-22', 'open': '2026-12-23T01:00:00+00:00'}])
def test_discontinuous_observer_preserves_obligations(waiting):
    obs = Observer('V2705')
    obs.day = '2026-12-22' if waiting else '2026-12-23'
    obs.waiting, obs.position_id, obs.exit_required, obs.streak = waiting, 'held', True, 2
    obs.seen['retained'] = ('hash', {})
    model = SimpleNamespace(observer=obs, contract='V2705', pullback={'armed': True},
                            windows={'LONG': EntryWindow('V2705', gap.LAST, gap.LAST, 1)})
    gap.break_continuity(SimpleNamespace(accounts={'V2705': SimpleNamespace(model=model)}))
    assert obs.day is obs.last_eod_day is obs.waiting is None and obs.streak == 0
    assert obs.position_id == 'held' and obs.exit_required and 'retained' in obs.seen
    assert model.windows['LONG'].source_end is model.pullback is None
    at = (gap.END + timedelta(hours=6, minutes=1)).isoformat()
    decision = obs.apply(dict(event_id="first", kind="BAR", contract="V2705", price_at=at, observed_at=at,
        previous_trading_day="2026-12-23", trading_day="2026-12-24", regime="UNKNOWN", position_id="held",
        layers=[dict(id="held", side="LONG", quantity=1, price="5198")], mark="5199", multiplier="5"))
    assert decision["phase"] == "BAR_CLOSE" and obs.exit_required


@pytest.mark.parametrize('compact', [False, True])
def test_gap_hides_stale_valuation_and_incomplete_day(compact):
    day = str(gap.DAY)
    result = dict(accounts={}, daily={day: dict(equity='12', day_start='10')},
                  equity='12', margin='1', valuation_unproven=['V2705'])
    before = deepcopy(result)
    opts = dict(simulation=dict(realized='0', daily_equity=[dict(trading_day=day, equity='12')])) if compact else {}
    value = project(result, products=(), status="SESSION_CLOSED", trading_day=day,
                    observation_gap={"day":day}, **opts)
    assert value["day_net"] is value["account"]["equity"] is value["account"]["margin"] is None
    assert result == before
    if compact:
        assert value['simulation']['daily_equity'][0]['equity'] is value['simulation']['realized'] is None
    else:
        assert value['account']['daily'][day]['incomplete']


def test_simulation_separates_both_interrupted_days():
    days = [str(gap.DAY), str(gap.NIGHT_DAY)]
    result = dict(accounts={}, daily={k: dict(equity='12', day_start='10') for k in days},
                  equity='12', margin='0', valuation_unproven=[])
    before = deepcopy(result)
    metadata = dict(products=(), status="SESSION_BREAK", trading_day=days[-1],
                    observation_gaps=[dict(day=d) for d in days])
    full = project(result, **metadata)
    compact = project(result, **metadata, simulation=dict(realized='2', daily_equity=[
        dict(trading_day=d, equity='12') for d in days]))
    assert result == before
    assert full['day_net'] is compact['day_net'] is compact['simulation']['realized'] is None
    assert full['account']['equity'] == '12'
    assert all(item['incomplete'] and item['equity'] is None for item in full['account']['daily'].values())
    assert all(point['equity'] is None for point in compact['simulation']['daily_equity'])


def test_night_gap_is_bounded_by_the_two_sessions():
    for boundary in (gap.NIGHT_END, gap.REOPEN):
        with pytest.raises(ValueError, match="WINDOW_INVALID"):
            gap.night_event(None, boundary)
    with pytest.raises(ValueError, match="STATE_DRIFT"):
        gap.night_event(SimpleNamespace(run_id="different", portfolio=None), gap.REOPEN - timedelta(seconds=1))


def test_wrong_originals_do_not_touch_warmup_or_ledger(monkeypatch):
    from app import subing_portfolio_worker as worker
    monkeypatch.setattr(worker, "read_completed", lambda *args, **kw: ({}, "0-0"))
    monkeypatch.setattr(worker, "prime_factors", lambda *args: pytest.fail("warmed without proof"))
    with pytest.raises(ValueError, match="NIGHT_PROOF_DRIFT"):
        worker.prepare_night_resume(None, None, {}, {})


def test_0901_is_the_next_minute_without_changing_the_last_mark():
    from app.subing_portfolio_journal import PortfolioJournal
    first = gap.REOPEN + timedelta(minutes=1)
    journal = SimpleNamespace(day=gap.NIGHT_DAY, gap=True, night_gap=True,
        calendar_ends=(gap.NIGHT_LAST, gap.NIGHT_LAST + timedelta(minutes=1), gap.NIGHT_END, first),
        portfolio=SimpleNamespace(last_at=gap.NIGHT_LAST))
    assert PortfolioJournal._next_minute(journal, gap.NIGHT_DAY, None) == first
    assert journal.portfolio.last_at == gap.NIGHT_LAST
