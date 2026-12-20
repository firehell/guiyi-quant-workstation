"""Only through run_research.py. Build one isolated Plus bundle for the paired studies."""

import os
from pathlib import Path
import sys
import sysconfig

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "output/sprint43/portfolio"
BUNDLE = OUT / "bundle"


def start():
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory
    from app.research_center.htdy_portfolios import frozen_bundle

    values, _ = profile(runtime_directory() / PROFILE)
    exe = values["GUIYI_BACKTEST_PLUS_PYTHON"]
    prior = (
        Path(values["GUIYI_BACKTEST_PLUS_BUNDLE"]).parent
        / ".guiyi-plus-step2-20261203-9j9bq2bb/bundle"
    )
    env = {
        **os.environ,
        **{k: values[k] for k in PLUS},
        "GUIYI_BACKTEST_PLUS_BUNDLE": str(BUNDLE),
        "OPENBLAS_NUM_THREADS": "1",
        "HTDY_API_LIB": sysconfig.get_path("purelib"),
        "SPRINT_HT": str(frozen_bundle(ROOT / "output")),
        "SPRINT_JM": str(prior),
    }
    os.execve(exe, [exe, "-B", "-u", __file__, "--native", *sys.argv[1:]], env)


if __name__ == "__main__":
    if "--native" not in sys.argv:
        start()
    sys.path.append(os.environ["HTDY_API_LIB"])
    from sprint_portfolio_native import main

    main(sys.argv[2:])
