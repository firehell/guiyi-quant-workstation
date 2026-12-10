"""Read-only validation of a replayed predecessor before starting a new Paper run."""

from datetime import date, datetime
from decimal import Decimal
import re

from app.subing_model.store import digest

RESTART_PROOF = "subing_paper_flat_restart_v1"


def validate_predecessor(store, proof, run_id):
    if (proof.get("schema") != RESTART_PROOF or proof.get("run_id") != run_id
            or not isinstance(run_id, str) or not re.fullmatch(r"subing-portfolio-(15|16)-[0-9T]+", run_id)):
        raise ValueError("PORTFOLIO_RESTART_PROOF_INVALID")
    row, events = store.load(run_id)
    result = row["state"]["result"]
    accounts = result["accounts"]
    if (not events or row["sequence"] != proof.get("sequence") or row["tail_hash"] != proof.get("tail_hash")
            or digest(row["state"]) != proof.get("projection_sha256") or events[-1]["day"] != proof.get("trading_day")
            or result.get("auto_order") is not False):
        raise ValueError("PORTFOLIO_RESTART_PROOF_STALE")
    if (result["pending_exit_contracts"] or result["valuation_unproven"]
            or any(row["open_layers"] or row["pending"] or row["summary"]["open_quantity"] != 0 for row in accounts.values())):
        raise ValueError("PORTFOLIO_PREDECESSOR_NOT_FLAT")
    last_day = events[-1]["day"]
    last_contexts = next((event["contexts"] for event in reversed(events)
                          if event["day"] == last_day and event.get("contexts")), None)
    if (not last_contexts or datetime.fromisoformat(events[-1]["minute"]) != max(
            datetime.fromisoformat(context["day_end"]) for context in last_contexts.values())):
        raise ValueError("PORTFOLIO_PREDECESSOR_DAY_INCOMPLETE")
    initial = Decimal(row["identity"]["policy"]["initial_cash"])
    return {
        "run_id": run_id, "sequence": row["sequence"], "tail_hash": row["tail_hash"],
        "through": last_day, "observed_at": events[-1]["observed_at"],
        "missing_day": date.fromisoformat(proof["missing_day"]).isoformat(),
        "initial_cash": str(initial), "equity": result["equity"],
        "net": str(Decimal(result["equity"]) - initial), "reason": "OBSERVATION_PREFIX_MISSING",
    }


def require_new_day(predecessor, day):
    if predecessor and day <= date.fromisoformat(predecessor["missing_day"]):
        raise ValueError("PORTFOLIO_RESTART_DAY_NOT_NEW")
