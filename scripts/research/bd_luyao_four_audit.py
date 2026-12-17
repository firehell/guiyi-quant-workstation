"""Reconcile four independent accounts per profile against archived F and report entry changes."""
import argparse
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.strategy_center.bd_luyao import ARCHIVE_SHA256
from scripts.research.bd_luyao_study import ARCHIVE, FUSION_PRODUCTS, RunStore, audit, require
from scripts.research.bd_luyao_entries import write_csv


def economics(r):
    keys = ("contract", "direction", "position_effect", "side", "quantity", "role", "sleeve",
            "signal_bar_end", "modeled_fill_at", "native_fill_at", "price", "fee")
    return [tuple(f[k] for k in keys) for f in r["report"]["native_fills"]]


def compare(base, current):
    shared = base.keys() & current.keys()
    lost = base.keys() - shared
    added = current.keys() - shared
    removed = sum((base[k] for k in lost), D(0))
    extra = sum((current[k] for k in added), D(0))
    changed = sum((current[k] - base[k] for k in shared), D(0))
    require(sum(current.values()) - sum(base.values()) == extra + changed - removed)
    return dict(shared=len(shared), shared_pnl_change=changed, removed_wins=sum(base[k] > 0 for k in lost),
                removed_losses=sum(base[k] < 0 for k in lost), removed=len(lost), removed_net=removed,
                added=len(added), added_net=extra)


def inspect(folder, archived, preview, stage, tick, base):
    record = json.loads((folder / f"{stage}{tick}.json").read_text())
    store = RunStore.open_reader(folder / "runs.sqlite3")
    r = store.research_publication(record["run_id"])
    checked = record.copy()
    entries, _ = audit(checked, r)
    require(checked == record and (record["product"], record["stage"], record["slippage_ticks"],
                                   record["direction"]) == (folder.name, stage, tick, "BOTH"))
    require(record["source_sha256"] == archived["source_sha256"] and record["open_cycles"] == 0)
    snap = r["snapshot"]
    require(snap["research_profile_id"] == r["config"]["profile_id"] == f"bd_luyao_study_{stage}_BOTH_v1")
    if stage == "F":
        old = preview.research_publication(archived["run_id"])
        require(old["result_digest"] == archived["result_digest"] and economics(old) == economics(r)
                and old["equity"] == r["equity"])
        base = entries
    attempts = r["report"]["attempts"]
    veto = set()
    for a in attempts:
        if "prior_tr20" not in a:
            continue
        narrow = D(a["stop_distance"]) < D(a["prior_tr20"])
        blocked = (stage in "GI" and a["trigger"] == "BREAKOUT") or (stage in "HI" and narrow)
        require(narrow == a["narrow"] and blocked == (a["action"] == "ENTRY_FILTERED"))
        if blocked:
            require(not a["orders"])
            veto.add((a["contract"], a["direction"], a["signal_bar_end"]))
    require(not entries.keys() & veto)
    require(stage == "F" or len(veto) > 0)
    fees = D(record["fees"])
    slip = D(snap["contract_multiplier"]) * D(snap["tick_size"]) * tick * sum(
        f["quantity"] for f in r["report"]["native_fills"])
    row = dict(product=folder.name, stage=stage, ticks=tick, cycles=len(entries),
               wins=sum(v > 0 for v in entries.values()), net=D(record["net_pnl"]),
               dd_pct=D(record["max_drawdown_pct"]), fees=fees, slip=slip,
               largest_win=D(record["largest_win"]), vetoed_base=len(veto & base.keys()),
               **compare(base, entries), fills=record["native_fills"], settlements=record["trading_days"],
               risk_overruns=record["risk_overruns"], run_id=record["run_id"],
               result_digest=record["result_digest"], source_sha256=record["source_sha256"],
               code_sha256=record["code_sha256"])
    return entries, row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--preview", type=Path, required=True)
    parser.add_argument("--through", choices=list("FGHI"), default="I")
    args = parser.parse_args()
    preview = RunStore.open_reader(args.preview / "runs.sqlite3")
    raw = ARCHIVE.read_bytes()
    require(sha256(raw).hexdigest() == ARCHIVE_SHA256)
    old = {(x["product"], x["slippage_ticks"]): x for x in json.loads(raw)["items"]
           if x["stage"] == "F" and x["direction"] == "BOTH"}
    rows = []
    for product in FUSION_PRODUCTS:
        for tick in (1, 2):
            base = None
            for stage in "FGHI":
                entries, result = inspect(args.out / product, old[product, tick], preview, stage, tick, base)
                if stage == "F":
                    base = entries
                rows.append(result)
                if stage == args.through:
                    break
            print(product, tick, args.through, "verified", flush=True)
    require(len({x["run_id"] for x in rows}) == len(rows) and len({x["code_sha256"] for x in rows}) == 1)
    write_csv(args.out / f"through-{args.through}.csv", rows)


if __name__ == "__main__":
    main()
