"""Supervise a bounded, separate Plus process from the local workstation."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
import fcntl
from hmac import compare_digest, digest as hmac_digest
import json
import logging
import os
from pathlib import Path
import re
import signal
import sqlite3
from stat import S_ISREG
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep

from guiyi_quant import bd_strategy

from .bd_inputs import TERMS_PATH, UR_TERMS_PATH
from .errors import ExpiryInterrupted
from .contracts import BD_EXECUTION_POLICY, EXECUTION_POLICY, BacktestError, RunConfig, admission_code
from .incremental import TIMELINE_VERSION
from .codec import digest, encode
from .native_signal_bars import PUBLISHED_EXECUTION_POLICY, PUBLISHED_FREQUENCIES
from .plus_bundle_access import bundle_access
from .plus_costs import MINIMUM_SIZE_EXECUTION_POLICY, reviewed_cost_path
from .native_strategy import strategy_for
from .provenance import code_digest, signal_authority_digest
from .store import RunStore

log = logging.getLogger(__name__)
_ROOT = Path(__file__).resolve().parents[4]
_ENTRY = Path(__file__).with_name("plus_entry.py")
_ROLLOVER_ENTRY = Path(__file__).with_name("rollover_entry.py")
_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,100}$")
_HEX = re.compile(r"^[0-9a-f]{64}$")
_REVISION = re.compile(r"^(?:rqalpha_plus_bundle_)?[0-9a-f]{64}$")
_ENV = (
    "HOME", "TMPDIR", "LANG", "LC_CTYPE", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
    "RQSDK_LICENSE",
)
_MAX_RUNTIME_SECONDS = 900
_MAX_RESULT_BYTES = 96 * 1024 * 1024
# Plus retains order and trade history in the native analyser checkpoint.
_MAX_CHECKPOINT_BYTES = 64 * 1024 * 1024


def default_store_path() -> Path:
    return Path.home() / ".local/state/guiyi/backtest-center/research.sqlite3"


@dataclass(frozen=True, slots=True)
class Settings:
    path: Path
    python: Path | None
    bundle: Path | None
    revision: str | None = None
    cost_profile: Path | None = None
    bd_cost_profile: Path = TERMS_PATH
    ur_cost_profile: Path = UR_TERMS_PATH

    @classmethod
    def local(cls):
        default = default_store_path()
        python = os.getenv("GUIYI_BACKTEST_PLUS_PYTHON")
        bundle = os.getenv("GUIYI_BACKTEST_PLUS_BUNDLE")
        costs = os.getenv("GUIYI_BACKTEST_PLUS_COST_PROFILE")
        return cls(
            Path(os.getenv("GUIYI_BACKTEST_STORE", str(default))).expanduser(),
            Path(python).expanduser() if python else None,
            Path(bundle).expanduser() if bundle else None,
            os.getenv("GUIYI_BACKTEST_CODE_REVISION"),
            Path(costs).expanduser() if costs else None,
            Path(os.getenv("GUIYI_BACKTEST_BD_COST_PROFILE", TERMS_PATH)).expanduser(),
            Path(os.getenv("GUIYI_BACKTEST_UR_COST_PROFILE", UR_TERMS_PATH)).expanduser(),
        )

    def code_identity(self, strategy_id="newow_trend") -> dict:
        revision = self.revision
        if revision is None and (_ROOT / ".git").exists():
            try:
                revision = subprocess.check_output(
                    ["git", "rev-parse", "--verify", "HEAD"], cwd=_ROOT, text=True,
                    stderr=subprocess.DEVNULL, timeout=5,
                ).strip()
            except (OSError, subprocess.SubprocessError):
                pass
        if not revision or not re.fullmatch(r"[0-9a-f]{40,64}", revision):
            raise BacktestError("BACKTEST_CODE_REVISION_UNAVAILABLE")
        return {"code_revision": revision, "code_sha256": code_digest(strategy_id)}

    def bundle_path(self) -> Path | None:
        path = self.bundle
        if path and (path / "bundle").is_dir() and not (path / "h5").is_dir():
            return path / "bundle"
        return path

    def costs_for(self, contract: str, strategy_id: str = "newow_trend", *,
                  minimum_order_size: bool = False) -> Path | None:
        if (strategy_id.startswith("newow_") or strategy_id == "bd_luyao") and self.cost_profile and self.cost_profile.name == "index.json":
            return self.cost_profile
        if strategy_id == "bd_luyao" and contract[:-4] in ("RB", "UR"):
            bundle = self.bundle_path()
            return bundle.parent / "historical-terms-2023-2026-v2" / "index.json" if bundle else None
        if reviewed := reviewed_cost_path(contract, minimum_order_size=minimum_order_size):
            return reviewed
        product = contract.rstrip("0123456789")
        if product == "UR":
            return self.ur_cost_profile
        if product in {"RB", "I"}:
            return self.bd_cost_profile
        return self.cost_profile

    def bundle_signature(self, contract: str, strategy_id: str = "newow_trend", *,
                         minimum_order_size: bool = False) -> str | None:
        bundle = self.bundle_path()
        if not bundle or not bundle.is_absolute() or not bundle.is_dir():
            return None
        from .plus_inputs import BASE_FILES

        paths = [(name, bundle / name) for name in (*BASE_FILES, f"h5/future/{contract}.h5")]
        if costs := self.costs_for(contract, strategy_id, minimum_order_size=minimum_order_size):
            paths.append(("dated_cost_profile", costs))
            if costs.name == "index.json":
                paths.append(("historical_cost_member", costs.with_name(f"{contract}.json.gz")))
                if strategy_id == "bd_luyao" and contract.startswith("UR"):
                    from .bd_luyao_terms import limit_file
                    paths.append(("historical_order_terms", limit_file(contract)))
                elif order_terms := reviewed_cost_path(contract, minimum_order_size=minimum_order_size):
                    paths.append(("historical_order_terms", order_terms))
        identities = []
        for label, path in paths:
            try:
                record = path.stat()
                identities.append((label, record.st_dev, record.st_ino, record.st_size,
                                   record.st_mtime_ns, record.st_ctime_ns))
            except OSError:
                identities.append((label, None))
        return digest(identities)

    def submission(self, config: dict) -> dict:
        try:
            code = self.code_identity(config["strategy_id"])
        except BacktestError:
            code = {}
        signature = self.bundle_signature(
            config["contract"], config["strategy_id"],
            minimum_order_size=Decimal(config.get("parameters", {}).get("minimum_order_size", 0)) == 1,
        )
        return {**code, "bundle_signature": signature}

    def rollover_code_sha256(self) -> str:
        from .rollover_identity import rollover_code_digest

        return rollover_code_digest()

    def verify_rollover_bundles(self, rollover: dict) -> None:
        for leg in rollover["legs"]:
            config = leg["config"]
            signature = self.bundle_signature(
                config["contract"], config["strategy_id"],
                minimum_order_size=Decimal(config.get("parameters", {}).get("minimum_order_size", 0)) == 1,
            )
            if signature != leg["bundle_signature"]:
                raise BacktestError("BACKTEST_SUBMITTED_DATA_CHANGED")


def _read(path: Path, limit: int) -> dict:
    if path.stat().st_size > limit:
        raise BacktestError("BACKTEST_ARTIFACT_LIMIT")
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise BacktestError("BACKTEST_ARTIFACT_INVALID")
    return data


def _snapshot(data: dict) -> None:
    engine = data.get("engine")
    if (
        not isinstance(engine, dict) or engine.get("name") != "rqalpha-plus" or not engine.get("version")
        or data.get("qualification") not in ("TRIAL", "QUALIFIED")
        or not isinstance(data.get("data_revision"), str) or not _REVISION.fullmatch(data["data_revision"])
        or not isinstance(data.get("input_sha256"), str) or not _HEX.fullmatch(data["input_sha256"])
    ):
        raise BacktestError("PLUS_INPUT_IDENTITY_INVALID")


def _result(data: dict, run_id: str, snapshot: dict) -> dict:
    if data.get("run_id") != run_id or data.get("snapshot_sha256") != digest(snapshot):
        raise BacktestError("BACKTEST_RESULT_IDENTITY_MISMATCH")
    result = data.get("result")
    if (
        not isinstance(result, dict) or not isinstance(result.get("summary"), dict)
        or not isinstance(result.get("report"), dict)
        or any(not isinstance(result.get(kind), list) for kind in ("bars", "markers", "trades", "equity"))
        or not result["equity"]
    ):
        raise BacktestError("BACKTEST_RESULT_INVALID")
    if any(not isinstance(row, dict) or not row.get("trade_id") for row in result["trades"]):
        raise BacktestError("BACKTEST_TRADE_IDENTITY_INVALID")
    return result


def _bd_expiry_lots(evidence, snapshot, mark, entry, pnl):
    from .plus_reconcile import money

    lots = evidence["lots"]
    if not isinstance(lots, list) or not lots:
        raise ValueError
    qty, basis, signed_profit = 0, Decimal(0), Decimal(0)
    seen = set()
    timestamps = []
    side = 1 if evidence["direction"] == "LONG" else -1
    for lot in lots:
        key = lot["native_entry_id"]
        n = lot["quantity"]
        price = Decimal(lot["entry_price"])
        entered = datetime.fromisoformat(lot["entry_at"])
        if (not isinstance(key, str) or not key or key in seen or type(n) is not int or n <= 0
                or not price.is_finite() or price <= 0 or lot["sleeve"] not in ("core", "tactical")
                or entered.utcoffset() is None or entered >= datetime.fromisoformat(evidence["marked_at"])
                or lot["status"] != "OPEN" or any(lot[field] != evidence[field]
                                                   for field in ("contract", "direction", "mark_price", "marked_at"))):
            raise ValueError
        expected = (mark - price) * side * n * snapshot["contract_multiplier"]
        if Decimal(lot["unrealized_pnl"]) != expected:
            raise ValueError
        timestamps.append(entered)
        seen.add(key)
        qty += n
        basis += price * n
        signed_profit += expected
    if (qty != evidence["quantity"] or money(basis / qty) != entry or pnl != signed_profit
            or min(timestamps) != datetime.fromisoformat(evidence["entry_at"])):
        raise ValueError


def _interruption(data: dict, run_id: str, snapshot: dict | None):
    evidence = data["interruption"]
    try:
        if snapshot is None or data.get("run_id") != run_id or data.get("snapshot_sha256") != digest(snapshot):
            raise ValueError
        is_bd = snapshot.get("execution_policy") == BD_EXECUTION_POLICY
        minimum_size = snapshot.get("order_size_policy") == MINIMUM_SIZE_EXECUTION_POLICY
        fields = {
            "status", "contract", "trading_day", "marked_at", "mark_price",
            "quantity", "direction", "entry_at", "entry_price", "unrealized_pnl",
        }
        if set(evidence) != (fields | {"lots"} if is_bd else fields):
            raise ValueError
        if (
            evidence["status"] != "ROLLOVER_INTERRUPTED" or evidence["contract"] != snapshot["physical_contract"]
            or evidence["trading_day"] != snapshot["contract_expiry"]
            or evidence["trading_day"] not in snapshot["evaluation_trading_days"]
            or evidence["direction"] not in ("LONG", "SHORT")
            or type(evidence["quantity"]) is not int or evidence["quantity"] < 1
            or not is_bd and (evidence["direction"] != "LONG" or not minimum_size and evidence["quantity"] != 1)
        ):
            raise ValueError
        marked, entered = (datetime.fromisoformat(evidence[k]) for k in ("marked_at", "entry_at"))
        if (marked.utcoffset() is None or entered.utcoffset() is None or entered >= marked
                or marked.date().isoformat() != evidence["trading_day"]):
            raise ValueError
        mark, entry, pnl = (Decimal(evidence[k]) for k in ("mark_price", "entry_price", "unrealized_pnl"))
        if not all(value.is_finite() for value in (mark, entry, pnl)) or min(mark, entry) <= 0:
            raise ValueError
        if is_bd:
            _bd_expiry_lots(evidence, snapshot, mark, entry, pnl)
        elif pnl != (mark - entry) * snapshot["contract_multiplier"] * evidence["quantity"]:
            raise ValueError
        return evidence
    except (AttributeError, KeyError, TypeError, ValueError, InvalidOperation):
        raise BacktestError("BACKTEST_INTERRUPTION_EVIDENCE_INVALID") from None


def _checkpoint_mac(secret: bytes, run_id: str, snapshot: dict, result: dict, checkpoint: dict) -> str:
    envelope = {
        "run_id": run_id, "snapshot_digest": digest(snapshot),
        "result_digest": digest(result), "checkpoint": checkpoint,
    }
    return hmac_digest(secret, encode(envelope).encode(), "sha256").hex()


def _local_key(path: Path, *, create: bool) -> bytes:
    if create and not path.exists():
        with NamedTemporaryFile(dir=path.parent, prefix=".backtest-key-") as staged:
            staged.write(os.urandom(32))
            staged.flush()
            os.fsync(staged.fileno())
            try:
                os.link(staged.name, path)
            except FileExistsError:
                pass
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as reader:
            info = os.fstat(reader.fileno())
            if not S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError
            data = reader.read(33)
            if len(data) != 32:
                raise ValueError
            return data
    except (OSError, ValueError):
        raise BacktestError("BACKTEST_CHECKPOINT_UNAUTHENTICATED") from None


def _group_alive(process: subprocess.Popen) -> bool:
    process.poll()
    try:
        os.killpg(process.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _stop(process: subprocess.Popen) -> None:
    deadline = monotonic() + 3
    if _group_alive(process):
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError:
            log.error("BACKTEST_ENGINE_STOP_UNCONFIRMED")
    while _group_alive(process) and monotonic() < deadline:
        sleep(0.05)
    if _group_alive(process):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            log.error("BACKTEST_ENGINE_STOP_UNCONFIRMED")
    # Keep the dispatcher lock and CANCELING state until termination is observable.
    while _group_alive(process):
        sleep(0.1)
    process.wait()


class Worker:
    def __init__(self, settings: Settings, store: RunStore):
        self.settings = settings
        self.store = store
        self.stopping = Event()
        self.checkpoint_key = store.path.with_name(store.path.name + ".checkpoint-key")
        self.thread = Thread(target=self.run, name="backtest-center", daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.stopping.set()
        self.thread.join(timeout=8)

    def run(self):
        lock_path = self.store.path.with_name(self.store.path.name + ".worker.lock")
        while not self.stopping.is_set():
            try:
                with lock_path.open("a+b") as lock:
                    try:
                        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        self.stopping.wait(1)
                        continue
                    self._supervise(lock.fileno())
            except (OSError, sqlite3.Error):
                log.error("BACKTEST_WORKER_STORAGE_UNAVAILABLE")
                self.stopping.wait(1)

    def _supervise(self, fd):
        from .experiments import advance_experiments

        self.store.recover()
        while not self.stopping.is_set():
            try:
                with bundle_access(self.settings.bundle_path()) as bundle_fds:
                    advance_experiments(self.store)
                    run = self.store.claim()
                    if run is not None:
                        self._execute_claimed(run, fd, bundle_fds)
                        continue
            except BacktestError as exc:
                if exc.code != "PLUS_BUNDLE_BUSY":
                    log.error("%s", exc.code)
            self.stopping.wait(0.25)

    def _execute_claimed(self, run, fd, bundle_fds):
        try:
            self._execute(run, fd, bundle_fds)
        except ExpiryInterrupted as exc:
            self.store.finish_stopped(run["run_id"], exc.code, interruption=exc.evidence)
        except BacktestError as exc:
            self.store.finish_stopped(run["run_id"], exc.code)
        except (OSError, ValueError, subprocess.SubprocessError):
            self.store.finish_stopped(run["run_id"], "BACKTEST_ENGINE_PROCESS_ERROR")

    def _execute(self, run, fd, bundle_fds=()):
        run_id = run["run_id"]
        submitted = run["submission_identity"]
        proof = (submitted or {}).get("selection_proof") or {}
        holdout, rollover = proof.get("holdout"), proof.get("rollover")
        checkpointed = bool(rollover and rollover.get("checkpoint_policy") == TIMELINE_VERSION)
        config = RunConfig.model_validate(run["config"], context={"physical_timeline": checkpointed})
        code = admission_code(config)
        if code:
            raise BacktestError(code)
        if config.strategy_id in ("luyao_mechanical", "bd_luyao") and (not rollover or not proof.get("selection") or holdout):
            raise BacktestError("PLUS_SIGNAL_SELECTION_REQUIRED")
        python, bundle = self.settings.python, self.settings.bundle_path()
        if not python or not python.is_absolute() or not python.is_file() or not os.access(python, os.X_OK):
            raise BacktestError("PLUS_PYTHON_UNAVAILABLE")
        if not bundle or not bundle.is_absolute() or not bundle.is_dir():
            raise BacktestError("PLUS_NATIVE_BUNDLE_UNAVAILABLE")
        identity = self.settings.code_identity(config.strategy_id)
        minimum_order_size = config.parameters.get("minimum_order_size") == 1
        if config.product in {"ic", "im"}:
            if not rollover or submitted is None:
                raise BacktestError("PLUS_SIGNAL_SELECTION_REQUIRED")
            if run.get("incremental"):
                raise BacktestError("BACKTEST_ROLLOVER_EXTENSION_UNAVAILABLE")
        if config.signal_frequency in PUBLISHED_FREQUENCIES and not proof.get("signal_publications_sha256"):
            raise BacktestError("PLUS_SIGNAL_SELECTION_REQUIRED")
        if proof.get("signal_publications_sha256"):
            authority = signal_authority_digest()
            if proof.get("signal_authority_sha256") != authority:
                raise BacktestError("BACKTEST_SUBMITTED_CODE_CHANGED")
            identity["signal_authority_sha256"] = authority
        if rollover and (holdout or run.get("incremental") and not checkpointed):
            raise BacktestError("BACKTEST_ROLLOVER_DERIVATION_UNVERIFIED")
        if submitted is not None:
            if identity.get("code_sha256") != submitted.get("code_sha256"):
                raise BacktestError("BACKTEST_SUBMITTED_CODE_CHANGED")
            signature = self.settings.bundle_signature(config.contract, config.strategy_id,
                                                       minimum_order_size=minimum_order_size)
            if signature != submitted.get("bundle_signature"):
                raise BacktestError("BACKTEST_SUBMITTED_DATA_CHANGED")
            if proof:
                from .contracts import BacktestSelection
                from .selection import holdout_plan, load_selection_plan

                selection = BacktestSelection.model_validate(proof["selection"])
                plan = load_selection_plan(selection, checkpointed=True) if checkpointed else load_selection_plan(selection)
                if holdout:
                    baseline = self.store.research_publication(holdout["source_run_id"])
                    if (holdout.get("source_result_digest") is not None
                            and baseline["result_digest"] != holdout["source_result_digest"]):
                        raise BacktestError("BACKTEST_HOLDOUT_SOURCE_CHANGED")
                    plan = holdout_plan(plan, RunConfig.model_validate(baseline["config"]))
                else:
                    plan = plan.with_capital_policy(proof.get("initial_capital_policy"))
                if config.strategy_id == "bd_luyao" and config.sample_type == "experiment":
                    plan = plan.with_fusion_study(config.profile_id, config.slippage_ticks)
                if (plan.config != config or plan.mapping_sha256 != proof["mapping_sha256"]
                        or digest(plan.sessions) != proof["sessions_sha256"]):
                    raise BacktestError("BACKTEST_PREFLIGHT_INPUT_CHANGED")
                published_digest = digest(plan.signal_publications) if plan.signal_publications else None
                if proof.get("signal_publications_sha256") != published_digest:
                    raise BacktestError("BACKTEST_PREFLIGHT_INPUT_CHANGED")
                if bool(plan.rollover_legs or plan.checkpointed) != bool(rollover):
                    raise BacktestError("BACKTEST_PREFLIGHT_INPUT_CHANGED")
                if rollover:
                    if (encode(plan.segments) != encode(rollover["segments"])
                            or [leg.model_dump(mode="json") for leg in plan.native_legs]
                            != [leg["config"] for leg in rollover["legs"]]
                            or digest(rollover) != proof["input_sha256"]
                            or encode(plan.rank1_proof) != encode(proof["rank1_proof"])):
                        raise BacktestError("BACKTEST_PREFLIGHT_INPUT_CHANGED")
                    if rollover["code_sha256"] != self.settings.rollover_code_sha256():
                        raise BacktestError("BACKTEST_SUBMITTED_CODE_CHANGED")
                    self.settings.verify_rollover_bundles(rollover)
        continuation, expected = None, None
        if run.get("incremental"):
            continuation, source_snapshot = self._continuation(run["source_run_id"])
            if continuation["checkpoint"]["through"] != run["incremental"]["through"]:
                raise BacktestError("BACKTEST_CHECKPOINT_INVALID")
            if source_snapshot.get("code_sha256") != identity["code_sha256"]:
                raise BacktestError("BACKTEST_CHECKPOINT_VERSION_CHANGED")
            if checkpointed and (source_snapshot.get("rollover_code_sha256") != rollover["code_sha256"]
                                 or continuation["checkpoint"].get("version") != TIMELINE_VERSION):
                raise BacktestError("BACKTEST_CHECKPOINT_VERSION_CHANGED")
        elif run["source_run_id"] and (not holdout or run["source_run_id"] != holdout["source_run_id"]):
            source = self.store.get(run["source_run_id"])
            expected = source["snapshot"] if source else None
        if expected and expected.get("code_sha256") != identity["code_sha256"]:
            raise BacktestError("REPLAY_CODE_REVISION_UNAVAILABLE")

        with TemporaryDirectory(prefix="plus-", dir=self.store.path.parent) as temp:
            scratch = Path(temp)
            bd_run = config.strategy_id == bd_strategy.STRATEGY_ID
            costs = self.settings.costs_for(config.contract, config.strategy_id, minimum_order_size=minimum_order_size)
            research_profile = bd_strategy.PROFILE_ID if bd_run else strategy_for(config.strategy_id).research_profile(
                config.product, config.signal_frequency,
            )
            execution_policy = BD_EXECUTION_POLICY if bd_run else EXECUTION_POLICY
            if not bd_run and config.signal_frequency in PUBLISHED_FREQUENCIES:
                execution_policy = PUBLISHED_EXECUTION_POLICY
            if minimum_order_size:
                execution_policy = MINIMUM_SIZE_EXECUTION_POLICY
            request = {"run_id": run_id, "config": run["config"], "expected": expected, "identity": identity,
                       "execution_policy": execution_policy,
                       "research_profile_id": research_profile,
                       "cost_profile": str(costs) if costs else None}
            if not bd_run and proof.get("signal_publications_sha256"):
                request.update(signal_publications=plan.signal_publications,
                               signal_through=[segment["end"] for segment in plan.segments])
            if not bd_run and proof.get("sessions_sha256"):
                request["sessions"] = plan.sessions
            if rollover:
                request.update(rollover=rollover, rank1_proof=plan.rank1_proof)
            (scratch / "request.json").write_text(encode(request))
            if continuation is not None:
                encoded = encode(continuation)
                if len(encoded.encode()) > _MAX_RESULT_BYTES:
                    raise BacktestError("BACKTEST_ARTIFACT_LIMIT")
                (scratch / "continuation.json").write_text(encoded)
            process = subprocess.Popen(
                [str(python), "-I", "-B", str(_ROLLOVER_ENTRY if rollover else _ENTRY), str(scratch), str(bundle.resolve())],
                cwd=scratch,
                env={"PATH": os.defpath, **{name: os.environ[name] for name in _ENV if name in os.environ}},
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True, pass_fds=(fd, *bundle_fds),
            )
            try:
                snapshot = self._monitor(process, scratch, run_id, expected, submitted, config)
            finally:
                _stop(process)

            response = scratch / "result.json"
            if not response.is_file():
                raise BacktestError("PLUS_PROCESS_EXITED_WITHOUT_RESULT")
            data = _read(response, _MAX_RESULT_BYTES)
            if error := data.get("error"):
                if error == "ROLLOVER_INTERRUPTED" and "interruption" in data:
                    raise ExpiryInterrupted(_interruption(data, run_id, snapshot))
                raise BacktestError(error if isinstance(error, str) and _CODE.fullmatch(error) else "PLUS_RUN_FAILED")
            if snapshot is None or process.returncode != 0:
                raise BacktestError("PLUS_ADMISSION_NOT_CONFIRMED")
            if rollover:
                self.settings.verify_rollover_bundles(rollover)
            result = _result(data, run_id, snapshot)
            self.store.phase(run_id, "PUBLISHING")
            checkpoint = None
            if (scratch / "checkpoint.json").is_file():
                if bd_run:
                    raise BacktestError("BD_INCREMENTAL_UNSUPPORTED")
                content = _read(scratch / "checkpoint.json", _MAX_CHECKPOINT_BYTES)
                if content.get("through") != result["equity"][-1].get("trading_day") or "hmac" in content:
                    raise BacktestError("BACKTEST_CHECKPOINT_INVALID")
                secret = _local_key(self.checkpoint_key, create=True)
                checkpoint = {**content, "hmac": _checkpoint_mac(secret, run_id, snapshot, result, content)}
            self._publish(run_id, result, checkpoint=checkpoint)

    def _continuation(self, source_run_id):
        archived = self.store.extension_source(source_run_id)
        if archived is None:
            raise BacktestError("BACKTEST_CHECKPOINT_UNAVAILABLE")
        checkpoint = dict(archived["checkpoint"])
        signature = checkpoint.pop("hmac", "")
        if not isinstance(signature, str) or not _HEX.fullmatch(signature):
            raise BacktestError("BACKTEST_CHECKPOINT_UNAUTHENTICATED")
        secret = _local_key(self.checkpoint_key, create=False)
        snapshot = archived["run"]["snapshot"]
        result = archived["result"]
        if not compare_digest(signature, _checkpoint_mac(secret, source_run_id, snapshot, result, checkpoint)):
            raise BacktestError("BACKTEST_CHECKPOINT_UNAUTHENTICATED")
        return {"checkpoint": checkpoint, "run_id": source_run_id, "result": result}, snapshot

    def _monitor(self, process, scratch, run_id, expected, submitted, config):
        deadline = monotonic() + _MAX_RUNTIME_SECONDS
        admission, ack = scratch / "admission.json", scratch / "admission.ok"
        snapshot = None
        while process.poll() is None:
            current = self.store.get(run_id)
            if current is None or current["status"] != "RUNNING":
                raise BacktestError("BACKTEST_CANCELED")
            if self.stopping.is_set():
                raise BacktestError("BACKTEST_WORKER_STOPPING")
            if monotonic() > deadline:
                raise BacktestError("BACKTEST_ENGINE_TIMEOUT")
            if snapshot is None and admission.is_file():
                snapshot = _read(admission, 128 * 1024)
                _snapshot(snapshot)
                if submitted is not None:
                    signature = self.settings.bundle_signature(
                        config.contract, config.strategy_id,
                        minimum_order_size=config.parameters.get("minimum_order_size") == 1,
                    )
                    if signature != submitted["bundle_signature"]:
                        raise BacktestError("BACKTEST_SUBMITTED_DATA_CHANGED")
                proof = (submitted or {}).get("selection_proof")
                if proof and any(snapshot.get(key) != proof[key] for key in ("input_sha256", "data_revision")):
                    raise BacktestError("BACKTEST_PREFLIGHT_INPUT_CHANGED")
                if proof and any(snapshot.get(key) != proof.get(key) for key in (
                    "signal_publications_sha256", "signal_authority_sha256",
                )):
                    raise BacktestError("BACKTEST_PREFLIGHT_INPUT_CHANGED")
                if proof and (rollover := proof.get("rollover")):
                    self.settings.verify_rollover_bundles(rollover)
                    contracts = list(dict.fromkeys(segment["contract"] for segment in rollover["segments"]))
                    if (snapshot.get("rollover_policy") != rollover["policy"]
                            or snapshot.get("rollover_code_sha256") != rollover["code_sha256"]
                            or snapshot.get("contract_segments") != rollover["segments"]
                            or snapshot.get("physical_contracts") != contracts
                            or snapshot.get("physical_contract") != config.contract):
                        raise BacktestError("BACKTEST_PREFLIGHT_INPUT_CHANGED")
                holdout = (proof or {}).get("holdout")
                if holdout and snapshot.get("engine") != holdout["source_engine"]:
                    raise BacktestError("BACKTEST_HOLDOUT_SOURCE_CHANGED")
                if expected and any(snapshot.get(key) != expected.get(key)
                                    for key in ("data_revision", "input_sha256", "engine", "data_files")):
                    raise BacktestError("REPLAY_INPUT_REVISION_UNAVAILABLE")
                if not self.store.admit(run_id, snapshot):
                    raise BacktestError("BACKTEST_CANCELED")
                ack.touch(exist_ok=False)
            self.stopping.wait(0.08)
        return snapshot

    def _publish(self, run_id, result, *, checkpoint=None):
        try:
            published = (self.store.publish(run_id, result, checkpoint=checkpoint) if checkpoint is not None
                         else self.store.publish(run_id, result))
        except sqlite3.Error:
            # A separate connection owns the readback. Keep the Run fenced
            # if storage is still unavailable, even when the process is gone.
            current = self.store.get(run_id)
            if current and current["status"] == "SUCCEEDED" and current["result_digest"] == digest(result):
                return
            self.store.finish_stopped(run_id, "BACKTEST_PUBLICATION_INTERRUPTED")
            return
        if not published:
            self.store.finish_stopped(run_id, "BACKTEST_CANCELED")
