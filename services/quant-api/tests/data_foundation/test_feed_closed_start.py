from dataclasses import replace
from datetime import timedelta

import pytest
from app.market_data.aggregation import SessionWindow
from app.market_data.live_market import RedisLiveStore
from app.market_data.market_feed import MarketFeedService, FeedLiveStore
from app.market_data.market_phase import MarketPhase, ProductMarketPhase
from app.market_data.observation_stream import ObservationStream
from tests.data_foundation import test_observation_stream as stream_tests
from tests.data_foundation.test_live_market import FakeDominants, FakePhases, _bar
from tests.data_foundation.test_observation_restore import fixture


@pytest.fixture
def isolated_redis():
    yield from stream_tests.isolated_redis.__wrapped__()


def build(redis, day, *, current_day=None):
    products = ("rb", "jm")
    mapping = {"rb": "RB2505", "jm": "JM2505"}
    window = SessionWindow(
        _bar(1).bar_end + timedelta(days=1),
        _bar(1).bar_end + timedelta(days=1, hours=1),
    )

    def provider():
        raise AssertionError("CLOSED_MUST_NOT_CONNECT_PROVIDER")

    return MarketFeedService(
        source_stream=ObservationStream(redis, kind="source"),
        provider_factory=provider,
        dominant_source=FakeDominants({(p, day): mapping[p] for p in products}),
        phase_resolver=FakePhases(
            {
                p: ProductMarketPhase(
                    p, MarketPhase.CLOSED, current_day, None, window.start
                )
                for p in products
            }
        ),
        coverage_sessions=lambda *_: (window,),
        store=FeedLiveStore(redis),
        operational_products=products,
        authoritative_dominants=True,
    )


def test_closed_start_snapshot_precedes_normal_new_day_and_connects_no_provider(
    isolated_redis,
):
    old = _bar(1).trading_day
    new = old + timedelta(days=1)
    source = ObservationStream(isolated_redis, kind="source")
    completed = ObservationStream(isolated_redis, kind="completed")
    source.initialize("live", old, cursor="0-0")
    completed.initialize("audit", old, cursor="0-0")
    completed.initialize("reference", old, cursor="0-0")
    feed = build(isolated_redis, new, current_day=new)
    prepare = source.prepare_registered_day

    def check_order(day):
        assert RedisLiveStore(isolated_redis).subscriptions(day) == {
            "rb": "RB2505",
            "jm": "JM2505",
        }
        prepare(day)

    source = feed.source_stream
    source.prepare_registered_day = check_order
    assert feed.poll(_bar(1).bar_end + timedelta(days=1)) is None
    assert feed._trading_day == new and feed._contracts == {
        "rb": "RB2505",
        "jm": "JM2505",
    }
    assert feed._provider is None
    for stream, consumer in (
        (source, "live"),
        (completed, "audit"),
        (completed, "reference"),
    ):
        assert stream.registered_day(consumer) == new
        assert stream.cursor(consumer, new) == "0-0"
        assert stream.tail(new) == "0-0"
    assert not isolated_redis.exists(source.key(new))
    assert not isolated_redis.exists(completed.key(new))


def test_unconsumed_previous_prefix_blocks_snapshot_and_new_day(isolated_redis):
    base, _, _, source, completed, _ = fixture(isolated_redis)
    new = base.trading_day + timedelta(days=1)
    before = source.cursor("live", base.trading_day)
    feed = build(isolated_redis, new, current_day=new)
    assert (
        feed.poll(base.bar_end + timedelta(days=1))
        == "OBSERVATION_DAY_BASELINE_UNPROVEN"
    )
    assert source.cursor("live", base.trading_day) == before
    assert source.registered_day("live") == base.trading_day
    assert completed.registered_day("audit") == base.trading_day
    assert RedisLiveStore(isolated_redis).subscriptions(new) is None


def test_closed_nontrading_day_never_infers_future_day(isolated_redis):
    old = _bar(1).trading_day
    source = ObservationStream(isolated_redis, kind="source")
    source.initialize("live", old, cursor="0-0")
    new = old + timedelta(days=1)
    feed = build(isolated_redis, new, current_day=None)
    assert feed.poll(_bar(1).bar_end + timedelta(days=1)) == 'OBSERVATION_CLEANUP_UNPROVEN'
    assert feed._available is False
    assert source.registered_day("live") == old
    assert RedisLiveStore(isolated_redis).subscriptions(new) is None


def initialize_previous(redis):
    old = _bar(1).trading_day
    source = ObservationStream(redis, kind="source")
    completed = ObservationStream(redis, kind="completed")
    source.initialize("live", old, cursor="0-0")
    completed.initialize("audit", old, cursor="0-0")
    completed.initialize("reference", old, cursor="0-0")
    return source, completed, old + timedelta(days=1)


def test_existing_different_snapshot_never_overwritten_or_registers(isolated_redis):
    source, completed, new = initialize_previous(isolated_redis)
    store = RedisLiveStore(isolated_redis)
    store.set_subscriptions(new, {"rb": "RB2501", "jm": "JM2501"})
    prior = isolated_redis.dump(store._subscription_key(new))
    assert (
        build(isolated_redis, new, current_day=new).poll(
            _bar(1).bar_end + timedelta(days=1)
        )
        == "OBSERVATION_SUBSCRIPTION_CONFLICT"
    )
    assert isolated_redis.dump(store._subscription_key(new)) == prior
    assert source.registered_day("live") == new - timedelta(days=1)
    assert completed.registered_day("reference") == new - timedelta(days=1)


def test_missing_formal_session_never_creates_subscription_or_registers(isolated_redis):
    source, _, new = initialize_previous(isolated_redis)
    feed = build(isolated_redis, new, current_day=new)
    feed._coverage_session_source = lambda *_: ()
    assert (
        feed.poll(_bar(1).bar_end + timedelta(days=1))
        == "LIVE_RANK1_CATALOG_UNAVAILABLE"
    )
    assert RedisLiveStore(isolated_redis).subscriptions(new) is None
    assert source.registered_day("live") == new - timedelta(days=1)


def test_tick_preopening_requires_same_frozen_authority_and_bounded_window(isolated_redis):
    day = _bar(1).trading_day
    feed = build(isolated_redis, day, current_day=day)
    feed._tick_source = True
    feed._formal_tick_binding = 'test-binding'
    feed._trading_day = day
    feed._contracts = {'rb': 'RB2505', 'jm': 'JM2505'}
    feed.source_stream.initialize('live', day, cursor='0-0')
    feed._store.set_subscriptions(day, feed._contracts)
    opening = _bar(1).bar_end
    window = SessionWindow(opening, opening + timedelta(hours=1))
    feed._coverage_session_source = lambda *_: (window,)
    feed._phase_resolver.resolve = lambda symbol, at: ProductMarketPhase(
        symbol, MarketPhase.TRADING, day if symbol == 'rb' else day + timedelta(days=1), window, None,
    )
    phases = {symbol: ProductMarketPhase(symbol, MarketPhase.CLOSED, None, None, opening)
              for symbol in feed._contracts}
    assert feed._current_day_opening_channels(opening - timedelta(seconds=31), phases) == set()
    assert feed._current_day_opening_channels(opening - timedelta(seconds=30), phases) == {'bar_RB2505'}
    mixed = {**phases, 'jm': replace(phases['jm'], phase=MarketPhase.TRADING)}
    assert feed._current_day_opening_channels(opening - timedelta(seconds=30), mixed) == set()
    feed._store.set_subscriptions(day, {'rb': 'RB2501', 'jm': 'JM2505'})
    assert feed._current_day_opening_channels(opening - timedelta(seconds=30), phases) == set()


def test_tick_feed_keeps_existing_subscription_through_same_day_break(isolated_redis):
    day = _bar(1).trading_day
    feed = build(isolated_redis, day, current_day=day)
    feed._tick_source = True
    feed._formal_tick_binding = "test-binding"
    feed._trading_day = day
    feed._contracts = {"rb": "RB2505", "jm": "JM2505"}
    feed._channels = {"bar_RB2505", "bar_JM2505"}
    feed.source_stream.initialize("live", day, cursor="0-0")
    feed._store.set_subscriptions(day, feed._contracts)
    now = _bar(1).bar_end
    feed._phase_resolver = FakePhases({
        "rb": ProductMarketPhase("rb", MarketPhase.BREAK, day, None, now + timedelta(minutes=15)),
        "jm": ProductMarketPhase("jm", MarketPhase.CLOSED, day, None, now + timedelta(hours=8)),
    })
    assert feed._current_day_opening_channels(now, feed._phases(now)) == {"bar_RB2505"}
    feed._store.set_subscriptions(day, {"rb": "RB2501", "jm": "JM2505"})
    assert feed._current_day_opening_channels(now, feed._phases(now)) == set()


@pytest.mark.parametrize("kind", ("stream", "identity", "cursor"))
def test_orphan_target_partition_never_receives_new_authority(isolated_redis, kind):
    source, _, new = initialize_previous(isolated_redis)
    if kind == "stream":
        isolated_redis.xadd(source.key(new), {"envelope": "unowned"})
    elif kind == "identity":
        isolated_redis.hset(source.identity_key(new), "unowned", "prior")
    else:
        isolated_redis.set(source.cursor_key("live", new), "0-0")
    assert (
        build(isolated_redis, new, current_day=new).poll(
            _bar(1).bar_end + timedelta(days=1)
        )
        == "OBSERVATION_DAY_BASELINE_UNPROVEN"
    )
    assert RedisLiveStore(isolated_redis).subscriptions(new) is None
    assert source.registered_day("live") == new - timedelta(days=1)


def test_feed_restart_does_not_recreate_cleaned_same_day_snapshot(isolated_redis):
    day = _bar(1).trading_day
    source = ObservationStream(isolated_redis, kind='source')
    source.initialize('live', day, cursor='0-0')
    completed = ObservationStream(isolated_redis, kind='completed')
    completed.initialize('audit', day, cursor='0-0')
    completed.initialize('reference', day, cursor='0-0')
    service = build(isolated_redis, day, current_day=day)
    now = _bar(1).bar_end + timedelta(hours=3)
    service.closed_cleanup_evidence = lambda *_: dict(trading_day=day.isoformat(), cleanup_verified=True,
        cleanup_checked_at=now.isoformat(), evidence_kind='retained')
    assert service.poll(now) is None
    assert service.closed_cleaned_proof['status'] == 'CLOSED_CLEANED'
    assert RedisLiveStore(isolated_redis).subscriptions(day) is None
    assert service._provider is None
    assert source.cursor('live', day) == source.tail(day) == '0-0'
    # Only a newly proven Session day permits the feed's existing initialization.
    new_day = day + timedelta(days=1)
    for symbol in service._products:
        service._phase_resolver.phases[symbol] = replace(service._phase_resolver.phases[symbol], trading_day=new_day)
        service._dominant_source.mapping[(symbol, new_day)] = 'RB2505' if symbol == 'rb' else 'JM2505'
    assert service.poll(now + timedelta(seconds=1)) is None
    assert service.closed_cleaned_proof is None
    assert source.registered_day('live') == completed.registered_day('audit') == new_day
    assert RedisLiveStore(isolated_redis).subscriptions(new_day) == {'rb': 'RB2505', 'jm': 'JM2505'}
    assert RedisLiveStore(isolated_redis).subscriptions(day) is None
    assert service._provider is None


def test_unproven_closed_feed_does_not_rebuild_registered_day(isolated_redis):
    day = _bar(1).trading_day
    source = ObservationStream(isolated_redis, kind='source')
    source.initialize('live', day, cursor='0-0')
    completed = ObservationStream(isolated_redis, kind='completed')
    completed.initialize('audit', day, cursor='0-0')
    completed.initialize('reference', day, cursor='0-0')
    service = build(isolated_redis, day, current_day=day)
    assert service.poll(_bar(1).bar_end + timedelta(hours=3)) == 'OBSERVATION_CLEANUP_UNPROVEN'
    assert RedisLiveStore(isolated_redis).subscriptions(day) is None
    assert service._provider is None


@pytest.mark.parametrize("case", ["valid", "old_backlog", "rank1_changed", "session_changed"])
def test_next_night_preopen_captures_the_first_completed_minute(isolated_redis, monkeypatch, caplog, case):
    from datetime import UTC, date, datetime
    from app.market_data.live_market import LIVE_FINALIZATION_DELAY
    from app.market_data.market_feed import DurableLiveMarketService, StreamLiveProvider
    from app.market_data.tick_feed import TickMarketDataProvider, TickPreviewStore

    old, new = date(2026, 12, 2), date(2026, 12, 3)
    start = datetime(2026, 12, 2, 13, tzinfo=UTC)  # 21:00 Beijing
    window = SessionWindow(start, start + timedelta(hours=2))
    source = ObservationStream(isolated_redis, kind='source')
    completed = ObservationStream(isolated_redis, kind='completed')
    source.initialize('live', old, cursor='0-0')
    completed.initialize('audit', old, cursor='0-0')
    if case == "old_backlog":
        completed.append(stream_tests.ObservationEnvelope(
            'unread', old, start - timedelta(hours=8), 'live:bar:rb:1m', {}, True,
        ))
    def cleanup(day, _now):
        return {'trading_day': old.isoformat(), 'cleanup_verified': True} if day == old else None

    class Phases:
        def resolve(self, symbol, at):
            if at < start:
                return ProductMarketPhase(symbol, MarketPhase.CLOSED, old, None, start)
            return ProductMarketPhase(symbol, MarketPhase.TRADING, new, window, None)

        def completed_observation_trading_day(self, symbol, at):
            return self.resolve(symbol, at).trading_day

    class SocketFixture:
        active = False

        def subscribe(self, channels):
            assert now < start and channels == ['tick_RB2705']

        def listen(self, *, handler):
            assert now < start
            self.handler = handler
            self.active = True
            return self

        def is_alive(self):
            return self.active

        def close(self):
            self.active = False

    socket = SocketFixture()
    authority = dict(dominant_source=FakeDominants({('rb', new): 'RB2705'}),
                     phase_resolver=Phases(), coverage_sessions=lambda *_: (window,),
                     operational_products=('rb',), authoritative_dominants=True)
    monkeypatch.setattr('app.market_data.market_feed.formal_tick_initial_day', lambda _: old)
    feed = MarketFeedService(
        source_stream=source, tick_source=True, formal_tick_binding='test-binding',
        provider_factory=lambda: TickMarketDataProvider(socket, connection_identity=lambda: socket,
            preview=TickPreviewStore(), clock=lambda: now),
        store=FeedLiveStore(isolated_redis), closed_cleanup_evidence=cleanup,
        clock=lambda: now, **authority,
    )
    now = start - timedelta(seconds=31)
    feed.poll(now)
    assert not socket.active
    now += timedelta(seconds=1)
    with caplog.at_level('INFO'):
        feed.poll(now)
    assert source.registered_day('live') == old
    assert completed.registered_day('audit') == old
    assert source.tail(new) == completed.tail(new) == '0-0'
    assert RedisLiveStore(isolated_redis).subscriptions(new) is None
    assert socket.active is (case != "old_backlog")
    if case == "old_backlog":
        return
    assert any(record.msg == 'TICK_PREOPEN_LISTENING' for record in caplog.records)
    assert not feed.quiescent(now)
    heartbeat = feed._store.feed_heartbeat()
    assert heartbeat['input_pending_count'] is None and heartbeat['closed_cleaned'] is None

    if case in ("rank1_changed", "session_changed"):
        now = start
        if case == "rank1_changed":
            authority['dominant_source'].mapping[('rb', new)] = 'RB2709'
        else:
            window = SessionWindow(start - timedelta(minutes=1), window.end)
        assert feed.poll(now) in ('LIVE_RANK1_CATALOG_CONFLICT', 'LIVE_SESSION_AUTHORITY_CHANGED')
        assert not socket.active
        assert source.registered_day('live') == old
        assert source.tail(new) == '0-0'
        assert RedisLiveStore(isolated_redis).subscriptions(new) is None
        return

    # The zero cumulative Tick reaches the already running listener before the
    # first in-session poll. Subsequent Ticks prove the first minute's volume.
    for second, volume in ((0, 0), (2, 4), (60, 5)):
        now = start + timedelta(seconds=second, milliseconds=100)
        socket.handler({'action': 'feed', 'channel': 'tick_RB2705', 'order_book_id': 'RB2705',
                        'datetime': start + timedelta(seconds=second), 'last': 100, 'volume': volume,
                        'trading_date': 20261203})
        with caplog.at_level('INFO'):
            assert feed.poll(now) is None
    assert source.registered_day('live') == new
    event, = source.read('live', new)
    assert event.source_generation
    assert datetime.fromisoformat(event.data['bar_end']) == start + timedelta(minutes=1)
    assert any(record.msg == 'TICK_SESSION_FIRST_OBSERVATION' and record.diagnostic_fields['baseline'] == 'proved'
               for record in caplog.records)
    live = DurableLiveMarketService(source_provider=StreamLiveProvider(source, require_tick=True),
        formal_tick_binding='test-binding', store=RedisLiveStore(isolated_redis),
        closed_cleanup_evidence=cleanup, **authority)
    first_minute = start + timedelta(minutes=1)
    assert live.poll(first_minute + LIVE_FINALIZATION_DELAY + timedelta(seconds=1)) is None
    bars = live._store.bars_between(new, 'rb', '1m', first_minute, first_minute)
    assert len(bars) == 1
    assert bars[0].volume == 4
    assert completed.tail(new) != '0-0'
