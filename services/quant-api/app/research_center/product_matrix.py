"""Read only local Backtest Center research archives. Never launch a job on GET."""

from datetime import date
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
import re

from app.backtest_center.codec import digest
from app.core.env import PROJECT_ROOT
from app.research_center.htdy_portfolios import unpack
from app.research_result_files import read_result_file, safe_result_root

DAYS = {"htdy": 726, "subing": 300, "donchian": 12}
LABELS = {"优先复验", "暂缓", "成本敏感", "缺证", "观察", "样本少", "短窗基准"}


def check(value):
    if not value:
        raise ValueError("MATRIX_INTEGRITY")


def products():
    scope = (
        (PROJECT_ROOT / "data/universe/active_products.txt").read_text().upper().split()
    )
    check(len(scope) == len(set(scope)) == 43)
    return scope


def matrix(root: Path):
    raw = read_result_file(safe_result_root(root / "sprint43") / "matrix.json")
    check(len(raw) <= 2_000_000)
    data = json.loads(raw)
    check(
        data["version"] == "native_matrix_v1"
        and digest(data["items"]) == data["sha256"]
    )
    scope = products()
    expected = {(s, p, t) for s in DAYS for p in scope for t in (1, 2)}
    pairs = {}
    ids = set()
    for item in data["items"]:
        strategy, p, t = item["strategy"], item["product"], item["ticks"]
        check(
            type(t) is int
            and (strategy, p, t) in expected
            and item["assessment"] in LABELS
        )
        expected.remove((strategy, p, t))
        pair = pairs.setdefault((strategy, p), [])
        pair.append(item)
        if "other_windows" in item:
            check((strategy, p, t, item["status"]) == ("htdy", "PS", 1, "BLOCKED"))
            windows = {}
            for w in item["other_windows"]:
                check(
                    (w["strategy"], w["product"], w["status"], w["supplement"])
                    == ("htdy", "PS", "COMPLETED", True)
                )
                check(
                    w["days"] == {"2025-01-07": 461, "2025-12-03": 242}[w["start"]]
                    and w["end"] == "2026-12-02"
                )
                check(
                    w["run_id"] not in ids and re.fullmatch("[a-f0-9]{64}", w["run_id"])
                )
                ids.add(w["run_id"])
                seen = windows.setdefault(w["start"], {})
                check(w["ticks"] not in seen and type(w["ticks"]) is int)
                seen[w["ticks"]] = (w["input_sha256"], w["calendar"])
            check(
                windows
                and all(set(v) == {1, 2} and v[1] == v[2] for v in windows.values())
            )
        if item["status"] == "BLOCKED":
            check(
                item["reason"]
                and item["assessment"] == "缺证"
                and "net_pnl" not in item
                and "run_id" not in item
            )
            continue
        check(item["status"] == "COMPLETED" and item["days"] == DAYS[strategy])
        check(date.fromisoformat(item["start"]) <= date.fromisoformat(item["end"]))
        check(
            all(
                type(item[k]) is int and item[k] >= 0
                for k in ("wins", "closed", "open", "fills", "loss_streak")
            )
        )
        check(item["wins"] <= item["closed"] and item["loss_streak"] <= item["closed"])
        check(
            all(
                re.fullmatch("[a-f0-9]{64}", item[k])
                for k in ("run_id", "sha256", "input_sha256", "calendar")
            )
        )
        check(item["run_id"] not in ids)
        ids.add(item["run_id"])
        check(
            all(
                D(item[k]).is_finite()
                for k in (
                    "net_pnl",
                    "max_drawdown_pct",
                    "without_best",
                    "first_half",
                    "second_half",
                )
            )
        )
        check(
            D(item["first_half"]) + D(item["second_half"]) == D(item["net_pnl"])
            and D(item["max_drawdown_pct"]) >= 0
        )
    check(not expected)
    for a, b in pairs.values():
        check(a["assessment"] == b["assessment"])
        if a["status"] == b["status"] == "COMPLETED":
            check(
                a["assessment"] != "缺证"
                and all(
                    a[k] == b[k] for k in ("start", "end", "input_sha256", "calendar")
                )
            )
    return data


def evidence(root: Path, uid: str):
    matches = [
        r
        for item in matrix(root)["items"]
        for r in [item, *item.get("other_windows", [])]
        if r.get("run_id") == uid
    ]
    check(len(matches) == 1)
    item = matches[0]
    kind = item["strategy"]
    product = item["product"].lower()
    if kind == "subing":
        file = root / "subing-v5-universe/runs" / (uid + ".json")
    else:
        prefix = f"{product}-{item['ticks']}-" if kind == "htdy" else ""
        folder = root / "sprint43" / kind
        if item.get("supplement"):
            check(
                kind == "htdy" and product in ("a", "eb", "eg", "jd", "ic", "im", "ps")
            )
            folder = root / "htdy43-complete-20261218"
        file = folder / (prefix + uid + ".json.gz")
    safe_result_root(file.parent)
    raw = read_result_file(file)
    check(sha256(raw).hexdigest() == item["sha256"])
    obj = json.loads(raw if kind == "subing" else unpack(raw))
    snap, result = obj["snapshot"], obj["result"]
    key = digest(snap)
    rh = digest(result)
    check(
        uid == obj["run_id"]
        and snap["input_sha256"] == item["input_sha256"]
        and rh == obj.get("sha", obj.get("result_sha256"))
    )
    if kind == "donchian":
        check(
            snap["execution_policy_version"] == "donchian_physical_next_minute_v2"
            and digest([key, rh]) == uid
            and snap["stress"] == (0 if item["ticks"] == 1 else 3)
            and snap["direction"] == "both"
            and snap["params"] == [20, 10]
        )
        check(
            all(
                re.fullmatch(product.upper() + r"\d{4}", c)
                for c in snap["physical_contracts"]
            )
        )
    else:
        check(
            uid == key
            and snap["product"] == product
            and snap["slip" if kind == "htdy" else "slippage_ticks"] == item["ticks"]
        )
    if kind == "htdy":
        check(
            (snap["execution_policy"], snap["frequency"], snap["decision_policy"])
            == (
                "htdy_single_independent_cost_v3",
                "60m",
                "htdy_32_completed_h1_terminal_reverse_minimum_v1",
            )
        )
    if kind == "subing":
        from app.research_center import subing_v5_archive as subing

        check(
            snap["decision_policy"] == subing.POLICY and snap["study"] == subing.STUDY
        )
    fills = result["report"]["native_fills"]
    days = result["report"]["native_settlements"]
    check(len(fills) == item["fills"] and len(days) == item["days"])
    check(digest([d["trading_day"] for d in days]) == item["calendar"])
    check(abs(D(days[-1]["equity"]) - 1000000 - D(item["net_pnl"])) < D(".00001"))
    return dict(
        run_id=uid,
        days=[{k: d[k] for k in ("trading_day", "equity", "fees")} for d in days],
        fills=[
            {
                k: f[k]
                for k in (
                    "contract",
                    "trading_day",
                    "direction",
                    "position_effect",
                    "quantity",
                    "price",
                    "fee",
                    "modeled_fill_at",
                    "native_fill_at",
                    "role",
                )
            }
            for f in fills
        ],
    )


def portfolios(root: Path, version="v1"):
    """A capital comparison needs all four identities at both costs, including explicit failures."""
    import csv
    import io

    base = safe_result_root(root / "sprint43/portfolio")
    check(version in ("v1", "v2"))
    dest = base if version == "v1" else safe_result_root(base / "v2")
    audit = json.loads(read_result_file(dest / "audit.json"))
    check(audit["version"] == version and audit["runs"] + audit["blocked"] == 32)

    def table(name):
        raw = read_result_file(dest / name)
        check(len(raw) < 1_000_000 and sha256(raw).hexdigest() == audit["sha256"][name])
        return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))

    rows = table("summary.csv")
    expected = {
        (str(c), g, t)
        for c in (100000, 200000, 500000, 1000000)
        for g in ("ht", "jm", "both", "risk")
        for t in ("1", "2")
    }
    blocked = table("blocked.csv") if audit["blocked"] else []
    check(len(blocked) == audit["blocked"] and len(rows) == audit["runs"])
    for item in blocked:
        expected.remove((item["capital"], item["group"], item["tick"]))
        check(item["reason"] and not item.get("net"))
    sources = set()
    net_by_scope = {}
    curves = {}
    entries = {}
    rejected = {}
    for r in rows:
        c, g, t = r["capital"], r["group"], r["tick"]
        check((c, g, t) in expected)
        expected.remove((c, g, t))
        uid = r["run_id"]
        check(re.fullmatch("[a-f0-9]{64}", uid))
        obj = json.loads(unpack(read_result_file(base / f"{g}-{c}-{t}-{uid}.json.gz")))
        s, v = obj["snapshot"], obj["result"]
        check(digest(s) == uid == obj["run_id"] and digest(v) == obj["sha"])
        check(
            (s["profile"], s["capital"], s["slip"], s["max_margin"])
            == (g, int(c), int(t), "0.3" if g == "risk" else "1")
        )
        check(
            s["policy"] == f"htdy_A_jm_V5_independent_cost_{version}"
            and s["window"] == ["2023-12-04", "2026-03-31"]
        )
        sources.add(digest([s["source"], s["inputs"], s["window"], s["policy"]]))
        entries[uid] = {
            (f["contract"], f["direction"], f["signal_available_at"]): str(
                f["native_trade_id"]
            )
            for f in v["fills"]
            if f["position_effect"] == "OPEN"
        }
        rejected[uid] = {
            (
                a["contract"],
                "LONG" if a["side"] == 1 else "SHORT",
                a["signal_available_at"],
            ): a["reason"]
            for a in v["attempts"]
            if a.get("reason") == "ESTIMATED_MARGIN_LIMIT"
        }
        daily = v["daily"]
        check(
            len(daily) == int(r["days"]) == 561 and len(v["fills"]) == int(r["fills"])
        )
        check(
            D(r["net"])
            == D(daily[-1]["after"]["equity"]) - D(c)
            == D(r["jm_net"]) + D(r["ht_net"])
        )
        check(
            sum((D(x["changes"].get("jm", "0")) for x in daily), D(0)) == D(r["jm_net"])
        )
        net = {
            key.upper(): sum((D(x["changes"][key]) for x in daily), D(0))
            for key in daily[0]["changes"]
        }
        check(
            set(net)
            == (
                {"JM"}
                if g == "jm"
                else {"AL", "ZN", "UR", "TA", "OI", "PK"}
                if g == "ht"
                else {"AL", "ZN", "UR", "TA", "OI", "PK", "JM"}
            )
        )
        if g != "jm":
            net["HT"] = sum(v for k, v in net.items() if k != "JM")
        net["ALL"] = D(r["net"])
        net_by_scope[c, g, t] = net
        if g in ("both", "risk"):
            curves[uid] = [x["after"]["equity"] for x in daily]
        peak = D(c)
        dd = D(0)
        for x in daily:
            eq = D(x["after"]["equity"])
            peak = max(eq, peak)
            dd = max(dd, (peak - eq) * 100 / peak)
        check(abs(dd - D(r["dd_pct"])) <= D(".00005"))
        check(
            all(
                D(r[k]).is_finite() and D(r[k]) >= 0
                for k in (
                    "commission",
                    "slippage",
                    "peak_margin_pct",
                    "rejected",
                    "closed",
                )
            )
        )
        check(sum((D(f["commission"]) for f in v["fills"]), D(0)) == D(r["commission"]))
        check(
            sum((D(f["execution_cost"]) for f in v["fills"]), D(0)) == D(r["slippage"])
        )
        r.pop("artifact")
    check(not expected and len(sources) == 1)
    ids = {(r["capital"], r["group"], r["tick"]): r["run_id"] for r in rows}
    attribution, overlap, comparison = map(
        table, ("attribution.csv", "overlap.csv", "comparison.csv")
    )
    for r in attribution + overlap:
        check(ids[r["capital"], r["group"], r["tick"]] == r["run_id"])
    remaining = {(uid, k) for key, uid in ids.items() for k in net_by_scope[key]}
    for r in attribution:
        remaining.remove((r["run_id"], r["scope"]))
        check(
            D(r["net"]) == net_by_scope[r["capital"], r["group"], r["tick"]][r["scope"]]
        )
    check(not remaining)
    required = set()
    for c, g, t in ids:
        if g not in ("risk", "both"):
            continue
        if (c, "ht", t) in ids and (c, "jm", t) in ids:
            required.update((c, t, "separate", g, k) for k in net_by_scope[c, g, t])
        if g == "risk" and (c, "both", t) in ids:
            required.update((c, t, "both", g, k) for k in net_by_scope[c, g, t])
    for r in comparison:
        c, t, b, g, k = r["capital"], r["tick"], r["baseline"], r["target"], r["scope"]
        required.remove((c, t, b, g, k))
        start = (
            sum(net_by_scope[c, q, t].get(k, D(0)) for q in ("ht", "jm"))
            if b == "separate"
            else net_by_scope[c, b, t][k]
        )
        check(abs(net_by_scope[c, g, t][k] - start - D(r["delta"])) < D(".00001"))
        check(ids[r["capital"], r["target"], r["tick"]] == r["target_run_id"])
        check(
            D(r["delta"])
            == D(r["matched_delta"])
            + D(r["avoided"])
            - D(r["missed"])
            + D(r["new_net"])
        )
    check(not required)
    affected = table("affected.csv")
    for change in affected:
        c, t, b = change["capital"], change["tick"], change["baseline"]
        uid = change["target_run_id"]
        event = (change["contract"], change["direction"], change["signal_available_at"])
        if b == "separate":
            b = "jm" if change["contract"].startswith("JM") else "ht"
        check(
            entries[ids[c, b, t]].get(event, "") == change["base_entry"]
            and entries[uid].get(event, "") == change["target_entry"]
            and rejected[uid].get(event, "") == change["target_rejection"]
        )
    check_effects(affected, comparison)
    joint = {uid for (_, group, _), uid in ids.items() if group in ("risk", "both")}
    check(len(overlap) == len(joint) and {x["run_id"] for x in overlap} == joint)
    return dict(
        items=rows,
        curves=curves,
        affected=affected,
        blocked=blocked,
        attribution=attribution,
        overlap=overlap,
        comparison=comparison,
    )


def check_effects(affected, comparisons):
    from collections import defaultdict

    changes = defaultdict(list)
    seen = set()
    for row in affected:
        key = (row["baseline"], row["target_run_id"])
        event = (*key, row["contract"], row["direction"], row["signal_available_at"])
        check(event not in seen)
        seen.add(event)
        check(
            (bool(row["base_net"]), bool(row["target_net"]))
            == (bool(row["base_entry"]), bool(row["target_entry"]))
            == {"absent": (True, False), "new": (False, True), "changed": (True, True)}[
                row["kind"]
            ]
        )
        check(D(row["target_net"] or 0) - D(row["base_net"] or 0) == D(row["delta"]))
        changes[key].append(row)
    for item in comparisons:
        if item["scope"] != "ALL":
            continue
        rows = changes.pop((item["baseline"], item["target_run_id"]), [])
        check(
            all(
                all(x[k] == item[k] for k in ("capital", "tick", "target"))
                for x in rows
            )
        )
        missing = [D(x["base_net"]) for x in rows if x["kind"] == "absent"]
        check(sum(D(x["delta"]) for x in rows) == D(item["delta"]))
        check(
            sum(-v for v in missing if v < 0) == D(item["avoided"])
            and sum(v for v in missing if v > 0) == D(item["missed"])
        )
        check(
            sum(v < 0 for v in missing) == int(item["avoided_n"])
            and sum(v > 0 for v in missing) == int(item["missed_n"])
        )
        for kind, number, value in (
            ("new", "new_n", "new_net"),
            ("changed", "changed", "matched_delta"),
        ):
            sub = [D(x["delta"]) for x in rows if x["kind"] == kind]
            check(len(sub) == int(item[number]) and sum(sub) == D(item[value]))
    check(not changes)
