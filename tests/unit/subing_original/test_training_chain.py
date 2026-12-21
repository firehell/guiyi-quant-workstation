from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_training_chain as chain

D = Decimal
AT = datetime(2026, 1, 12, 2, 15, tzinfo=UTC)


def test_trade_chains_change_remaining_only_after_a_fill():
    fills = [{
        'fill_at': (AT + timedelta(minutes=minute)).isoformat(), 'decision_id': f'decision-{minute}',
        'contract': 'JM2605', 'action': action, 'quantity': qty, 'gross': gross, 'fee': fee,
    } for minute, action, qty, gross, fee in ((1, 'OPEN', 4, 0, 4), (2, 'REDUCE', 1, 15, 2), (3, 'CLEAR', 3, 30, 7))]
    trade, = chain.trade_chains(fills)
    assert trade['status'] == 'CLOSED' and trade['net'] == D(32)
    assert [row['remaining_after_fill'] for row in trade['fills']] == [4, 3, 0]
    with pytest.raises(ValueError, match='EXIT_WITHOUT_OWNED_POSITION'):
        chain.trade_chains(fills[1:])


def test_reconciles_truncated_session_bucket_without_taking_minutes_of_previous_bar():
    trade_day = date(2026, 1, 12)
    opened = AT - timedelta(minutes=75)
    def row(at):
        return SimpleNamespace(execution=SimpleNamespace(bar=SimpleNamespace(
            bar_end=at, trading_day=trade_day, session_open_at=opened,
            open=D(100), high=D(105), low=D(99), close=D(102), volume=D(1),
        )))
    minutes = [row(opened + timedelta(minutes=lead)) for lead in range(1, 76)]
    window = chain.SessionWindow(opened, AT)
    sessions = {trade_day: (window,)}
    overlap = {}
    expected = set()
    for freq in chain.FREQS:
        previous = opened
        for stamp in chain.expected_intraday_ends((window,), freq):
            proposed = {'trading_day': str(trade_day), 'open': '100', 'high': '105', 'low': '99', 'close': '102',
                        'volume': str(int((stamp - previous) / timedelta(minutes=1)))}
            overlap.setdefault(stamp, {})[freq] = ({'bar_end': previous.isoformat()}, proposed)
            expected.add((freq, stamp))
            previous = stamp
    assert chain._validate_overlapping_bars(overlap, minutes, sessions) == expected
    with pytest.raises(ValueError, match='SOURCE_MINUTE_SCOPE'):
        chain._validate_overlapping_bars(overlap, minutes[:-2] + minutes[-1:], sessions)
    with pytest.raises(ValueError, match='SOURCE_MINUTE_SCOPE'):
        chain._validate_overlapping_bars(overlap, minutes[:-1], sessions)
    del overlap[AT]['30m']
    with pytest.raises(ValueError, match='ENDPOINT_COVERAGE missing=1'):
        chain._validate_overlapping_bars(overlap, minutes, sessions)


def test_trade_scope_has_only_opened_archive_and_recomputes_all_golden_crosses():
    if not chain.MODEL.is_file() or not chain.archive.ARCHIVE.is_dir():
        pytest.skip('local opened Original archives unavailable')
    model, rows, since, sources = chain.load_inputs()
    events, candidates, structures = chain._decision_rows(rows, since, sources)
    assert len(candidates) == 35
    assert model.model_sha256 == chain.MODEL_SHA
    assert all(since <= date.fromisoformat(facts.trading_day) <= chain.THROUGH for facts in candidates.values())
    assert any(at.astimezone(chain.archive.TZ).hour >= 21 for at in candidates)
    at, _ = next(iter(candidates.items()))
    assert events[at]['15m'] and structures['15m', at].cross == 'GOLDEN'


def test_only_actual_predictions_can_create_scoped_simulation_intents():
    if not chain.MODEL.is_file() or not chain.archive.ARCHIVE.is_dir():
        pytest.skip('local opened Original archives unavailable')
    model, rows, since, sources = chain.load_inputs()
    _, candidates, _ = chain._decision_rows(rows, since, sources)
    at, facts, forecast = next((at, facts, predicted) for at, facts in candidates.items()
                               if (predicted := chain.entry.evaluate_learned_entry(model, facts, as_of=at)).status == 'OPEN')
    simulated = chain._offline_intent(forecast, facts)
    assert simulated.confirmed_at == at and simulated.decision_id.startswith(f'{chain.RUN_ID}:SIMULATION_ONLY:')
    alternative = chain.entry.evaluate_learned_entry(model, facts, as_of=at, counterfactual_volume=facts.actual_volume)
    assert alternative.status == 'OPEN' and chain._offline_intent(alternative, facts) is None
