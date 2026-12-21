"""Single invocation for the active universe. All computation goes through run_research."""

import argparse
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / "services/quant-api/.venv/bin/python"


def steps(scope, readback, version="v1"):
    if scope in ("all", "products"):
        if not readback:
            yield ("htdy_universe.py",)
        yield ("htdy_universe.py", "--audit")
        if not readback:
            yield ("sprint_donchian.py",)
        # The matrix checks the pinned V5 run pairs directly, including source hashes.
        yield ("sprint_matrix.py",)
    if scope == "all":
        yield ("sprint_factors.py",)
    if scope in ("all", "shared"):
        if not readback:
            yield ("sprint_portfolio.py", "--prepare")
            yield ("sprint_portfolio.py",)
        yield ("sprint_portfolio_audit.py", "--version", version if readback else "v2")
    if scope in ("all", "stress"):
        if not readback:
            yield ("sprint_stress.py",)
        yield ("sprint_stress.py", "--report")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scope", choices=("all", "products", "shared", "stress"), default="products"
    )
    parser.add_argument(
        "--readback",
        action="store_true",
        help="Reconcile local evidence without starting the engine",
    )
    parser.add_argument(
        "--archive-version",
        choices=("v1", "v2"),
        help="Existing shared batch for --readback; default v1",
    )
    args = parser.parse_args()
    if args.archive_version and (
        not args.readback or args.scope not in ("all", "shared")
    ):
        parser.error("--archive-version needs --readback and --scope shared or all")
    for name, *opts in steps(args.scope, args.readback, args.archive_version or "v1"):
        print("Batch", name, *opts, flush=True)
        result = subprocess.run(
            [PYTHON, "scripts/run_research.py", "scripts/research/" + name, *opts],
            cwd=ROOT,
        )
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
