"""Freeze one P1-12 physical 60m input under the same prefix for both candidates."""

import argparse
import json
from datetime import date
from pathlib import Path

from app.backtest_center.codec import digest
from app.backtest_center.native_strategy import strategy_for
from phase1_donchian_inputs import prepare
from phase1_paired_run import write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("product")
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    required = max(20, strategy_for("newow_trend").warmup_bars)
    try:
        payload = prepare(args.product, "60m", args.start, args.end, required)
    except Exception as exc:
        code = getattr(exc, "code", None)
        if not code:
            raise
        day = getattr(exc, "trading_day", None)
        print(json.dumps(dict(status="excluded", code=code, day=str(day) if day else None,
                              contract=getattr(exc, "contract", None), required_prior_bars=required)))
        return 2
    fingerprint = digest(payload)
    snapshot = {"sha256": fingerprint, "payload": payload}
    if args.output.exists():
        existing = json.loads(args.output.read_bytes())
        if existing["sha256"] != fingerprint or digest(existing["payload"]) != fingerprint:
            raise ValueError("PAIRED_INPUT_ALREADY_BOUND_TO_DIFFERENT_SNAPSHOT")
    else:
        write_json(args.output, snapshot, immutable=True)
    print(json.dumps(dict(status="verified", mapping_days=len(payload["rank1"]),
                          required_prior_bars=required, sha256=fingerprint)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
