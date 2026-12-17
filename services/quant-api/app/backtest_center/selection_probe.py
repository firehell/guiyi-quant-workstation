"""Verify pinned Plus inputs under its own interpreter without starting an engine."""

from dataclasses import replace
from datetime import UTC, date, datetime
import json
from pathlib import Path
import platform
import sys


def missing_minute_day(bundle, contract, sessions, code):
    """Locate the first proven gap only after the native admission has rejected it."""
    from app.backtest_center.errors import BacktestError
    from app.backtest_center.plus_inputs import Session, _bundle_file, _day, _validate_minute_identity, local
    import h5py

    days = sorted(sessions)
    if code == "PLUS_EXECUTION_MINUTES_MISSING":
        return days[0] if days else None
    try:
        root = bundle.resolve(strict=True)
        path = _bundle_file(root, f"h5/future/{contract}.h5", code)
        with h5py.File(path, "r") as source:
            index = [(str(_day(row["date"])), int(row["line_no"])) for row in source["index"]]
            values = source["data"]
            positions = {day: position for position, (day, _) in enumerate(index)}
            if len(positions) != len(index) or list(positions) != sorted(positions):
                return None
            for day in days:
                if day not in positions:
                    return day
                position = positions[day]
                opening = index[position][1]
                closing = index[position + 1][1] if position + 1 < len(index) else len(values)
                if not 0 <= opening < closing <= len(values):
                    return None
                trading_day = date.fromisoformat(day)
                expected = [
                    t for start, end in sessions[day]
                    for t in Session(trading_day, local(datetime.fromisoformat(start)),
                                     local(datetime.fromisoformat(end))).minute_ends()
                ]
                if closing - opening != len(expected):
                    return day
                try:
                    for end, row in zip(expected, values[opening:closing], strict=True):
                        _validate_minute_identity(end, trading_day, row)
                except BacktestError:
                    return day
    except (BacktestError, OSError, KeyError, TypeError, ValueError, OverflowError):
        return None
    return None


def probe_leg(bundle: Path, payload: dict) -> dict:
    from app.backtest_center.ec_transition import TransitionBlocked
    from app.backtest_center.errors import BacktestError
    from app.backtest_center.native_plus import _input_identity
    from app.backtest_center.native_signal_bars import (
        PUBLISHED_FREQUENCIES, SignalPublicationBlocked, execution_days, published_schedule,
    )
    from app.backtest_center.plus_costs import DatedCosts
    from app.backtest_center.plus_inputs import NativeConfig, preflight

    signals = tuple(payload.get("signal_publications", ()))
    config = replace(NativeConfig.from_effective(payload["config"]), signal_publications=signals)
    cost_path = Path(payload["costs"]) if payload["costs"] else None
    cost_days = ()
    try:
        packet = preflight(config, bundle, sessions=payload["sessions"])
        actual = {}
        for window in packet.sessions:
            actual.setdefault(window.day.isoformat(), []).append(
                [window.start.astimezone(UTC).isoformat(), window.end.astimezone(UTC).isoformat()]
            )
        if actual != payload["sessions"]:
            different_day = next(day for day in sorted(actual.keys() | payload["sessions"].keys())
                                 if actual.get(day) != payload["sessions"].get(day))
            return {"error": "BACKTEST_PLUS_CALENDAR_SESSION_MISMATCH", "trading_day": different_day}
        if config.signal_frequency in PUBLISHED_FREQUENCIES:
            if "signal_through" not in payload:
                raise BacktestError("PLUS_SIGNAL_PUBLICATION_EVIDENCE_MISSING")
            published_schedule(
                packet, config.signal_frequency, signals, date.fromisoformat(payload["signal_through"]),
                activation_start=next(day for day in packet.days if day >= config.start),
            )
        cost_days = execution_days(config, packet)
        costs = DatedCosts.load(cost_path, config.contract, cost_days, signal_frequency=config.signal_frequency,
                                minimum_order_size=config.minimum_order_size, verified_sessions=packet.sessions,
                                fusion=config.strategy_id == "bd_luyao")
        if config.strategy_id == "bd_luyao" and not costs.quantity_limits:
            return {"error": "PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED", "trading_day": config.start.isoformat()}
        costs.verify_unchanged()
        packet.verify_unchanged()
        result = {"input_sha256": _input_identity(packet, costs, signals), "data_revision": packet.dataset_revision}
    except BacktestError as exc:
        result = {"error": exc.code}
        if isinstance(exc, (SignalPublicationBlocked, TransitionBlocked)) and exc.trading_day is not None:
            result["trading_day"] = exc.trading_day.isoformat()
        elif exc.code in {"PLUS_EXECUTION_MINUTE_COVERAGE_MISSING", "PLUS_EXECUTION_MINUTES_MISSING"}:
            result["trading_day"] = missing_minute_day(bundle, config.contract, payload["sessions"], exc.code)
        elif exc.code in {
            "PLUS_COST_PROFILE_COVERAGE_MISSING", "PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT",
            "PLUS_DAILY_OPENING_LIMIT_UNVERIFIED", "PLUS_HISTORICAL_COST_CONFLICT",
            "PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED",
        }:
            for day in cost_days:
                try:
                    DatedCosts.load(cost_path, config.contract, (day,), signal_frequency=config.signal_frequency,
                                    minimum_order_size=config.minimum_order_size, verified_sessions=packet.sessions,
                                    fusion=config.strategy_id == "bd_luyao")
                except BacktestError as error:
                    if error.code == exc.code:
                        result["trading_day"] = day.isoformat()
                        break
        elif exc.code == "PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE":
            result["trading_day"] = next((day for day in sorted(payload["sessions"])
                                          if day >= config.start.isoformat()), None)
    return result


def main() -> None:
    api = Path(__file__).resolve().parents[2]
    core = api.parents[1] / "packages/quant-core"
    sys.path.insert(0, str(api))
    if core.exists():
        sys.path.insert(0, str(core))

    from app.backtest_center.errors import BacktestError

    def deny_side_effects(event, _):
        if event.startswith("socket.") or event in {"subprocess.Popen", "os.posix_spawn", "os.fork", "os.exec", "os.system"}:
            raise BacktestError("BACKTEST_PREFLIGHT_EXTERNAL_ACCESS_BLOCKED")

    platform.processor()
    sys.addaudithook(deny_side_effects)
    payload = json.load(sys.stdin)
    bundle = Path(payload["bundle"])
    results = []
    for index, request in enumerate(payload["legs"]):
        result = probe_leg(bundle, request)
        if "error" in result:
            print(json.dumps({**result, "leg_index": index}))
            return
        results.append(result)
    print(json.dumps({"legs": results}))


if __name__ == "__main__":
    main()
