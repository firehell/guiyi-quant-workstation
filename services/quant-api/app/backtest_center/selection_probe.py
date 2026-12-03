"""Verify pinned Plus inputs under its own interpreter without starting an engine."""

from datetime import UTC
import json
from pathlib import Path
import platform
import sys


def main() -> None:
    api = Path(__file__).resolve().parents[2]
    core = api.parents[1] / "packages/quant-core"
    sys.path.insert(0, str(api))
    if core.exists():
        sys.path.insert(0, str(core))

    from app.backtest_center.errors import BacktestError
    from app.backtest_center.native_plus import _input_identity
    from app.backtest_center.plus_costs import DatedCosts
    from app.backtest_center.plus_inputs import NativeConfig, preflight

    def deny_side_effects(event, _):
        if event.startswith("socket.") or event in {"subprocess.Popen", "os.posix_spawn", "os.fork", "os.exec", "os.system"}:
            raise BacktestError("BACKTEST_PREFLIGHT_EXTERNAL_ACCESS_BLOCKED")

    platform.processor()
    sys.addaudithook(deny_side_effects)
    payload = json.load(sys.stdin)
    try:
        config = NativeConfig.from_effective(payload["config"])
        packet = preflight(config, Path(payload["bundle"]))
        actual = {}
        for window in packet.sessions:
            actual.setdefault(window.day.isoformat(), []).append(
                [window.start.astimezone(UTC).isoformat(), window.end.astimezone(UTC).isoformat()]
            )
        if actual != payload["sessions"]:
            raise BacktestError("BACKTEST_PLUS_CALENDAR_SESSION_MISMATCH")
        costs = DatedCosts.load(Path(payload["costs"]) if payload["costs"] else None, config.contract, packet.days)
        costs.verify_unchanged()
        packet.verify_unchanged()
        result = {"input_sha256": _input_identity(packet, costs), "data_revision": packet.dataset_revision}
    except BacktestError as exc:
        result = {"error": exc.code}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
