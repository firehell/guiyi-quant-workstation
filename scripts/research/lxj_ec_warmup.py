"""EC2608 pre-activation evidence for this experiment's 60m warmup only."""

from contextlib import contextmanager
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace

if __name__ == "__main__" and "--native" not in sys.argv:
    import os
    import sysconfig
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory

    settings, _ = profile(runtime_directory() / PROFILE)
    exe = settings["GUIYI_BACKTEST_PLUS_PYTHON"]
    env = dict(os.environ, **{k: settings[k] for k in PLUS})
    env.update(HTDY_API_LIB=sysconfig.get_path("purelib"), OPENBLAS_NUM_THREADS="1")
    os.execve(exe, [exe, "-B", "-u", __file__, "--native"], env)

from app.backtest_center import ec_transition as ec, plus_inputs
from app.backtest_center.errors import BacktestError

CONTRACT = "EC2608"
MINUTES = {
    ec.FRIDAY: "6aefc9bf9c5b4556af50ec6740ce8ab6257d6535c6e725c8b501023f21bef949",
    ec.MONDAY: "e1c31b3ccdf16535a6274cb5618708750a2f0c2940fb9e02685c45bdee71e31d",
}
OBSERVED = {
    ec.FRIDAY: tuple(map(D, ("2365", "2329.7", "2373.0", "2795.6", "1863.7"))),
    ec.MONDAY: tuple(map(D, ("2439", "2365", "2427.5", "2838", "1892"))),
}


def check(ok):
    if not ok:
        raise BacktestError("EC2608_WARMUP_UNVERIFIED")


def daily_evidence(directory):
    selected = {}
    for day in ec.DAYS:
        raw = (directory / f"kx{day:%Y%m%d}.dat").read_bytes()
        check(sha256(raw).hexdigest() == ec.ORIGINALS[str(day)])
        doc = json.loads(raw, parse_float=D)
        check(str(doc["report_date"]) == day.strftime("%Y%m%d"))
        (row,) = [
            r
            for r in doc["o_curinstrument"]
            if r["PRODUCTID"] == "ec_f" and str(r["DELIVERYMONTH"]) == "2608"
        ]
        check((row["SETTLEMENTPRICE"], row["PRESETTLEMENTPRICE"]) == OBSERVED[day][:2])
        selected[day] = row
    return selected


def verify_minutes(day, rows, last, official):
    check(len(rows) == 225 and sha256(rows.tobytes()).hexdigest() == MINUTES[day])
    actual = (
        rows[0]["open"],
        max(rows["high"]),
        min(rows["low"]),
        last,
        sum(rows["volume"]),
    )
    check(
        tuple(D(str(x)) for x in actual)
        == tuple(
            official[k]
            for k in (
                "OPENPRICE",
                "HIGHESTPRICE",
                "LOWESTPRICE",
                "CLOSEPRICE",
                "VOLUME",
            )
        )
    )


@contextmanager
def warmup_only(directory):
    """Add a dated proof in this isolated process. Restore before any account runs."""
    evidence = daily_evidence(directory)
    original = plus_inputs.confirmed_physical_close
    policy = "lxj_ec2608_warmup_v1_" + sha256(Path(__file__).read_bytes()).hexdigest()
    seen = set()

    def physical(contract, daily, daily_row, rows, last):
        receipt = original(contract, daily, daily_row, rows, last)
        if contract != CONTRACT or daily.day not in MINUTES:
            return receipt
        day = daily.day
        check(
            receipt is None
            and day not in seen
            and D(str(daily_row["volume"])) == evidence[day]["VOLUME"]
        )
        verify_minutes(day, rows, last, evidence[day])
        seen.add(day)
        return MINUTES[day]

    check(CONTRACT not in ec._BRIDGES)
    ec._BRIDGES[CONTRACT] = ec.SettlementBridge(policy, OBSERVED, D("2365"), D("2365"))
    plus_inputs.confirmed_physical_close = physical
    try:
        yield
        check(seen == set(ec.DAYS))
    finally:
        plus_inputs.confirmed_physical_close = original
        del ec._BRIDGES[CONTRACT]


def main():
    from lxj_period_native import mapping, bundle, bundle_access, prepare, study, DEST

    (segment,) = [s for s in mapping("ec", 1)["segments"] if s["contract"] == CONTRACT]
    check(segment["warmup"] == "2026-06-09" and segment["start"] == "2026-07-01")
    with bundle_access(bundle):
        with warmup_only(DEST.parent):
            s, specs, data, source = prepare("ec", "60m")
        check(
            not source["errors"]
            and not any(
                set(packet.days) & set(ec.DAYS)
                for c, packet, _ in specs
                if c.contract == CONTRACT
            )
        )
        study(
            s, specs, data, source, SimpleNamespace(ticks=(1, 2), models=range(1, 10))
        )


if __name__ == "__main__":
    main()
