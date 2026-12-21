"""Audit opening-range sensitivity on opened physical JM2605 research data."""

from collections import Counter
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk31 as p17
from guiyi_quant import subing_original_risk32 as p18
from scripts.research import subing_original_combined32 as combined32
from scripts.research import subing_original_discipline32 as discipline
from scripts.research import subing_original_entry33 as entry33
from scripts.research import subing_original_replay33 as replay33
from scripts.research import subing_original_risk32 as risk32

POLICIES = ("p17_only", "rising_close", "rising_close_and_vwap")
ENTRY_MODELS = ("entry31", "entry32", "entry33")
OUTPUT = Path("output/subing-original-evidence-34/risk")
ledger = discipline.ledger


def opening_checks(decision):
    """A proven range exit releases this restriction under all comparisons."""
    exited = decision.reason == "P17_RANGE_EXIT_CONFIRMED"
    comparable = decision.reason in ("VWAP_STRENGTH_RECHECK", "STILL_IN_RANGE_WITHOUT_STRENGTH")
    return {
        "p17_only": exited,
        "rising_close": exited or (comparable and decision.price_delta > 0),
        "rising_close_and_vwap": decision.reason in p18.RECHECK,
    }


def qualify(action, allowed):
    if action in p17.OPEN_ACTIONS and not allowed:
        return "WAIT_OPENING_RANGE"
    return action


def _admissions(market):
    opened = combined32.joined_signals()
    inputs = tuple(combined32.prior._inputs(market.work))
    latest = entry33.training_signals(market.work, inputs)
    rows = []
    for original, updated in zip(opened["signals"], latest, strict=True):
        at, side = updated["at"], updated["side"]
        if (at != datetime.fromisoformat(original["at"]) or side != original["side"]
                or updated["batch32_action"] != original["entry32"]["base"]):
            raise ValueError("RISK34_SIGNAL_IDENTITY")
        observation = market.review(at, side=side, frequency="15m")
        if _wire(asdict(observation)) != original["discipline"]:
            raise ValueError("RISK34_OPENING_PREFIX")
        base = dict(entry31=original["entry31"]["base"], entry32=original["entry32"]["base"],
                    entry33=updated["action"])
        allowed = opening_checks(observation)
        actions = {policy: {model: qualify(action, allowed[policy]) for model, action in base.items()}
                   for policy in POLICIES}
        if any(actions[POLICIES[-1]][model] != original[model]["opening32"] for model in ENTRY_MODELS[:2]):
            raise ValueError("RISK34_BASELINE_ACTION_DRIFT")
        for outcomes in actions.values():
            if any(action != base[model] and action != "WAIT_OPENING_RANGE" for model, action in outcomes.items()):
                raise ValueError("RISK34_OPENING_GATE_CREATED_ACTION")
        row = market.work.index[at]
        rows.append(dict(
            at=at, day=row.execution.bar.trading_day, side=side, physical_source=row.execution.bar.source_identity,
            range=asdict(observation), base=base, allowed=allowed, actions=actions,
        ))
    return opened, rows


def _simulate(rows):
    """Run each distinct vector once. The established research engine checks the ledger on restart."""
    cache, reports = {}, {}
    for model in ENTRY_MODELS:
        reports[model] = {}
        for policy in POLICIES:
            actions = {row["at"]: row["actions"][policy][model] for row in rows}
            identity = payload_hash(tuple(actions.items()))
            if identity not in cache:
                account = replay33.run(actions, run_label=f"risk34:{model}:{policy}")
                cache[identity] = dict(
                    summary=account["summary"], candidates=account["candidates"], fills=account["fills"],
                    order_events=account["opening_order_events"], rounds=account["rounds"],
                    market_sha256=account["market_sha256"], tape_sha256=account["account_tape_sha256"],
                    restart_reconciled=account["restart_reconciled"],
                    handover_predecessors=account["handover_predecessors"],
                )
            reports[model][policy] = identity
    admitted = {row["at"] for row in rows if "OPEN_LONG" in row["base"].values()}
    receipts = []
    for at in sorted(admitted):
        by_model = {}
        for model in ENTRY_MODELS:
            by_policy = {}
            for policy in POLICIES:
                result = cache[reports[model][policy]]
                candidate, = (item for item in result["candidates"] if datetime.fromisoformat(item["at"]) == at)
                key = candidate.get("request_id")
                by_policy[policy] = dict(action=candidate["input_action"], result=candidate["result"],
                                         order_events=result["order_events"].get(key, []),
                                         open_fills=[item for item in result["fills"]
                                                     if item["decision_id"] == key and item["action"] == "OPEN"])
            by_model[model] = by_policy
        receipts.append(dict(at=at, model=by_model))
    return dict(vectors=reports, accounts=cache, pre_opening_long_receipts=receipts)


class _OpeningRestrictedLegacy(discipline.ReviewedLongReplay):
    def __init__(self, prepared, market, policy):
        super().__init__(prepared)
        self.market_proof, self.opening_policy = market, policy
        self.account = ledger.account.Account(f"risk34:legacy:{policy}", self.account.policy, calendar=self.calendar)

    def _entry(self, minute, at):
        _, forecast, screen, _, _ = self.inputs[at]
        gate = ledger.longs._conditional_gate(forecast, screen)
        review = self.market_proof.review(at, side="LONG", frequency="15m")
        if qualify(gate, opening_checks(review)[self.opening_policy]) == "WAIT_OPENING_RANGE":
            self.candidates.append(dict(
                at=at, day=minute.execution.bar.trading_day, result="WAIT_OPENING_RANGE",
                opening_reason=review.reason, recovery_rechecked=False,
            ))
            return
        super()._entry(minute, at)


def _old_account(run):
    book = run.account
    pauses, recovery = discipline._inspect_recovery(run)
    b19_ids = {row["obligation"]["intent_id"] for row in run.b19}
    return dict(
        queued=sum(row["result"] == "RESEARCH_OPEN_QUEUED" for row in run.candidates),
        candidates=run.candidates, fills=ledger._fill_values(book), rounds=len(book.closed_rounds),
        b19_fills=sum(item.decision_id in b19_ids for item in book.fills),
        final_equity=book.equity(), pending_open=bool(book.pending_opens), pending_exit=bool(book.pending_exits),
        position_quantity=run.state.quantity, account_day_loss_triggers=book.day_loss_triggers,
        pauses=pauses, recovery=recovery, tape_sha256=payload_hash(discipline._commands(book)),
    )


def _legacy(market):
    prepared = ledger.longs._prepared()
    if prepared[1] != market.data[-1]:
        raise ValueError("RISK34_LEGACY_MARKET_IDENTITY")
    baseline = _old_account(discipline.ReviewedLongReplay(prepared).drive())
    outcomes = {}
    before = {row["at"]: row["result"] for row in baseline["candidates"]}
    for policy in POLICIES:
        current = _old_account(_OpeningRestrictedLegacy(prepared, market, policy).drive())
        current["changed_candidates"] = [
            dict(at=row["at"], original=before[row["at"]], updated=row["result"])
            for row in current["candidates"] if before[row["at"]] != row["result"]
        ]
        outcomes[policy] = current
    return dict(baseline=baseline, policies=outcomes)


def replay():
    market = risk32.OpeningDisciplineReplay()
    joined, rows = _admissions(market)
    disagreement = [row for row in rows if len(set(row["allowed"].values())) > 1]
    changed = [row for row in rows if any(row["actions"][policy] != row["actions"][POLICIES[-1]]
                                          for policy in POLICIES)]
    paired_charts = []
    for at, owner in zip(risk32.risk30.P18_CLOCKS, ("OPEN_LONG", "WAIT"), strict=True):
        row, = (row for row in rows if row["at"] == at)
        paired_charts.append(dict(at=at, owner_given_other_facts=owner, observed=row))
    account = _simulate(rows)
    if any(payload_hash(run["market_sha256"]) != joined["market_sha256"]
           for run in account["accounts"].values()):
        raise ValueError("RISK34_SIMULATION_MARKET_IDENTITY")
    legacy = _legacy(market)
    timing = discipline._time(market.data)
    probe = risk32.prior._course_opening_probe(market.work)
    early_hits = {row["at"] for row in probe["qualifying_price_examples"]}
    return _wire(dict(
        policy="risk34_opened_jm2605_discipline_audit", trading_days=len(market.work.openings),
        scope="OPENED_2025-12-05_TO_2026-02-05_JM2605",
        market_sha256=joined["market_sha256"], turnover_sha256=joined["turnover_sha256"],
        sources=market.data[-1], answer_sha256=market.work.answer_sha,
        opening_close_diagnostics=joined["closes"], signal_count=len(rows),
        pre_opening_counts={model: Counter(row["base"][model] for row in rows) for model in ENTRY_MODELS},
        opening_disagreements=disagreement, changed_actions=changed, p18_given_charts=paired_charts,
        early_course_probe=probe, early_course_crosses=sorted(early_hits & {row["at"] for row in rows}),
        signals=rows, research_accounts=account, legacy_conditional=legacy, reviewed_holding_clocks=timing,
        independent_score=None, r5_status="PARTIAL", readiness="RESEARCH_ONLY",
    ))


if __name__ == "__main__":
    report = replay()
    path = OUTPUT / (payload_hash(report) + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n")
    print(path)
