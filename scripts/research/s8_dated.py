"""Recover only P1 market orders supported by verified daily bounds on the same cost file."""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D, localcontext
import csv
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import sysconfig
from tempfile import NamedTemporaryFile

from scripts.research.s8_coverage import OUT, P1, require, save


def symmetric(bounds, close, days):
    return set(days) == set(bounds) == set(close) and all(
        type(lo) is int
        and type(hi) is int
        and type(cap) is int
        and 0 < lo <= hi
        and lo == close[day]
        and cap > 0
        for day, (lo, hi, cap) in bounds.items()
    )


def supplement(ch, data, pin, tick, bundle):
    import newow_period_native as dated
    from app.backtest_center.plus_costs import reviewed_cost_path

    specs = []
    fees = {}
    frozen = []
    for segment in data["segments"]:
        contract = segment["contract"]
        cfg = ch.NativeConfig(
            contract,
            *(date.fromisoformat(segment[k]) for k in ("warmup", "start", "through")),
            D(1000000),
            D(1),
            tick,
            "historical",
            signal_frequency="60m",
            strategy_id=ch.STRATEGY,
        )
        sessions = {
            d: w
            for d, w in data["sessions"].items()
            if segment["warmup"] <= d <= segment["through"]
        }
        packet = ch.preflight(cfg, bundle, sessions=sessions)
        days = ch.execution_days(cfg, packet)
        costs = ch.DatedCosts.load(
            None,
            contract,
            days,
            minimum_order_size=True,
            signal_frequency="60m",
            verified_sessions=packet.sessions,
        )
        path = reviewed_cost_path(contract)
        ch._require(
            path
            and path.is_file()
            and path.resolve() == costs.path.resolve()
            and sha256(path.read_bytes()).hexdigest()
            == costs.artifact_sha256
            == (costs.order_terms_sha256 or costs.artifact_sha256),
            "P1_SAME_PROFILE_REQUIRED",
        )
        bounds, exit_min, _ = dated.period_limits(cfg, packet, costs, days)
        ch._require(
            symmetric(bounds, exit_min, days), "P1_ASYMMETRIC_OR_UNKNOWN_MINIMUM"
        )
        # The unchanged channel sizes exits using the opening floor. Never import a limit-only policy.
        costs = replace(costs, quantity_limits=bounds)
        costs.verify_unchanged()
        ch._require(contract not in fees and costs.order_policy is None, "P1_IDENTITY")
        specs.append((cfg, packet, costs))
        fees[contract] = costs
        frozen.append(
            dict(
                contract=contract,
                market_slice=packet.slice_hash,
                bundle_revision=packet.dataset_revision,
                costs=costs.rows_sha256,
                cost_file=costs.artifact_sha256,
                files=packet.snapshot()["data_files"],
                bounds={str(d): b for d, b in bounds.items()},
            )
        )
    config = replace(specs[0][0], end=date.fromisoformat(data["through"]))
    code = {
        p.name: sha256(p.read_bytes()).hexdigest()
        for p in (
            Path(__file__),
            Path(dated.__file__),
            Path(ch.__file__),
            Path(ch.__file__).with_name("phase1_donchian_model.py"),
            Path(ch.__file__).with_name("phase1_donchian_inputs.py"),
        )
    }
    snapshot = dict(
        strategy_id=ch.STRATEGY,
        execution_policy_version=ch.POLICY,
        decision_policy="donchian_close_channel_v1",
        availability_policy="completed_plus_2_seconds",
        quantity_evidence="same_file_daily_symmetric_v1",
        money_policy=ch.MONEY_POLICY,
        physical_contracts=list(fees),
        inputs=frozen,
        code=code,
        native_code_sha256=ch.code_digest("signed_futures"),
        rollover_code_sha256=ch.rollover_code_digest(),
        signal_authority_sha256=ch.signal_authority_digest(),
        params=ch.VARIANTS[0],
        direction="both",
        stress={1: 0, 2: 3}[tick],
        input_sha256=ch.digest([pin, frozen]),
    )
    uid = ch.digest(snapshot)
    run = ch.ChannelRun(
        config,
        uid,
        specs,
        fees,
        data["segments"],
        data["rank1"],
        snapshot,
        lambda _: None,
        params=ch.VARIANTS[0],
        direction="both",
        inputs=data["segments"],
    )
    try:
        result = ch.run_engine(run)
    except ch.BacktestError as exc:
        if not run.started:
            raise
        result = dict(
            diagnostic=exc.code,
            native_fills=run.fills,
            native_settlements=run.settlements,
            attempts=[a for leg in run.legs for a in leg.attempts],
        )
    sha = ch.digest(result)
    return dict(
        run_id=ch.digest([uid, sha]),
        configuration_id=uid,
        input_manifest_sha256=pin,
        snapshot=snapshot,
        result=result,
        result_sha256=sha,
    )


def retry(bundle):
    import phase1_donchian_native as ch
    from phase1_donchian_verify import verify
    from app.backtest_center.plus_reconcile import MONEY_CONTEXT

    rows = []
    with (OUT / "donchian.csv").open(encoding="utf-8-sig") as source:
        blocked = list(csv.DictReader(source))
    for row in blocked:
        if (
            row["status"] != "BLOCKED"
            or row["reason"] != "DONCHIAN_DATED_QUANTITY_LIMITS_MISSING"
        ):
            continue
        p, tick = row["product"], int(row["ticks"])
        path = P1 / ("scope-" + p + "-60m-input.json")
        packet = json.loads(path.read_bytes())
        data = packet["payload"]
        require(
            ch.digest(data) == packet["sha256"] == row["input_sha"]
            and data["product"] == p
            and data["frequency"] == "60m"
            and len(data["rank1"]) == 12,
            "P1_SOURCE",
        )
        record = dict(row, prior=row["reason"], reason="")
        rows.append(record)
        try:
            run = supplement(ch, data, packet["sha256"], tick, bundle)
            name = OUT / (run["run_id"] + ".json.gz")
            raw = gzip.compress(
                json.dumps(run, separators=(",", ":")).encode(), mtime=0
            )
            if not name.exists():
                with NamedTemporaryFile(dir=OUT) as tmp:
                    tmp.write(raw)
                    tmp.flush()
                    os.link(tmp.name, name)
            require(name.read_bytes() == raw and name.resolve() == name, "P1_RUN")
            record.update(
                run_id=run["run_id"], artifact=name.name, sha256=sha256(raw).hexdigest()
            )
            if "diagnostic" in run["result"]:
                record["reason"] = run["result"]["diagnostic"]
            else:
                with localcontext(MONEY_CONTEXT):
                    report = verify(name, path, bundle)
                require(report["days"] == 12, "P1_DAYS")
                record.update(
                    status="COMPLETED",
                    days=12,
                    fills=report["fills"],
                    net=report["net_cny"],
                )
        except ch.BacktestError as e:
            record["reason"] = e.code
        print(p, tick, record["status"], record["reason"], flush=True)
    if rows:
        save("dated.csv", rows)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory

        values, _ = profile(runtime_directory() / PROFILE)
        exe = values["GUIYI_BACKTEST_PLUS_PYTHON"]
        os.execve(
            exe,
            [exe, "-B", "-u", __file__, "native"],
            {
                **os.environ,
                **{k: values[k] for k in PLUS},
                "HTDY_API_LIB": sysconfig.get_path("purelib"),
            },
        )
    sys.path.append(os.environ["HTDY_API_LIB"])
    from app.backtest_center.plus_bundle_access import bundle_access

    bundle = Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"])
    with bundle_access(bundle):
        retry(bundle)
