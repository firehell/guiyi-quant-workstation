from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Event

import pytest

from app.compute_runtime import ComputeBusy, ComputeRuntime
from app.compute_runtime.owned_live import OwnedLiveCommit, OwnedLiveScope, verify_minute_original
from app.market_data.market_foundation_scope import MINUTE_SOURCE_POLICY
from app.market_data.observation_stream import ObservationEnvelope
from guiyi_quant.compute import REGISTRY


START = datetime(2026, 11, 26, 1, tzinfo=UTC)
M30 = OwnedLiveScope("subing_simulation", "jm", "JM2701", "30m", START.date())
H1 = replace(M30, frequency="60m")


def _commit(scope, index=1, previous=None):
    bar_end = START + timedelta(minutes=index)
    return OwnedLiveCommit(scope, f"{index}-0", bar_end, bar_end + timedelta(seconds=2),
                           previous, "a" * 64, "b" * 64)


@pytest.fixture
def minute_original():
    end = START + timedelta(minutes=30)
    return ObservationEnvelope(
        observation_id=f"{START.date()}:JM2701:30m:{end.isoformat()}",
        trading_day=START.date(),
        source_observed_at=end + timedelta(seconds=1),
        channel="live:bar:jm:30m",
        data={"bar_end": end.isoformat(), "trading_day": str(START.date()), "contract": "JM2701",
              "market_source": MINUTE_SOURCE_POLICY},
        notification_eligible=True,
        stream_id="12-0",
        raw_received_at=end + timedelta(seconds=1, milliseconds=25),
        confirmed_at=end + timedelta(seconds=2),
        source_generation=f"rqdata-minute:{'a' * 32}:1",
    )


def test_owned_live_binds_completed_minute_to_original(minute_original):
    end = START + timedelta(minutes=30)
    commit = OwnedLiveCommit.from_original(M30, minute_original, previous_bar_end=None)
    assert commit.bar_end == end < commit.confirmed_at
    assert commit.confirmed_at == minute_original.confirmed_at
    assert commit.stream_id == minute_original.stream_id
    assert commit.original_digest == commit.input_digest


@pytest.mark.parametrize("issue", [
    "legacy", "unmarked", "wrong_contract", "wrong_day", "wrong_period",
    "no_index", "observed_before_close", "early_confirmation", "late_confirmation", "recovered",
])
def test_owned_live_rejects_unproved_or_nonforward_minute(minute_original, issue):
    original = minute_original
    end = START + timedelta(minutes=30)
    match issue:
        case "legacy":
            original = replace(original, source_generation=f"rqdata-tick:{'a' * 32}:1")
        case "unmarked":
            original = replace(original, data={key: value for key, value in original.data.items()
                                               if key != "market_source"})
        case "wrong_contract":
            original = replace(original, data={**original.data, "contract": "JM2705"})
        case "wrong_day":
            original = replace(original, trading_day=START.date() + timedelta(days=1))
        case "wrong_period":
            original = replace(original, channel="live:bar:jm:60m")
        case "no_index":
            original = replace(original, stream_id="")
        case "observed_before_close":
            original = replace(original, source_observed_at=end - timedelta(seconds=1))
        case "early_confirmation":
            original = replace(original, confirmed_at=end + timedelta(seconds=1, milliseconds=50))
        case "late_confirmation":
            original = replace(original, confirmed_at=end + timedelta(seconds=31))
        case "recovered":
            original = replace(original, notification_eligible=False)
    with pytest.raises(ValueError, match="COMPUTE_OWNED_LIVE_ORIGINAL_INVALID"):
        verify_minute_original(original, M30.product, M30.contract, M30.frequency, M30.trading_day)


def test_owned_live_validates_replay_and_scope_before_running_consumer():
    original = _commit(M30)
    owner = object()
    calls = []
    with ComputeRuntime(REGISTRY, owned_live_scopes=(M30,)) as runtime:
        def run():
            calls.append("called")
            return "calculated"

        jumped = _commit(M30, 2, original.bar_end)
        with pytest.raises(ValueError, match="COMPUTE_OWNED_LIVE_PREFIX_REQUIRED"):
            runtime.submit_owned_live(jumped, owner=owner, run=run).result()
        assert runtime.submit_owned_live(original, owner=owner, run=run).result().duplicate is False
        assert runtime.submit_owned_live(original, owner=owner, run=run).result().duplicate is True
        with pytest.raises(ValueError, match="COMPUTE_OWNED_LIVE_COMMIT_CONFLICT"):
            runtime.submit_owned_live(replace(original, input_digest="c" * 64), owner=owner, run=run).result()
        with pytest.raises(ValueError, match="COMPUTE_OWNED_LIVE_OWNER_CONFLICT"):
            runtime.submit_owned_live(original, owner=object(), run=run).result()
        with pytest.raises(ValueError, match="COMPUTE_SCOPE_NOT_ENABLED"):
            runtime.submit_owned_live(_commit(H1), owner=owner, run=run)
        assert runtime.submit_owned_live(jumped, owner=owner, run=run).result().duplicate is False
        assert calls == ["called", "called"]


def test_failed_paper_step_fences_both_periods_until_owner_rebuilds():
    owner = object()

    def fail():
        raise RuntimeError("PARTIAL_FACTOR_FAILURE")

    with ComputeRuntime(REGISTRY, owned_live_scopes=(M30, H1)) as runtime:
        with pytest.raises(RuntimeError, match="PARTIAL_FACTOR_FAILURE"):
            runtime.submit_owned_live(_commit(M30), owner=owner, run=fail).result()
        with pytest.raises(ValueError, match="COMPUTE_OWNED_LIVE_RESTORE_REQUIRED"):
            runtime.submit_owned_live(_commit(H1), owner=owner, run=lambda: pytest.fail()).result()
    with ComputeRuntime(REGISTRY, owned_live_scopes=(M30, H1)) as restarted:
        assert restarted.submit_owned_live(_commit(H1), owner=object(), run=lambda: 1).result().result == 1


def test_owned_live_queue_budget_applies_while_first_job_is_running():
    started, release = Event(), Event()

    def wait():
        started.set()
        assert release.wait(3)
        return True

    with ComputeRuntime(REGISTRY, live_pending=1, owned_live_scopes=(M30, H1)) as runtime:
        first = runtime.submit_owned_live(_commit(M30), owner=object(), run=wait)
        try:
            assert started.wait(3)
            with pytest.raises(ComputeBusy, match="live"):
                runtime.submit_owned_live(_commit(H1), owner=object(), run=lambda: pytest.fail())
        finally:
            release.set()
        assert first.result(timeout=3).result is True


def test_htdy_admits_only_a_proved_owner_per_product_and_day():
    from app.compute_runtime.htdy_live import HTDYLiveCompute

    compute = HTDYLiveCompute(("rb",))
    try:
        owner = object()
        scope = OwnedLiveScope("htdy_simulation", "rb", "RB2701", "60m", START.date())
        commit = _commit(scope)
        assert compute.submit_owned_live(commit, owner=owner, run=lambda: 1).result().result == 1
        assert compute.submit_owned_live(commit, owner=owner, run=lambda: 2).result().duplicate
        with pytest.raises(ValueError, match="COMPUTE_OWNED_LIVE_OWNER_CONFLICT"):
            compute.submit_owned_live(
                replace(commit, scope=replace(scope, contract="RB2705")), owner=owner, run=pytest.fail,
            )
        with pytest.raises(ValueError, match="HTDY_LIVE_SCOPE_UNPROVEN"):
            compute.submit_owned_live(_commit(M30), owner=owner, run=pytest.fail)
    finally:
        compute.close()
