"""Replay an answered, sealed holding prefix and prepare at most one more question."""

from dataclasses import dataclass, fields, replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import re

from app.market_data.catalog import CatalogError
from app.market_data.domain import BarFrequency
from app.market_data.errors import InfrastructureError
from app.market_data.market_data_service import MarketDataError
from app.market_data.research_inputs import ResearchInputError, safe_diagnostic
from guiyi_quant import subing_original_jm_research_v3 as reviewed
from guiyi_quant.subing_original.account import SubmitExit
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState
from guiyi_quant.subing_original.exits import ExitObligation, JM_15M_LONG_EXIT_V2
from scripts.research import subing_original_blind_holding18 as first
from scripts.research import subing_original_full_blind_holding as old


FIRST_POLICY = JM_15M_LONG_EXIT_V2
POLICY = reviewed.POLICY
FREQUENCIES = {"15m": BarFrequency.M15, "30m": BarFrequency.M30, "60m": BarFrequency.H1}
ONE_MINUTE = timedelta(minutes=1)


@dataclass(frozen=True)
class PathStep:
    packet: dict
    question_sha256: str
    answer: dict
    answer_sha256: str


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _time(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError("HOLDING_PATH_NAIVE_TIME")
    return at


def _scheduled(fact):
    return _time(fact["cutoff"]), date.fromisoformat(fact["trading_day"]), fact["frequency"]


def _schedule_entry(due):
    end, day, frequency = due
    return dict(cutoff=end.isoformat(), trading_day=day.isoformat(), frequency=frequency)


def _answer_fields(entry, quantity):
    answer = entry.answer
    action = answer["action"]
    requested = answer["quantity"]
    handover = answer["handover_to"]
    if (not _sha(entry.answer_sha256) or not _sha(entry.question_sha256)
            or answer.get("step_sha256", entry.question_sha256) != entry.question_sha256
            or action not in ("HOLD", "REDUCE", "CLEAR")
            or (not (type(requested) is int and 0 < requested < quantity) if action == "REDUCE" else requested is not None)
            or handover is not None and (handover not in ("30m", "60m") or action != "HOLD")
            or type(answer["previous_low_confirmed"]) is not bool):
        raise ValueError("HOLDING_PATH_ANSWER_SCOPE")
    return action, requested, handover


def _same_minute(row, end, day, previous):
    bar = row.execution.bar
    start = previous.bar_end if previous.session_open_at == bar.session_open_at else bar.session_open_at
    if (end != bar.bar_end or end != start + ONE_MINUTE or row.received_at != end
            or bar.trading_day != day or row.execution.facts.physical_contract != old.CONTRACT
            or (bar.product, bar.physical_contract, bar.frequency) != (old.PRODUCT, old.CONTRACT, "1m")
            or not row.active_rank1 or day < previous.trading_day or not bar.session_open_at < end <= bar.session_close_at
            or bar.session_open_at != previous.session_open_at and bar.session_open_at < previous.bar_end):
        raise ResearchInputError("HOLDING_PATH_MINUTE_GAP_OR_OLD_LEG_UNPROVEN")


def _read_context(frequency, cutoff, context, evidence, minutes, previous_context):
    ends = [_time(bar["bar_end"]) for bar in context]
    if not _sha(evidence.get("prefix_sha256")) or evidence.get("rank1") != old.CONTRACT:
        raise ResearchInputError("HOLDING_PATH_CONTEXT_IDENTITY")
    if len(ends) < 2 or ends[-1] != cutoff or any(a >= b for a, b in zip(ends, ends[1:])):
        raise ResearchInputError("HOLDING_PATH_CONTEXT_CLOCK")
    if previous_context:
        old_by_end = {row["bar_end"]: row for row in previous_context}
        overlap = [row for row in context if row["bar_end"] in old_by_end]
        if (not overlap or overlap[-1] != previous_context[-1]
                or any(row != old_by_end[row["bar_end"]] for row in overlap)):
            raise ResearchInputError("HOLDING_PATH_REVISED_PREFIX")
    current = context[-1]
    last = minutes[cutoff].execution.bar
    start = max(ends[-2], last.session_open_at)
    count = (cutoff - start) // ONE_MINUTE
    if not 1 <= count <= int(frequency[:-1]) or start + count * ONE_MINUTE != cutoff:
        raise ResearchInputError("HOLDING_PATH_AGGREGATION_WIDTH")
    candidates = [minutes.get(start + index * ONE_MINUTE) for index in range(1, count + 1)]
    if any(row is None or row.execution.bar.session_open_at != last.session_open_at
           or row.execution.bar.trading_day != last.trading_day for row in candidates):
        raise ResearchInputError("HOLDING_PATH_AGGREGATION_MINUTES")
    span = [row.execution.bar for row in candidates]
    prices = (span[0].open, max(bar.high for bar in span), min(bar.low for bar in span),
              span[-1].close, sum(bar.volume for bar in span))
    if (current["trading_day"] != last.trading_day.isoformat()
            or prices != tuple(D(current[k]) for k in ("open", "high", "low", "close", "volume"))):
        raise ResearchInputError("HOLDING_PATH_AGGREGATION_VALUES")
    return start


def _promote(state, observation):
    """Transfer the completed legacy first decision without replaying it under a newer rule."""
    if not state.quantity:
        return state
    progress = state.continuation
    active = state.period.active_frequency == "15m"
    technical = state.exit_state
    guard = reviewed.HoldingProgress(
        qualified_run=progress.qualified_run if active else 0,
        handover_blocked=active and (progress.opening_sequence_unproven_at is not None or
                                    progress.effective_exit_at is not None and progress.protection_failed_at is None),
        restarted_15m=active and progress.protection_failed_at is not None,
        prior_low_sequence_proven=not active or progress.opening_sequence_unproven_at is None,
        last_close=observation.close if active and technical.last_bar_end == observation.bar_end else None,
    )
    return reviewed.JmResearchState(**{field.name: getattr(state, field.name) for field in fields(DecisionState)},
                                    holding_progress=guard)


class _Replay:
    def __init__(self, case, opening_model, packet):
        self.study = old.Study(case, opening_model, packet["identity"])
        self.minutes = {}
        self.contexts = {"15m": case["context"]}
        self.model_contexts = dict(self.contexts)
        self.answer_application = None
        self.preview = None
        if packet["model_commit"] != old.MODEL or packet["status"] != "AWAITING_ANSWER":
            raise ValueError("HOLDING_PATH_FIRST_PACKET")
        opening = packet["opening"]
        anchor = old.recorded_minute(opening["anchor"])
        bar = anchor.execution.bar
        if ((bar.product, bar.physical_contract, bar.frequency) != (old.PRODUCT, old.CONTRACT, "1m")
                or anchor.received_at != self.study.signal or anchor.facts_known_at > self.study.signal):
            raise ValueError("HOLDING_PATH_SIGNAL_ANCHOR")
        self.study.open_requests(anchor)
        self.minutes[self.study.signal] = anchor
        for record in opening["minutes"]:
            if self.study.owner_state.quantity:
                raise ValueError("HOLDING_PATH_OPENING_AFTER_FILL")
            self.take_minute(old.recorded_minute(record))
        if (opening["status"] != "OPEN_FILLED" or self.study.projection() != opening["projection"]
                or old.opening_status(self.study) != "OPEN_FILLED"):
            raise ValueError("HOLDING_PATH_OPENING_DRIFT")
        fill_bar = self.study.owner.last_at
        question = packet["first_management"]
        target = _time(question["cutoff"])
        if not question["minutes"] or target <= fill_bar:
            raise ValueError("HOLDING_PATH_LEGACY_FIRST_CLOCK")
        for record in question["minutes"]:
            row = old.recorded_minute(record)
            self.take_minute(row)
            if _complete_width(self.study.owner_state, row.execution.bar) and self.study.owner.last_at != target:
                raise ValueError("HOLDING_PATH_SKIPPED_FIRST_MANAGEMENT")
        context = question["contexts"]["15m"]
        _read_context("15m", target, context, question["provenance"]["15m"], self.minutes, self.contexts["15m"])
        original_states = dict(self.study.states)
        if self.study.owner.last_at != target or self.study.question(question["contexts"], target) != question["forecast"]:
            raise ValueError("HOLDING_PATH_LEGACY_FORECAST_DRIFT")
        if self.study.projection() != question["projection"]:
            raise ValueError("HOLDING_PATH_LEGACY_PROJECTION_DRIFT")
        _, _, observation = self.study.pending_question
        self.first_bridge = {
            scope: self._first_comparison(original_states[account.run_id], question["forecast"][key], observation)
            for scope, account, key in (
                ("given_owner_position", self.study.owner, "given_owner_position"),
                ("autonomous_model", self.study.model, "autonomous_model_decision"),
            )
        }
        self.contexts["15m"] = self.model_contexts["15m"] = context
        self.current = question
        self.number = 1

    @staticmethod
    def _first_comparison(before, frozen, observation):
        if not before.quantity:
            return None
        if before.exit_state.last_confirmed_at is None:
            before = replace(before, exit_state=replace(before.exit_state, last_bar_end=None))
        frame = DecisionFrame(observation.confirmed_at, exit=observation)
        newer = reviewed.advance_jm_research(_promote(before, observation), frame).decision
        return dict(frozen=frozen, reviewed_counterfactual=old.decision_view(newer),
                    same_status_and_action=(frozen["status"], frozen["exit"] and frozen["exit"]["action"],
                                            frozen["exit"] and frozen["exit"]["quantity"]) ==
                    (newer.status, newer.exit and newer.exit.action, newer.exit and newer.exit.quantity))

    def take_minute(self, row):
        last = self.study.owner.last_at
        bar = row.execution.bar
        _same_minute(row, bar.bar_end, bar.trading_day, self.minutes[last].execution.bar)
        self.study.apply_minute(row)
        self.minutes[bar.bar_end] = row

    def decide(self, account, frequency, cutoff, context, evidence):
        state = self.study.states[account.run_id]
        if (not state.quantity or state.period.active_frequency != frequency or cutoff <= state.period.active_since
                or self.study.owner.last_at != cutoff):
            raise ValueError("HOLDING_PATH_ACTIVE_MANAGEMENT")
        book = self.contexts if account is self.study.owner else self.model_contexts
        start = _read_context(frequency, cutoff, context, evidence, self.minutes, book.get(frequency))
        observation = old.technical_observation(context, frequency, cutoff + old.TIME_TICK)
        mark = self.minutes[cutoff]
        held = account.positions[old.CONTRACT]
        floating = sum((mark.execution.bar.close - lot.price) * lot.quantity * mark.execution.facts.multiplier
                       for lot in held.lots)
        frame = DecisionFrame(observation.confirmed_at, exit=observation, gross_floating=floating, mark_at=mark.received_at)
        forecast = reviewed.advance_jm_research(
            state, frame, active_bar_started_at=start, previous_close=D(context[-2]["close"]),
        ).decision
        book[frequency] = context
        return forecast, observation

    def model_point(self, frequency, cutoff, context, evidence):
        account = self.study.model
        before = self.study.states[account.run_id]
        forecast, _ = self.decide(account, frequency, cutoff, context, evidence)
        self.study.states[account.run_id] = forecast.state
        if forecast.status == "EXIT_INTENT":
            account.apply(SubmitExit(forecast.exit))
        return dict(cutoff=cutoff.isoformat(), frequency=frequency, context=context, provenance=evidence,
                    position=old.position_view(before), decision=old.decision_view(forecast))

    def question(self, frequency, cutoff, context, evidence, model_point):
        before = self.study.owner_state
        forecast, observation = self.decide(self.study.owner, frequency, cutoff, context, evidence)
        self.preview = before, forecast, observation
        independent = self.study.states[self.study.model.run_id]
        return dict(owner_position=old.position_view(before),
                    owner_confirmed_previous_low_count=self.study.owner_confirmed_previous_low_count,
                    management_frequency=frequency, has_new_active_30m=frequency == "30m",
                    has_new_active_60m=frequency == "60m", given_owner_position=old.decision_view(forecast),
                    autonomous_model_position=model_point["position"] if model_point else old.position_view(independent),
                    autonomous_model_decision=model_point["decision"] if model_point else None)

    def answer(self, entry):
        if self.current != entry.packet or self.current["status"] != "AWAITING_ANSWER":
            raise ValueError("HOLDING_PATH_ANSWER_WRONG_QUESTION")
        before = self.study.owner_state
        action, requested, handover = _answer_fields(entry, before.quantity)
        if self.number == 1:
            _, proposal, bar = self.study.pending_question
        else:
            _, proposal, bar = self.preview
        broken = bar.previous_low is not None and bar.close < bar.previous_low
        if entry.answer["previous_low_confirmed"] and not broken:
            raise ValueError("HOLDING_PATH_PREVIOUS_LOW_UNPROVEN")
        self.answer_application = dict(question_sha256=entry.question_sha256, answer_sha256=entry.answer_sha256,
                                       action=action, handover_to=handover, status="APPLIED")
        if handover and (before.exit_state.pending or proposal.handover is None or proposal.status != "HANDOVER"
                         or proposal.handover.period.active_frequency != handover):
            self.answer_application["status"] = "HANDOVER_REQUEST_NOT_SUPPORTED"
            return
        if self.number == 1:
            self.study.answer(entry.answer, entry.answer_sha256)
            for account in (self.study.owner, self.study.model):
                self.study.states[account.run_id] = _promote(self.study.states[account.run_id], bar)
        else:
            self._apply_reviewed_answer(entry, before, proposal, bar, broken, action, requested, handover)
        if handover:
            self.study.owner_confirmed_previous_low_count = 0
        if action in ("CLEAR", "REDUCE") and self.study.owner.pending_exits[old.CONTRACT].evidence_ids[0] != entry.answer_sha256:
            self.answer_application["status"] = "EXISTING_EXIT_RETAINED"
        self.number += 1

    def _apply_reviewed_answer(self, entry, before, proposal, bar, broken, action, requested, handover):
        if handover:
            self.study.states[self.study.owner.run_id] = proposal.state
            return
        pending = before.exit_state.pending
        state = proposal.state
        if proposal.status == "HANDOVER":
            progress = replace(before.holding_progress, qualified_run=before.holding_progress.qualified_run + 1,
                               last_close=bar.close)
            held = replace(before.exit_state, last_confirmed_at=bar.confirmed_at, last_bar_end=bar.bar_end)
            state = replace(before, as_of=bar.confirmed_at, exit_state=held, holding_progress=progress)
        confirmed_low = entry.answer["previous_low_confirmed"]
        held = replace(state.exit_state, pending=pending, first_break_at=before.exit_state.first_break_at)
        if confirmed_low:
            self.study.owner_confirmed_previous_low_count += 1
            if held.first_break_at is None:
                held = replace(held, first_break_at=bar.bar_end, intervening_bars=0)
        if action != "HOLD" and not (pending and (pending.action == "CLEAR" or action == "REDUCE")):
            quantity = before.quantity if action == "CLEAR" else requested
            pending = ExitObligation(
                f"{held.position_id}:owner:{entry.answer_sha256}", held.position_id, old.CONTRACT, action, quantity,
                quantity, bar.confirmed_at, ("OWNER_SEALED_EXIT",), (entry.answer_sha256,),
            )
            self.study.owner.apply(SubmitExit(pending))
            held = replace(held, pending=pending)
            progress = replace(state.holding_progress, qualified_run=0, handover_blocked=not (broken and bar.frequency == "15m"))
            state = replace(state, holding_progress=progress)
        self.study.states[self.study.owner.run_id] = replace(state, exit_state=held)

    def finish(self, packet):
        self.current = packet
        return packet

    def packet(self, status, minutes, model_steps, *, schedule=None, reason=None, cutoff=None, frequency=None,
               context=None, evidence=None):
        result = dict(status=status, minutes=minutes, model_steps=model_steps, projection=self.study.projection(),
                      holding_policy=POLICY, first_question_policy=FIRST_POLICY, first_policy_comparison=self.first_bridge,
                      answer_application=self.answer_application, schedule=schedule or {"owner": None, "model": []})
        if reason is not None:
            result["reason"] = reason
        if status == "AWAITING_ANSWER":
            latest_model = model_steps[-1] if model_steps and _time(model_steps[-1]["cutoff"]) == cutoff else None
            result.update(cutoff=cutoff.isoformat(), management_frequency=frequency,
                          contexts={frequency: context}, provenance={frequency: evidence},
                          forecast=self.question(frequency, cutoff, context, evidence, latest_model))
        return self.finish(result)

    def restore_packet(self, packet):
        status = packet["status"]
        if status not in ("AWAITING_ANSWER", "FLAT", "DATA_INSUFFICIENT"):
            raise ValueError("HOLDING_PATH_PACKET_STATUS")
        blocked = self.answer_application["status"] == "HANDOVER_REQUEST_NOT_SUPPORTED"
        if blocked and (status != "DATA_INSUFFICIENT" or packet["reason"] != "HOLDING_PATH_OWNER_HANDOVER_UNPROVEN"
                        or packet["minutes"] or packet["model_steps"]):
            raise ValueError("HOLDING_PATH_AFTER_UNSUPPORTED_HANDOVER")
        saved_events = packet["model_steps"]
        events = {_time(event["cutoff"]): event for event in saved_events}
        if len(events) != len(saved_events):
            raise ValueError("HOLDING_PATH_DUPLICATE_MODEL_POINT")
        replayed = []
        target = _time(packet["cutoff"]) if status == "AWAITING_ANSWER" else None
        schedule = packet["schedule"]
        owner_due = _scheduled(schedule["owner"]) if schedule["owner"] is not None else None
        model_due = list(map(_scheduled, schedule["model"]))
        start = self.study.owner.last_at
        state = self.study.owner_state
        if (owner_due and (owner_due[0] <= start or owner_due[2] != state.period.active_frequency)
                or target is not None and (owner_due is None or target != owner_due[0] or packet["management_frequency"] != owner_due[2])
                or model_due and model_due[0][0] <= start
                or any(a[0] >= b[0] for a, b in zip(model_due, model_due[1:]))):
            raise ValueError("HOLDING_PATH_SEALED_SCHEDULE")
        next_model = 0
        for index, record in enumerate(packet["minutes"]):
            row = old.recorded_minute(record)
            bar = row.execution.bar
            self.take_minute(row)
            if target is not None and bar.bar_end > target:
                raise ValueError("HOLDING_PATH_FUTURE_TO_QUESTION")
            last_record = index == len(packet["minutes"]) - 1
            owner_flat = not self.study.owner_state.quantity
            if owner_flat and (not last_record or status != "FLAT"):
                raise ValueError("HOLDING_PATH_AFTER_OWNER_FLAT")
            if owner_due is None or bar.bar_end > owner_due[0] or bar.bar_end == owner_due[0] and (
                not last_record or bar.trading_day != owner_due[1]
            ):
                raise ValueError("HOLDING_PATH_OWNER_SCHEDULE_ENDPOINT")
            if _complete_width(self.study.owner_state, bar) and (target is not None and target != bar.bar_end
                    or target is None and not last_record):
                raise ValueError("HOLDING_PATH_SKIPPED_OWNER_MANAGEMENT")
            event = events.pop(bar.bar_end, None)
            independent = self.study.states[self.study.model.run_id]
            due = model_due[next_model] if next_model < len(model_due) and independent.quantity else None
            if event:
                if due != (bar.bar_end, bar.trading_day, event["frequency"]):
                    raise ValueError("HOLDING_PATH_MODEL_SCHEDULE_ENDPOINT")
                replayed.append(self.model_point(event["frequency"], bar.bar_end, event["context"], event["provenance"]))
                next_model += 1
            elif ((due and due[0] <= bar.bar_end or _complete_width(independent, bar))
                  and not (last_record and (status == "DATA_INSUFFICIENT" or owner_flat and packet.get("reason")))):
                raise ValueError("HOLDING_PATH_SKIPPED_MODEL_MANAGEMENT")
        if (events or status == "FLAT" and self.study.owner_state.quantity
                or len(model_due) > next_model + 1):
            raise ValueError("HOLDING_PATH_INCOMPLETE_PACKET")
        if status == "AWAITING_ANSWER":
            frequency = packet["management_frequency"]
            if not packet["minutes"] or set(packet["contexts"]) != {frequency} or set(packet["provenance"]) != {frequency}:
                raise ValueError("HOLDING_PATH_MANAGEMENT_PACKET")
            rebuilt = self.packet(status, packet["minutes"], replayed, schedule=schedule, cutoff=target, frequency=frequency,
                                  context=packet["contexts"][frequency], evidence=packet["provenance"][frequency])
        else:
            reason = packet.get("reason")
            if status == "DATA_INSUFFICIENT" and (not isinstance(reason, str) or not reason):
                raise ValueError("HOLDING_PATH_MISSING_DATA_REASON")
            rebuilt = self.packet(status, packet["minutes"], replayed, schedule=schedule, reason=reason)
        if rebuilt != packet:
            raise ValueError("HOLDING_PATH_REPLAY_DRIFT")


def _complete_width(state, bar):
    if not state.quantity or bar.bar_end <= state.period.active_since:
        return False
    span = bar.bar_end - bar.session_open_at
    duration = timedelta(minutes=int(state.period.active_frequency[:-1]))
    return span % duration == timedelta(0) or bar.bar_end == bar.session_close_at


def _restore(case, opening_model, first_packet, history, last_packet=None):
    path = _Replay(case, opening_model, first_packet)
    seen = set()
    for index, entry in enumerate(history):
        if not isinstance(entry, PathStep) or seen.intersection((entry.answer_sha256, entry.question_sha256)):
            raise ValueError("HOLDING_PATH_DUPLICATE_OR_INVALID_ANSWER")
        seen.update((entry.answer_sha256, entry.question_sha256))
        if index:
            path.restore_packet(entry.packet)
        path.answer(entry)
    if last_packet is not None:
        if history:
            path.restore_packet(last_packet)
        elif last_packet != path.current:
            raise ValueError("HOLDING_PATH_FIRST_PACKET_DRIFT")
    return path


def validate_path(case, opening_model, first_packet, history, *, last_packet=None):
    """Rebuild an immutable question and answer prefix without consulting the market source."""
    path = _restore(case, opening_model, first_packet, tuple(history), last_packet)
    return path.study.projection()


def _due(source, state, day, after):
    if not state.quantity:
        return None
    frequency = state.period.active_frequency
    endpoint, trading_day = first._endpoint(source, FREQUENCIES[frequency], day, after)
    return endpoint, trading_day, frequency


def advance_path(case, opening_model, first_packet, history, source):
    """Consume only the physical prefix through the next owner management point or earlier interruption."""
    history = tuple(history)
    if not history:
        raise ValueError("HOLDING_PATH_OWNER_ANSWER_REQUIRED")
    path = _restore(case, opening_model, first_packet, history)
    if path.answer_application["status"] == "HANDOVER_REQUEST_NOT_SUPPORTED":
        return path.packet("DATA_INSUFFICIENT", [], [], reason="HOLDING_PATH_OWNER_HANDOVER_UNPROVEN")
    if not path.study.owner_state.quantity:
        return path.packet("FLAT", [], [])
    rows, model_steps = [], []
    schedule = {"owner": None, "model": []}
    accounts = path.study
    mark, mark_day = accounts.owner.last_at, accounts.owner.day
    try:
        owner_due = _due(source, accounts.owner_state, mark_day, mark)
        target, target_day, frequency = owner_due
        schedule["owner"] = _schedule_entry(owner_due)
        model_due = _due(source, accounts.states[accounts.model.run_id], mark_day, mark)
        if model_due is not None:
            schedule["model"].append(_schedule_entry(model_due))
        while mark < target:
            endpoint, day = first._endpoint(source, BarFrequency.M1, mark_day, mark)
            if endpoint > target or model_due is not None and model_due[0] < endpoint:
                raise ResearchInputError("HOLDING_PATH_MISSING_MANAGEMENT_MINUTE")
            row = source.minute(endpoint, day)
            _same_minute(row, endpoint, day, path.minutes[mark].execution.bar)
            path.take_minute(row)
            rows.append(old.minute_record(row))
            mark, mark_day = endpoint, day
            context = evidence = None
            independent = accounts.states[accounts.model.run_id]
            if not independent.quantity:
                model_due = None
            if independent.quantity and model_due is not None and mark == model_due[0]:
                _, model_day, model_frequency = model_due
                context, evidence = source.context(FREQUENCIES[model_frequency], model_day, mark)
                model_steps.append(path.model_point(model_frequency, mark, context, evidence))
                if model_frequency != frequency:
                    context = evidence = None
                model_due = (_due(source, accounts.states[accounts.model.run_id], mark_day, mark)
                             if mark < target and accounts.owner_state.quantity else None)
                if model_due is not None:
                    schedule["model"].append(_schedule_entry(model_due))
            if not accounts.owner_state.quantity:
                return path.packet("FLAT", rows, model_steps, schedule=schedule)
            if mark == target:
                if context is None:
                    context, evidence = source.context(FREQUENCIES[frequency], target_day, mark)
                return path.packet("AWAITING_ANSWER", rows, model_steps, schedule=schedule, cutoff=mark, frequency=frequency,
                                   context=context, evidence=evidence)
    except (ResearchInputError, MarketDataError, CatalogError, InfrastructureError) as error:
        diagnostic = safe_diagnostic(error, product=old.PRODUCT, stage="holding_path")
        status = "DATA_INSUFFICIENT" if accounts.owner_state.quantity else "FLAT"
        return path.packet(status, rows, model_steps, schedule=schedule, reason=diagnostic["code"])
    raise ValueError("HOLDING_PATH_EMPTY_ADVANCE")
