from datetime import UTC, datetime, timedelta

from app.market_data.live_market import live_bar_channel
from app.market_data.observation_stream import ObservationEnvelope, ObservationStream, completed_observation_id
from app.market_data.window_progress import contract_window_progress
from tests.data_foundation.test_observation_stream import isolated_redis  # noqa: F401


def test_window_progress_verifies_completion_and_cursor_independently(isolated_redis, monkeypatch):  # noqa: F811
    from app.market_data import window_progress

    end = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=1)
    day = end.date()
    channel = live_bar_channel("rb", "1m")
    payload = {"contract": "RB2701", "bar_end": end.isoformat(), "trading_day": day.isoformat()}
    source = ObservationStream(isolated_redis, kind="source")
    completed = ObservationStream(isolated_redis, kind="completed")
    assert source.append(ObservationEnvelope("proof", day, end, channel, payload, False,
                                             raw_received_at=end, source_generation="rqdata-tick:" + "a" * 32 + ":1"))
    completed.initialize("reference", day, cursor="0-0")
    identifier = completed.append(ObservationEnvelope(
        completed_observation_id(day, "RB2701", "1m", end), day, end, channel, payload, True,
        raw_received_at=end, confirmed_at=end + timedelta(seconds=2),
    ))
    monkeypatch.setattr(window_progress.Redis, "from_url", lambda *_args, **_kwargs: isolated_redis)
    monkeypatch.setattr(window_progress, "formal_archive_root", lambda: None)
    monkeypatch.setattr(window_progress, "retained_cleanup_receipt", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(window_progress, "load_operational_products", lambda: ("rb",))
    coverage = dict(trading_day=day, symbol="rb", contract="RB2701", partition_available=False, verified=[])

    result = contract_window_progress(coverage, endpoint=end, now=datetime.now(UTC))
    assert result["completed"]["status"] == "verified"
    assert result["received"]["status"] == "verified"
    assert result["archive"]["status"] == "unknown"
    assert result["canonical"]["status"] == "unknown"
    assert result["consumers"] == [{"consumer": "reference", "status": "behind"}]
    completed.ack("reference", day, expected_cursor="0-0", next_id=identifier)
    assert contract_window_progress(coverage, endpoint=end, now=datetime.now(UTC))["consumers"] == [
        {"consumer": "reference", "status": "reached"},
    ]
