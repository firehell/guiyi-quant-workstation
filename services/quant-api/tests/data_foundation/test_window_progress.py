from datetime import UTC, datetime, timedelta
from socket import socket

import pytest
from redis import Redis
from sqlalchemy.engine import URL

from app.market_data.market_foundation_scope import MINUTE_SOURCE_POLICY, formal_minute_fingerprint

from app.market_data.live_market import live_bar_channel
from app.market_data.observation_stream import ObservationEnvelope, ObservationStream, completed_observation_id
from app.market_data.window_progress import contract_window_progress
from tests.data_foundation.test_observation_stream import isolated_redis  # noqa: F401


@pytest.fixture
def formal_window(isolated_redis, tmp_path, monkeypatch):  # noqa: F811
    from app.market_data import window_progress

    port = isolated_redis.connection_pool.connection_kwargs["port"]
    url = f"redis://127.0.0.1:{port}/0"
    database = URL.create("postgresql+psycopg", host="127.0.0.1", port=55623, database="guiyi_quant")
    canonical = tmp_path.resolve()
    monkeypatch.setattr(window_progress, "REDIS_URL", url)
    monkeypatch.setattr(window_progress, "formal_archive_root", lambda: None)
    monkeypatch.setattr(window_progress, "retained_cleanup_receipt", lambda *_args, **_kwargs: None)
    with Redis.from_url(url, decode_responses=True) as redis:
        assert redis.dbsize() == 0
        redis.set("live:market-foundation:formal-binding", formal_minute_fingerprint(redis, database, canonical))
        redis.set("live:market-foundation:source", MINUTE_SOURCE_POLICY)
        try:
            yield redis, database, canonical
        finally:
            redis.flushdb()


def test_window_progress_verifies_completion_and_cursor_independently(formal_window):
    redis, database, canonical = formal_window
    end = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=1)
    day = end.date()
    channel = live_bar_channel("rb", "1m")
    payload = {"contract": "RB2701", "bar_end": end.isoformat(), "trading_day": day.isoformat(),
               "market_source": MINUTE_SOURCE_POLICY}
    source = ObservationStream(redis, kind="source")
    completed = ObservationStream(redis, kind="completed")
    source_generation = "rqdata-minute:" + "a" * 32 + ":1"
    source.append(ObservationEnvelope("retired", day, end, channel, payload, False,
                                      raw_received_at=end, source_generation="rqdata-tick:" + "a" * 32 + ":1"))
    coverage = dict(trading_day=day, symbol="rb", contract="RB2701", partition_available=False, verified=[])

    def read(observed_database=database):
        return contract_window_progress(
            coverage, endpoint=end, now=datetime.now(UTC), database=observed_database, canonical_root=canonical,
        )

    assert read()["source"]["status"] == "unknown"
    assert source.append(ObservationEnvelope("proof", day, end, channel, payload, False,
                                             raw_received_at=end, source_generation=source_generation))
    completed.initialize("diagnostic-reader", day, cursor="0-0")
    identifier = completed.append(ObservationEnvelope(
        completed_observation_id(day, "RB2701", "1m", end), day, end, channel, payload, True,
        raw_received_at=end, confirmed_at=end + timedelta(seconds=2), source_generation=source_generation,
    ))
    rejected = read(database.set(database="other"))
    assert rejected["completed"]["reason"] == "MARKET_FORMAL_BINDING_UNPROVEN"
    assert rejected["consumers"] is None

    result = read()
    assert result["completed"]["status"] == "verified"
    assert result["received"]["status"] == "verified"
    assert result["archive"]["status"] == "unknown"
    assert result["canonical"]["status"] == "unknown"
    assert result["consumers"] == [{"consumer": "diagnostic-reader", "status": "behind"}]
    completed.ack("diagnostic-reader", day, expected_cursor="0-0", next_id=identifier)
    assert read()["consumers"] == [{"consumer": "diagnostic-reader", "status": "reached"}]


def test_window_progress_reports_unreachable_journal_without_attributing_provider(monkeypatch, tmp_path):
    from app.market_data import window_progress

    endpoint = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=1)
    coverage = dict(trading_day=endpoint.date(), symbol="ag", contract="AG2702",
                    partition_available=True, verified=[endpoint])
    monkeypatch.setattr(window_progress, "formal_archive_root", lambda: None)
    monkeypatch.setattr(
        window_progress, "retained_cleanup_receipt",
        lambda *_args, **_kwargs: {"canonical_readback": {"ag": "revision"}, "cleanup_checked_at": endpoint},
    )
    with socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        monkeypatch.setattr(window_progress, "REDIS_URL", f"redis://127.0.0.1:{reserved.getsockname()[1]}/0")
        database = URL.create("postgresql+psycopg", host="127.0.0.1", database="guiyi_quant")
        result = contract_window_progress(coverage, endpoint=endpoint, now=datetime.now(UTC),
                                          database=database, canonical_root=tmp_path.resolve())

    for stage in ("source", "received", "completed"):
        assert result[stage] == {"status": "unknown", "at": None, "reason": "OBSERVATION_JOURNAL_UNREACHABLE"}
    assert result["consumers"] is None
    assert result["canonical"]["status"] == "verified"
    assert result["archive"] == {"status": "scope_verified", "at": endpoint, "reason": None}
