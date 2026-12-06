"""Run the guided rollover adapter in the pinned Plus subprocess."""

import json
from pathlib import Path
import platform
import sys
from time import monotonic, sleep


def main(scratch: Path, bundle: Path) -> None:
    api = Path(__file__).resolve().parents[2]
    core = api.parents[1] / "packages/quant-core"
    sys.path.insert(0, str(api))
    if core.exists():
        sys.path.insert(0, str(core))

    from app.backtest_center.codec import digest, encode
    from app.backtest_center.errors import BacktestError
    from app.backtest_center.provenance import code_digest
    from app.backtest_center.rollover_identity import rollover_code_digest

    def deny_process(event, _):
        if event in {"subprocess.Popen", "os.posix_spawn", "os.fork", "os.forkpty", "os.exec", "os.system"}:
            raise BacktestError("PLUS_NESTED_PROCESS_BLOCKED")

    platform.processor()
    sys.addaudithook(deny_process)
    request = json.loads((scratch / "request.json").read_text())
    snapshot = None

    def send(name, value):
        staged = scratch / (name + ".tmp")
        staged.write_text(encode(value))
        staged.rename(scratch / name)

    def admit(native):
        nonlocal snapshot
        if snapshot is not None:
            raise BacktestError("PLUS_ADMISSION_ALREADY_RECORDED")
        snapshot = {**native, **request["identity"], "execution_policy": native["execution_policy_version"]}
        send("admission.json", snapshot)
        deadline = monotonic() + 30
        while not (scratch / "admission.ok").is_file():
            if monotonic() >= deadline:
                raise BacktestError("PLUS_ADMISSION_ACK_TIMEOUT")
            sleep(0.05)

    def verify_code():
        if (code_digest(request["config"]["strategy_id"]) != request["identity"]["code_sha256"]
                or rollover_code_digest() != request["rollover"]["code_sha256"]):
            raise BacktestError("BACKTEST_ENGINE_CODE_IDENTITY_MISMATCH")

    try:
        verify_code()
        from app.backtest_center.rollover_native import execute

        cost_profile = Path(request["cost_profile"]) if request.get("cost_profile") else None
        continuation = scratch / "continuation.json"
        source = json.loads(continuation.read_text()) if continuation.is_file() else None
        result = execute(request["config"], request["run_id"], bundle, request["rollover"],
                         request["rank1_proof"], admit, cost_profile=cost_profile, sessions=request.get("sessions"),
                         signal_publications=tuple(request.get("signal_publications", ())), source=source,
                         checkpoint_out=lambda data: send("checkpoint.json", data))
        if snapshot is None:
            raise BacktestError("PLUS_ADMISSION_NOT_CONFIRMED")
        verify_code()
        send("result.json", {"run_id": request["run_id"], "snapshot_sha256": digest(snapshot), "result": result})
        return
    except BacktestError as exc:
        code = exc.code
    except ImportError:
        code = "PLUS_DEPENDENCIES_UNAVAILABLE"
    except Exception:
        code = "PLUS_RUN_FAILED"
    send("result.json", {"error": code})
    raise SystemExit(1)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
