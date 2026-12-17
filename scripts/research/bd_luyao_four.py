"""Run independent V1 entry experiments, only in a separate research store per product."""
from pathlib import Path
import os
import sys

if __name__ == "__main__" and not os.environ.get("BDLY_RESEARCH_READY"):
    from app.private_settings import load_private_readonly_settings, read_only_dependency_environment
    values, _ = load_private_readonly_settings(Path.home() / "Library/Application Support/GuiyiQuant/project.env")
    env = {**os.environ, **read_only_dependency_environment(values), "BDLY_RESEARCH_READY": "1"}
    os.execve(sys.executable, [sys.executable, "-B", *sys.argv], env)

import argparse
import json

from scripts.research.bd_luyao_study import FUSION_PRODUCTS, RunStore, Settings, Worker, audit, run, settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("product", choices=FUSION_PRODUCTS)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--attempt", type=int, default=1)
    args = parser.parse_args()
    settings()
    folder = args.out.resolve() / args.product
    os.environ["GUIYI_BACKTEST_STORE"] = str(folder / "runs.sqlite3")
    os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"] = str(args.bundle.resolve(strict=True))
    config = Settings.local()
    store = RunStore(config.path, config.submission, bundle=config.bundle_path())
    worker = Worker(config, store)
    worker.start()
    try:
        for row in run(store, args.product, args.attempt, stages="FGHI"):
            if row["status"] != "COMPLETE":
                raise RuntimeError(row["reason"])
            audit(row, store.research_publication(row["run_id"]))
            path = folder / f"{row['stage']}{row['slippage_ticks']}.json"
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(row, sort_keys=True))
            tmp.replace(path)
    finally:
        worker.close()


if __name__ == "__main__":
    main()
