"""Pin JM's remaining 165 days from the same successful native selection, without changing any account."""

from contextlib import closing
import json
import sqlite3
from scripts.research import subing_v5_universe as universe
from scripts.research.subing_jm_v257 import SOURCE
from app.backtest_center.codec import digest, encode

OUT = universe.ROOT / "output/sprint8/extension"
START, END = "2026-04-01", "2026-12-02"
DAYS = 165


def selection():
    with closing(sqlite3.connect(universe.DB.as_uri() + "?mode=ro", uri=True)) as db:
        raw, snapshot, sha = db.execute(
            "SELECT submission_identity,snapshot,result_digest FROM bt_runs WHERE run_id=? AND status='SUCCEEDED'",
            (SOURCE,),
        ).fetchone()
    proof = json.loads(raw)["selection_proof"]
    snap = json.loads(snapshot)
    universe.check(digest(proof["rollover"]) == snap["input_sha256"], "JM_SELECTION")
    rank = [d for d in proof["rank1_proof"] if START <= d["trading_day"] <= END]
    days = [d["trading_day"] for d in rank]
    universe.check(
        days == sorted(set(days))
        and len(days) == DAYS
        and (days[0], days[-1]) == (START, END),
        "EXTENSION_DAYS",
    )
    legs = []
    for seg, leg in zip(proof["segments"], proof["rollover"]["legs"], strict=True):
        if seg["end"] < START or seg["start"] > END:
            continue
        start = max(START, seg["start"])
        legs.append(
            dict(part=dict(seg, start=start), config=dict(leg["config"], start=start))
        )
    universe.check(
        [x["part"]["contract"] for x in legs] == ["JM2605", "JM2609", "JM2701"],
        "EXTENSION_LEGS",
    )
    return dict(
        item=dict(
            start=START, end=END, uid=SOURCE, rank=digest(rank), source_digest=sha
        ),
        rank=rank,
        legs=legs,
        files=snap["data_files"],
    )


if __name__ == "__main__":
    evidence = selection()
    universe.check(OUT == OUT.resolve(), "OUT")
    universe.seal(OUT / "selection.json", encode(evidence).encode())
    universe.factors_for_rank(
        "jm", evidence["item"], evidence["rank"], market_context=None, destination=OUT
    )
    print("verified", DAYS, digest(evidence))
