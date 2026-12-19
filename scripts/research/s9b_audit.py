"""9.4 readback. Reuse 8.2 settlement and minute reconciliation for both arms."""

import json
import re
from datetime import datetime, timedelta
from decimal import Decimal as D, localcontext
from hashlib import sha256

from s9b_loss import OUT, ROOT, check, digest, write
import s8a_audit as audit
import s9b_exit

BASE_IDS = {
    1: "c20b340d5c8233d1d62dc6029d89b50f1f986c3e17d9ff7c68fc887e57527c36",
    2: "f531a8497e7a34933dedc80b32879513214ae61394daafe1c6bde0fa75642613",
}


def verify_pair(control, test):
    for k, v in control.items():
        if k not in {"git", "script", "study", "extra_terms_adapter"}:
            check(test[k] == v, "DRIFT_" + k)
    check(
        control["study"] == "s8a_fixed_six_slots_v1"
        and test["study"] == s9b_exit.STUDY
        and control["native_code_sha256"] == audit.STUDY_CODE
        and test["control_code"] == control["script"]
        and test["script"] == sha256(audit.read(audit.CODE / "s9b_exit.py")).hexdigest()
        and test["protocol_sha256"] == sha256(audit.read(OUT / "约定.md")).hexdigest(),
        "CONTROL",
    )
    for p, h in test["adapters"].items():
        check(sha256(audit.read(audit.CODE / p)).hexdigest() == h, "ADAPTER_DRIFT")


def triggers(s, r):
    """Confirm first qualifying close, strict clock and signal ATR without engine internals."""
    bars = {}
    for p in audit.BASE:
        path = ROOT / f"output/htdy-six-periods-20261216/60m/{p}.json"
        src = json.loads(audit.read(path))["payload"]
        check(digest(src) == s["inputs"][p], "INPUT")
        for seg in src["segments"]:
            seq = [
                (datetime.fromisoformat(b[0]), D(b[2]), D(b[3]), D(b[4]))
                for b in seg["signal_bars"]
            ]
            bars[seg["contract"]] = seq, {v[0]: i for i, v in enumerate(seq)}
    entries = {
        f["native_trade_id"]: f for f in r["fills"] if f["position_effect"] == "OPEN"
    }
    exits = {f["signal_id"]: f for f in r["fills"] if f["role"] == "GIVEBACK_CLOSE"}
    check(
        len(exits) == sum(f["role"] == "GIVEBACK_CLOSE" for f in r["fills"]),
        "PARTIAL_FILL",
    )
    delay = timedelta(seconds=2)
    count = 0
    for a in r["attempts"]:
        if a["role"] != "GIVEBACK_CLOSE":
            continue
        entry = entries[a["entry_id"]]
        end = datetime.fromisoformat(a["signal_bar_end"])
        check(
            entry["contract"] == a["contract"]
            and end + delay
            == datetime.fromisoformat(a["signal_available_at"])
            < datetime.fromisoformat(a["intent_created_at"]),
            "INTENT_TIME",
        )
        seq, ix = bars[a["contract"]]
        start = ix[datetime.fromisoformat(entry["signal_available_at"]) - delay]
        check(start >= 20, "PREHEAT")
        atr = (
            sum(
                max(seq[i][1], seq[i - 1][3]) - min(seq[i][2], seq[i - 1][3])
                for i in range(start - 19, start + 1)
            )
            / 20
        )
        check(atr > 0 and atr == D(a["atr20"]), "BAD_UNIT")
        sign = 1 if entry["direction"] == "LONG" else -1
        peak = D(0)
        for at, _, _, close in seq[start + 1 : ix[end] + 1]:
            if at <= datetime.fromisoformat(entry["native_fill_at"]):
                continue
            move = sign * (close - D(entry["price"]))
            peak = max(peak, move)
            if peak >= 2 * atr and 2 * move <= peak:
                check(
                    at == end and D(a["peak"]) == peak and D(a["move"]) == move,
                    "LATE_EXIT",
                )
                break
        else:
            raise ValueError("UNPROVEN_TRIGGER")
        fill = exits.pop(a["signal_id"], None)
        if fill:
            check(
                datetime.fromisoformat(a["intent_created_at"])
                < datetime.fromisoformat(fill["native_order_at"])
                < datetime.fromisoformat(fill["native_fill_at"])
                and entry["quantity"] == fill["quantity"]
                and entry["contract"] == fill["contract"]
                and entry["direction"] == fill["direction"]
                and fill["position_effect"] != "OPEN",
                "FILL_TIME",
            )
        else:
            check(not any(order["filled"] for order in a["orders"]), "EXIT_FILL_LOST")
        count += 1
    check(not exits and count, "TRIGGER")
    return count


def differences(old, new, identity):
    details, parts = [], {}
    for key in sorted(old.keys() | new.keys()):
        before, after = old.get(key), new.get(key)
        if before == after:
            continue
        delta = (after or D(0)) - (before or D(0))
        if before is None:
            reason = "added"
        elif after is None:
            reason = "skipped"
        elif before < 0:
            reason = "loss_relief" if delta > 0 else "loss_worse"
        elif before > 0:
            reason = "win_gain" if delta > 0 else "win_missed"
        else:
            reason = "flat_changed"
        parts.setdefault(reason, []).append(delta)
        details.append(
            dict(
                **identity,
                contract=key[0],
                direction=key[1],
                signal=key[2],
                reason=reason,
                before=before,
                after=after,
                delta=delta,
            )
        )
    result = {}
    for name in ("loss_relief", "loss_worse", "win_gain", "win_missed", "flat_changed"):
        result[name] = sum(parts.get(name, []), D(0))
        result[name + "_n"] = len(parts.get(name, []))
    return details, result


def main():
    done = re.findall(
        r"^DONE A([12]) ([a-f0-9]{64})$", audit.read(OUT / "run.log").decode(), re.M
    )
    check([v[0] for v in done] == ["1", "2"], "INCOMPLETE")
    output, affected, by_product = [], [], []
    for t, uid in done:
        tick = int(t)
        for folder, case, rid in (
            (audit.OUT, "A", BASE_IDS[tick]),
            (OUT, "giveback", uid),
        ):
            s, r, stream, sha = audit.artifact(folder, "A", tick, rid)
            identity = dict(case=case, tick=tick, run_id=rid)
            if case == "A":
                control, n = s, 0
            else:
                verify_pair(control, s)
                n = triggers(s, r)
            d = audit.scoped_projection(audit.BASE, r, stream, audit.config("A", tick))
            trades = audit.cohort(r, d["trades"])
            blocks = audit.segment_changes(d["days"])
            if case == "A":
                base, original, prior = d, trades, blocks
            changes = {k + "_delta": v - prior[k] for k, v in blocks.items()}
            diff = audit.impact(original, trades)
            details, parts = differences(original, trades, identity)
            check(
                diff["delta"]
                == d["net"] - base["net"]
                == sum(row["delta"] for row in details)
                and diff["kept_delta"]
                == sum(v for k, v in parts.items() if not k.endswith("_n")),
                "DRIFT",
            )
            affected.extend(details)
            for p in audit.BASE:
                before, after = base["contribution"][p], d["contribution"][p]
                by_product.append(
                    dict(
                        **identity,
                        product=p.upper(),
                        before=before,
                        after=after,
                        delta=after - before,
                    )
                )
            output.append(
                dict(
                    **identity,
                    net=d["net"],
                    dd_pct=d["drawdown"] * 100,
                    minute_dd_pct=d["minute_drawdown"] * 100,
                    dd_delta_pp=(d["drawdown"] - base["drawdown"]) * 100,
                    closed=d["closed"],
                    open=len(d["trades"]) - d["closed"],
                    commission=d["commission"],
                    slippage=d["execution_cost"],
                    days=len(d["days"]),
                    minutes=d["minutes"],
                    triggers=n,
                    protective_fills=sum(
                        f["role"] == "GIVEBACK_CLOSE" for f in r["fills"]
                    ),
                    unfilled_protection=n
                    - sum(f["role"] == "GIVEBACK_CLOSE" for f in r["fills"]),
                    expired_protection=sum(
                        a["role"] == "GIVEBACK_CLOSE"
                        and a.get("reason") == "EXIT_UNFILLED"
                        for a in r["attempts"]
                    ),
                    **blocks,
                    **changes,
                    **parts,
                    **diff,
                    artifact=str((folder / f"A{tick}-{rid}.json.gz").relative_to(ROOT)),
                    sha256=sha,
                    minute_sha256=r["minute_sha"],
                )
            )
            print(case, tick, d["net"], diff["delta"], n)
    write("changed", affected)
    write("products", by_product)
    write("exit", output)


if __name__ == "__main__":
    with localcontext(audit.MONEY_CONTEXT):
        main()
