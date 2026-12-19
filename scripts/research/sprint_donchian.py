"""Run both original-fee cost levels on the fixed P1-10 intraday cohort."""

import csv
import gzip
import json
import os
import sys
import tempfile
from decimal import Decimal, localcontext
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / "output/phase1-donchian-202612"
OUT = ROOT / "output/sprint43/donchian"


def main():
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory

    values, _ = profile(runtime_directory() / PROFILE)
    python = values["GUIYI_BACKTEST_PLUS_PYTHON"]
    if sys.executable != python:
        os.execve(
            python,
            [python, "-B", "-u", __file__],
            {**os.environ, **{k: values[k] for k in PLUS}},
        )

    from app.backtest_center.codec import digest
    from app.backtest_center.plus_reconcile import MONEY_CONTEXT
    from app.backtest_center.errors import BacktestError
    from app.backtest_center.plus_bundle_access import bundle_access
    from phase1_donchian_native import simulate, VARIANTS
    from phase1_donchian_verify import verify, require

    products = (ROOT / "data/universe/active_products.txt").read_text().split()
    require(len(products) == len(set(products)) == 43, "scope")
    bundle = Path(values["GUIYI_BACKTEST_PLUS_BUNDLE"])
    rows = []
    require(OUT.resolve() == OUT, "result path")
    OUT.mkdir(parents=True, exist_ok=True)
    for p in products:
        stem = "scope-" + p + "-60m"
        path = INPUT / (stem + "-input.json")
        proof = json.loads((INPUT / (stem + "-eligibility.json")).read_bytes())
        for tick, stress in ((1, 0), (2, 3)):
            row = dict(
                product=p.upper(),
                ticks=tick,
                status="BLOCKED",
                reason="",
                run_id="",
                artifact="",
                start="2026-11-16",
                end="2026-12-01",
                capital=1000000,
                net_pnl="",
                max_drawdown_pct="",
                closed="",
                open="",
                commission="",
                slippage="",
                sha256="",
            )
            rows.append(row)
            if proof.get("code"):
                row["reason"] = proof["code"]
                continue
            source = json.loads(path.read_bytes())
            data = source["payload"]
            require(
                digest(data) == source["sha256"] == proof["sha256"]
                and (data["product"], data["since"], data["through"], data["frequency"])
                == (p, row["start"], row["end"], "60m"),
                "input",
            )
            try:
                with bundle_access(bundle):
                    run = simulate(
                        data, proof["sha256"], VARIANTS[0], "both", stress, bundle
                    )
                    name = OUT / (run["run_id"] + ".json.gz")
                    raw = gzip.compress(
                        json.dumps(run, separators=(",", ":")).encode(), mtime=0
                    )
                    with tempfile.NamedTemporaryFile(dir=OUT) as f:
                        f.write(raw)
                        f.flush()
                        try:
                            os.link(f.name, name)
                        except FileExistsError:
                            require(name.read_bytes() == raw, "run collision")
                    if "diagnostic" in run["result"]:
                        row["reason"] = run["result"]["diagnostic"]
                        continue
                    with localcontext(MONEY_CONTEXT):
                        a = verify(name, path, bundle)
                    require(a["days"] == 12, "coverage")
                    row.update(
                        status="COMPLETED",
                        run_id=run["run_id"],
                        artifact=str(name.relative_to(ROOT)),
                        net_pnl=a["net_cny"],
                        max_drawdown_pct=str(Decimal(a["max_dd"]) * 100),
                        closed=a["closed_long"] + a["closed_short"],
                        open=a["terminal_open_entries"],
                        commission=a["fees_cny"],
                        sha256=sha256(raw).hexdigest(),
                    )
            except BacktestError as e:
                row["reason"] = e.code
            print(p, tick, row["reason"] or row["status"], flush=True)
    with tempfile.NamedTemporaryFile("w", dir=OUT, delete=False, newline="") as f:
        writer = csv.DictWriter(f, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    os.replace(f.name, OUT / "summary.csv")


if __name__ == "__main__":
    main()
