"""Batch 9.4. Isolated completed-H1 giveback request; all execution stays in Plus."""
from collections import deque
from datetime import datetime
from decimal import Decimal, localcontext
from pathlib import Path
from types import FunctionType
import gc
import subprocess
import sys
import traceback

import s8a_universe as baseline

OUT = baseline.ROOT / "output/sprint9/loss"
STUDY = "htdy_h1_2atr_half_giveback_v1"


def protection(peak, move, atr):
    if atr <= 0:
        raise ValueError("ATR_MISSING")
    peak = max(peak, move)
    return peak, peak >= 2 * atr and 2 * move <= peak


def variant(ht):
    class ProtectedLeg(ht.Leg):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            bars = self.manager.inputs["segments"][self.index]["signal_bars"]
            self.closes = deque((datetime.fromisoformat(b[0]), Decimal(b[4])) for b in bars)
            self.units = ht.physical_atr(bars, 2)
            self.entry_id = None

        def advance_signals(self, at, active):
            super().advance_signals(at, active)
            delay = self.manager.parent.delay
            while self.closes and self.closes[0][0] + delay < at:
                end, close = self.closes.popleft()
                if not active or not self.witness.side or self.exit:
                    continue
                entry = self.fills[-1]
                ht.require(entry["position_effect"] == "OPEN" and delay.total_seconds() == 2)
                if datetime.fromisoformat(entry["native_fill_at"]) >= end:
                    continue
                if self.entry_id != entry["native_trade_id"]:
                    self.entry_id = entry["native_trade_id"]
                    self.peak = Decimal(0)
                    self.atr = self.units[datetime.fromisoformat(entry["signal_available_at"]) - delay]
                move = self.witness.side * (close - Decimal(entry["price"]))
                self.peak, close_now = protection(self.peak, move, self.atr)
                if close_now:
                    self.exit = self.attempt("GIVEBACK_CLOSE", end, end + delay,
                                             self.witness.side, at, self.atr)
                    self.exit.update(peak=str(self.peak), move=str(move), entry_id=self.entry_id)
                    self.pending = None

    return type("ProtectedSleeve", (ht.Sleeve,), {"leg_type": ProtectedLeg})


def native():
    import htdy_portfolio_native as ht

    ht.require(baseline.BASE == ht.PRODUCTS and OUT.resolve() == OUT)
    ht.archived_contract()
    identity = dict(
        git=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        script=ht.hashfile(Path(__file__)),
        runner=ht.hashfile(baseline.CODE / "htdy_portfolio.py"),
        adapters={p: ht.hashfile(baseline.CODE / p) for p in (
            "htdy_portfolio_native.py", "phase1_donchian_native.py",
            "phase1_paired_native.py", "phase1_donchian_model.py",
            "htdy_portfolio_risk.py", "htdy_universe.py", "newow_period_native.py",
        )},
        terms_code=ht.TERMS_SHA, native_code_sha256=ht.code_digest("signed_futures"),
        rollover=ht.rollover_code_digest(), study=STUDY,
        protocol_sha256=ht.hashfile(OUT / "约定.md"),
        control_code=ht.hashfile(baseline.CODE / "s8a_universe.py"),
    )
    with ht.bundle_access(ht.bundle), localcontext(ht.MONEY_CONTEXT):
        source = {}
        for p in baseline.BASE:
            source[p] = ht.prepare(p, "60m", Decimal(baseline.CAPITAL))
            print("prepared", p)
        driver = FunctionType(ht.execute.__code__, {
            **vars(ht), "OUTPUT": OUT, "Sleeve": variant(ht),
        })
        for tick in (1, 2):
            driver("A", baseline.config("A", tick), source, identity)
            gc.collect()


if __name__ == "__main__":
    try:
        FunctionType(baseline.main.__code__, {
            **vars(baseline), "__file__": __file__, "OUT": OUT, "native": native,
        })()
    except Exception as exc:
        print("STOP", type(exc).__name__, getattr(exc, "code", ""),
              [(Path(x.filename).name, x.lineno, x.name)
               for x in traceback.extract_tb(exc.__traceback__)[-8:]])
        sys.exit(1)
