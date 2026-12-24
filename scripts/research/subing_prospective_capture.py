"""Manual research retention of pre-session ownership and post-close completed originals."""
import argparse
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

from app.backtest_center.codec import digest, encode
from app.compute_runtime.owned_live import verify_minute_original, verify_minute_provenance
from app.market_data.aggregation import aggregate_from_1m, expected_intraday_ends
from app.market_data.domain import normalize_contract_for_symbol
from app.market_data.live_market import live_bar_channel
from app.market_data.observation_stream import DAILY_LIMIT, FORWARD_MAX_DELAY, ObservationEnvelope, _text
from app.subing_model.pipeline import bar
from scripts.research.subing_course_market import check
from scripts.research.subing_prospective import OUTPUT, PRODUCTS, verify

OUTPUT_DIR = OUTPUT / 'observations'
PERIODS = ('1m', '60m')
SH = ZoneInfo('Asia/Shanghai')


def _window(day, now, preopen=False):
    check(date(2027, 4, 1) <= day <= date(2027, 9, 30) and now.utcoffset() is not None
          and (date(2027, 3, 31) <= now.astimezone(SH).date() <= day if preopen
               else day <= now.astimezone(SH).date()), 'CAPTURE_WINDOW')


def schedule(market, day, now, preopen=False):
    _window(day, now, preopen)
    check(len(PRODUCTS) == len(set(PRODUCTS)) == 20, 'CAPTURE_SCOPE')
    result = {}
    for p in PRODUCTS:
        previous = market.previous_trading_day(p, day)
        old = market.main_contracts(symbol=p, since=previous, through=previous)
        check(previous < day and len(old) == 1 and old[0].trade_date == previous and old[0].symbol == p,
              'CAPTURE_PREVIOUS_OWNER')
        outgoing = normalize_contract_for_symbol(p, old[0].contract)
        owners = market.main_contracts(symbol=p, since=day, through=day)
        check(len(owners) == 1 and owners[0].trade_date == day and owners[0].symbol == p, 'CAPTURE_OWNER')
        contract = normalize_contract_for_symbol(p, owners[0].contract)
        evidence = market.historical_metadata_evidence(symbol=p, since=day, through=day)
        check(outgoing and contract and evidence['symbol'] == p and len(evidence['calendar']) == 1
              and evidence['calendar'][0][:2] == [day.isoformat(), True], 'CAPTURE_METADATA')
        windows = tuple(market.session_windows(symbol=p, trading_day=day))
        check(windows and windows[-1].end.astimezone(SH).date() == day, 'CAPTURE_SESSION')
        if preopen:
            check(previous <= now.astimezone(SH).date()
                  and now < min(w.start for w in windows), 'CAPTURE_ALREADY_OPEN')
        else:
            check(max(w.end for w in windows) + FORWARD_MAX_DELAY <= now, 'CAPTURE_NOT_CLOSED')
        result[p] = contract, windows, dict(evidence, previous_day=previous.isoformat(), previous_contract=outgoing)
    return result


def metadata_for(scope):
    return {p: dict(contract=contract, metadata_sha256=digest(facts), evidence=facts,
                    sessions=[[w.start.isoformat(), w.end.isoformat()] for w in windows])
            for p, (contract, windows, facts) in scope.items()}


def before_open(day, scope, protocol, observed):
    _window(day, observed, preopen=True)
    check(list(scope) == list(PRODUCTS) and len(scope) == 20 and observed < min(
        window.start for _, windows, _ in scope.values() for window in windows), 'CAPTURE_ALREADY_OPEN')
    return dict(schema='subing_research_preopen_v1', protocol=protocol, day=day.isoformat(),
                observed_at=observed.isoformat(), metadata=metadata_for(scope))


def collect(stream, day, scope, now, protocol):
    """No ACK or registration. Cross-check every selected wire envelope against its original index."""
    _window(day, now)
    check(stream.kind == 'completed' and list(scope) == list(PRODUCTS) and len(scope) == 20, 'CAPTURE_SCOPE')
    channels = {live_bar_channel(p, f): (p, f) for p in PRODUCTS for f in PERIODS}
    expected = {(p, f, end) for p, f in channels.values() for end in expected_intraday_ends(scope[p][1], f)}
    source = stream.redis.xrange(stream.key(day), count=DAILY_LIMIT + 1)
    check(len(source) <= DAILY_LIMIT, 'CAPTURE_OVERFLOW')
    rows, gaps, clock, bars, seen = [], [], [], {}, set()
    # An outgoing physical leg is not part of today's rank-one observation stream.
    rolls = {p: facts['previous_contract'] for p, (contract, _, facts) in scope.items()
             if facts['previous_contract'] != contract}
    for identifier, fields in source:
        uid = _text(identifier)
        raw = _text(fields.get('envelope', fields.get(b'envelope')))
        event = ObservationEnvelope.from_json(raw, stream_id=uid)
        if event.channel not in channels:
            continue
        p, f = channels[event.channel]
        contract = scope[p][0]
        end = verify_minute_provenance(event, p, contract, f, day)
        key = p, f, end
        check(key in expected and uid not in seen and event.to_json() == raw
              and stream.read_original(day, event.observation_id) == event, 'CAPTURE_ORIGINAL')
        expected.remove(key)
        seen.add(uid)
        # Redis XADD IDs are milliseconds. Preserve their lower bound, never invent end + 2s.
        arrived = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(uid.split('-')[0]))
        known = max(arrived, event.confirmed_at)
        check(arrived + timedelta(milliseconds=1) > event.confirmed_at and known <= now, 'CAPTURE_CLOCK')
        check('recovery_policy' not in event.data, 'CAPTURE_RECOVERY')
        bars[key] = bar(event.data)
        try:
            verify_minute_original(event, p, contract, f, day)
        except ValueError:
            gaps.append([event.observation_id, 'DELAYED_OR_INELIGIBLE'])
        if known > end + timedelta(seconds=2):
            clock.append(event.observation_id)
        rows.append(dict(stream_id=uid, observation_id=event.observation_id, envelope=raw,
                         first_known_not_before=known.isoformat()))
    check(stream.tail(day) == (_text(source[-1][0]) if source else '0-0'), 'CAPTURE_STREAM_CHANGED')
    for p, (contract, windows, _) in scope.items():
        if not any(k[0] == p for k in expected):
            minutes = tuple(bars[p, '1m', end] for end in expected_intraday_ends(windows, '1m'))
            for hour in aggregate_from_1m(minutes, sessions=windows, target_frequency='60m', contract=contract):
                if bars[p, '60m', hour.bar_end] != hour:
                    gaps.append([p, hour.bar_end.isoformat(), 'HOUR_MISMATCH'])
    gaps.extend([p, f, end.isoformat(), 'MISSING_ORIGINAL'] for p, f, end in sorted(expected))
    status = 'TIMING_REVIEW_REQUIRED' if clock else 'ORIGINALS_RETAINED'
    if rolls:
        status = 'ROLL_EVIDENCE_REQUIRED'
    return dict(schema='subing_research_completed_v1', protocol=protocol, day=day.isoformat(),
                stream=stream.key(day), index=stream.identity_key(day), metadata=metadata_for(scope), rows=rows,
                gaps=gaps, outgoing_legs_to_verify=rolls, after_modeled_clock=clock,
                status='INSUFFICIENT_EVIDENCE' if gaps else status)


def seal(data):
    """Content addressed, no overwrites. Incomplete evidence remains inspectable."""
    path = OUTPUT_DIR / date.fromisoformat(data['day']).isoformat() / (digest(data) + '.json')
    check(path.resolve() == path, 'CAPTURE_PATH')
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = encode(data).encode()
    with NamedTemporaryFile(dir=path.parent) as staged:
        staged.write(raw)
        staged.flush()
        os.fsync(staged.fileno())
        try:
            os.link(staged.name, path)
        except FileExistsError:
            pass
    check(path.resolve() == path and path.is_file() and path.read_bytes() == raw, 'CAPTURE_READBACK')
    return path


def link_preopen(data, day, scope, protocol):
    """Never discard closing originals if the first observation is missing or no longer matches."""
    path = OUTPUT_DIR / day.isoformat() / 'preopen.json'
    check(path.resolve() == path, 'CAPTURE_PATH')
    if path.exists():
        try:
            first = json.loads(path.read_bytes())
            expected = before_open(day, scope, protocol, datetime.fromisoformat(first['observed_at']))
            original = path.parent / (digest(first) + '.json')
            if (first == expected and original.resolve() == original and original.is_file()
                    and original.samefile(path)):
                data['preopen_sha256'] = digest(first)
                return
        except (KeyError, TypeError, ValueError):
            pass  # Preserve the post-close records with PREOPEN_UNPROVEN.
    data['gaps'].append([day.isoformat(), 'PREOPEN_UNPROVEN'])
    data['status'] = 'INSUFFICIENT_EVIDENCE'


def capture(day, preopen=False):
    now = datetime.now(UTC)
    _window(day, now, preopen)
    protocol = verify()
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import MarketCatalog
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.subing_portfolio_worker import completed_stream, settings_and_redis

    settings, client = settings_and_redis()
    with closing(client):
        db = normalize_database_url(settings['DATABASE_URL'])
        root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
        engine = create_engine(db, connect_args={'connect_timeout': 5})
        try:
            with Session(engine, autoflush=False) as session, readonly_transaction(session, timeout_seconds=30):
                market = MarketDataService(MarketCatalog(session, root), CanonicalMonthlyStore(root))
                scope = schedule(market, day, now, preopen)
                if preopen:
                    observed = session.scalar(text('SELECT clock_timestamp()'))
        finally:
            engine.dispose()
        if preopen:
            data = before_open(day, scope, protocol, observed)
            check(now <= observed <= datetime.now(UTC) and verify() == protocol, 'CAPTURE_TIME')
            path = OUTPUT_DIR / day.isoformat() / 'preopen.json'
            check(path.resolve() == path, 'CAPTURE_PATH')
            if not path.exists():
                os.link(seal(data), path)
            audit = dict(gaps=[])
            link_preopen(audit, day, scope, protocol)
            check(not audit['gaps'], 'CAPTURE_PREOPEN_DRIFT')
            return dict(status='PREOPEN_RETAINED', path=str(path), issues=0, timing_review=0)
        stream = completed_stream(settings, client, db)
        data = collect(stream, day, scope, now, protocol)
        link_preopen(data, day, scope, protocol)
    check(verify() == protocol, 'CAPTURE_DRIFT')
    return dict(status=data['status'], path=str(seal(data)), originals=len(data['rows']),
                timing_review=len(data['after_modeled_clock']), outgoing=len(data['outgoing_legs_to_verify']),
                issues=len(data['gaps']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--day', type=date.fromisoformat, required=True)
    parser.add_argument('--preopen', action='store_true')
    args = parser.parse_args()
    try:
        outcome = capture(args.day, args.preopen)
    except Exception:
        raise SystemExit('SUBING_RESEARCH_CAPTURE_UNAVAILABLE') from None
    print(encode(outcome))
    if outcome['issues'] or outcome['timing_review'] or outcome.get('outgoing'):
        raise SystemExit(2)
