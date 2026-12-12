"""Verify selected first-camp lesson 024 cursors using completed, physical MDS prefixes."""
from dataclasses import asdict
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import gzip
from hashlib import file_digest, sha256
import json
from pathlib import Path
import subprocess
import sys

from scripts.research import subing_original_short_course as source
from scripts.research.subing_original_batch6 import publish
from guiyi_quant.subing_original_short_course import SubingThs15mKernel, cross_point

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'output/subing-original-evidence-19/class'
MARKET = OUTPUT / 'market.json.gz'
REPORT = OUTPUT / 'report.json'
VIDEO = Path('/Volumes/扩展盘/期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）/024.专项训练第二节   小资金短线机会11 .25.mp4')
VIDEO_SHA = 'f09cdb515d91e7c989c88c095ee049e54c07c86fc3602565dca3b5d2da28b4ae'
MARKET_SHA = '76d5ad9b6780e41cb9d80de46e235bdfb3fc6359050d7a41ac54a57269306b3e'
REQUESTS = (
    ('jm', 'JM2401', '5m', '2023-11-21 11:25', '2023-11-21'),
    ('jm', 'JM2401', '15m', '2023-11-21 11:15', '2023-11-21'),
    ('jm', 'JM2401', '1d', '2023-11-20 15:00', '2023-11-20'),
    ('sa', 'SA2401', '5m', '2023-11-23 22:50', '2023-11-24'),
    ('sa', 'SA2401', '1d', '2023-11-23 15:00', '2023-11-23'),
)
FRAME_SECONDS = (60, 445, 585, 960, 1193, 1196, 1212, 1216, 1860, 2382, 3480)
INDEX_STARTS = (0, 300, 600, 900, 1200, 2100, 2400, 2700)
DT = datetime.fromisoformat


def encoded(value):
    return json.dumps(source._wire(value), ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(',', ':')).encode() + b'\n'


def _read(market, product, contract, frequency, end, trading_day):
    cutoff, day = source._time(end), date.fromisoformat(trading_day)
    identity = dict(symbol=product, contract=contract, frequency=source.BarFrequency(frequency))
    expected = market.expected_contract_replay_endpoints(**identity, trading_day=day, cutoff=cutoff)
    chunks = tuple(market.iter_contract_replay_chunks(**identity, through=day, cutoff=cutoff))
    bars = tuple(row for chunk in chunks for row in chunk.bars)
    if (any(chunk.source_quality for chunk in chunks) or not expected or expected[-1] != (cutoff, day)
            or tuple((row.bar_end, row.trading_day) for row in bars) != expected):
        raise ValueError('CLASS19_PHYSICAL_PREFIX_UNPROVEN')
    proof = market.contract_source_evidence(**identity, before=cutoff + timedelta(microseconds=1))
    return dict(product=product, contract=contract, frequency=frequency, cutoff=cutoff, trading_day=day,
                rows=[asdict(row) for row in bars], rows_sha256=source.payload_hash([asdict(row) for row in bars]),
                authoritative_endpoint_sha256=source.payload_hash(expected), source_sha256=source.payload_hash(proof))


def capture():
    config, _ = source.load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(config['GUIYI_CANONICAL_DATA_ROOT'])
    engine = source.create_engine(source.normalize_database_url(config['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with source.Session(engine, autoflush=False) as db, source.readonly_transaction(db, timeout_seconds=90):
            market = source.MarketDataService(source.MarketCatalog(db, root), source.CanonicalMonthlyStore(root))
            symbol = market.catalog.contract_fact('sa', 'SA2409')
            prior_jm = market.previous_trading_day('jm', date(2023, 11, 21))
            prior_sa = market.previous_trading_day('sa', date(2023, 11, 24))
            jm_higher = market.expected_contract_replay_endpoints(symbol='jm', contract='JM2401', frequency='15m',
                trading_day=date(2023, 11, 21), cutoff=source._time(REQUESTS[0][3]) - timedelta(microseconds=1),
                since=date(2023, 11, 21))
            if (prior_jm, prior_sa) != tuple(date.fromisoformat(REQUESTS[i][-1]) for i in (2, 4)) or not jm_higher:
                raise ValueError('CLASS19_PREVIOUS_TRADING_DAY_UNPROVEN')
            if jm_higher[-1] != (source._time(REQUESTS[1][3]), date(2023, 11, 21)):
                raise ValueError('CLASS19_LATEST_15M_UNPROVEN')
            return dict(series=[_read(market, *request) for request in REQUESTS], sa2409_listed=symbol.listed_date,
                        prior_jm=prior_jm, prior_sa=prior_sa, jm_expected_15m=jm_higher[-1])
    finally:
        engine.dispose()


def _frames(series):
    rows = series['rows']
    expected = tuple((DT(row['bar_end']), date.fromisoformat(row['trading_day'])) for row in rows)
    if (not expected or expected[-1] != (DT(series['cutoff']), date.fromisoformat(series['trading_day']))
            or any(a[0] >= b[0] or a[1] > b[1] for a, b in zip(expected, expected[1:]))
            or source.payload_hash(expected) != series['authoritative_endpoint_sha256']
            or source.payload_hash(rows) != series['rows_sha256']):
        raise ValueError('CLASS19_PREFIX_DRIFT')
    kernel = SubingThs15mKernel(frequency=series['frequency'])
    state, closes, previous = kernel.initial_state(), [], None
    for index, row in enumerate(rows):
        closes.append(D(row['close']))
        state, event = kernel.step(state, float(row['close']), bar_end=row['bar_end'])
        lines = event.dif, event.dea
        if previous is not None and None not in (*previous, *lines) and index >= 21:
            current10, current21 = sum(closes[-10:]) / 10, sum(closes[-21:]) / 21
            previous10, previous21 = sum(closes[-11:-1]) / 10, sum(closes[-22:-1]) / 21
            average_cross = ('DEATH' if previous10 >= previous21 and current10 < current21 else
                             'GOLDEN' if previous10 <= previous21 and current10 > current21 else 'NONE')
            macd = cross_point(previous, *lines)
            volume, old_volume = D(row['volume']), D(rows[index-1]['volume'])
            yield (expected[index][0].astimezone(source.TZ).strftime('%Y-%m-%d %H:%M'),
                dict(ohlcv=row, previous_bar_end=rows[index-1]['bar_end'], sma10=current10, sma21=current21,
                     previous_sma10=previous10, previous_sma21=previous21, ema21=event.ema21,
                     dif=event.dif, dea=event.dea, macd_cross=macd.cross, intersection=macd.height,
                     average_cross=average_cross, previous_volume=old_volume,
                     previous_volume_ratio=volume / old_volume if old_volume > 0 else None))
        previous = lines


def _lesson_sources():
    with VIDEO.open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != VIDEO_SHA:
            raise ValueError('CLASS19_VIDEO_DRIFT')
    frames = {}
    for sec in FRAME_SECONDS:
        rgb = subprocess.check_output(('/opt/homebrew/bin/ffmpeg', '-loglevel', 'error', '-ss', str(sec),
                                       '-i', str(VIDEO), '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1'))
        if not rgb:
            raise ValueError('CLASS19_VIDEO_FRAME_MISSING')
        frames[sec] = sha256(rgb).hexdigest()
    indices = ROOT / 'output/subing-original-evidence-19/course-index'
    transcripts = {}
    for sec in INDEX_STARTS:
        raw = (indices / f'024-{sec}.json').read_bytes()
        block = json.loads(raw)
        if (block['video'], block['start'], block['source']) != (VIDEO.name, sec, VIDEO_SHA) or not block['segments']:
            raise ValueError('CLASS19_TRANSCRIPT_BLOCK_DRIFT')
        transcripts[sec] = sha256(raw).hexdigest()
    return dict(video_sha256=VIDEO_SHA, frame_rgb24_sha256=frames, transcript_sha256=transcripts)


def replay():
    """Read frozen course input and sources without a market connection or forecast action."""
    raw = gzip.decompress(MARKET.read_bytes())
    if sha256(raw).hexdigest() != MARKET_SHA:
        raise ValueError('CLASS19_MARKET_DIGEST')
    tape = json.loads(raw)
    periods = []
    for series, request in zip(tape['series'], REQUESTS, strict=True):
        product, contract, frequency, end, day = request
        if (series['product'], series['contract'], series['frequency'], DT(series['cutoff']), series['trading_day']) != (
                product, contract, frequency, source._time(end), day):
            raise ValueError('CLASS19_REQUEST_SCOPE')
        periods.append(dict(_frames(series)))
    jm, jm15, jmd, sa, sad = periods
    jm_end = '2023-11-21 11:25'
    entry = jm[jm_end]
    last_jm_death = max(key for key, frame in jm.items() if key < jm_end and frame['macd_cross'] == 'DEATH')
    if tuple(D(entry['ohlcv'][key]) for key in ('open','high','low','close','volume')) != (2056,2058,2022,2027,10519):
        raise ValueError('CLASS19_JM_COURSE_ANCHOR_DRIFT')
    cases = {
        'jm_short_breakout': dict(course_seconds=[2345, 2428], frame_seconds=2382,
            depicted_bar=dict(end=jm_end, **entry), adjacent_preceding=jm['2023-11-21 11:20'],
            last_macd_death_before_break=dict(end=last_jm_death, **jm[last_jm_death]),
            strict_before_15m=jm15['2023-11-21 11:15'], strict_before_1d=jmd['2023-11-20 15:00'],
            known_prior_local_high=jm['2023-11-21 10:05'],
            scope='SELF_REPORTED_ENTRY_AND_VISUAL_PRICE_VOLUME_PATTERN_ASSOCIATION',
            exact_order_fill_or_contemporaneous_box_proven=False),
        'sa_short_countertrend': dict(course_seconds=[1189, 1229], frame_seconds=[1193, 1196, 1212, 1216],
            observations={clock: sa[f'2023-11-23 {clock}'] for clock in ('21:10','21:15','21:20','22:15','22:45','22:50')},
            strict_before_1d=sad['2023-11-23 15:00'], scope='CLASSROOM_ELIGIBILITY_EXAMPLE_NOT_ACTUAL_FILL'),
        'sa_box_volume': dict(course_seconds=[442, 503, 583, 605], frame_seconds=[445, 585],
            alternatives={key: sa[key] for key in ('2023-10-27 21:55','2023-10-30 09:10','2023-10-30 10:05')},
            scope='RANGE_BREAKOUT_VOLUME_NOT_GENERAL_ENTRY_THRESHOLD', exact_circled_bar_proven=False),
        'sa2409_symbol_conflict': dict(course_seconds=[930, 978], frame_seconds=960,
            screen_symbol='SA2409', screen_date='2023-08-30', narrated='SA2309', verified_first_listing=tape['sa2409_listed'],
            scope='SCREEN_DATE_BEFORE_PHYSICAL_LISTING', physical_series_remap_proven=False),
    }
    if (entry['macd_cross'] != 'NONE' or sa['2023-11-23 21:10']['macd_cross'] != 'DEATH'
            or sa['2023-11-23 21:20']['average_cross'] != 'DEATH' or tape['sa2409_listed'] <= '2023-08-30'):
        raise ValueError('CLASS19_COURSE_SEQUENCE_DRIFT')
    return source._wire(dict(scope='OPENED_COURSE_024_POINT_IN_TIME_FACTS_ONLY', market_sha256=MARKET_SHA,
        sources=_lesson_sources(), series=[{k: v for k, v in s.items() if k != 'rows'} | {'rows': len(s['rows'])}
                 for s in tape['series']], cases=cases, order_intent=None, independent_score=None))


def _save(path, raw):
    if not path.exists():
        publish(path, raw)
    if path.read_bytes() != raw:
        raise ValueError('CLASS19_ARTIFACT_DRIFT')


if __name__ == '__main__':
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if sys.argv[1:] == ['--capture']:
        try:
            raw = encoded(capture())
        except source.SQLAlchemyError:
            sys.exit('CLASS19_LOCAL_CATALOG_READ_FAILED')
        except source.MarketDataError as exc:
            sys.exit(f'CLASS19_MDS_READ_FAILED {exc.code}')
        if sha256(raw).hexdigest() != MARKET_SHA:
            sys.exit('CLASS19_MARKET_DIGEST')
        _save(MARKET, gzip.compress(raw, mtime=0))
    elif not sys.argv[1:]:
        raw = encoded(replay())
        _save(REPORT, raw)
    else:
        sys.exit('expected --capture or no arguments')
    print(sha256(raw).hexdigest())
