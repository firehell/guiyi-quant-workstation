"""Read the already-open JM2605 training and calibration witnesses for R3/D5."""

import gzip
import json
from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal

from guiyi_quant.subing_original.account import OriginalAccount, ResearchPolicy, SubmitExit
from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.exits import ExitState
from guiyi_quant.subing_original.holding import HoldingPeriod
from guiyi_quant.subing_original_period_review import PeriodFact, evaluate_period_entry
from scripts.research import subing_original_account_journal as journal
from scripts.research import subing_original_jm_calibration as archive
from scripts.research import subing_original_review02_holding as structures


ROOT = archive.ROOT / "output/subing-original-training-chain/verified"
REPORT_SHA = "7ea2a3fd9db61f98f712c089f3b14ee26dd9eb621c98574f555eee3b1c95d63b"
TAPE_SHA = "6b825a57b15ce7d6f0bd78e9a378d6157ac2412ec70e7b6f1d7c12f0de7af8a7"
SCOPE = "JM_15M_LONG_SINGLE_POSITION"
TICK = timedelta(microseconds=1)


def _at(row):
    return datetime.fromisoformat(row["bar_end"])


def _price_side(row, frequency, sources):
    at = _at(row)
    difference = Decimal(row["close"]) - Decimal(str(row["ema"]))
    side = "LONG" if difference > 0 else "SHORT" if difference < 0 else None
    return PeriodFact("jm", "JM2605", frequency, at, at + TICK, sources[f"{frequency}.json"], side, "EMA_SIDE")


def _contexts(rows, endpoint, trading_day, sources):
    return tuple(
        _price_side(next(row for row in reversed(rows[freq]) if _at(row) < endpoint
                         and (freq != "1d" or row["trading_day"] < trading_day)), freq, sources)
        for freq in ("30m", "60m", "1d")
    )


def _entry_witness(report, rows, sources, endpoint):
    candidate = next(row for row in report["candidates"] if _at(row) == endpoint)
    if candidate["signal"]["status"] != "OPEN" or candidate["signal"]["counterfactual"]:
        raise ValueError("PERIOD_REVIEW_TRAINING_SIGNAL_UNPROVEN")
    local = next(row for row in rows["15m"] if _at(row) == endpoint)
    entry = PeriodFact("jm", "JM2605", "15m", endpoint, endpoint + TICK, report["model_sha256"],
                       "LONG", "INDEPENDENT_ENTRY")
    backgrounds = _contexts(rows, endpoint, candidate["day"], sources)
    share_endpoint = tuple(_price_side(row, freq, sources) for freq in ("30m", "60m") for row in rows[freq]
                           if _at(row) == endpoint)
    result = evaluate_period_entry(
        DecisionState("jm", "JM2605"), (entry, *backgrounds, *share_endpoint), as_of=endpoint + TICK, scope=SCOPE,
    )
    return {
        "scope": "AFTER_ANSWER_LEARNED_ENTRY_PREDICTION_AND_ACTUAL_COMPLETED_PRICE_SIDES",
        "facts": tuple(asdict(fact) for fact in (_price_side(local, "15m", sources), *backgrounds, *share_endpoint)),
        "judgment": asdict(result),
    }


def _account_at_exit(report, clear):
    account = OriginalAccount(report["run_id"], ResearchPolicy(("jm",)))
    with gzip.open(ROOT / "account-tape.jsonl.gz", "rt", encoding="utf-8") as file:
        for line in file:
            command = journal._command(json.loads(line))
            account.apply(command)
            if isinstance(command, SubmitExit) and command.obligation.intent_id == clear["exit"]["intent_id"]:
                return account, command.obligation
    raise ValueError("PERIOD_REVIEW_TRAINING_EXIT_UNPROVEN")


def _exit_witness(report, rows, sources):
    cutoff = datetime.fromisoformat("2026-02-02T03:00:00+00:00")
    handover = next(row for row in report["holding_trace"] if row["status"] == "HANDOVER")
    clear = next(row for row in report["holding_trace"] if _at(row) == cutoff and row["frequency"] == "30m")
    account, obligation = _account_at_exit(report, clear)
    position = account.positions["JM2605"]
    handover_period = handover["handover"]["period"]
    active_since = datetime.fromisoformat(handover_period["active_since"])
    if (position.position_id, position.quantity, obligation.remaining) != (obligation.position_id, 3, 3):
        raise ValueError("PERIOD_REVIEW_TRAINING_POSITION_UNPROVEN")
    period = HoldingPeriod("15m", "30m", active_since, handover_period["handover_evidence_id"])
    exit_state = ExitState(position.position_id, "jm", "JM2605", "LONG", "30m", active_since,
                           pending=obligation)
    state = DecisionState("jm", "JM2605", obligation.confirmed_at, quantity=position.quantity,
                          period=period, exit_state=exit_state)
    current = tuple(_price_side(row, freq, sources) for freq in ("15m", "30m") for row in rows[freq]
                    if _at(row) == cutoff)
    upper = tuple(fact for fact in _contexts(rows, cutoff, "2026-02-02", sources) if fact.frequency in ("60m", "1d"))
    actual = (*current, *upper)
    result = evaluate_period_entry(state, actual, as_of=obligation.confirmed_at, scope=SCOPE)
    review_at = obligation.confirmed_at + TICK
    assumed = PeriodFact("jm", "JM2605", "15m", cutoff, review_at,
                         "given-new-entry-while-clear-is-pending", "LONG", "INDEPENDENT_ENTRY")
    counterfactual = evaluate_period_entry(state, (*actual, assumed), as_of=review_at, scope=SCOPE)
    return {
        "scope": "ACTUAL_TRAINING_MARKET_AND_PREEXISTING_SIMULATED_EXIT",
        "active_frequency": period.active_frequency, "quantity": state.quantity,
        "facts": tuple(asdict(f) for f in actual), "judgment": asdict(result),
        "if_independent_long_entry_also_present_given_for_comparison_only": {
            "assumed_entry": asdict(assumed), "judgment": asdict(counterfactual),
        },
    }


def replay():
    report_path = ROOT / "report.json"
    if archive.digest(report_path) != REPORT_SHA or archive.digest(ROOT / "account-tape.jsonl.gz") != TAPE_SHA:
        raise ValueError("PERIOD_REVIEW_TRAINING_ARTIFACT_DRIFT")
    report = json.loads(report_path.read_bytes())
    rows, sources = structures.read_archive()
    if any(report["source_sha256"].get(key) != digest for key, digest in sources.items()):
        raise ValueError("PERIOD_REVIEW_TRAINING_BAR_SOURCE_DRIFT")
    return {
        "report_sha256": REPORT_SHA, "tape_sha256": TAPE_SHA,
        "earlier_daily_price_below_ema": _entry_witness(report, rows, sources, datetime.fromisoformat("2025-12-17T03:00:00+00:00")),
        "earlier_30m_and_60m_prices_below_ema": _entry_witness(
            report, rows, sources, datetime.fromisoformat("2026-01-15T01:15:00+00:00")
        ),
        "existing_30m_clear": _exit_witness(report, rows, sources),
    }


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, indent=2, default=str))
