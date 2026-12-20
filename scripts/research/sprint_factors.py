"""Walk-forward diagnostics on previously seen, independently funded native accounts.

Never splice equity between different positions and never train on 2022.
"""

import csv
import io
import json
from decimal import Decimal as D
from hashlib import sha256

from app.research_center.htdy_portfolios import unpack, verify_trades
from scripts.research.sprint_matrix import ROOT, digest, lifecycle, publish, read, require

IDS = {
    "A": [
        (
            "c0d69c930f1310f662148bfe0f7d958c6038984307030553dc9e6b33f176c1ae",
            "5e377b9a1a2acf2395b11566892b6b670117b6c16349589fe6f8134bb8bccd7b",
        ),
        (
            "5b61f27cea052266ec29c8f033c7040474c35d33ae9d261a846856016f026043",
            "9f089212c362e51726e4e0a836a3cae63aa5c385d1b6c8102bbbe1fd871e651d",
        ),
    ],
    "JM": [
        (
            "01ee4e7f430cc8e7c97429b54a7c57269a25748af7b4b6c4aaf8f529293436a0",
            "4f39c5fc3b9d8c1b6d1665968f8b0979cb1a1e02afc44aa78cb3a51a20907534",
        ),
        (
            "1202d6b067ba8af7235a24c995619328c6d47922b71191882f7d98892f1feb1a",
            "8c70242646d141323a14dd365f139b2d53e2ce3892e94055ec1560dd1884a874",
        ),
    ],
}


def source(group, filtered, tick):
    uid = IDS[group][filtered][tick - 1]
    a = group == "A"
    folder = (
        ROOT
        / "output"
        / ("stage-review-20261218/回测原件" if a else "strategy-gates-20261218/long")
    )
    path = folder / (f"A{tick}-{uid}.json.gz" if a else uid + ".json")
    raw = read(path)
    run = json.loads(unpack(raw) if a else raw)
    s, r = run["snapshot"], run["result"]
    require(
        uid == digest(s) == run["run_id"]
        and digest(r) == run.get("sha", run.get("result_sha256")),
        "RUN_ID",
    )
    require(
        s["factor_gate"] == (("ur_volume" if a else "atr") if filtered else "base"),
        "GATE",
    )
    if a:
        require(
            s["slip"] == tick and s["policy"] == "shared_htdy_prefix_research_v3",
            "HT_POLICY",
        )
        require(
            sha256(read(folder / f"A{tick}-{uid}.minutes.gz")).hexdigest()
            == r["minute_sha"],
            "MINUTE",
        )
        trades = verify_trades(r, s, independent=True)[0]
        dates = [x["day"] for x in r["daily"]]
        eq = [D(200000)] + [D(x["after"]["equity"]) for x in r["daily"]]
        economic = trades["net"]
        require(
            all(
                eq[i + 1] - eq[i] == sum(map(D, x["changes"].values()))
                for i, x in enumerate(r["daily"])
            ),
            "CHANGES",
        )
    else:
        require(s["variant"] == "V5" and s["slippage_ticks"] == tick, "JM_POLICY")
        daily = r["report"]["native_settlements"]
        dates = [x["trading_day"] for x in daily]
        eq = [D(1000000)] + [D(x["equity"]) for x in daily]
        require(
            all(eq[i] == D(x["previous_equity"]) for i, x in enumerate(daily)), "PRIOR"
        )
        economic = lifecycle(r["trades"])[2]
    require(
        len(dates) == (726 if a else 783)
        and dates == sorted(set(dates))
        and abs(eq[-1] - eq[0] - economic) < D(".01"),
        "COVERAGE",
    )
    return dates, eq, s["input_sha256"], s["factor_pin"]


def folds(dates, curves, lookback):
    for i in range(242, len(dates), 121):
        if i < lookback:
            continue
        end = min(i + 121, len(dates))

        def net(k, t, start, stop):
            return curves[k, t][stop] - curves[k, t][start]

        train = [
            net(1, t, i - lookback, i) - net(0, t, i - lookback, i) for t in (1, 2)
        ]
        pick = all(d > 0 for d in train)
        for t in (1, 2):
            base = net(0, t, i, end)
            trial = net(1, t, i, end)
            yield dict(
                lookback=lookback,
                train_start=dates[i - lookback],
                train_end=dates[i - 1],
                start=dates[i],
                end=dates[end - 1],
                days=end - i,
                tick=t,
                train_delta=train[t - 1],
                choice="filtered" if pick else "base",
                base_net=base,
                filtered_net=trial,
                test_delta=trial - base,
            )


def main():
    rows = []
    for group in IDS:
        curves = {}
        pins = set()
        for k in (0, 1):
            for t in (1, 2):
                dates, curves[k, t], src, feature = source(group, k, t)
                pins.add((digest(dates), src, feature))
        require(len(pins) == 1, "PAIRED_INPUTS")
        for j in (242, 221, 263):
            for f in folds(dates, curves, j):
                if j == 242:
                    print(group, f["start"], f["tick"], f["choice"], f["test_delta"])
                rows.append(
                    dict(
                        group=group,
                        **f,
                        base_run=IDS[group][0][f["tick"] - 1],
                        factor_run=IDS[group][1][f["tick"] - 1],
                    )
                )
    buf = io.StringIO()
    w = csv.DictWriter(buf, list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    publish("factor_folds.csv", buf.getvalue().encode("utf-8-sig"))


if __name__ == "__main__":
    main()
