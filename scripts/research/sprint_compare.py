"""Compare the two fully audited shared batches by economic evidence, not process-generated IDs."""

import csv
import gzip
import io
import json
from decimal import Decimal as D
from hashlib import sha256

from app.research_center.product_matrix import portfolios
from app.backtest_center.codec import digest
from scripts.research.sprint_matrix import ROOT, publish, read, require

BASE = ROOT / "output/sprint43/portfolio"


def execution(result):
    return [
        {
            k: v
            for k, v in f.items()
            if k not in ("native_order_id", "native_trade_id", "signal_id")
        }
        for f in result["fills"]
    ]


def submissions(result):
    # Decision IDs contain the source run key. Keep every price, size, time and rejection.
    return [
        {
            **{
                k: v
                for k, v in a.items()
                if k not in ("signal_id", "decision", "orders")
            },
            "orders": [
                {k: v for k, v in order.items() if k != "native_order_id"}
                for order in a["orders"]
            ],
        }
        for a in result["attempts"]
    ]


def raw(r):
    prefix = "-".join(r[k] for k in ("group", "capital", "tick", "run_id"))
    obj = json.loads(gzip.decompress(read(BASE / (prefix + ".json.gz"))))
    require(
        digest(obj["snapshot"]) == obj["run_id"] == r["run_id"]
        and digest(obj["result"]) == obj["sha"],
        "ACCOUNT_DIGEST",
    )
    minutes = read(BASE / (r["run_id"] + ".minutes.gz"))
    require(sha256(minutes).hexdigest() == obj["result"]["minute_sha"], "MINUTE_DRIFT")
    return obj, sha256(gzip.decompress(minutes)).hexdigest()


def key(r):
    return r["group"], r["capital"], r["tick"]


def main():
    a, b = (portfolios(ROOT / "output", v) for v in ("v1", "v2"))
    rows = []
    previous = {key(r): r for r in a["items"]}
    require({key(r) for r in b["items"]} == set(previous), "COMPLETION_CHANGED")
    require(
        sorted(a["blocked"], key=key) == sorted(b["blocked"], key=key),
        "FAILURE_CHANGED",
    )
    for r in b["items"]:
        first = previous[key(r)]
        before, minute1 = raw(first)
        after, minute2 = raw(r)

        def params(x):
            return {
                k: v for k, v in x["snapshot"].items() if k not in ("policy", "source")
            }

        require(params(before) == params(after), "CONFIG_CHANGED")
        left, right = before["result"], after["result"]
        comparisons = dict(
            orders=submissions(left) == submissions(right),
            fills=execution(left) == execution(right),
            days=left["daily"] == right["daily"],
            minutes=minute1 == minute2,
            summary=all(first[k] == r[k] for k in first if k != "run_id"),
        )
        rows.append(
            dict(
                group=r["group"],
                capital=r["capital"],
                tick=r["tick"],
                **comparisons,
                net_delta=D(r["net"]) - D(first["net"]),
                run_v1=first["run_id"],
                run_v2=r["run_id"],
            )
        )
    buf = io.StringIO()
    writer = csv.DictWriter(buf, list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    print("completed", len(rows), "same failure clocks", len(a["blocked"]))
    for field in comparisons:
        print(field, sum(r[field] for r in rows))
    require(all(r[k] for r in rows for k in comparisons), "EXECUTION_CHANGED")
    publish("version_comparison.csv", buf.getvalue().encode("utf-8-sig"))


if __name__ == "__main__":
    main()
