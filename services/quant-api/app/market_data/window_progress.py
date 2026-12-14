"""Read evidence for one minute in an existing physical-contract coverage window."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError, TimeoutError as RedisTimeoutError
from redis.retry import Retry
from sqlalchemy.engine import URL

from app.market_data.live_market import live_bar_channel
from app.market_data.market_archive import formal_archive_root, retained_cleanup_receipt
from app.market_data.market_foundation_scope import MINUTE_SOURCE_POLICY, require_formal_minute_binding
from app.market_data.observation_stream import ObservationEnvelope, ObservationStream, completed_observation_id
from app.market_data.operational_universe import load_operational_products
from app.market_data.session_clock import SHANGHAI
from app.redis_connections import REDIS_URL


def _progress(status, *, at=None, reason=None):
    return {"status": status, "at": at, "reason": reason}


def _matching(event, day, channel, contract, endpoint):
    return (
        event.channel == channel
        and event.trading_day == day
        and event.data.get("market_source") == MINUTE_SOURCE_POLICY
        and (event.source_generation or "").startswith("rqdata-minute:")
        and event.data.get("contract") == contract
        and event.data.get("trading_day") == day.isoformat()
        and datetime.fromisoformat(event.data["bar_end"]) == endpoint
    )


def _source_record(stream, day, channel, contract, endpoint, now):
    # Stream identifiers represent Redis arrival, so a bounded scan can prove
    # a match but cannot prove absence or attribute a missing provider record.
    minimum = f"{int((endpoint - timedelta(minutes=1)).timestamp() * 1000)}-0"
    upper = min(now, endpoint + timedelta(minutes=2))
    maximum = f"{int(upper.timestamp() * 1000)}-{2**64 - 1}"
    for identifier, fields in stream.redis.xrevrange(stream.key(day), max=maximum, min=minimum, count=1024):
        raw = fields.get("envelope", fields.get(b"envelope"))
        stream_id = identifier.decode() if isinstance(identifier, bytes) else identifier
        event = ObservationEnvelope.from_json(raw, stream_id=stream_id)
        if _matching(event, day, channel, contract, endpoint):
            if stream.read_original(day, event.observation_id) != event:
                raise ValueError("OBSERVATION_ORIGINAL_UNPROVEN")
            return event
    return None


def _completed_record(stream, day, channel, contract, endpoint, now):
    events = []
    for stamp in (endpoint.astimezone(SHANGHAI), endpoint.astimezone(UTC)):
        identity = completed_observation_id(day, contract, "1m", stamp)
        if stream.redis.hexists(stream.identity_key(day), identity):
            events.append(stream.read_original(day, identity))
    if not events:
        return None
    event, = events
    if not _matching(event, day, channel, contract, endpoint) or not event.confirmed_at or not (
        endpoint <= event.confirmed_at <= now
    ):
        raise ValueError("OBSERVATION_ORIGINAL_UNPROVEN")
    return event


def _consumer_state(stream, day, names, completed):
    rows = []
    target = tuple(map(int, completed.stream_id.split("-")))
    for name in names:
        try:
            cursor = stream.cursor(name, day)
        except ValueError:
            rows.append({"consumer": name, "status": "unknown"})
            continue
        rows.append({
            "consumer": name,
            "status": "reached" if tuple(map(int, cursor.split("-"))) >= target else "behind",
        })
    return rows


def contract_window_progress(
    coverage: dict, *, endpoint: datetime, now: datetime, database: URL, canonical_root: Path,
) -> dict:
    day, symbol, contract = (coverage[field] for field in ("trading_day", "symbol", "contract"))
    channel = live_bar_channel(symbol, "1m")
    output = {
        "endpoint": endpoint,
        "source": _progress("unknown", reason="SOURCE_EVIDENCE_UNAVAILABLE"),
        "received": _progress("unknown", reason="SOURCE_RECORD_UNPROVEN"),
        "completed": _progress("unknown", reason="COMPLETED_RECORD_UNPROVEN"),
        "archive": _progress("unknown", reason="ARCHIVE_SCOPE_UNPROVEN"),
        "canonical": _progress("verified", at=endpoint) if endpoint in coverage["verified"]
        else _progress("missing" if coverage["partition_available"] else "unknown",
                       reason="CANONICAL_ENDPOINT_MISSING" if coverage["partition_available"]
                       else "CANONICAL_PARTITION_UNAVAILABLE"),
        "consumers": None,
    }
    failure = (RedisError, ValueError, TypeError, KeyError, ArithmeticError)
    try:
        with Redis.from_url(REDIS_URL, socket_timeout=1, socket_connect_timeout=1, retry=Retry(NoBackoff(), 0)) as redis:
            try:
                require_formal_minute_binding(redis, database, canonical_root)
            except (RedisConnectionError, RedisTimeoutError):
                output.update({stage: _progress("unknown", reason="OBSERVATION_JOURNAL_UNREACHABLE")
                               for stage in ("source", "received", "completed")})
            except ValueError:
                return {**output, **{stage: _progress("unknown", reason="MARKET_FORMAL_BINDING_UNPROVEN")
                                     for stage in ("source", "received", "completed")}}
            else:
                source = ObservationStream(redis, kind="source")
                completed = ObservationStream(redis, kind="completed")
                try:
                    event = _source_record(source, day, channel, contract, endpoint, now)
                    if event and event.raw_received_at and event.raw_received_at <= now:
                        output["received"] = _progress("verified", at=event.raw_received_at)
                        output["source"] = _progress("verified", at=event.source_observed_at)
                except (RedisConnectionError, RedisTimeoutError):
                    output["source"] = _progress("unknown", reason="OBSERVATION_JOURNAL_UNREACHABLE")
                    output["received"] = _progress("unknown", reason="OBSERVATION_JOURNAL_UNREACHABLE")
                except failure:
                    pass
                try:
                    event = _completed_record(completed, day, channel, contract, endpoint, now)
                except (RedisConnectionError, RedisTimeoutError):
                    output["completed"] = _progress("unknown", reason="OBSERVATION_JOURNAL_UNREACHABLE")
                else:
                    if event:
                        output["completed"] = _progress("verified", at=event.confirmed_at)
                        output["consumers"] = _consumer_state(completed, day, completed.registered_consumers(), event)
    except failure:
        pass

    try:
        products = load_operational_products()
        if symbol in products:
            evidence = retained_cleanup_receipt(formal_archive_root(), day=day, products=products, now=now)
            if evidence and symbol in evidence["canonical_readback"]:
                # This is a day/scope receipt. Exact physical readability is
                # proven separately by MarketDataService's coverage result.
                output["archive"] = _progress("scope_verified", at=evidence["cleanup_checked_at"])
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return output
