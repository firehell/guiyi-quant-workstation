"""Sprint 8.2 — fixed-capital HTDY H1 constituent study through native Plus.

Run under scripts/run_research.py. Every account is an independent replay,
including the two controls. Preserve A's simultaneous exposure ceiling of six.
"""

import gc
import json
import os
import subprocess
import sys
import sysconfig
import traceback
from dataclasses import replace
from decimal import Decimal, localcontext
from pathlib import Path
from types import FunctionType

ROOT = Path(__file__).resolve().parents[2]
CODE = ROOT / "scripts/research"
OUT = ROOT / "output/sprint8/universe"
BASE = ("al", "oi", "pk", "ta", "ur", "zn")
# Same pinned vector as htdy_portfolio_native.PINS, derived from the two
# completed 60m native run snapshots in output/sprint43/htdy.
EXTRA = {
    "pp.60m": "97d1ee81b06f6759e6f1874d1a0ab7d83f91762e8566bd452858fd847ede545e",
    "ma.60m": "6ca0ba3062ac00dc6166e8e8eb5ea5e22d9272e210081f957d38cde75596341c",
}
CASES = {
    "A": BASE,
    **{"drop_" + p: tuple(v for v in BASE if v != p) for p in BASE},
    "add_pp": (*BASE, "pp"),
    "add_ma": (*BASE, "ma"),
    "add_both": (*BASE, "ma", "pp"),
}
CAPITAL = 200_000
CONTROL = {
    1: "db7668982607ead41a00a9c8343a6a72044eb789d5091b3ccc88b217445e9896",
    2: "026121bb495ea51b66f4fbce7e8e0228a13c664cb97c2175a74a21e0256da552",
}


def config(case, tick):
    from htdy_portfolio import configurations, require

    require(case in CASES and type(tick) is int and tick in (1, 2))
    _, params = configurations(["--group", "A", "--ticks", str(tick)])[0]
    require(params["capital"] == CAPITAL and params["max_positions"] == 6)
    return dict(params, modes=dict.fromkeys(CASES[case], "both"),
                frequencies=dict.fromkeys(CASES[case], "60m"))


def native():
    import htdy_portfolio_native as ht
    import htdy_universe as u

    ht.require(BASE == ht.PRODUCTS and OUT.resolve() == OUT)
    # A's validator accepts CZCE and SHFE. Reuse the already audited
    # exchange-aware single-market adapter for PP (DCE) and MA (CZCE).
    ht.archived_contract()
    adapter = u.load_module(u.SOURCE / "run.py", u.read(u.SOURCE / "run.py"), u.ARCHIVE_SHA)
    pins = ht.PINS | EXTRA
    identity = dict(
        git=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        script=ht.hashfile(Path(__file__)),
        runner=ht.hashfile(CODE / "htdy_portfolio.py"),
        adapters={p: ht.hashfile(CODE / p) for p in (
            "htdy_portfolio_native.py", "phase1_donchian_native.py",
            "phase1_paired_native.py", "phase1_donchian_model.py",
            "htdy_portfolio_risk.py", "htdy_universe.py", "newow_period_native.py",
        )},
        terms_code=ht.TERMS_SHA, extra_terms_adapter=u.ARCHIVE_SHA,
        native_code_sha256=ht.code_digest("signed_futures"),
        rollover=ht.rollover_code_digest(),
        study="s8a_fixed_six_slots_v1",
    )
    with ht.bundle_access(ht.bundle), localcontext(ht.MONEY_CONTEXT):
        source = {}
        for p in BASE:
            source[p] = ht.prepare(p, "60m", Decimal(CAPITAL))
            print("prepared", p)
        for case, products in CASES.items():
            for p in products:
                if p not in source:
                    s, pin, specs = adapter.prepare(p)
                    source[p] = (s, pin, [(replace(c, initial_capital=Decimal(CAPITAL)), m, f)
                                           for c, m, f in specs])
                    print("prepared", p)
            subset = {p: source[p] for p in sorted(products)}
            # Give only this isolated invocation its own scope and archive.
            # The parent driver and other research modules stay untouched.
            driver = FunctionType(ht.execute.__code__, {
                **vars(ht), "OUTPUT": OUT, "PRODUCTS": tuple(subset), "PINS": pins,
                "Shared": type("ConstituentRun", (ht.Shared,), {"lead_product": next(iter(subset))}),
            })
            for tick in (1, 2):
                driver(case, config(case, tick), subset, identity)
                gc.collect()


def main():
    sys.path[:0] = [str(CODE), str(ROOT), str(ROOT / "services/quant-api"),
                    str(ROOT / "packages/quant-core")]
    if sys.argv[1:] == ["--native"]:
        native()
        return
    if sys.argv[1:]:
        raise ValueError("INVALID_ARGUMENT")
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory
    from htdy_universe import OUT as HISTORY, check

    OUT.mkdir(exist_ok=True, parents=True)
    bundle = HISTORY / "inputs/bundle"
    check(bundle.resolve() == bundle and bundle.is_dir() and OUT.resolve() == OUT, "INVALID_PATH")
    values, _ = profile(runtime_directory() / PROFILE)
    exe = values["GUIYI_BACKTEST_PLUS_PYTHON"]
    lib = sysconfig.get_path("purelib")
    os.chdir(ROOT)
    os.execve(exe, [exe, "-B", "-u", str(Path(__file__).resolve()), "--native"],
              {**os.environ, **{k: values[k] for k in PLUS},
               "GUIYI_BACKTEST_PLUS_BUNDLE": str(bundle),
               "API_LIB": lib, "HTDY_API_LIB": lib, "OPENBLAS_NUM_THREADS": "1"})


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STOP", type(exc).__name__, getattr(exc, "code", ""),
              [(Path(x.filename).name, x.lineno, x.name)
               for x in traceback.extract_tb(exc.__traceback__)[-8:]])
        sys.exit(1)
