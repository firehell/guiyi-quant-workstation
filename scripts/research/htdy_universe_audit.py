"""Read-only cross-checks of order, fill, settlement and SHA identities.

Invoked with htdy_universe.py --audit. Rebuild only the local CSV, never
substitute a different run or recalculate an order.
"""

import csv
import fcntl
import gzip
import io
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal as D, localcontext

from app.backtest_center.codec import digest
from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.plus_reconcile import MONEY_CONTEXT, ACCOUNT_BINARY_TOLERANCE
from app.backtest_center.rollover_trial import settlement_attribution

import htdy_universe as study

FIRST_READER = "084ca0388d43a43e97706b18b16be4734a88b5a6593f4c4a548c2fd1a5d83dc1"
check = study.check
at = datetime.fromisoformat


def validate_attempts(report):
    attempts = {}
    for attempt in report["attempts"]:
        previous = None
        for order in attempt["orders"]:
            submit = at(order["candidate_open_at"])
            check(
                at(order["reference_known_at"]) < submit
                and at(order["ready_after"]) < submit
                and submit + timedelta(minutes=1) == at(order["candidate_bar_end"]),
                "ORDER_CLOCK",
            )
            if previous:
                check(
                    previous["filled"] == 0
                    and order["position_effect"] != "OPEN"
                    and submit
                    > at(previous["candidate_bar_end"]) + timedelta(seconds=2),
                    "RETRY_CLOCK",
                )
            previous = order
            if order["filled"]:
                key = order["native_order_id"]
                check(
                    key not in attempts
                    and not order.get("candidate_guard")
                    and order["filled"]
                    == order["quantity"]
                    <= D(order["minute_volume"]),
                    "FILL_VOLUME",
                )
                attempts[key] = (attempt, order)
    return attempts


def validate_signals(report, source):
    # Keep physical ownership and endpoint direction tied to the original
    # completed H1 observations. Forced exits are checked separately as fills.
    actions = {}
    for i, contract, signals in source["signals"]:
        if len(signals) != 1:
            continue
        key = (contract, at(source["history"][i][0]))
        check(key not in actions and signals[0] in ("buy", "sell"), "SIGNAL_ALIAS")
        actions[key] = signals[0].upper()
    for attempt in report["attempts"]:
        if not attempt["orders"] or attempt["role"] not in (
            "SIGNAL_OPEN",
            "REVERSE_CLOSE",
        ):
            continue
        end = at(attempt["signal_bar_end"])
        known = end + timedelta(seconds=2)
        direction = actions.get((attempt["contract"], end))
        check(
            known
            == at(attempt["signal_available_at"])
            < at(attempt["intent_created_at"])
            and all(o["side"] == direction for o in attempt["orders"]),
            "SIGNAL_UNBOUND",
        )


def reconcile(result, product, source):
    report = result["report"]
    validate_signals(report, source)
    orders = validate_attempts(report)
    daily = defaultdict(list)
    holding = None
    trades = set()
    for fill in report["native_fills"]:
        attempt, order = orders.pop(fill["native_order_id"])
        identity = (fill["contract"], fill["direction"], fill["quantity"])
        check(
            fill["native_trade_id"] not in trades
            and fill["signal_id"] == attempt["signal_id"]
            and fill["contract"] == attempt["contract"]
            and fill["position_effect"] == order["position_effect"]
            and fill["direction"] == order["direction"]
            and fill["side"] == order["side"]
            and D(fill["price"]) == D(order["candidate_reference_open"])
            and fill["quantity"] == order["filled"]
            and fill["native_order_at"] == order["candidate_open_at"]
            and fill["native_fill_at"] == order["candidate_bar_end"]
            and fill["modeled_fill_at"] == fill["native_order_at"]
            and at(fill["signal_available_at"])
            <= at(fill["intent_created_at"])
            < at(fill["native_order_at"]),
            "FILL_UNBOUND",
        )
        trades.add(fill["native_trade_id"])
        if fill["position_effect"] == "OPEN":
            check(
                holding is None and fill["quantity"] == order["bounds"][0],
                "MINIMUM_LOT",
            )
            holding = identity
        else:
            check(holding == identity, "CLOSE_POSITION")
            holding = None
        daily[fill["trading_day"]].append(fill)
    terminal = report["terminal_position"]
    check(
        not orders
        and holding
        == (
            (terminal["contract"], terminal["direction"], terminal["quantity"])
            if terminal
            else None
        ),
        "INVENTORY_MISMATCH",
    )
    before, inventory = D(1000000), {}
    for record, equity, rank in zip(
        report["native_settlements"], result["equity"], source["rank1"], strict=True
    ):
        day = record["trading_day"]
        fills = daily.pop(day, [])
        value = D(record["equity"])
        marks = [dict(mark) for mark in record["marks"]]
        change = settlement_attribution(
            marks,
            fills,
            inventory,
            multiplier=GUIDED_PRODUCTS[product].multiplier,
        )
        check(
            day == equity["trading_day"] == rank["trading_day"]
            and record["contract"] == rank["contract"]
            and marks == record["marks"]
            and {m["contract"]: m["quantity"] for m in marks if m["quantity"]}
            == {k: v for k, v in record["positions"].items() if v}
            and before == D(record["previous_equity"])
            and value == before + change == D(equity["equity"])
            and D(record["fees"]) == sum(D(x["fee"]) for x in fills)
            and abs(value - D(record["after"]["native_equity"]["repr"]))
            <= ACCOUNT_BINARY_TOLERANCE,
            "DAY_RECONCILIATION",
        )
        before, inventory = value, record["positions"]
    check(
        not daily
        and len(report["rollovers"]) == len(source["segments"]) - 1
        and all(x["old_flat_at"] for x in report["rollovers"]),
        "ROLL_INCOMPLETE",
    )


def read_run(p, t, prior, signal):
    if prior["status"] == "COMPLETED":
        path = study.OUT / f"{p}-{t}-{prior['run_id']}.json.gz"
        check(
            str(path.relative_to(study.ROOT)) == prior["artifact"]
            and re.fullmatch("[0-9a-f]{64}", prior["run_id"])
            and re.fullmatch("[0-9a-f]{64}", prior["sha256"]),
            "RUN_PATH",
        )
        raw = study.read(path, prior["sha256"])
    else:
        # On the first run the Plus stock imports truncated only the final CSV
        # projection. Recover an exact single original, never pick the newest.
        check(
            prior["status"] == "BLOCKED" and prior["reason"].endswith(" PNL_MISMATCH"),
            "NO_ARCHIVE",
        )
        candidates = [
            x
            for x in study.OUT.iterdir()
            if re.fullmatch(rf"{p}-{t}-[0-9a-f]{{64}}\.json\.gz", x.name)
        ]
        check(len(candidates) == 1, "AMBIGUOUS_ARCHIVE")
        path = candidates[0]
        raw = study.read(path)
    body = json.loads(gzip.decompress(raw))
    snap, result = body["snapshot"], body["result"]
    uid = digest(snap)
    check(
        body["run_id"] == uid
        and path.name == f"{p}-{t}-{uid}.json.gz"
        and digest(result) == body["sha"],
        "RUN_ID",
    )
    check(
        snap["product"] == p
        and snap["slip"] == t
        and snap["frequency"] == "60m"
        and snap["execution_policy"] == "htdy_single_independent_cost_v3"
        and snap["availability_policy"] == "completed_plus_2_seconds"
        and snap["decision_policy"]
        == "htdy_32_completed_h1_terminal_reverse_minimum_v1"
        and snap["formula"] == "huotian_dayou_original_v0"
        and snap["capital"] == "1000000"
        and snap["base"] == study.BASE
        and snap["v3"] == study.NATIVE_SHA
        and snap["archive"] == (study.SI_SHA if p == "si" else study.ARCHIVE_SHA)
        and snap["adapters"]["phase1_donchian_native.py"] == study.CHANNEL_SHA
        and snap["signal_sha256"] == signal["sha256"]
        and snap["minute_files"] == study.MINUTE_PIN
        and snap["revision"] == study.BUNDLE_PIN
        and snap["input_sha256"]
        == digest(
            [signal["sha256"], snap["native"], study.MINUTE_PIN, study.BUNDLE_PIN]
        ),
        "RUN_IDENTITY",
    )
    # The first launch preceded the explicit execution_code key. Its BASE
    # contains the identical execution module. Keep the original Run intact.
    if snap["script"] == FIRST_READER:
        study.read(study.OUT / "source/htdy_universe.py", FIRST_READER)
        study.read(study.OUT / "source/htdy_universe_inputs.py", snap["inputs_code"])
        check("execution_code" not in snap, "UNEXPECTED_SOURCE_ID")
    else:
        check(snap["execution_code"] == study.EXECUTION_SHA, "EXECUTION_DRIFT")
        study.read(study.CODE / "htdy_universe.py", snap["script"])
        study.read(study.CODE / "htdy_universe_inputs.py", snap["inputs_code"])
    if prior["status"] != "COMPLETED":
        check(snap["script"] == FIRST_READER, "RECOVERY_SCOPE")
    reconcile(result, p, signal["payload"])
    row = dict(
        product=p.upper(),
        ticks=t,
        status="COMPLETED",
        run_id=uid,
        artifact=str(path.relative_to(study.ROOT)),
        sha256=study.sha(raw),
        **study.summary(result, t),
    )
    report = result["report"]
    return (
        row,
        snap["input_sha256"],
        Counter(
            fills=len(report["native_fills"]),
            rollovers=len(report["rollovers"]),
            retries=sum(len(a["orders"][1:]) for a in report["attempts"]),
        ),
    )


def audit():
    with study.batch_lock() as lock, localcontext(MONEY_CONTEXT):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        records = list(
            csv.DictReader(
                io.StringIO(study.read(study.OUT / "summary.csv").decode("utf-8"))
            )
        )
        products, _, gaps = study.scope()
        study.read(study.EXECUTION, study.EXECUTION_SHA)
        check(
            [(r["product"], int(r["ticks"])) for r in records]
            == [(p.upper(), t) for p in products for t in (1, 2)],
            "MATRIX_INCOMPLETE",
        )
        rows = []
        pairs = {}
        totals = Counter()
        for previous in records:
            p, t = previous["product"].lower(), int(previous["ticks"])
            if p in gaps:
                check(
                    previous["status"] == "BLOCKED"
                    and previous["reason"] == gaps[p]
                    and not previous["run_id"],
                    "EXCLUSION",
                )
                rows.append(previous)
                continue
            signal = json.loads(study.read(study.SOURCE / (p + ".json")))
            check(
                digest(signal["payload"]) == signal["sha256"]
                and signal["payload"]["product"] == p,
                "SIGNAL_DRIFT",
            )
            row, identity, count = read_run(p, t, previous, signal)
            check(pairs.setdefault(p, identity) == identity, "PAIR_DRIFT")
            rows.append(row)
            totals.update(count)
        study.publish(rows)
        print(
            "VERIFIED",
            len(pairs) * 2,
            "RUNS",
            len(pairs) * 2 * 726,
            "DAYS",
            dict(totals),
            len(gaps) * 2,
            "BLOCKED",
        )
