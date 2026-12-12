from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from app.market_data.research_inputs import ResearchInputError
from scripts.research import subing_original_blind_holding18 as first
from scripts.research import subing_original_full_blind_holding as old
from scripts.research import subing_original_holding_path as path
from scripts.research import subing_original_pending_open as pending_open
from scripts.research import subing_original_review01_replay as opened
from tests.unit.subing_original.test_full_blind_holding import SESSION, SIGNAL, at, chart_row, minute
from tests.unit.subing_original.test_pending_open import OpenedMinutes


class Tape:
    def __init__(self, rows, frames, *, fail_at=None):
        self.rows = {row.execution.bar.bar_end: row for row in rows}
        self.frames = frames
        self.calls = []
        self.fail_at = fail_at
        self.failure = ResearchInputError("FIXTURE_MISSING_MINUTE")

    @contextmanager
    def source(self):
        yield self

    def next_endpoint(self, frequency, day, after):
        ends = self.rows if frequency.value == "1m" else self.frames[frequency.value]
        available = [end for end in ends if end > after and end in self.rows]
        if not available:
            raise ResearchInputError("FIXTURE_NO_FURTHER_ENDPOINT")
        end = min(available)
        return end, self.rows[end].execution.bar.trading_day

    def minute(self, endpoint, day):
        self.calls.append(("1m", endpoint))
        if endpoint == self.fail_at:
            raise self.failure
        row = self.rows[endpoint]
        assert row.execution.bar.trading_day == day
        return row

    def context(self, frequency, day, cutoff):
        self.calls.append((frequency.value, cutoff))
        frames = self.frames[frequency.value]
        assert cutoff in frames and frames[cutoff]["trading_day"] == day.isoformat()
        selected = [frames[at] for at in sorted(frames) if at <= cutoff][-28:]
        return selected, {"rank1": old.CONTRACT, "prefix_sha256": old.digest(old.encoded(selected))}


def _frames(rows):
    return {datetime.fromisoformat(row["bar_end"]): row for row in rows}


def _answer(packet, i, *, action="HOLD", quantity=None, handover=None, previous_low=False):
    return path.PathStep(packet, old.digest(f"question-{i}".encode()),
                         dict(action=action, quantity=quantity, handover_to=handover,
                              previous_low_confirmed=previous_low),
                         old.digest(f"answer-{i}".encode()))


def _run(case, model, packet, steps, tape, *, expected):
    tape.calls.clear()
    result = path.advance_path(case, model, packet, steps, tape)
    assert result["status"] == expected, result
    assert path.validate_path(case, model, packet, steps, last_packet=result) == result["projection"]
    return result


def _opening(case, model, identity, tape):
    packet = first._first_point(case, model, identity, {"status": model["status"]}, tape.source)
    assert packet["status"] == "AWAITING_ANSWER"
    assert path.validate_path(case, model, packet, (), last_packet=packet["first_management"]) == packet["first_management"]["projection"]
    return packet


def test_real_march_2_prefix_matches_frozen_first_and_uses_archived_owner_answers():
    case, model, anchor, rows, pairs, identity = opened._read_tape(old.OUTPUT)
    frames = {"15m": _frames(case["context"] + [p[-1] for p in pairs["15m"]]),
              "30m": _frames([pairs["30m"][0][0], *(p[-1] for p in pairs["30m"])])}
    tape = Tape((anchor, *rows), frames)
    packet = _opening(case, model, identity, tape)
    directory = old.case_directory(old.OUTPUT, case["case"])
    first_question, first_lock = old.read_json(directory / "step-0001.json")
    assert packet["first_management"]["forecast"] == first_question["forecast"]
    history = []
    question = packet["first_management"]
    for i, lock in ((1, first_lock), (2, old.read_json(directory / "step-0002.json")[1])):
        answer, answer_sha = old.read_json(directory / f"answer-{i:04d}.json")
        history.append(path.PathStep(question, lock, answer, answer_sha))
        question = _run(case, model, packet, history, tape, expected="AWAITING_ANSWER")
        assert datetime.fromisoformat(question["cutoff"]) == datetime.fromisoformat(pairs["15m"][i][-1]["bar_end"])
        assert all(at <= datetime.fromisoformat(question["cutoff"]) for _, at in tape.calls)
        assert question["forecast"]["owner_position"]["quantity"] == 4
        assert question["forecast"]["autonomous_model_decision"] is None
    assert question["first_question_policy"] == old.JM_15M_LONG_EXIT_V2
    assert question["holding_policy"] == path.POLICY


def _synthetic(*, independent=False, partial=False, clear_at_boundary=False, first_break=False):
    bars = []
    frames = {}
    seed = minute(0)
    for index in range(421):
        end = at(index)
        price = D(94 if first_break and index == 15 else 100 if index < 2 else 103)
        volume = D(2 if partial and index == 16 else 0 if (
            partial and 17 <= index <= 32 or clear_at_boundary and 16 <= index < 30
        ) else 9)
        bar = replace(seed.execution.bar, bar_end=end, confirmed_at=end, session_close_at=SESSION + timedelta(hours=8),
                      open=price, close=price, high=D(106), low=min(D(96), price), volume=volume)
        bars.append(replace(seed, received_at=end, execution=replace(seed.execution, bar=bar)))
    for width in (15, 30, 60):
        freq = f"{width}m"
        context = []
        older = chart_row(-width) | dict(low="96", high="106", trading_day=SESSION.date().isoformat())
        prior = chart_row(0) | dict(low="96", high="106", trading_day=SESSION.date().isoformat())
        if freq == "15m":
            context.extend((older, prior))
        else:
            end = SESSION
            context.append(prior | dict(bar_end=end.isoformat()))
        for index, row in enumerate(bars):
            clock = row.execution.bar.bar_end
            if index == 0 or (clock - SESSION) % timedelta(minutes=width):
                continue
            predecessor = datetime.fromisoformat(context[-1]["bar_end"])
            span = [item.execution.bar for item in bars if predecessor < item.execution.bar.bar_end <= clock]
            context.append(chart_row(index) | dict(open=str(span[0].open), close=str(span[-1].close),
                           low=str(min(item.low for item in span)), high="106", ema21=90.0 if first_break else 98.0,
                           volume=str(sum(item.volume for item in span)), trading_day=SESSION.date().isoformat()))
        frames[freq] = _frames(context)
    case = dict(case=SESSION.date().isoformat(), trading_day=SESSION.date().isoformat(), cutoff=SIGNAL.isoformat(),
                context=list(frames["15m"].values())[:2])
    model = dict(status="WAIT_CONFIRMATION", intent=None)
    if independent:
        model = dict(status="OPEN", intent=dict(product=old.PRODUCT, contract=old.CONTRACT, frequency="15m", side="LONG",
            trading_day=case["trading_day"], confirmed_at=case["cutoff"], bar_end=case["cutoff"], decision_id="model-actual"))
    identity = {"entry_owner_sha256": "a" * 64, "entry_model_sha256": "b" * 64}
    return case, model, identity, Tape(bars, frames)


def test_pending_clear_survives_hold_and_partial_fills_poll_until_flat():
    case, model, identity, tape = _synthetic(partial=True)
    packet = _opening(case, model, identity, tape)
    history = [_answer(packet["first_management"], 1, action="CLEAR")]
    pending = _run(case, model, packet, history, tape, expected="AWAITING_ANSWER")
    position = pending["forecast"]["owner_position"]
    assert position["quantity"] == position["pending"]["remaining"] == 2
    history.append(_answer(pending, 2))
    closed = _run(case, model, packet, history, tape, expected="FLAT")
    owner = next(iter(closed["projection"].values()))
    assert [fill["quantity"] for fill in owner["fills"]] == [4, 2, 2]
    assert [fill["bar_end"] for fill in owner["fills"][-2:]] == [at(16).isoformat(), at(33).isoformat()]
    assert tape.calls[-1] == ("1m", at(33))


def test_explicit_unsupported_handover_stops_before_reading_any_prices():
    case, model, identity, tape = _synthetic()
    packet = _opening(case, model, identity, tape)
    entry = _answer(packet["first_management"], 1, handover="30m")
    result = _run(case, model, packet, [entry], tape, expected="DATA_INSUFFICIENT")
    assert tape.calls == []
    assert result["reason"] == "HOLDING_PATH_OWNER_HANDOVER_UNPROVEN"
    assert result["answer_application"]["answer_sha256"] == entry.answer_sha256


def test_owner_first_reduction_decrements_only_on_the_following_executable_minute():
    case, model, identity, tape = _synthetic(first_break=True)
    packet = _opening(case, model, identity, tape)
    original = packet["first_management"]
    recommendation = original["forecast"]["given_owner_position"]["exit"]
    assert recommendation and (recommendation["action"], recommendation["quantity"]) == ("REDUCE", 1)
    history = [_answer(original, 1, action="REDUCE", quantity=1, previous_low=True)]
    after = _run(case, model, packet, history, tape, expected="AWAITING_ANSWER")
    assert after["forecast"]["owner_position"]["quantity"] == 3
    simulated = next(iter(after["projection"].values()))["fills"][-1]
    assert (simulated["action"], simulated["quantity"], simulated["fill_at"]) == ("REDUCE", 1, at(16).isoformat())


def test_owner_final_fill_and_independent_management_share_exactly_the_same_last_minute():
    case, model, identity, tape = _synthetic(independent=True, clear_at_boundary=True)
    packet = _opening(case, model, identity, tape)
    final = _run(case, model, packet, [_answer(packet["first_management"], 1, action="CLEAR")], tape, expected="FLAT")
    owner, independent = final["projection"].values()
    assert owner["position"]["quantity"] == 0 and independent["position"]["quantity"] == 4
    assert final["model_steps"][-1]["cutoff"] == owner["fills"][-1]["fill_at"] == at(30).isoformat()
    assert tape.calls[-1] == ("15m", at(30))


def test_model_hands_over_on_own_clock_when_owner_keeps_original_period():
    case, model, identity, tape = _synthetic(independent=True)
    packet = _opening(case, model, identity, tape)
    question, history = packet["first_management"], []
    for i in range(1, 8):
        history.append(_answer(question, i))
        question = _run(case, model, packet, history, tape, expected="AWAITING_ANSWER")
        if i == 6:
            assert set(question["contexts"]) == {"15m"}
            assert question["forecast"]["owner_position"]["basis"] == "15m"
            assert question["forecast"]["autonomous_model_position"]["basis"] == "30m"
            assert question["model_steps"][-1]["frequency"] == "30m"
    assert question["forecast"]["owner_position"]["basis"] == "15m"
    assert question["forecast"]["autonomous_model_position"]["basis"] == "30m"
    assert question["forecast"]["autonomous_model_decision"] is None


def test_hold_hands_15_to_30_and_60_only_after_typed_complete_sequences():
    case, model, identity, tape = _synthetic(independent=True)
    packet = _opening(case, model, identity, tape)
    question = packet["first_management"]
    history = []
    for i in range(1, 14):
        take = "30m" if i == 6 else "60m" if i == 13 else None
        if take:
            assert question["forecast"]["given_owner_position"]["handover"]["period"]["active_frequency"] == take
        if take == "60m":
            start = datetime.fromisoformat(question["cutoff"])
            short_tail = start + timedelta(minutes=15)
            sample = tape.frames["60m"][start]
            tape.frames["60m"][short_tail] = sample | {"bar_end": short_tail.isoformat(), "volume": "135"}
        history.append(_answer(question, i, handover=take))
        question = _run(case, model, packet, history, tape, expected="AWAITING_ANSWER")
    assert question["management_frequency"] == "60m"
    assert question["forecast"]["owner_position"]["basis"] == "60m"
    assert question["forecast"]["autonomous_model_position"]["basis"] == "60m"
    assert question["forecast"]["has_new_active_60m"]
    assert question["cutoff"] == short_tail.isoformat()
    assert question["schedule"]["owner"]["cutoff"] == question["schedule"]["model"][0]["cutoff"] == short_tail.isoformat()
    with pytest.raises(ValueError, match="SKIPPED_MODEL_MANAGEMENT"):
        path.validate_path(case, model, packet, history, last_packet=question | {"model_steps": []})


def test_real_opened_march_2_delayed_open_keeps_legacy_forecast_and_uses_actual_fill_clock():
    data = opened._read_tape(old.OUTPUT)
    source = OpenedMinutes(data, late_until="13:44")
    packet = pending_open.resolve(source.case, source.model, source.initialize(), source)
    assert packet["status"] == "AWAITING_ANSWER"
    assert len(packet["opening"]["minutes"]) == 15
    first_question = packet["first_management"]
    assert datetime.fromisoformat(first_question["cutoff"]) == source.at("14:00")
    restored = path.validate_path(source.case, source.model, packet, (), last_packet=first_question)
    assert restored == first_question["projection"]
    case, model, anchor, rows, pairs, _ = data
    frames = {"15m": _frames(case["context"] + [pair[-1] for pair in pairs["15m"]])}
    result = _run(case, model, packet, [_answer(first_question, 1)], Tape((anchor, *rows), frames),
                  expected="AWAITING_ANSWER")
    assert datetime.fromisoformat(result["cutoff"]) == source.at("14:15")


@pytest.mark.parametrize("failure", [ResearchInputError, path.MarketDataError, path.CatalogError, path.InfrastructureError])
def test_insufficient_minute_returns_retained_replayable_prefix(failure):
    case, model, identity, tape = _synthetic()
    packet = _opening(case, model, identity, tape)
    tape.fail_at = at(20)
    tape.failure = failure("FIXTURE_MISSING_MINUTE")
    result = _run(case, model, packet, [_answer(packet["first_management"], 1)], tape, expected="DATA_INSUFFICIENT")
    assert len(result["minutes"]) == 4
    assert result["reason"] == "FIXTURE_MISSING_MINUTE"
    assert tape.calls[-1] == ("1m", at(20))
    with pytest.raises(ValueError, match="OWNER_ANSWER_REQUIRED"):
        path.advance_path(case, model, packet, (), tape)
    with pytest.raises(ValueError, match="ANSWER_SCOPE"):
        path.advance_path(case, model, packet, [_answer(packet["first_management"], 1, action="UNSURE")], tape)
