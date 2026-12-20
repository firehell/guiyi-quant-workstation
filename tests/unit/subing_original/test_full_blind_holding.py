from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionBar, ExecutionFacts, StrategyBar
from guiyi_quant.subing_original.account import ExecutionMinute
from scripts.research import subing_original_full_blind_holding as h


SESSION = datetime(2026, 1, 26, 1, tzinfo=UTC)
SIGNAL = SESSION + timedelta(minutes=15)


def at(index):
    return SIGNAL + timedelta(minutes=index)


def minute(index, *, volume=9):
    end, day, close = at(index), SESSION.date(), D(100)
    fee = FeeSchedule(D(0), D(1), D(0), D(2), D(0), D(3), "fixture-fee")
    facts = ExecutionFacts("JM2605", day, D(1), D(10), D(100), D(".1"), D(".1"),
                           D(200), D(10), fee, "fixture-terms")
    bar = StrategyBar("jm", "JM2605", "1m", end, day, close, D(104), D(96), close, D(volume), None,
                      "fixture-minute", end, session_open_at=SESSION, session_close_at=SESSION+timedelta(hours=3))
    return ExecutionMinute(ExecutionBar(bar, facts), end, SESSION, True, 1, 1000)


def chart_row(number, *, close="100", low="99", ema21=98.0):
    return {"bar_end": at(number).isoformat(), "close": close, "low": low, "high": "103",
            "open": "100", "volume": "12", "ema21": ema21, "dif": 1.0, "dea": 0.5}


def study():
    return h.Study(
        {"case": SESSION.date().isoformat(), "trading_day": SESSION.date().isoformat(),
         "cutoff": SIGNAL.isoformat(), "context": [chart_row(0)]},
        {"status": "WAIT_CONFIRMATION", "intent": None},
        {"entry_owner_sha256": "owner", "entry_model_sha256": "model"},
    )


class FixtureSource:
    def __init__(self, *, opening_volume=9, closing_volume=9):
        self.calls = []
        self.opening_volume = opening_volume
        self.closing_volume = closing_volume

    def next_endpoint(self, frequency, day, after):
        if frequency.value == "1m":
            return after+timedelta(minutes=1), day
        number = (after-SIGNAL)//timedelta(minutes=15)+1
        return at(number*15), day

    def minute(self, endpoint, day):
        index = (endpoint-SIGNAL)//timedelta(minutes=1)
        self.calls.append(("1m", index))
        volume = self.opening_volume if index == 1 else self.closing_volume if index == 16 else 9
        return minute(index, volume=volume)

    def context(self, frequency, day, cutoff):
        index = (cutoff-SIGNAL)//timedelta(minutes=1)
        self.calls.append((frequency.value, index))
        return [chart_row(index-15), chart_row(index, close="98", low="96", ema21=97.0)], {"fixture": True}


def take_answer(**changes):
    return {"action": "HOLD", "quantity": None, "handover_to": None,
            "previous_low_confirmed": False, **changes}


def test_next_advances_one_complete_chart_and_keeps_model_recommendation_out_of_owner_state():
    current, source = study(), FixtureSource()
    packet = h.opening_packet(current, source)
    assert packet["status"] == "OPEN_FILLED"
    assert [(fill.bar_end, fill.quantity) for fill in current.owner.fills] == [(at(1), 4)]
    assert not current.model.fills
    step = h.capture_packet(current, source, {"15m": [chart_row(0)]})
    assert step["cutoff"] == at(15).isoformat()
    assert [(freq, row) for freq, row in source.calls if row > 15] == []
    assert step["forecast"]["given_owner_position"]["exit"]["action"] == "REDUCE"
    assert step["forecast"]["autonomous_model_decision"] is None
    current.answer(take_answer(), "explicit-owner-hold")
    assert current.owner_state.quantity == 4 and current.owner_state.exit_state.pending is None
    assert current.owner_state.continuation.protection_failed_at == at(15)
    assert current.owner_state.continuation.effective_exit_at is None
    assert current.owner_confirmed_previous_low_count == 0


def test_owner_close_updates_only_after_valid_partial_minute_fills_and_reads_no_later_chart():
    current, source = study(), FixtureSource(closing_volume=2)
    h.opening_packet(current, source)
    h.capture_packet(current, source, {"15m": [chart_row(0)]})
    current.answer(take_answer(action="CLEAR"), "owner-clear")
    assert current.owner_state.quantity == 4 and current.owner_state.exit_state.pending.remaining == 4
    closed = h.capture_packet(current, source, {})
    assert closed["status"] == "FLAT"
    assert [(fill.bar_end, fill.quantity) for fill in current.owner.fills] == [(at(1), 4), (at(16), 2), (at(17), 2)]
    assert source.calls[-1] == ("1m", 17)
    assert not current.model.fills and current.owner_state.exit_state is None


def test_seal_restores_deterministically_and_waits_for_explicit_resolution(tmp_path):
    current, source = study(), FixtureSource()
    opened = h.opening_packet(current, source)
    h.publish(tmp_path/"open.json", h.encoded({"identity": current.identity, "model_commit": h.MODEL, **opened}))
    parent = h.digest((tmp_path/"open.json").read_bytes())
    step = h.capture_packet(current, source, {"15m": [chart_row(0)]})
    content = h.lock_bytes(1, step, parent=parent)
    lock = h.digest(content)
    h.publish(tmp_path/"step-0001.json", content)
    h.publish(tmp_path/"step-0001.png", b"chart-artifact")
    h.publish_commitment(tmp_path, 1, lock)
    h.publish_commitment(tmp_path, 1, lock)
    h.seal_answer(tmp_path, 1, step, lock, action="UNSURE", quantity=None, handover=None, previous_low=False,
                  response="还不确定")
    number, _, _, waiting = h.restore(tmp_path, study(), opened | {"identity": current.identity, "model_commit": h.MODEL})
    assert number == 1 and waiting[0]["status"] == "OWNER_ACTION_UNRESOLVED"
    h.seal_answer(tmp_path, 1, step, lock, action="HOLD", quantity=None, handover=None, previous_low=False,
                  response="先持有")
    rebuilt = study()
    number, _, _, waiting = h.restore(tmp_path, rebuilt, opened | {"identity": current.identity, "model_commit": h.MODEL})
    assert number == 2 and waiting is None
    assert rebuilt.owner_state.quantity == 4
    assert len(rebuilt.owner.fills) == 1 and not rebuilt.model.fills


def test_initial_rejection_only_terminates_if_no_fill_and_the_owner_order_has_a_terminal_event():
    current, source = study(), FixtureSource(opening_volume=2)
    assert h.opening_status(current) == "OPEN_NOT_PROVEN"
    packet = h.opening_packet(current, source)
    assert packet["status"] == "OPEN_TERMINATED_NO_FILL"
    assert not current.owner.fills and not current.owner.pending_opens
    assert current.owner.order_events[-1].reason == "INSUFFICIENT_VOLUME_FOR_OPEN"


def test_owner_can_acknowledge_a_price_break_on_model_abstention_without_assigning_a_model_fill():
    current = study()
    h.opening_packet(current, FixtureSource())
    older = chart_row(0) | {"dif": 1.0, "dea": 0.5}
    latest = chart_row(15, close="98", ema21=97.0) | {"dif": -1.0, "dea": 0.0}
    forecast = current.question({"15m": [older, latest]}, at(15))
    assert forecast["given_owner_position"]["status"] == "WAIT_EVIDENCE"
    current.answer(take_answer(action="REDUCE", quantity=1, previous_low_confirmed=True), "owner-first-low")
    assert current.owner_state.quantity == 4 and not current.model.fills
    assert current.owner_state.exit_state.first_break_at == at(15)
    assert current.owner_confirmed_previous_low_count == 1
    assert current.owner_state.exit_state.pending.reasons == ("OWNER_SEALED_EXIT",)


def test_30m_handover_waits_for_a_new_completed_30m_candle():
    current = study()
    h.opening_packet(current, FixtureSource())
    for number in range(1, 7):
        cutoff = number*15
        forecast = current.question({"15m": [chart_row(cutoff-15), chart_row(cutoff)]}, at(cutoff))
        current.answer(take_answer(handover_to="30m" if number == 6 else None), f"answer-{number}")
    assert forecast["given_owner_position"]["status"] == "HANDOVER"
    assert current.owner_state.period.active_frequency == "30m"
    contexts = {"15m": [chart_row(90), chart_row(105)], "30m": [chart_row(60), chart_row(90, close="96")]}
    stale = current.question(contexts, at(105))
    assert stale["has_new_active_30m"] is False
    assert stale["given_owner_position"]["status"] == "HOLD"
    current.answer(take_answer(), "no-new-30m")
    contexts = {"15m": [chart_row(105), chart_row(120)], "30m": [chart_row(90), chart_row(120, close="96")]}
    fresh = current.question(contexts, at(120))
    assert fresh["has_new_active_30m"] is True
    assert fresh["given_owner_position"]["status"] == "WAIT_EVIDENCE"
