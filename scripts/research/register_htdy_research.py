"""Explicitly verify and register the six original portfolios or one new CLI result."""

import argparse

from app.research_center.htdy_portfolios import (
    ARCHIVE,
    BASELINES,
    NATIVE,
    OUTPUT,
    publish,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--original", action="store_true")
    # --native is reserved for interpreter handoff by scripts/run_research.py.
    options.add_argument("--register-run", nargs=2, metavar=("LABEL", "RUN_ID"))
    args = parser.parse_args()
    if args.original:
        for label, (uid, _) in BASELINES.items():
            print(label, publish(OUTPUT, label, uid, ARCHIVE).name, flush=True)
    else:
        print(publish(OUTPUT, *args.register_run, NATIVE).name)


if __name__ == "__main__":
    main()
