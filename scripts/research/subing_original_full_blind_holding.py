"""Advance one SuBing Original holding question after a sealed actual-volume answer."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
import subprocess

from app.market_data.research_inputs import ResearchInputError, _wire, payload_hash, validate_series
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_inputs import ExecutionBar, StrategyBar
from guiyi_quant.subing_original.account import (
    EXECUTION_VERSION, ExecutionMinute, MinuteBatch, OpenRequest, OriginalAccount, ResearchPolicy,
    SubmitExit, SubmitOpenings,
)
from guiyi_quant.subing_original.decision import (
    DecisionFrame, DecisionState, advance, apply_account_protection, apply_entry_cancellation, apply_fill,
)
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original.exits import JM_15M_LONG_EXIT_V2, ExitObservation, ExitObligation, evaluate_exit
from guiyi_quant.subing_original.holding import evaluate_15m_continuation
from scripts.research import subing_original_blind as bars
from scripts.research.subing_original_account_journal import _command, _record
from scripts.research.subing_original_batch6 import digest, encoded, publish
from scripts.research import subing_original_full_blind_entry as entry


MODEL = "20f578887fdc4351f454cf44598aad2bbfcf1145"
PROTOCOL = bars.ROOT / "docs/research/subing-original-full-blind-protocol.md"
OUTPUT = bars.ROOT / "output/subing-original-full-blind"
ARCHIVE = bars.ROOT / "output/newow-full-execution-inputs-20261202"
PRODUCT, CONTRACT = bars.PRODUCT, bars.CONTRACT
OPEN_LOTS = 4
RISK_PROBE = Decimal(10)
TIME_TICK = timedelta(microseconds=1)


def verify_core():
    import guiyi_quant

    root = bars.ROOT / "packages/quant-core/guiyi_quant"
    paths = ("subing_original", "indicators", "subing_inputs", "paper", "subing_one_lot/portfolio.py")
    path = Path(guiyi_quant.__file__).resolve().parent
    result = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "diff", "--quiet", MODEL, "--", *(str(root / n) for n in paths)],
        cwd=bars.ROOT, capture_output=True, check=False,
    )
    if path != root or result.returncode:
        raise ValueError("FULL_BLIND_HOLDING_MODEL_IDENTITY")


def read_json(path):
    raw = path.read_bytes()
    return json.loads(raw), digest(raw)


def read_opening(root, case):
    if case not in entry.CASES:
        raise ValueError("FULL_BLIND_HOLDING_CASE_SCOPE")
    stem = f"case-{date.fromisoformat(case).isoformat()}"
    content = (root / f"{stem}.json").read_bytes()
    body, case_sha = json.loads(content), digest(content)
    if entry.owner_choice(root, case, content) != "OPEN_LONG":
        raise ValueError("FULL_BLIND_HOLDING_OPENING_UNPROVEN")
    answer, answer_sha = read_json(root / f"{stem}-owner-seal.json")
    commitment, commitment_sha = read_json(root / f"{stem}-model.sha256.json")
    model, model_sha = read_json(root / "model-locks" / f"{stem}-actual_volume.json")
    protocol_sha = digest(PROTOCOL.read_bytes())
    if (body["case"] != case or body["trading_day"] != case or body["contract"] != CONTRACT or body["frequency"] != "15m"
            or body["status"] != "FIRST_COMPLETED_GOLDEN_CROSS" or body["protocol_sha256"] != protocol_sha
            or body["provenance"]["rank1"] != CONTRACT or body["context"][-1]["bar_end"] != body["cutoff"]
            or answer["case"] != case or answer["protocol_sha256"] != protocol_sha
            or answer["case_sha256"] != case_sha or answer["actual_volume"] != "OPEN_LONG"
            or answer["model_commitment_sha256"] != commitment_sha
            or model["case"] != case or model["protocol_sha256"] != protocol_sha
            or model["case_sha256"] != case_sha or model["model_commit"] != MODEL
            or commitment["lock_sha256"]["actual_volume"] != model_sha
            or datetime.fromisoformat(answer["recorded_at"]) <= datetime.fromisoformat(model["locked_at"])):
        raise ValueError("FULL_BLIND_HOLDING_OPENING_UNPROVEN")
    return body, model["decision"], {
        "case_sha256": case_sha, "entry_owner_sha256": answer_sha, "entry_model_sha256": model_sha,
        "protocol_sha256": protocol_sha,
    }


def technical_observation(context, frequency, at):
    previous, current = context[-2:]
    endpoint = datetime.fromisoformat(current["bar_end"])
    if endpoint > at:
        raise ValueError("FULL_BLIND_HOLDING_FUTURE_BAR")
    geometry = cross_point((previous["dif"], previous["dea"]), current["dif"], current["dea"])
    return ExitObservation(
        PRODUCT, CONTRACT, frequency, endpoint, at, Decimal(current["close"]),
        datetime.fromisoformat(previous["bar_end"]), Decimal(previous["low"]), Decimal(previous["high"]),
        Decimal(str(current["ema21"])), raw_macd_cross=geometry.cross == "DEATH",
    )


def position_view(state):
    if not state.quantity:
        return {"quantity": 0, "basis": None, "confirmed_previous_low_count": None, "pending": None}
    technical = state.exit_state
    return _wire(dict(
        quantity=state.quantity, basis=state.period.active_frequency,
        confirmed_previous_low_count=(
            int(technical.first_break_at is not None)
            if technical.episode_evidence_id and technical.consecutive_observations else None
        ),
        pending=asdict(technical.pending) if technical.pending else None,
    ))


def decision_view(step):
    return _wire(dict(status=step.status, reasons=step.reasons,
                      exit=asdict(step.exit) if step.exit else None,
                      handover=asdict(step.handover) if step.handover else None))


class Study:
    """Project the human account, model account and a model question on the human pre-state."""

    def __init__(self, case, opening_model, identity):
        self.signal = datetime.fromisoformat(case["cutoff"])
        self.signal_day = date.fromisoformat(case["trading_day"])
        self.signal_close = Decimal(case["context"][-1]["close"])
        self.identity = identity
        self.policy = ResearchPolicy((PRODUCT,))
        self.owner = OriginalAccount(f"{case['case']}-holding-owner", self.policy)
        self.model = OriginalAccount(f"{case['case']}-holding-independent", self.policy)
        self.states = {self.owner.run_id: DecisionState(PRODUCT, CONTRACT),
                       self.model.run_id: DecisionState(PRODUCT, CONTRACT)}
        self.opening_model = opening_model
        self.owner_confirmed_previous_low_count = 0

    @property
    def owner_state(self):
        return self.states[self.owner.run_id]

    def needs_30m(self):
        return any(state.period and state.period.active_frequency == "30m" for state in self.states.values())

    def open_requests(self, row):
        if (row.execution.bar.bar_end, row.execution.bar.trading_day, row.execution.bar.close) != (
            self.signal, self.signal_day, self.signal_close,
        ) or not row.active_rank1:
            raise ValueError("FULL_BLIND_HOLDING_SIGNAL_MINUTE_MISMATCH")
        for account in (self.owner, self.model):
            account.apply(MinuteBatch((row,)))
            if account is self.model and self.opening_model["status"] != "OPEN":
                continue
            if account is self.model:
                locked = self.opening_model["intent"]
                if (locked["product"], locked["contract"], locked["frequency"], locked["side"], locked["trading_day"],
                        datetime.fromisoformat(locked["confirmed_at"]), datetime.fromisoformat(locked["bar_end"])) != (
                    PRODUCT, CONTRACT, "15m", "LONG", self.signal_day.isoformat(), self.signal, self.signal,
                ):
                    raise ValueError("FULL_BLIND_HOLDING_INDEPENDENT_ENTRY_MISMATCH")
                intent_id = locked["decision_id"]
            else:
                intent_id = f"{account.run_id}:owner-open"
            intent = EntryIntent(intent_id, PRODUCT, CONTRACT, "LONG", self.signal, "15m", self.signal, self.signal_day)
            opening = OpenRequest(
                intent_id, PRODUCT, CONTRACT, "LONG", OPEN_LOTS, self.signal, self.signal_close-RISK_PROBE,
                self.identity["entry_owner_sha256" if account is self.owner else "entry_model_sha256"],
            )
            account.apply(SubmitOpenings(self.signal, (opening,)))
            if CONTRACT in account.pending_opens:
                self.states[account.run_id] = DecisionState(PRODUCT, CONTRACT, as_of=self.signal, pending_entry=intent)

    def apply_minute(self, row):
        for account in (self.owner, self.model):
            state = self.states[account.run_id]
            if account is self.model and not (state.quantity or state.pending_entry):
                continue
            fills, events = len(account.fills), len(account.order_events)
            account.apply(MinuteBatch((row,)))
            for event in account.order_events[events:]:
                if state.pending_entry and event.decision_id == state.pending_entry.decision_id and event.status in (
                    "REJECTED", "CANCELLED", "EXPIRED",
                ):
                    state = apply_entry_cancellation(state, event)
            for fill in account.fills[fills:]:
                if fill.action == "OPEN":
                    state = apply_fill(state, fill, episode_evidence_id=f"{fill.fill_id}:opening-zero-first-breaks",
                                       exit_rule_version=JM_15M_LONG_EXIT_V2)
                else:
                    state = apply_fill(state, fill)
            pending = account.pending_exits.get(CONTRACT)
            if pending and (state.exit_state is None or pending != state.exit_state.pending):
                state = apply_account_protection(state, pending)
            position = account.positions.get(CONTRACT)
            if state.quantity != (position.quantity if position else 0):
                raise ValueError("FULL_BLIND_HOLDING_ACCOUNT_STATE_CONFLICT")
            self.states[account.run_id] = state

    def step_for(self, state, contexts, at):
        active = state.period.active_frequency
        context = contexts.get(active)
        observation = technical_observation(context, active, at) if context else None
        if observation and (observation.bar_end <= state.period.active_since or
                            state.exit_state.last_bar_end and observation.bar_end <= state.exit_state.last_bar_end):
            observation = None
        return advance(state, DecisionFrame(at, exit=observation)), observation

    def question(self, contexts, cutoff):
        at = cutoff + TIME_TICK
        before = self.owner_state
        conditioned, observation = self.step_for(before, contexts, at)
        model_before = self.states[self.model.run_id]
        autonomous = None
        if model_before.quantity:
            autonomous, _ = self.step_for(model_before, contexts, at)
            self.states[self.model.run_id] = autonomous.state
            if autonomous.status == "EXIT_INTENT":
                self.model.apply(SubmitExit(autonomous.exit))
        self.pending_question = (before, conditioned, observation)
        return {
            "owner_position": position_view(before),
            "owner_confirmed_previous_low_count": self.owner_confirmed_previous_low_count,
            "has_new_active_30m": bool(observation and observation.frequency == "30m"),
            "given_owner_position": decision_view(conditioned),
            "autonomous_model_position": position_view(model_before),
            "autonomous_model_decision": decision_view(autonomous) if autonomous else None,
        }

    def answer(self, answer, seal_hash):
        before, conditioned, observed = self.pending_question
        requested = answer["action"]
        pending = before.exit_state.pending
        result = conditioned.state
        if conditioned.status == "HANDOVER":
            old_basis = evaluate_exit(before.exit_state, observed, quantity=before.quantity).state
        else:
            old_basis = result.exit_state
        keep = replace(old_basis, pending=pending, first_break_at=before.exit_state.first_break_at)
        continuation = before.continuation
        if observed and observed.frequency == before.period.active_frequency == "15m":
            facts = evaluate_exit(before.exit_state, observed, quantity=before.quantity)
            if facts.status != "IGNORED":
                status = "KEEP_PENDING" if pending else facts.status if facts.status == "WAIT_EVIDENCE" else "NO_ACTION"
                continuation, _ = evaluate_15m_continuation(
                    before.period, continuation, observed, replace(facts, state=keep, status=status, intent=None),
                    momentum=None,
                )
        result = replace(result, period=before.period, exit_state=keep, continuation=continuation)
        legally_broken = (
            observed is not None and observed.frequency == "15m" and observed.previous_low is not None
            and observed.close < observed.previous_low
        )
        if answer["previous_low_confirmed"] and legally_broken:
            self.owner_confirmed_previous_low_count += 1
            if keep.first_break_at is None:
                keep = replace(keep, first_break_at=observed.bar_end, intervening_bars=0)
                result = replace(result, exit_state=keep)
        if (answer["handover_to"] == "30m" and requested == "HOLD" and not pending
                and conditioned.status == "HANDOVER"):
            result = conditioned.state
        elif requested in ("REDUCE", "CLEAR") and not (pending and
                (pending.action == "CLEAR" or requested == "REDUCE")):
            quantity = before.quantity if requested == "CLEAR" else answer["quantity"]
            if not (type(quantity) is int and 1 <= quantity <= before.quantity):
                raise ValueError("FULL_BLIND_HOLDING_ANSWER_QUANTITY")
            evidence = (seal_hash,)
            reasons = ("OWNER_SEALED_EXIT",)
            if answer["previous_low_confirmed"] and requested == "REDUCE":
                known = (conditioned.status == "EXIT_INTENT" and
                         conditioned.exit.reasons == ("JM_15M_FIRST_PREVIOUS_LOW",))
                if known:
                    keep = replace(keep, first_break_at=conditioned.state.exit_state.first_break_at)
                    evidence += (JM_15M_LONG_EXIT_V2,)
                    reasons = conditioned.exit.reasons
            obligation = ExitObligation(
                f"{keep.position_id}:owner:{seal_hash}", keep.position_id, CONTRACT, requested, quantity, quantity,
                result.as_of, reasons, evidence,
            )
            self.owner.apply(SubmitExit(obligation))
            result = replace(
                result, exit_state=replace(keep, pending=obligation),
                continuation=replace(continuation, effective_exit_at=continuation.effective_exit_at or result.as_of),
            )
        self.states[self.owner.run_id] = result

    def projection(self):
        return _wire({
            account.run_id: {"position": position_view(self.states[account.run_id]),
                             "pending_open": CONTRACT in account.pending_opens,
                             "fills": [asdict(row) for row in account.fills],
                             "order_events": [asdict(row) for row in account.order_events]}
            for account in (self.owner, self.model)
        })


class CanonicalSource:
    def __init__(self, market, archive):
        self.market, self.archive = market, archive
        self.fact = market.catalog.contract_fact(PRODUCT, CONTRACT)
        if self.fact.exchange != "DCE":
            raise ResearchInputError("FULL_BLIND_HOLDING_PHYSICAL_IDENTITY")
        self.day_facts = {}
        self.terms = {}

    def schedule(self, day):
        if day not in self.day_facts:
            calendar = self.market.calendar_day_facts(symbol=PRODUCT, since=day, through=day)
            if calendar != ((day, True),):
                raise ResearchInputError("FULL_BLIND_HOLDING_CALENDAR_UNPROVEN")
            windows = self.market.session_windows(symbol=PRODUCT, trading_day=day)
            owners = self.market.main_contracts(symbol=PRODUCT, since=day, through=day)
            if not windows or len(owners) != 1 or owners[0].trade_date != day:
                raise ResearchInputError("FULL_BLIND_HOLDING_SESSION_OR_MAPPING_UNPROVEN")
            self.day_facts[day] = windows, owners[0].contract
        return self.day_facts[day]

    def endpoints(self, frequency, day, *, cutoff=None, after=None):
        windows, _ = self.schedule(day)
        return self.market.expected_contract_replay_endpoints(
            symbol=PRODUCT, contract=CONTRACT, frequency=frequency, trading_day=day, since=day,
            cutoff=cutoff or windows[-1].end, after=after,
        )

    def next_endpoint(self, frequency, day, after):
        limit = self.fact.expired_date
        while day < limit:
            calendar = self.market.calendar_day_facts(symbol=PRODUCT, since=day, through=day)
            if len(calendar) != 1 or calendar[0][0] != day:
                raise ResearchInputError("FULL_BLIND_HOLDING_CALENDAR_UNPROVEN")
            if calendar[0][1]:
                expected = self.endpoints(frequency, day, after=after)
                if expected:
                    return expected[0]
            day += timedelta(days=1)
        raise ResearchInputError("FULL_BLIND_HOLDING_OLD_LEG_NO_FURTHER_ENDPOINT")

    def query(self, frequency, start, end, expected):
        from app.market_data.domain import SeriesKind, SeriesQuery

        result = self.market.query(SeriesQuery(SeriesKind.CONTRACT, PRODUCT, frequency, start, end, contract=CONTRACT))
        validate_series(result, product=PRODUCT, contract=CONTRACT, frequency=frequency, expected=expected)
        return result.bars, result.request_identity

    def minute(self, endpoint, day):
        from app.market_data.domain import BarFrequency
        from scripts.research.subing_original_account_witness import archive_days

        windows, owner = self.schedule(day)
        span = next((window for window in windows if window.start < endpoint <= window.end), None)
        if span is None:
            raise ResearchInputError("FULL_BLIND_HOLDING_MINUTE_SESSION_UNPROVEN")
        if day not in self.terms:
            outgoing = () if owner == CONTRACT else ((CONTRACT, day),)
            owners, terms, _ = archive_days(self.archive, (PRODUCT,), (day,), outgoing=outgoing)
            if owners.get((PRODUCT, day)) != owner or (CONTRACT, day) not in terms:
                raise ResearchInputError("FULL_BLIND_HOLDING_EXECUTION_FACTS_MISSING")
            self.terms[day] = terms[CONTRACT, day]
        facts, minimum, maximum = self.terms[day]
        if minimum is None or maximum is None:
            raise ResearchInputError("FULL_BLIND_HOLDING_ORDER_BOUNDS_UNPROVEN")
        one_minute = timedelta(minutes=1)
        candles, request = self.query(BarFrequency.M1, endpoint-one_minute, endpoint, ((endpoint, day),))
        candle = candles[0]
        provenance = payload_hash((request, candle.as_record()))
        observation = StrategyBar(
            PRODUCT, CONTRACT, "1m", endpoint, day, candle.open, candle.high, candle.low, candle.close, candle.volume,
            candle.open_interest, provenance, endpoint, session_open_at=span.start, session_close_at=windows[-1].end,
        )
        # The archive has no original delivery clock. This is a historical endpoint proxy.
        return ExecutionMinute(ExecutionBar(observation, facts), endpoint, windows[0].start,
                               owner == CONTRACT, minimum, maximum)

    def context(self, frequency, day, cutoff):
        windows, owner = self.schedule(day)
        prior = self.market.previous_trading_day(PRODUCT, day)
        final = self.schedule(prior)[0][-1].end
        warm = bars.history(self.market, frequency, self.fact.listed_date, prior, final)
        expected = self.endpoints(frequency, day, cutoff=cutoff)
        acquired = ()
        if expected:
            acquired, _ = self.query(frequency, windows[0].start, cutoff, expected)
        raw = (*warm, *acquired)
        computed = [
            bars.factors_row(bar, factor) for bar, factor in bars.run_factors(frequency, raw)
            if factor.ready and factor.valid
        ][-bars.CONTEXT:]
        if len(computed) != bars.CONTEXT or computed[-1]["bar_end"] != raw[-1].bar_end:
            raise ResearchInputError("FULL_BLIND_HOLDING_WARMUP_UNPROVEN")
        return _wire(computed), {"prefix_sha256": payload_hash(tuple(row.as_record() for row in raw)),
                                 "rank1": owner}


@contextmanager
def readonly_source(archive):
    from sqlalchemy import create_engine
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session
    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import MarketCatalog
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings

    settings, _ = load_private_readonly_settings(Path.home() / "Library/Application Support/GuiyiQuant/project.env")
    canonical = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
    engine = create_engine(normalize_database_url(settings["DATABASE_URL"]), connect_args={"connect_timeout": 5})
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=180):
            yield CanonicalSource(MarketDataService(MarketCatalog(db, canonical), CanonicalMonthlyStore(canonical)), archive)
    except OperationalError:
        raise ResearchInputError("FULL_BLIND_HOLDING_CATALOG_UNREACHABLE") from None
    finally:
        engine.dispose()


def minute_record(row):
    return _record(MinuteBatch((row,)))


def recorded_minute(body):
    command = _command(body)
    if not isinstance(command, MinuteBatch) or len(command.rows) != 1:
        raise ValueError("FULL_BLIND_HOLDING_WRONG_COMMAND")
    return command.rows[0]


def opening_packet(study, source):
    from app.market_data.domain import BarFrequency

    anchor = source.minute(study.signal, study.signal_day)
    study.open_requests(anchor)
    rows = []
    if study.owner_state.pending_entry:
        endpoint, day = source.next_endpoint(BarFrequency.M1, study.signal_day, study.signal)
        row = source.minute(endpoint, day)
        rows.append(minute_record(row))
        study.apply_minute(row)
    disposition = opening_status(study)
    return {"anchor": minute_record(anchor), "minutes": rows, "projection": study.projection(), "status": disposition,
            "research_execution_version": EXECUTION_VERSION,
            "risk_budget_probe_points": str(RISK_PROBE), "automatic_price_stop": False}


def opening_status(study):
    if study.owner_state.quantity:
        return "OPEN_FILLED"
    if study.owner_state.pending_entry:
        return "OPEN_STILL_PENDING"
    if (not study.owner.fills and CONTRACT not in study.owner.pending_opens and
            any(event.decision_id == f"{study.owner.run_id}:owner-open"
                and event.status in ("REJECTED", "CANCELLED", "EXPIRED") for event in study.owner.order_events)):
        return "OPEN_TERMINATED_NO_FILL"
    return "OPEN_NOT_PROVEN"


def capture_packet(study, source, previous_frames, *, taken=None):
    from app.market_data.domain import BarFrequency

    anchor, anchor_day = study.owner.last_at, study.owner.day
    target, day = source.next_endpoint(BarFrequency.M15, anchor_day, anchor)
    if taken is None:
        taken = []
    while anchor < target:
        endpoint, anchor_day = source.next_endpoint(BarFrequency.M1, anchor_day, anchor)
        if endpoint > target:
            raise ResearchInputError("FULL_BLIND_HOLDING_MINUTE_COVERAGE")
        row = source.minute(endpoint, anchor_day)
        study.apply_minute(row)
        taken.append(minute_record(row))
        anchor = endpoint
        if not study.owner_state.quantity:
            return {"status": "FLAT", "minutes": taken, "projection": study.projection()}
    contexts, provenance = {}, {}
    frequencies = (BarFrequency.M15, BarFrequency.M30) if study.needs_30m() else (BarFrequency.M15,)
    for frequency in frequencies:
        context, evidence = source.context(frequency, day, target)
        previous = previous_frames.get(frequency.value, ())
        previous_by_end = {row["bar_end"]: row for row in previous}
        overlap = [row for row in context if row["bar_end"] in previous_by_end]
        if previous and (not overlap or previous[-1] != overlap[-1] or
                         any(row != previous_by_end[row["bar_end"]] for row in overlap)):
            raise ResearchInputError("FULL_BLIND_HOLDING_OBSERVED_PREFIX_CHANGED")
        contexts[frequency.value], provenance[frequency.value] = context, evidence
    if datetime.fromisoformat(contexts["15m"][-1]["bar_end"]) != target:
        raise ResearchInputError("FULL_BLIND_HOLDING_CUTOFF_UNPROVEN")
    return {
        "status": "AWAITING_ANSWER", "cutoff": target.isoformat(), "minutes": taken,
        "contexts": contexts, "provenance": provenance, "forecast": study.question(contexts, target),
        "projection": study.projection(),
    }


def case_directory(root, case):
    return root / "holding" / date.fromisoformat(case).isoformat()


def restore(directory, study, opening, *, initial_context=()):
    if opening["identity"] != study.identity or opening["model_commit"] != MODEL:
        raise ValueError("FULL_BLIND_HOLDING_START_IDENTITY")
    study.open_requests(recorded_minute(opening["anchor"]))
    for row in opening["minutes"]:
        study.apply_minute(recorded_minute(row))
    if opening["projection"] != study.projection() or opening["status"] != opening_status(study):
        raise ValueError("FULL_BLIND_HOLDING_OPENING_REPLAY_CONFLICT")
    number = 1
    parent = digest((directory / "open.json").read_bytes())
    last_frames = {"15m": initial_context}
    while (path := directory / f"step-{number:04d}.json").is_file():
        step, lock = read_json(path)
        if step["parent_sha256"] != parent or step["number"] != number or step["model_commit"] != MODEL:
            raise ValueError("FULL_BLIND_HOLDING_STEP_CHAIN")
        for row in step["minutes"]:
            study.apply_minute(recorded_minute(row))
        if step["status"] == "AWAITING_ANSWER":
            cutoff = datetime.fromisoformat(step["cutoff"])
            if study.question(step["contexts"], cutoff) != step["forecast"]:
                raise ValueError("FULL_BLIND_HOLDING_FORECAST_REPLAY_CONFLICT")
            last_frames.update(step["contexts"])
        if step["projection"] != study.projection():
            raise ValueError("FULL_BLIND_HOLDING_EXECUTION_REPLAY_CONFLICT")
        answer_path = directory / f"answer-{number:04d}.json"
        if step["status"] != "AWAITING_ANSWER" or not answer_path.is_file():
            return number, parent, last_frames, (step, lock)
        answer, parent = read_json(answer_path)
        image = directory / f"step-{number:04d}.png"
        if (answer["step_sha256"] != lock or answer["number"] != number or not image.is_file()
                or digest(image.read_bytes()) != answer["image_sha256"]
                or not datetime.fromisoformat(step["locked_at"]) < datetime.fromisoformat(answer["recorded_at"])):
            raise ValueError("FULL_BLIND_HOLDING_ANSWER_CHAIN")
        if answer["action"] == "UNSURE":
            resolution_path = directory / f"resolution-{number:04d}.json"
            if not resolution_path.is_file():
                return number, parent, last_frames, ({**step, "status": "OWNER_ACTION_UNRESOLVED"}, lock)
            resolution, resolution_sha = read_json(resolution_path)
            if (resolution["prior_answer_sha256"] != parent or resolution["step_sha256"] != lock
                    or resolution["number"] != number or resolution["action"] == "UNSURE"
                    or resolution["image_sha256"] != answer["image_sha256"]
                    or not datetime.fromisoformat(answer["recorded_at"]) < datetime.fromisoformat(resolution["recorded_at"])):
                raise ValueError("FULL_BLIND_HOLDING_RESOLUTION_CHAIN")
            answer, parent = resolution, resolution_sha
        study.answer(answer, parent)
        number += 1
    return number, parent, last_frames, None


def confirmed_no_entry(output, case):
    directory = case_directory(output, case)
    opening = directory / "open.json"
    if not opening.is_file():
        return False
    study = Study(*read_opening(output, case))
    frozen, _ = read_json(opening)
    if frozen["status"] != "OPEN_TERMINATED_NO_FILL":
        return False
    restore(directory, study, frozen)
    return opening_status(study) == "OPEN_TERMINATED_NO_FILL"


def lock_bytes(number, step, *, parent):
    return encoded({"number": number, "parent_sha256": parent, "model_commit": MODEL,
                    "locked_at": datetime.now(UTC).isoformat(), **step})


def seal_answer(directory, number, step, commitment, *, action, quantity, handover, previous_low, response):
    handover_status = None
    if handover:
        handover_status = (
            "SUPPORTED" if step["forecast"]["given_owner_position"]["status"] == "HANDOVER"
            else "REQUEST_NOT_APPLIED"
        )
    body = dict(number=number, step_sha256=commitment, action=action, quantity=quantity,
                handover_to=handover, handover_status=handover_status,
                previous_low_confirmed=previous_low, owner_response=response.strip())
    if (step["status"] != "AWAITING_ANSWER" or not response.strip() or
            action not in ("HOLD", "REDUCE", "CLEAR", "UNSURE") or
            action == "REDUCE" and not (type(quantity) is int and 1 <= quantity <= step["forecast"]["owner_position"]["quantity"])
            or action != "REDUCE" and quantity is not None
            or handover is not None and (handover != "30m" or action != "HOLD")):
        raise ValueError("FULL_BLIND_HOLDING_INVALID_ANSWER")
    image = directory / f"step-{number:04d}.png"
    if not image.is_file():
        raise ValueError("FULL_BLIND_HOLDING_NOT_RENDERED")
    path = directory / f"answer-{number:04d}.json"
    if path.is_file():
        before, prior_sha = read_json(path)
        if before == {**body, "recorded_at": before["recorded_at"], "image_sha256": digest(image.read_bytes())}:
            return
        if before["action"] != "UNSURE" or action == "UNSURE":
            raise ValueError("FULL_BLIND_HOLDING_ANSWER_ALREADY_SEALED")
        body["prior_answer_sha256"] = prior_sha
        path = directory / f"resolution-{number:04d}.json"
        if path.is_file():
            previous, _ = read_json(path)
            if previous == {**body, "recorded_at": previous["recorded_at"], "image_sha256": digest(image.read_bytes())}:
                return
            raise ValueError("FULL_BLIND_HOLDING_RESOLUTION_ALREADY_SEALED")
    publish(path, encoded({**body, "recorded_at": datetime.now(UTC).isoformat(),
                           "image_sha256": digest(image.read_bytes())}))


def render(directory, number, expected=None):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import font_manager, pyplot as plt
    from matplotlib.patches import Rectangle

    step, commitment = read_json(directory / f"step-{number:04d}.json")
    if step["status"] != "AWAITING_ANSWER" or expected and commitment != expected:
        raise ValueError("FULL_BLIND_HOLDING_RENDER_LOCK_MISMATCH")
    target = directory / f"step-{number:04d}.png"
    if target.is_file():
        print(target, commitment)
        return
    owner = step["forecast"]["owner_position"]
    panels = {key: context for key, context in step["contexts"].items() if key == "15m" or owner["basis"] == "30m"}
    font = font_manager.FontProperties(fname="/System/Library/Fonts/Hiragino Sans GB.ttc")
    fig, axes = plt.subplots(
        3, len(panels), figsize=(11.8 + 3 * (len(panels) - 1), 7), squeeze=False,
        gridspec_kw={"height_ratios": (2, 1.1, .9)}, layout="constrained",
    )
    pending = owner["pending"]
    pending_label = f"{'减仓' if pending['action'] == 'REDUCE' else '全平'}待成交 {pending['remaining']} 手" if pending else "无待成交"
    cutoff = datetime.fromisoformat(step["cutoff"]).astimezone(bars.TZ)
    count = step["forecast"]["owner_confirmed_previous_low_count"]
    fig.suptitle(
        f"焦煤 JM2605 持仓第 {number} 题 · {cutoff:%Y-%m-%d %H:%M} 北京时间\n"
        f"研究多仓 {owner['quantity']} 手 · {owner['basis']} 管理 · 已确认前低 {count} 次 · {pending_label}",
        fontproperties=font, fontsize=14,
    )
    for (frequency, context), (price, macd, volume) in zip(panels.items(), axes.T, strict=True):
        at = datetime.fromisoformat(context[-1]["bar_end"]).astimezone(bars.TZ)
        basis = ""
        if frequency == "30m":
            basis = " · 本次有新完成 30m" if step["forecast"]["has_new_active_30m"] else " · 本次无新可用 30m"
        price.set_title(f"{frequency} 完成行情至 {at:%m-%d %H:%M}{basis}", fontproperties=font)
        for i, row in enumerate(context):
            opening, high, low, close, lots = (float(row[k]) for k in ("open", "high", "low", "close", "volume"))
            color = "#ad2845" if close >= opening else "#117965"
            price.vlines(i, low, high, color=color, linewidth=1)
            price.add_patch(Rectangle((i-.32, min(opening, close)), .64, max(abs(close-opening), .05), color=color))
            volume.bar(i, lots/1000, color=color, width=.64)
        price.plot([row["ema21"] for row in context], color="#4452a4", label="EMA21")
        macd.plot([row["dif"] for row in context], color="#075984", label="DIF")
        macd.plot([row["dea"] for row in context], color="#a55013", label="DEA")
        macd.axhline(0, color="#657081", linewidth=.8, linestyle="--", label="零轴")
        price.set_ylabel("价格", fontproperties=font)
        macd.set_ylabel("MACD", fontproperties=font)
        volume.set_ylabel("成交量（千手）", fontproperties=font)
        for ax in (price, macd):
            ax.legend(loc="upper left", frameon=False, prop=font, ncols=3)
        for ax in (price, macd, volume):
            ax.set_xlim(-.5, len(context)-.5)
            ax.axvspan(len(context)-1.5, len(context)-.5, alpha=.14, color="#e6a82d")
            ax.grid(axis="y", alpha=.25)
            ax.spines[["top", "right"]].set_visible(False)
        ticks = sorted({0, len(context)//3, len(context)*2//3, len(context)-1})
        volume.set_xticks(ticks, [datetime.fromisoformat(context[i]["bar_end"]).strftime("%m-%d\n%H:%M") for i in ticks])
        for ax in (price, macd):
            ax.tick_params(labelbottom=False)
    from io import BytesIO

    image = BytesIO()
    fig.savefig(image, format="png", dpi=145, facecolor="white")
    plt.close(fig)
    publish(target, image.getvalue())
    print(target, commitment)


def advance_case(root, case, archive):
    from app.market_data.catalog import CatalogError
    from app.market_data.errors import InfrastructureError
    from app.market_data.market_data_service import MarketDataError

    verify_core()
    body, decision, identity = read_opening(root, case)
    study = Study(body, decision, identity)
    directory = case_directory(root, case)
    lock_dir = directory / "locks"
    lock_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    opening_path = directory / "open.json"
    if not opening_path.exists():
        with readonly_source(archive) as source:
            opened = opening_packet(study, source)
        publish(opening_path, encoded({"identity": identity, "model_commit": MODEL, **opened}))
        study = Study(body, decision, identity)
    opened, _ = read_json(opening_path)
    number, parent, last_frames, waiting = restore(directory, study, opened, initial_context=body["context"])
    if waiting:
        step, commitment = waiting
        publish_commitment(lock_dir, number, commitment)
        print(f"{case} {step['status']} {number:04d} {commitment}")
        return
    if opened["status"] != "OPEN_FILLED":
        print(f"{case} {opened['status']}")
        return
    taken = []
    try:
        with readonly_source(archive) as source:
            step = capture_packet(study, source, last_frames, taken=taken)
    except (ResearchInputError, MarketDataError, InfrastructureError, CatalogError) as exc:
        from app.market_data.research_inputs import safe_diagnostic

        diagnostic = safe_diagnostic(exc, product=PRODUCT, stage="holding_capture")
        if diagnostic["code"] == "FULL_BLIND_HOLDING_CATALOG_UNREACHABLE":
            raise
        step = {"status": "INTERRUPTED", "diagnostic": diagnostic, "minutes": taken,
                "projection": study.projection()}
    content = lock_bytes(number, step, parent=parent)
    publish(directory / f"step-{number:04d}.json", content)
    publish_commitment(lock_dir, number, digest(content))
    print(f"{case} {step['status']} {number:04d} {digest(content)}")


def publish_commitment(directory, number, step_hash):
    path = directory / f"step-{number:04d}.sha256"
    content = (step_hash + "\n").encode()
    if not path.is_file():
        try:
            publish(path, content)
        except FileExistsError:
            pass
    if path.read_bytes() != content:
        raise ValueError("FULL_BLIND_HOLDING_EXISTING_COMMITMENT_CONFLICT")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, help="Date key of a sealed actual-volume entry question")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--next", action="store_true")
    modes.add_argument("--render", type=int, metavar="NUMBER")
    modes.add_argument("--answer", type=int, metavar="NUMBER")
    parser.add_argument("--step-sha256")
    parser.add_argument("--action", choices=("HOLD", "REDUCE", "CLEAR", "UNSURE"))
    parser.add_argument("--quantity", type=int)
    parser.add_argument("--handover", choices=("30m",))
    parser.add_argument("--previous-low", action="store_true")
    parser.add_argument("--response")
    args = parser.parse_args()
    directory = case_directory(args.output, args.case)
    try:
        if args.next:
            advance_case(args.output, args.case, args.archive)
        elif args.render:
            number = args.render
            expected = (directory / "locks" / f"step-{number:04d}.sha256").read_text().strip()
            render(directory, number, expected)
        elif args.answer and args.action and args.response and args.step_sha256:
            step, commitment = read_json(directory / f"step-{args.answer:04d}.json")
            if commitment != args.step_sha256 or commitment != (
                directory / "locks" / f"step-{args.answer:04d}.sha256"
            ).read_text().strip():
                raise ValueError("FULL_BLIND_HOLDING_ANSWER_LOCK_MISMATCH")
            seal_answer(directory, args.answer, step, commitment, action=args.action, quantity=args.quantity,
                        handover=args.handover, previous_low=args.previous_low, response=args.response)
            if args.handover and step["forecast"]["given_owner_position"]["status"] != "HANDOVER":
                print("OWNER_HANDOVER_REQUEST_NOT_APPLIED")
        else:
            parser.error("An answer requires the action, original response and announced SHA-256")
    except (FileNotFoundError, KeyError, TypeError, ValueError) as exc:
        code = str(exc) if type(exc) is ValueError else getattr(exc, "code", "FULL_BLIND_HOLDING_EVIDENCE_UNPROVEN")
        if not (code.startswith("FULL_BLIND_") and code.replace("_", "").isalnum()):
            code = "FULL_BLIND_HOLDING_EVIDENCE_UNPROVEN"
        raise SystemExit(code) from None


if __name__ == "__main__":
    main()
