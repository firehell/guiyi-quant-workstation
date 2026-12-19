"""One prespecified 5m gate at a time, via the workstation's native Plus adapters."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal as D, localcontext
import fcntl
import gc
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[2]
CODE = ROOT / "scripts/research"
OUT = ROOT / "output/sprint8/factors"
CASES = {
    "A": ("base", "atr", "width", "volume", "stddev", "efficiency"),
    "I": ("base", "channel20"),
}
POLICY = "htdy_5m_open_gate_v1"


def require(value, code):
    if not value:
        raise ValueError(code)


def pin(path):
    require(path.resolve() == path, "PATH")
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def seal(path, data):
    require(path.resolve() == path, "PATH")
    if not path.exists():
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(data)
        Path(tmp.name).replace(path)
    require(data == path.read_bytes(), "SEAL_DRIFT")


def indicators(table):
    """Right endpoints only. Never take the centered XMA from a complete chart."""
    import numpy as np
    import talib
    from numpy.lib.stride_tricks import sliding_window_view as window
    from guiyi_quant.compute.generic import require_talib_defaults

    require_talib_defaults()
    h, lo, c, v = table.T
    require(
        len(h) >= 92 and np.isfinite(table).all() and min(lo) > 0 and min(v) >= 0,
        "BAR_INVALID",
    )

    def last_edge(x):
        a = window(x, 32)
        return np.column_stack(
            [a[:, j - 12 : j + 13].mean(1) for j in range(19, 32)]
        ).mean(1)

    width = np.r_[np.full(31, np.nan), 3 * (last_edge(h) - last_edge(lo)) / c[31:]]
    return dict(
        atr=talib.ATR(h, lo, c, timeperiod=14) / c,
        width=width,
        stddev=talib.STDDEV(c, timeperiod=20, nbdev=1) / c,
    )


def observation(table, values, i):
    import numpy as np
    from guiyi_quant.indicators.htdy_original import xma

    if i < 91:
        return {}
    high, low, close, vol = table[: i + 1].T

    def terminal(a):
        return xma(xma(a[-32:], 25), 25)[-1]

    require(
        abs(3 * (terminal(high) - terminal(low)) / close[-1] - values["width"][i])
        < 1e-12,
        "WIDTH_PREFIX",
    )
    result = {}
    for name, arr in values.items():
        limit = np.median(arr[i - 60 : i])
        require(np.isfinite(limit) and np.isfinite(arr[i]), "INVALID_FACTOR")
        result[name] = bool(arr[i] > limit)
    if vol[-6:-1].sum() > 0:
        result["volume"] = bool(vol[-1] > vol[-6:-1].mean())
    path = np.abs(np.diff(close[-21:])).sum()
    if path > 0:
        result["efficiency"] = bool(abs(close[-1] - close[-21]) >= 0.4 * path)
    upper, lower = max(high[-20:]), min(low[-20:])
    if upper > lower:
        location = (close[-1] - lower) / (upper - lower)
        require(0 <= location <= 1, "RANGE")
        result["channel20"] = 1 if location >= 0.8 else -1 if location <= 0.2 else 0
    return result


def key(contract, end):
    t = datetime.fromisoformat(end)
    require(t.tzinfo is not None and not t.microsecond, "BAD_CLOCK")
    return f"{contract}@{int(t.timestamp())}"


def points(prepared):
    import numpy as np
    from phase1_newow_prefix import group_signal_bars

    signal, _, specs = prepared
    targets = defaultdict(set)
    for i, contract, actions in signal["signals"]:
        if len(actions) == 1:
            targets[contract].add(key(contract, signal["history"][i][0]))
    result = {}
    for cfg, packet, _ in specs:
        wanted = targets[cfg.contract]
        if not wanted:
            continue
        bars = [
            k.bar.bar
            for k in group_signal_bars(
                packet.minutes, replace(cfg, signal_frequency="5m"), packet.slice_hash
            )
        ]
        stamps = [key(cfg.contract, b.bar_end.isoformat()) for b in bars]
        require(
            len(set(stamps)) == len(stamps)
            and all(x.bar_end < y.bar_end for x, y in zip(bars, bars[1:]))
            and wanted <= set(stamps),
            "ENDPOINT",
        )
        table = np.asarray(
            [[b.high, b.low, b.close, b.volume] for b in bars], dtype=float
        )
        values = indicators(table)
        indices = [i for i, t in enumerate(stamps) if t in wanted]
        for i in indices:
            if i >= 91:
                import talib

                h, lo, c, _ = table[: i + 1].T
                require(
                    talib.ATR(h, lo, c, timeperiod=14)[-1] / c[-1] == values["atr"][i]
                    and talib.STDDEV(c, timeperiod=20, nbdev=1)[-1] / c[-1]
                    == values["stddev"][i],
                    "TA_PREFIX",
                )
            require(stamps[i] not in result, "ALIAS")
            result[stamps[i]] = observation(table, values, i)
    require(set(result) == set().union(*targets.values()), "FACTOR_MISSING")
    return result


def accept(obs, gate, side):
    require(gate in CASES["A"] + CASES["I"] and side in (-1, 1), "BAD_GATE")
    if gate == "base" or gate not in obs:
        return True
    if gate == "channel20":
        return obs[gate] != side
    return obs[gate]


def guarded(leg, features, gate):
    class Opening(leg):
        def advance_signals(self, at, active):
            super().advance_signals(at, active)
            item = self.pending
            if item and item["role"] == "SIGNAL_OPEN":
                end = item["signal_bar_end"]
                require(
                    datetime.fromisoformat(end) + timedelta(seconds=2)
                    == datetime.fromisoformat(item["signal_available_at"])
                    < at,
                    "EARLY",
                )
                if not accept(features[key(self.contract, end)], gate, item["side"]):
                    item.update(reason="FACTOR_SKIP", contract=self.contract)
                    self.pending = None

    return Opening


def identity(name, features):
    from app.backtest_center.codec import encode, digest

    seal(OUT / (name + ".json"), encode(features).encode())
    return dict(
        factor_study=POLICY,
        factor_pin=digest(features),
        gate_code=pin(Path(__file__)),
        bar_code=pin(CODE / "phase1_newow_prefix.py"),
        git=subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, cwd=ROOT
        ).strip(),
    )


def portfolio():
    import htdy_portfolio_native as h
    from htdy_portfolio import configurations
    from app.research_center.htdy_portfolios import NATIVE

    h.OUTPUT = OUT / NATIVE
    configs = configurations(["--group", "A", "--ticks", "1", "2"])
    with h.bundle_access(h.bundle), localcontext(h.MONEY_CONTEXT):
        inputs = {}
        features = {}
        for p in h.PRODUCTS:
            inputs[p] = h.prepare(p, "60m", D(200000))
            features.update(points(inputs[p]))
            print("prepared", p, len(features))
        ident = identity("A", features)
        ident.update(
            script=pin(CODE / "htdy_portfolio_native.py"),
            runner=pin(CODE / "htdy_portfolio.py"),
            adapters={
                n: pin(CODE / n)
                for n in (
                    "phase1_donchian_native.py",
                    "phase1_paired_native.py",
                    "phase1_donchian_model.py",
                    "htdy_portfolio_risk.py",
                )
            },
            terms_code=h.TERMS_SHA,
            native_code_sha256=h.code_digest("signed_futures"),
            rollover=h.rollover_code_digest(),
        )
        sleeve = h.Sleeve
        for gate in CASES["A"]:

            class Filtered(sleeve):
                leg_type = guarded(h.Leg, features, gate)

            h.Sleeve = Filtered
            for g, cfg in configs:
                print("RUN", g, gate, cfg["slip"])
                h.execute(g, cfg, inputs, dict(ident, factor_gate=gate))
                gc.collect()


def iron():
    import htdy_universe as u

    _, records, _ = u.scope()
    v3, adapters = u.load_adapters()
    adapter = adapters[False]
    with v3.bundle_access(v3.bundle), localcontext(v3.MONEY_CONTEXT):
        files = sorted(
            (p.name, pin(p))
            for p in (v3.bundle / "h5/future").iterdir()
            if p.suffix == ".h5"
        )
        require(len(files) == 578 and v3.digest(files) == u.MINUTE_PIN, "BUNDLE_DRIFT")
        prepared = adapter.prepare("i")
        features = points(prepared)
        ident = identity("I", features)
        ident.update(
            base=u.BASE,
            script=pin(CODE / "htdy_universe.py"),
            inputs_code=pin(CODE / "htdy_universe_inputs.py"),
            v3=u.NATIVE_SHA,
            execution_code=pin(u.EXECUTION),
            rollover=v3.rollover_code_digest(),
            native_code=v3.code_digest("signed_futures"),
            adapters={
                "phase1_donchian_native.py": u.CHANNEL_SHA,
                "newow_period_native.py": pin(CODE / "newow_period_native.py"),
                "htdy_portfolio.py": pin(CODE / "htdy_portfolio.py"),
            },
        )
        require(ident["execution_code"] == u.EXECUTION_SHA, "EXECUTION_DRIFT")
        account = u.account
        u.OUT = OUT / "iron"
        u.OUT.mkdir(exist_ok=True)
        for gate in CASES["I"]:
            runner = account(adapter, v3)
            runner.leg_type = guarded(runner.leg_type, features, gate)
            u.account = lambda _a, _v, cls=runner: cls
            for tick in (1, 2):
                print("RUN", "I", gate, tick)
                row = u.run_one(
                    v3,
                    adapter,
                    "i",
                    tick,
                    records["i", tick],
                    prepared,
                    dict(ident, factor_gate=gate),
                )
                print("DONE", "I" + str(tick), row["run_id"])
                gc.collect()


def launch(group):
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory
    from app.research_center.htdy_portfolios import frozen_bundle

    require(group in CASES, "INVALID_GROUP")
    v, _ = profile(runtime_directory() / PROFILE)
    exe = v["GUIYI_BACKTEST_PLUS_PYTHON"]
    lib = sysconfig.get_path("purelib")
    bundle = (
        frozen_bundle(ROOT / "output")
        if group == "A"
        else ROOT / "output/sprint43/htdy/inputs/bundle"
    )
    require(bundle.resolve() == bundle and bundle.is_dir(), "INPUT")
    env = {
        **os.environ,
        **{k: v[k] for k in PLUS},
        "GUIYI_BACKTEST_PLUS_BUNDLE": str(bundle),
        "HTDY_API_LIB": lib,
        "API_LIB": lib,
    }
    os.execve(exe, [exe, "-B", "-u", __file__, "--native", group], env)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        launch(sys.argv[1])
    require(sys.argv[1:] in (["--native", "A"], ["--native", "I"]), "INVALID_GROUP")
    sys.path.append(os.environ["HTDY_API_LIB"])
    group = sys.argv[-1]
    OUT.mkdir(parents=True, exist_ok=True)
    require(OUT.resolve() == OUT, "OUTPUT")
    with (OUT / (group + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        (portfolio if group == "A" else iron)()
