from datetime import UTC, date, datetime
import json
import os
from types import SimpleNamespace

import pytest

from app.market_data.after_market import _evidence_hash
from app.runtime_cohort_errors import CohortError
from app import runtime_market_scope_cutover as cutover

DAY = date(2026, 11, 30)
NOW = datetime(2026, 11, 30, 10, 10, tzinfo=UTC)
COMMIT = "a" * 40
PRODUCTS = ("rb", "rs")
SUBSCRIPTIONS = {"rb": "RB2701", "rs": "RS2701"}


def test_index_admission_accepts_separate_verified_workstation_ports(monkeypatch):
    host = cutover.IndexAdmissionMarketStartHost()
    products = tuple(f"old{index}" for index in range(57))
    monkeypatch.setattr(cutover, "load_operational_products", lambda: (*products, "ic", "im"))
    monkeypatch.setattr(cutover, "_bound_operational_products", lambda _: products)
    market = SimpleNamespace(root="/market", commit=COMMIT, generation=120, tag="v2.0.27", enabled=True)
    ports = SimpleNamespace(root="/ports", commit="b" * 40, generation=128, tag="v2.0.35", enabled=True)
    services = dict.fromkeys(("market-feed", "live", "reference-worker", "after-market",
                              "late-provider-recovery", "weekly-audit"), market)
    services.update(api=ports, web=ports, **{"home-projection": SimpleNamespace(enabled=False)})
    checked = []
    monkeypatch.setattr(host, "verify_release", lambda *args: checked.append(args))
    assert host._check_old(SimpleNamespace(services=services)) == COMMIT
    assert {entry[2] for entry in checked} == {COMMIT, ports.commit}
    services["late-provider-recovery"] = ports
    with pytest.raises(CohortError, match="MARKET_SCOPE_CUTOVER_OWNER_UNPROVEN"):
        host._check_old(SimpleNamespace(services=services))


@pytest.mark.parametrize("registered,occupied", [(DAY, False), (date(2026, 11, 27), True), (None, False)])
def test_index_admission_refuses_current_or_already_staged_day(monkeypatch, registered, occupied):
    from contextlib import nullcontext

    host = cutover.IndexAdmissionMarketStartHost()
    redis = SimpleNamespace(exists=lambda *_: occupied)
    monkeypatch.setattr(cutover, "_redis", lambda _: nullcontext(redis))
    monkeypatch.setattr(cutover, "ObservationStream", lambda *_, **__: SimpleNamespace(
        registered_day=lambda _: registered, key=lambda day: str(day),
        identity_key=lambda day: str(day), cursor_key=lambda *args: str(args),
    ))
    monkeypatch.setattr(host, "_retained", lambda *a, **kw: pytest.fail("read past occupied target"))
    with pytest.raises(CohortError, match="MARKET_SCOPE_CUTOVER_JOURNAL_UNPROVEN"):
        host._archived_authority({"REDIS_URL": "fixture"}, None, DAY, COMMIT)


@pytest.mark.parametrize("index_session_already_started", [False, True])
def test_index_same_day_requires_a_future_first_index_session(monkeypatch, index_session_already_started):
    from contextlib import nullcontext
    from datetime import timedelta

    host = cutover.QuietWindowIndexAdmissionHost()
    old = SimpleNamespace(start=NOW - timedelta(hours=3), end=NOW - timedelta(hours=2))
    opening = SimpleNamespace(start=NOW + timedelta(hours=2), end=NOW + timedelta(hours=3))
    sessions = {"rb": (old, opening), "ic": (opening,), "im": (opening,)}
    if index_session_already_started:
        sessions["ic"] = (old, opening)
    monkeypatch.setattr(host, "now", lambda: NOW)
    monkeypatch.setattr(host, "predecessor_products", lambda: ("rb",))
    monkeypatch.setattr(host, "_catalog_session", lambda _: nullcontext((None, None)))
    monkeypatch.setattr(cutover, "load_operational_products", lambda: ("rb", "ic", "im"))
    monkeypatch.setattr(cutover, "catalog_day_ready", lambda *_: True)
    monkeypatch.setattr(cutover, "catalog_day_fingerprint", lambda *_: "digest")
    monkeypatch.setattr(cutover, "session_windows_for_trading_day", lambda _, *, symbol, **_kw: sessions[symbol])
    monkeypatch.setattr(cutover, "MarketCatalog", lambda *_: SimpleNamespace(exchange_for_symbol=lambda _: "exchange"))
    monkeypatch.setattr(cutover, "CanonicalMonthlyStore", lambda _: None)
    monkeypatch.setattr(cutover, "MarketDataService", lambda catalog, _: SimpleNamespace(
        catalog=catalog, dominant_segment_for_day=lambda product, _: SimpleNamespace(contract=product.upper()+"2612"),
    ))
    monkeypatch.setattr(cutover, "MarketPhaseResolver", lambda _: SimpleNamespace(resolve=lambda _, at:
        SimpleNamespace(phase=cutover.MarketPhase.CLOSED, trading_day=None, next_session_start=opening.start)
        if at == NOW else SimpleNamespace(phase=cutover.MarketPhase.TRADING, trading_day=DAY, current_session=opening)))
    if index_session_already_started:
        with pytest.raises(CohortError, match="MARKET_SCOPE_CUTOVER_QUIET_WINDOW_UNPROVEN"):
            host.closed_day_authority({}, DAY)
    else:
        assert host.closed_day_authority({}, DAY)["subscriptions"] == {
            "rb": "RB2612", "ic": "IC2612", "im": "IM2612",
        }


@pytest.mark.parametrize("drift", [False, True])
def test_index_admission_rechecks_archived_bytes_and_cursor_in_later_cohort(monkeypatch, drift):
    successor_day = date(2026, 12, 1)
    old = {"rb": "RB2701"}
    new = {**old, "ic": "IC2612", "im": "IM2612"}
    sealed = {"tail": "1-0", "count": 1, "sha256": "a" * 64, "cursors": {"live": "1-0"}}
    completed_sealed = {**sealed, "cursors": {}}
    frozen = {"source": {DAY: sealed}, "completed": {DAY: completed_sealed}}
    monkeypatch.setattr(cutover, "ObservationStream", lambda _, *, kind: SimpleNamespace(kind=kind))

    def journal(stream, day, consumers, *, validate_event, sealed_prefixes, **_):
        assert day == successor_day
        assert sealed_prefixes == frozen[stream.kind]
        for trade_date, contracts in ((DAY, old), (successor_day, new)):
            for product, contract in contracts.items():
                data = {"contract": contract, "subscription_snapshot": contracts}
                validate_event(stream.kind, SimpleNamespace(
                    channel=f"live:bar:{product}:1m", trading_day=trade_date,
                    data=data, source_generation="proof", confirmed_at=NOW,
                ))
        predecessor = frozen[stream.kind][DAY]
        if drift and stream.kind == "source":
            predecessor = {**predecessor, "cursors": {"live": "2-0"}}
        return {DAY.isoformat(): predecessor, successor_day.isoformat(): {}}

    monkeypatch.setattr(cutover, "_journal_snapshot", journal)
    if drift:
        with pytest.raises(CohortError, match="MARKET_SCOPE_CUTOVER_JOURNAL_UNPROVEN"):
            cutover._tick_journals(None, successor_day, tuple(new), admission=frozen)
    else:
        streams, mapping = cutover._tick_journals(None, successor_day, tuple(new), admission=frozen)
        assert mapping == new and streams["source"][DAY.isoformat()] == sealed


@pytest.mark.parametrize(
    ("current_instance", "current_config", "accepted"),
    [
        ("redis-proof", None, True),
        ("restarted", "c" * 64, True),
        ("restarted", "d" * 64, False),
        ("restarted", None, False),
    ],
)
def test_admitted_history_requires_anchored_formal_config_after_restart(
    monkeypatch, tmp_path, current_instance, current_config, accepted,
):
    products = tuple(f"old{index}" for index in range(57)) + ("ic", "im")
    next_day = date(2026, 12, 1)
    generation = 129
    frozen = {"tail": "1-0", "count": 1, "sha256": "a" * 64, "cursors": {}}
    streams = {kind: {DAY.isoformat(): frozen} for kind in ("source", "completed")}
    plan = {"kind": cutover._KIND, "day": next_day.isoformat(), "config_sha256": "c" * 64,
            "new": {"services": {"market-feed": {
        "generation": generation, "root": str(tmp_path / "already-retired"),
    }}}, "authority": {"scope_change": cutover.INDEX_ADMISSION, "subscriptions": dict.fromkeys(products, "bound"),
                        "retained_tick": {"streams": streams, "redis_instance": "redis-proof"}}}
    plan["plan_sha256"] = cutover.digest(plan)
    attempt = tmp_path / "market-direct-start-attempts" / plan["plan_sha256"]
    attempt.mkdir(parents=True, mode=0o700)
    for name, value in (("plan.json", plan), ("scope-verified.json", {
            "plan_sha256": plan["plan_sha256"], "generation": generation})):
        f = attempt / name
        f.touch(mode=0o600)
        f.write_text(json.dumps(value))
    monkeypatch.setattr(cutover, "redis_instance", lambda _: current_instance)
    monkeypatch.setattr(cutover, "ObservationStream", lambda *_, **__: SimpleNamespace(days=lambda: (DAY, next_day)))
    if not accepted:
        with pytest.raises(CohortError, match="MARKET_SCOPE_CUTOVER_JOURNAL_UNPROVEN"):
            cutover.admitted_history(None, tmp_path, next_day, products, runtime_config_sha256=current_config)
        return
    assert cutover.admitted_history(None, tmp_path, next_day, products, runtime_config_sha256=current_config) == {
        "source": {DAY: frozen}, "completed": {DAY: frozen},
    }


@pytest.fixture
def scope_archive(monkeypatch):
    revisions = dict.fromkeys(PRODUCTS, "proof")
    receipt = SimpleNamespace(identity="archive", trading_day=DAY, revisions=revisions)
    evidence = {"code_commit": COMMIT, "canonical_readback": revisions, "rank1_matches_snapshot": True,
                "formal_rank1_sha256": _evidence_hash(SUBSCRIPTIONS), "snapshot_sha256": _evidence_hash(SUBSCRIPTIONS)}
    monkeypatch.setattr(cutover, "current_retained_receipt", lambda *a, **kw: receipt)
    monkeypatch.setattr(cutover, "verified_retained_cleanup", lambda *a, **kw: evidence)


def test_missing_archive_stops_before_reading_redis(monkeypatch, tmp_path):
    monkeypatch.setattr(cutover, "current_retained_receipt", lambda *a, **kw: None)
    monkeypatch.setattr(cutover, "verified_retained_cleanup", lambda *a, **kw: None)
    with pytest.raises(CohortError, match="MARKET_SCOPE_CUTOVER_ARCHIVE_UNPROVEN"):
        cutover.archived_tick_frontier(object(), tmp_path, day=DAY, products=PRODUCTS,
                                       archive_commit=COMMIT, now=NOW)


def test_old_tick_journal_and_cursor_are_preserved(scope_archive, tmp_path):
    from redis import Redis
    from app.market_data.observation_stream import ObservationEnvelope, ObservationStream

    port = os.environ.get("GUIYI_TEST_REDIS_PORT")
    if not port:
        pytest.skip("requires dedicated test Redis")
    assert int(port) >= 1024 and int(port) != 6379
    with Redis(host="127.0.0.1", port=int(port)) as client:
        assert client.dbsize() == 0
        keys = []
        try:
            for kind in ("source", "completed"):
                stream = ObservationStream(client, kind=kind)
                key, index = stream.key(DAY), stream.identity_key(DAY)
                keys.extend((key, index))
                data = {"contract": "RB2701"}
                if kind == "source":
                    data["subscription_snapshot"] = SUBSCRIPTIONS
                event = ObservationEnvelope("original", DAY, NOW, "live:bar:rb:1m", data, True,
                    raw_received_at=NOW, confirmed_at=NOW if kind == "completed" else None,
                    source_generation="rqdata-tick:" + "a" * 32 + ":1")
                identifier = stream.append(event)
                if kind == "source":
                    cursor, reg = stream.cursor_key("live", DAY), stream.registration_key("live")
                    keys.extend((cursor, reg))
                    client.set(reg, DAY.isoformat())
                    client.set(cursor, identifier)

            def proof():
                return cutover.archived_tick_frontier(client, tmp_path, day=DAY, products=PRODUCTS,
                                                       archive_commit=COMMIT, now=NOW)

            before = client.mget(cursor, reg)
            first = proof()
            assert proof() == first
            assert client.mget(cursor, reg) == before
            assert set(first["streams"]) == {"source", "completed"}
            assert all(row[DAY.isoformat()]["count"] == 1 for row in first["streams"].values())

            completed = ObservationStream(client, kind="completed")
            unexpected = completed.registration_key("unregistered")
            client.set(unexpected, DAY.isoformat())
            keys.append(unexpected)
            with pytest.raises(CohortError, match="MARKET_SOURCE_(CONSUMER_SCOPE_CHANGED|OLD_BACKLOG)"):
                proof()
            client.delete(unexpected)
            client.set(cursor, "0-0")
            with pytest.raises(CohortError, match="MARKET_SOURCE_(CONSUMER_SCOPE_CHANGED|OLD_BACKLOG)"):
                proof()
        finally:
            client.delete(*keys)



@pytest.mark.parametrize("admit_index", [False, True])
def test_same_day_selection_cas_preserves_journals_and_handles_interrupted_stage(admit_index):
    from redis import Redis
    from app.market_data.live_market import RedisLiveStore
    from app.market_data.observation_stream import ObservationEnvelope, ObservationStream

    port = os.environ.get("GUIYI_TEST_REDIS_PORT")
    if not port:
        pytest.skip("requires dedicated test Redis")
    assert int(port) >= 1024 and int(port) != 6379
    before = {"rb": "RB2701"} if admit_index else SUBSCRIPTIONS
    after = {**before, "ic": "IC2612", "im": "IM2612"} if admit_index else {"rb": "RB2701"}
    original = json.dumps(before)
    active_key = RedisLiveStore._subscription_key(DAY)
    retained_key = cutover._retained_subscription_key(DAY)
    with Redis(host="127.0.0.1", port=int(port)) as client:
        assert client.dbsize() == 0
        source = ObservationStream(client, kind="source")
        completed = ObservationStream(client, kind="completed")
        cursor = source.cursor_key("live", DAY)
        registration = source.registration_key("live")
        journal_keys = (source.key(DAY), source.identity_key(DAY),
                        completed.key(DAY), completed.identity_key(DAY), cursor, registration)
        try:
            for stream in (source, completed):
                data = {"contract": "RB2701"}
                if stream is source:
                    data["subscription_snapshot"] = before
                event = ObservationEnvelope("original", DAY, NOW, "live:bar:rb:1m", data, True,
                    raw_received_at=NOW, confirmed_at=NOW if stream is completed else None,
                    source_generation="rqdata-tick:" + "a" * 32 + ":1")
                stream.append(event)
            client.set(registration, DAY.isoformat())
            client.set(cursor, source.tail(DAY))
            client.set(active_key, original, ex=60)
            before = [client.dump(key) for key in journal_keys]
            deadline = client.pexpiretime(active_key)
            proof, raw, staged = cutover._same_day_tick_proof(client, DAY, after, admit_index=admit_index)
            assert raw == original and staged is False

            client.set(cursor, "0-0")
            with pytest.raises(CohortError, match="MARKET_SOURCE_OLD_BACKLOG"):
                cutover._commit_same_day_selection(client, DAY, after, proof, may_exist=False, admit_index=admit_index)
            assert client.get(active_key) == original.encode() and not client.exists(retained_key)
            client.set(cursor, source.tail(DAY))

            cutover._commit_same_day_selection(client, DAY, after, proof, may_exist=False, admit_index=admit_index)
            assert client.get(retained_key) == original.encode()
            assert RedisLiveStore(client).subscriptions(DAY) == after
            assert client.pexpiretime(active_key) == deadline
            assert [client.dump(key) for key in journal_keys] == before
            assert cutover._same_day_tick_proof(client, DAY, after, admit_index=admit_index) == (proof, original, True)
            cutover._commit_same_day_selection(client, DAY, after, proof, may_exist=True, admit_index=admit_index)
            with pytest.raises(CohortError, match="MARKET_SCOPE_CUTOVER_JOURNAL_UNPROVEN"):
                cutover._commit_same_day_selection(client, DAY, after, proof, may_exist=False, admit_index=admit_index)
            assert [client.dump(key) for key in journal_keys] == before
        finally:
            client.delete(*journal_keys, active_key, retained_key)


@pytest.mark.parametrize("failure", [None, "prefix_digest", "old_scope_after_cutover", "missing_receipt", "missing_switch", "wrong_switch_prefix"])
@pytest.mark.parametrize("admit_index", [False, True])
def test_cohort_checks_certified_old_scope_and_new_scope_in_retained_day(tmp_path, monkeypatch, failure, admit_index):
    from datetime import timedelta
    from hashlib import sha256

    from redis import Redis

    from app.market_data.live_market import RedisLiveStore
    from app.market_data.market_foundation_scope import _FORMAL_INITIAL_DAY
    from app.market_data.observation_stream import ObservationEnvelope, ObservationStream
    from app.reference_trading.recovery_campaign import digest
    from app.runtime_tick_cohort import journal_frontier

    port = os.environ.get("GUIYI_TEST_REDIS_PORT")
    if not port:
        pytest.skip("requires dedicated test Redis")
    assert 1024 <= int(port) <= 65535 and port != "6379"
    next_day = DAY + timedelta(days=1)
    from app.market_data.operational_universe import load_active_products

    before = ({product: product.upper()+"2701" for product in load_active_products()
               if product not in {"ic", "im"}} if admit_index else SUBSCRIPTIONS)
    after = {**before, "ic": "IC2612", "im": "IM2612"} if admit_index else {"rb": "RB2701"}
    successor = {**after, "rb": "RB2705"}
    old_product = "rb" if admit_index else "rs"
    new_product = "ic" if admit_index else "rb"
    initial = DAY - timedelta(days=3) if admit_index else DAY
    monkeypatch.setattr(cutover, "redis_instance", lambda _: "1" * 64)
    with Redis(host="127.0.0.1", port=int(port)) as client:
        assert client.dbsize() == 0

        def append(kind, owner, day, name, mapping, product):
            stream = ObservationStream(client, kind=kind)
            payload = {"contract": mapping[product]}
            if kind == "source":
                payload["subscription_snapshot"] = mapping
            at = NOW + (day - DAY)
            identifier = stream.append(ObservationEnvelope(
                name, day, at, f"live:bar:{product}:1m", payload, True,
                raw_received_at=at, confirmed_at=at if kind == "completed" else None,
                source_generation="rqdata-tick:" + "a" * 32 + ":1",
            ))
            if owner is not None:
                client.set(stream.registration_key(owner), day.isoformat())
                client.set(stream.cursor_key(owner, day), identifier)

        try:
            if admit_index:
                append("source", "live", initial, "prior-source", before, "rb")
                append("completed", None, initial, "prior-completed", before, "rb")
                ObservationStream(client, kind="source").initialize_new_day("live", DAY)
            append("source", "live", DAY, "retired-source", before, old_product)
            append("completed", None, DAY, "retired-completed", before, old_product)
            originals, _ = cutover._tick_journals(client, DAY, before)
            raw = json.dumps(before)
            client.set(cutover._retained_subscription_key(DAY), raw)
            if failure == "prefix_digest":
                originals["source"][DAY.isoformat()]["sha256"] = "0" * 64
            client.set(_FORMAL_INITIAL_DAY, initial.isoformat())
            frozen = {"quiet_window": True, "prior_subscription_json": raw,
                      "initial_day": initial.isoformat(), "redis_instance": "1" * 64,
                      "selection_sha256": sha256(raw.encode()).hexdigest(), "streams": originals}
            plan = {"kind": cutover._KIND, "day": DAY.isoformat(), "target_instance": frozen["redis_instance"],
                    "authority": {"subscriptions": after, "retained_tick": frozen}}
            if admit_index:
                plan["authority"]["scope_change"] = cutover.INDEX_ADMISSION
                plan["new"] = {"services": {"market-feed": {"generation": 130}}}
            plan["plan_sha256"] = digest(plan)
            if failure != "missing_receipt":
                folder = tmp_path / "market-direct-start-attempts" / plan["plan_sha256"]
                folder.mkdir(mode=0o700, parents=True)
                path = folder / "plan.json"
                path.write_text(json.dumps(plan))
                path.chmod(0o600)
                if admit_index and failure != "missing_switch":
                    verification = {"plan_sha256": plan["plan_sha256"],
                                    "generation": 131 if failure == "wrong_switch_prefix" else 130}
                    verified_path = folder / "scope-verified.json"
                    verified_path.write_text(json.dumps(verification))
                    verified_path.chmod(0o600)
            if not admit_index and failure != "missing_switch":
                anchored_streams = json.loads(json.dumps(originals))
                if failure == "wrong_switch_prefix":
                    anchored_streams["completed"][DAY.isoformat()]["sha256"] = "0" * 64
                switched = {"kind": cutover.TICK_COHORT_KIND,
                            "window": {"day": DAY.isoformat(), "subscriptions": after},
                            "tick": {"frontier": {"initial_day": DAY.isoformat(), "journals": {
                                "prior_selection_sha256": frozen["selection_sha256"], "streams": anchored_streams,
                            }}}}
                switched["plan_sha256"] = digest(switched)
                folder = tmp_path / "cohort-attempts" / switched["plan_sha256"]
                folder.mkdir(mode=0o700, parents=True)
                state = {"plan_sha256": switched["plan_sha256"], "phase": "switched",
                         "effects": {"verified": {"frontier_preserved": True, "continuous_identity": "matched"}}}
                for name, document in (("plan.json", switched), ("state.json", state)):
                    path = folder / name
                    path.write_text(json.dumps(document))
                    path.chmod(0o600)
            suffix_product = "rb" if failure == "old_scope_after_cutover" else new_product
            suffix = before if failure == "old_scope_after_cutover" else after
            append("source", "live", DAY, "same-day-source", suffix, suffix_product)
            append("completed", None, DAY, "same-day-completed", after, new_product)
            if admit_index:
                # The earlier source can expire before its completed stream.
                # Only the previously sealed completed bytes can then pass.
                source = ObservationStream(client, kind="source")
                client.delete(source.key(initial), source.identity_key(initial), source.cursor_key("live", initial))
                if failure in {"prefix_digest", "old_scope_after_cutover"}:
                    with pytest.raises(CohortError, match="MARKET_(SCOPE_CUTOVER_JOURNAL|SOURCE_FROZEN_PREFIX)_UNPROVEN"):
                        cutover._verify_bound_index_prefix(client, DAY, plan)
                else:
                    # Resume can verify a legal suffix before the durable
                    # scope-verification receipt has been written.
                    cutover._verify_bound_index_prefix(client, DAY, plan)
                    cursor = source.cursor_key("live", DAY)
                    client.set(cursor, "9999999999999-0")
                    with pytest.raises(ValueError, match="OBSERVATION_CURSOR_EXPIRED"):
                        cutover._verify_bound_index_prefix(client, DAY, plan)
                    client.set(cursor, "0-0")
                    with pytest.raises(CohortError, match="MARKET_SCOPE_CUTOVER_JOURNAL_UNPROVEN"):
                        cutover._verify_bound_index_prefix(client, DAY, plan)
                    client.set(cursor, source.tail(DAY))
            ObservationStream(client, kind="source").initialize_new_day("live", next_day)
            append("source", "live", next_day, "next-source", successor, "rb")
            append("completed", None, next_day, "next-completed", successor, "rb")
            client.set(RedisLiveStore._subscription_key(next_day), json.dumps(successor))
            state = {key: client.dump(key) for key in client.scan_iter()}
            if failure:
                with pytest.raises(CohortError, match="MARKET_(SCOPE_CUTOVER_JOURNAL|SOURCE_FROZEN_PREFIX)_UNPROVEN"):
                    journal_frontier(client, next_day, successor, runtime_dir=tmp_path)
            else:
                proof = journal_frontier(client, next_day, successor, runtime_dir=tmp_path)
                assert proof["retirement_plan_sha256"] == plan["plan_sha256"]
                assert proof["retirement_anchor_sha256"] == (plan if admit_index else switched)["plan_sha256"]
                assert proof["prior_selection_sha256"] == frozen["selection_sha256"]
                for stream in proof["streams"].values():
                    assert stream[DAY.isoformat()]["count"] == 2
                    assert stream[next_day.isoformat()]["count"] == 1
            assert {key: client.dump(key) for key in client.scan_iter()} == state
        finally:
            keys = list(client.scan_iter())
            if keys:
                client.delete(*keys)
