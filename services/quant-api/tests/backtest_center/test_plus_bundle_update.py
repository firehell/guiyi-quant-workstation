from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from app.backtest_center import plus_bundle_daily as daily, plus_bundle_update as updater
from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.store import RunStore
from app.backtest_center.worker import Settings
from app.market_data.after_market import AfterMarketResult, _evidence_hash
from app.market_data.aggregation import SessionWindow
from app.runtime_entry import run_after_market


DAY = date(2026, 11, 30)
END = datetime(2026, 11, 30, 7, tzinfo=UTC)
TARGETS = {"FU2701": (END,)}


def test_plus_profile_accepts_coordinated_peers_and_rejects_mixed_release(tmp_path, monkeypatch):
    from app import runtime_bindings, runtime_deployment, runtime_handover, runtime_identity
    from app.api.workstation_settings import PROFILE
    from app.runtime_contracts import PLUS_BUNDLE_PEER_FILES

    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    market_env = runtime / "market-minute.env"
    market_env.write_text("# guiyi-market-source: rqdata_minute\n")
    market_env.chmod(0o600)
    profile = runtime / PROFILE
    profile.write_text(json.dumps({
        "GUIYI_BACKTEST_PLUS_PYTHON": str(tmp_path / "bin" / "python"),
        "GUIYI_BACKTEST_PLUS_BUNDLE": str(tmp_path / "bundle"),
        "GUIYI_BACKTEST_PLUS_COST_PROFILE": str(tmp_path / "costs.json"),
        "RQSDK_LICENSE": "test-only",
    }))
    profile.chmod(0o600)
    store = tmp_path / "research.sqlite3"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GUIYI_BACKTEST_STORE", str(store))
    monkeypatch.setattr(runtime_deployment, "_default_backtest_path", lambda _home: store)
    monkeypatch.setattr(runtime_deployment, "runtime_directory", lambda: runtime)
    monkeypatch.setattr(runtime_handover, "runtime_directory", lambda: runtime)

    current_app = Path(daily.__file__).resolve().parents[1]
    archive = tmp_path / "archive" / "services/quant-api/app"
    api_root = tmp_path / "api"
    api = api_root / "services/quant-api/app"
    for app in (archive, api):
        for name in PLUS_BUNDLE_PEER_FILES:
            target = app / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((current_app / name).read_bytes())
    monkeypatch.setattr(daily, "__file__", str(archive / "backtest_center/plus_bundle_daily.py"))
    binding = SimpleNamespace(root=str(api_root), label="com.guiyi.quant-api", enabled=True,
                              commit="a" * 40, tag="v1.2.3", generation=7)
    monkeypatch.setattr(runtime_bindings, "resolve_service_binding", lambda _service: binding)
    loaded = (
        f"gui/fixture = {{\nstate = running\npid = 901\nworking directory = {tmp_path}\nenvironment = {{\n"
        f"GUIYI_PROJECT_ROOT => {api_root}\nGUIYI_RUNTIME_COMMIT => {binding.commit}\n"
        f"GUIYI_RUNTIME_TAG => {binding.tag}\nGUIYI_RUNTIME_GENERATION => {binding.generation}\n"
        f"GUIYI_RUNTIME_ENV => {market_env}\n}}\n}}"
    )
    monkeypatch.setattr(runtime_identity, "read_launchd_service", lambda *_args, **_kwargs: loaded)
    monkeypatch.setattr(runtime_identity, "read_command", lambda *_args, **_kwargs: "")

    settings, signature = daily._profile(apply=True)
    assert settings.path == store and settings.bundle == tmp_path / "bundle"
    assert len(signature) == 64
    with monkeypatch.context() as malformed:
        malformed.setattr(runtime_identity, "read_launchd_service", lambda *_args, **_kwargs: "invalid")
        with pytest.raises(BacktestError, match="PLUS_BUNDLE_STORE_UNPROVEN"):
            daily._profile(apply=True)
    market_env.chmod(0o644)
    with pytest.raises(BacktestError, match="PLUS_BUNDLE_STORE_UNPROVEN"):
        daily._profile(apply=True)
    market_env.chmod(0o600)
    with market_env.open("a") as config:
        config.write("GUIYI_RUNTIME_DIR=/other/runtime\n")
    with pytest.raises(BacktestError, match="PLUS_BUNDLE_STORE_UNPROVEN"):
        daily._profile(apply=True)
    market_env.write_text("# guiyi-market-source: rqdata_minute\n")
    peer = api / PLUS_BUNDLE_PEER_FILES[0]
    peer.write_bytes(peer.read_bytes() + b"\n# different deployed peer\n")
    with pytest.raises(BacktestError, match="PLUS_BUNDLE_API_LOCK_UNAVAILABLE"):
        daily._profile(apply=True)
    assert not store.exists()


def test_selection_follows_formal_rank1_and_rejects_missing_proof(monkeypatch, tmp_path):
    monkeypatch.setattr(daily, "load_operational_products", lambda: ("fu", "rb"))
    ranks = {"fu": "FU2701", "rb": "RB2701"}
    manager = SimpleNamespace(
        catalog=SimpleNamespace(main_map=lambda product, start, end:
                                [SimpleNamespace(contract=ranks[product])] if product in ranks else []),
        coverage=SimpleNamespace(contract_session_windows=lambda key, day:
                                 (SessionWindow(END - timedelta(minutes=1), END),)),
    )
    proofs = []

    def retained(root, **kwargs):
        proofs.append(kwargs)
        return {} if kwargs["formal_rank1_sha256"] == _evidence_hash(ranks) else None

    monkeypatch.setattr(daily, "retained_cleanup_receipt", retained)
    assert daily._targets(manager, tmp_path, DAY, END) == TARGETS
    assert proofs[-1]["products"] == ("fu", "rb")
    ranks["fu"] = "FU2705"
    assert daily._targets(manager, tmp_path, DAY, END) == {"FU2705": (END,)}
    monkeypatch.setattr(daily, "retained_cleanup_receipt", lambda *args, **kwargs: None)
    with pytest.raises(BacktestError, match="PLUS_BUNDLE_ARCHIVE_UNAVAILABLE"):
        daily._targets(manager, tmp_path, DAY, END)
    del ranks["fu"]
    with pytest.raises(BacktestError, match="PLUS_BUNDLE_RANK1_UNAVAILABLE"):
        daily._targets(manager, tmp_path, DAY, END)


@pytest.mark.parametrize(
    ("market_status", "error", "expected_calls"),
    [("passed", None, [DAY]), ("skipped", "NON_TRADING_DAY", []), ("failed", "RQDATA_NOT_READY", [])],
)
def test_only_supervised_success_dispatches_plus_and_preserves_market_result(
    monkeypatch, tmp_path, market_status, error, expected_calls,
):
    calls = []
    market = AfterMarketResult(market_status, DAY, 1, error)
    monkeypatch.setattr(daily, "run_daily_bundle", lambda day, **kwargs: calls.append(day) or {
        "status": "failed", "error_code": "PLUS_BUNDLE_DOWNLOAD_FAILED",
    })
    adapters = {
        "session_factory": nullcontext,
        "manager_factory": lambda session: None,
        "after_market_factory": lambda manager, **kwargs: SimpleNamespace(
            archive_root=tmp_path, run=lambda: market,
        ),
    }
    assert "plus_bundle" not in run_after_market(**adapters)
    outcome = run_after_market(**adapters, schedule_plus_bundle=True)
    assert calls == expected_calls
    assert outcome["status"] == market_status
    assert outcome["plus_bundle"]["status"] == ("failed" if expected_calls else "skipped")


@pytest.fixture
def update_setup(monkeypatch, tmp_path):
    if sys.platform != "darwin":
        pytest.skip("Mac bundle clone and exchange")
    root = tmp_path.resolve()
    bundle = root / "bundle"
    bundle.mkdir()
    (bundle / "h5").mkdir()
    (bundle / "original").write_text("prior")
    bin_path = root / "bin"
    bin_path.mkdir()
    python = bin_path / "python"
    python.symlink_to(sys.executable)
    sdk = bin_path / "rqsdk"
    sdk.touch(mode=0o700)
    settings = Settings(root / "runs.db", python, bundle)
    checked = []

    def readback(python_path, path, day, targets):
        assert python_path == python and day == DAY and targets == TARGETS
        if not (path / "fresh").exists():
            raise BacktestError("PLUS_EXECUTION_MINUTE_COVERAGE_MISSING")
        return {"FU2701": 1}

    def populate(sdk_path, stage, contracts, env):
        assert sdk_path == sdk and contracts == ("FU2701",)
        (stage / "bundle" / "original").write_text("revised")
        (stage / "bundle" / "fresh").touch()
        assert (bundle / "original").read_text() == "prior"

    monkeypatch.setattr(updater, "_readback", readback)
    monkeypatch.setattr(updater, "_sdk", populate)
    monkeypatch.setattr(updater, "_DRAIN_TIMEOUT", 0)
    return settings, bundle, checked, lambda: updater.update_bundle(
        settings, DAY, TARGETS, license_value="test-only", recheck_targets=lambda: checked.append(True),
    )


def test_atomic_publication_retains_previous_bundle_and_repeat_skips_sdk(update_setup):
    _, bundle, checked, update = update_setup
    previous_inode = bundle.stat().st_ino
    assert update() == {"changed": True, "minute_counts": {"FU2701": 1}, "rollback_at_expected_path": True}
    backup = bundle.with_name(updater._BACKUP)
    assert (bundle / "original").read_text() == "revised"
    assert backup.stat().st_ino == previous_inode
    assert (backup / "original").read_text() == "prior"
    assert update() == {"changed": False, "minute_counts": {"FU2701": 1}}
    assert checked == [True]


def test_interrupt_after_exchange_keeps_rollback_copy(update_setup, monkeypatch):
    _, bundle, _, update = update_setup
    exchange = updater._exchange

    def interrupted(left, right):
        exchange(left, right)
        raise KeyboardInterrupt

    monkeypatch.setattr(updater, "_exchange", interrupted)
    with pytest.raises(KeyboardInterrupt):
        update()
    assert (bundle / "original").read_text() == "revised"
    previous, = bundle.parent.glob(".guiyi-plus-stage-*/bundle/original")
    assert previous.read_text() == "prior"


@pytest.mark.parametrize("failure", ["sdk", "short_day", "queued_run", "reader", "targets_changed"])
def test_failure_cannot_publish_or_change_live_bundle(update_setup, monkeypatch, failure):
    settings, bundle, checked, update = update_setup
    expected = {
        "sdk": "PLUS_BUNDLE_DOWNLOAD_FAILED",
        "short_day": "PLUS_EXECUTION_MINUTE_COVERAGE_MISSING",
        "queued_run": "PLUS_BUNDLE_BUSY", "reader": "PLUS_BUNDLE_BUSY",
        "targets_changed": "PLUS_BUNDLE_TARGETS_CHANGED",
    }[failure]
    if failure == "sdk":
        def unavailable(*args):
            (args[1] / "bundle" / "original").write_text("partial")
            raise BacktestError(expected)
        monkeypatch.setattr(updater, "_sdk", unavailable)
    if failure == "short_day":
        monkeypatch.setattr(updater, "_sdk", lambda *args: None)
    if failure == "queued_run":
        RunStore(settings.path, bundle=bundle).submit("queued", {
            "product": "fu", "contract": "FU2701",
            "warmup_start": "2026-11-27", "start": DAY, "end": DAY,
        })
    if failure == "targets_changed":
        publish = updater._publish

        def changed():
            raise BacktestError(expected)

        monkeypatch.setattr(updater, "_publish", lambda *args: publish(*args[:-1], changed))
    guard = bundle_access(bundle) if failure == "reader" else nullcontext()
    with guard, pytest.raises(BacktestError, match=expected):
        update()
    assert not checked and not (bundle / "fresh").exists()
    assert (bundle / "original").read_text() == "prior"
    assert list(bundle.parent.glob(".guiyi-plus-stage-*")) == []


def test_child_keeps_exchange_fenced_after_parent_closes_its_fd(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    with bundle_access(bundle) as fds:
        process = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.read()"],
            stdin=subprocess.PIPE, pass_fds=fds,
        )
    try:
        with pytest.raises(BacktestError, match="PLUS_BUNDLE_BUSY"):
            with bundle_access(bundle, exclusive=True):
                pytest.fail("publication acquired the child's lock")
    finally:
        process.communicate(timeout=10)
    with bundle_access(bundle, exclusive=True):
        assert process.returncode == 0
