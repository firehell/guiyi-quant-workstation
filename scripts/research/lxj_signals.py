"""Read only verified Plus minute slices. No positions, matching or return inference."""

import gzip
import os
import sys
import sysconfig
from collections import Counter
from decimal import Decimal as D, localcontext
from pathlib import Path
from hashlib import sha256


def launch():
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory

    cfg, _ = profile(runtime_directory() / PROFILE)
    exe = cfg["GUIYI_BACKTEST_PLUS_PYTHON"]
    env = dict(os.environ, **{k: cfg[k] for k in PLUS})
    env.update(HTDY_API_LIB=sysconfig.get_path("purelib"), OPENBLAS_NUM_THREADS="1")
    os.execve(exe, [exe, "-B", "-u", __file__, "--native"], env)


def main():
    if "--native" not in sys.argv:
        launch()
    import lxj_native as study
    from lxj_model import Model, admissible
    from app.backtest_center.errors import BacktestError
    from app.backtest_center.codec import digest, encode

    dest = study.OUT / "1y" / "signals"
    dest.mkdir(exist_ok=True)
    sd = sha256(Path(__file__).with_name("lxj_model.py").read_bytes()).hexdigest()
    scope = sorted(set(study.load_operational_products()) - study.CFFEX_INDEX_PRODUCTS)
    study._require(len(scope) == 41, "SCOPE_DRIFT")
    with study.bundle_access(study.bundle):
        for p in scope:
            s = study.mapping(p, 1)
            stats = Counter()
            plans = []
            pins = []
            errors = {}
            days = set()
            checks = 0
            for part in s["segments"]:
                c = study.NativeConfig(
                    part["contract"],
                    study.DAY(part["warmup"]),
                    study.DAY(part["start"]),
                    study.DAY(part["through"]),
                    D(1000000),
                    D(1),
                    1,
                    "historical",
                    signal_frequency="1m",
                    strategy_id="lxj_original",
                    minimum_order_size=True,
                )
                sessions = {
                    d: w
                    for d, w in s["sessions"].items()
                    if part["warmup"] <= d <= part["through"]
                }
                packet = study.preflight(c, study.bundle, sessions=sessions)
                pins.append([c.contract, packet.slice_hash])
                try:
                    study.terms(c, packet)
                except BacktestError as exc:
                    errors[c.contract] = exc.code
                with localcontext() as ctx:
                    ctx.prec = 28
                    through = study.DAY(part["end"])
                    _, _, _, data, counts = study.inputs(c, packet, {}, through)
                    stats.update(counts)
                    # Replay a truncated prefix directly, without the end of the final Session.
                    model = Model(study.GUIDED_PRODUCTS[p].multiplier)
                    ends = study.intraday_endpoints(packet.sessions, "5m")
                    remain = len(data) // 2 + 1
                    for m in packet.minutes.values():
                        day = m.session.day
                        live = day >= c.start
                        ma, signals = model.step(
                            m, m.end in ends, study.execution_tick(p, day), live
                        )
                        if live:
                            study._require(
                                (ma, signals) == data[m.end][:2], "PREFIX_DRIFT"
                            )
                            remain -= 1
                            checks += 1
                            if not remain:
                                break
                    for at, (_, out, _, _) in data.items():
                        day = packet.minutes[at].session.day
                        days.add(str(day))
                        for k, r in out.items():
                            study._require(
                                admissible(r.side, r.reference, r.stop, r.target),
                                "INVALID_PLAN",
                            )
                            plans.append(
                                [
                                    k,
                                    c.contract,
                                    str(day),
                                    at.isoformat(),
                                    r.side,
                                    r.branch,
                                    str(r.reference),
                                    str(r.stop),
                                    str(r.target),
                                ]
                            )
            study._require(len(days) == 242, "WINDOW")
            x = dict(
                input_sha256=digest(s),
                product=p,
                model=sd,
                days=sorted(days),
                native=pins,
                errors=errors,
                stats=dict(stats),
                plans=plans,
                prefix_minutes=checks,
            )
            path = dest / f"{p}.gz"
            path.with_suffix(".tmp").write_bytes(
                gzip.compress(encode(dict(data=x, sha=digest(x))).encode(), mtime=0)
            )
            path.with_suffix(".tmp").replace(path)
            print(p, len(plans), checks, len(errors), set(errors.values()))


if __name__ == "__main__":
    main()
