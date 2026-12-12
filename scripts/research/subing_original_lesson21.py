"""JM2401 retrospective: a screen cursor and an oral account are not fill evidence."""
from datetime import datetime
from decimal import Decimal as D
import gzip
from hashlib import file_digest, sha256
import json
from pathlib import Path
import sys

from scripts.research import subing_original_course14_inputs as history
from scripts.research import subing_original_course14 as chart
from scripts.research.subing_original_batch6 import publish
from scripts.research.subing_original_chain_check import read, ROOT

source = history.source
OUT = ROOT / 'output/subing-original-evidence-21/lesson'
MARKET = OUT / 'market-v2.json.gz'
REPORT = OUT / 'report-v2.json'
VIDEO = ROOT.parent / '期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）/002.强势行情分析11.28日 .mp4'
DAY = '2023-11-24'
CONTRACT = 'JM2401'


def _store(data):
    minute = data[0]
    minute['full_prefix_endpoints_sha256'] = minute['endpoints_sha256']
    minute['rows'] = [r for r in minute['rows'] if r[1] == DAY]
    minute['endpoints_sha256'] = source.payload_hash([r[:2] for r in minute['rows']])
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    OUT.mkdir(parents=True, exist_ok=True)
    if not MARKET.exists():
        publish(MARKET, gzip.compress(raw, mtime=0))
    if gzip.decompress(MARKET.read_bytes()) != raw:
        raise ValueError('LESSON21_MARKET_DRIFT')
    print(sha256(raw).hexdigest())


def capture():
    config, _ = source.load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(config['GUIYI_CANONICAL_DATA_ROOT'])
    engine = source.create_engine(source.normalize_database_url(config['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with source.Session(engine, autoflush=False) as db, source.readonly_transaction(db, timeout_seconds=120):
            market = source.MarketDataService(source.MarketCatalog(db, root), source.CanonicalMonthlyStore(root))
            day = datetime.fromisoformat(DAY).date()
            owners = market.main_contracts(symbol='jm', since=day, through=day)
            if [r.contract for r in owners] != [CONTRACT]:
                raise ValueError('LESSON21_RANK1')
            data = [history.read(market, 'jm', CONTRACT, freq, DAY + ' 15:00') for freq in ('1m', '5m')]
            for s in data:
                s['rank1_on_day'] = CONTRACT
    except source.SQLAlchemyError:
        sys.exit('LESSON21_CATALOG_UNAVAILABLE')
    except source.MarketDataError as exc:
        sys.exit('LESSON21_MDS_' + exc.code)
    finally:
        engine.dispose()
    _store(data)


def _key(r):
    return datetime.fromisoformat(r[0]).astimezone(source.TZ).strftime('%m%d %H:%M')


def _match_day(m, bars):
    """Compare each archived 5m OHLCV against five consecutive same-day 1m bars."""
    rows = [r for r in bars if r[1] == DAY]
    if len(m) != 345 or len(rows) != 69 or any(a[0] >= b[0] for a, b in zip(m, m[1:])):
        raise ValueError('LESSON21_DAY')
    for i, r in enumerate(rows):
        group = m[i*5:(i+1)*5]
        stop = datetime.fromisoformat(r[0])
        if any(a[1] != DAY or (stop - datetime.fromisoformat(a[0])).total_seconds() != (4-j)*60
               for j, a in enumerate(group)):
            raise ValueError('LESSON21_ENDPOINT')
        if (D(group[0][2]), max(D(a[3]) for a in group), min(D(a[4]) for a in group), D(group[-1][5]),
                sum(D(a[6]) for a in group)) != tuple(map(D, r[2:])):
            raise ValueError('LESSON21_AGGREGATION')
    return tuple(map(_key, rows))


def replay():
    with VIDEO.open('rb') as stream:
        video_sha = file_digest(stream, 'sha256').hexdigest()
    locate = json.loads(read(OUT.parent / 'course-index/002-900.json',
                             '2f18bbcdfa073cbb5d0282da5ed36124cc76b76dd4198fc6b710c9e3c175a080'))
    if (video_sha != '3b9c1e3df59e36162e4a265904525afd27f0b37cd40f258572b168f6990891e1'
            or locate['source'] != video_sha or locate['video'] != VIDEO.name):
        raise ValueError('LESSON21_VIDEO')
    raw = gzip.decompress(MARKET.read_bytes())
    pin = sha256(raw).hexdigest()
    if pin != '388302ca427d6042013faf768647f3bcf766b3b421876b60c1f313e6d10ec889':
        raise ValueError('LESSON21_MARKET')
    minute, five = json.loads(raw)
    for s, freq in ((minute, '1m'), (five, '5m')):
        if s['endpoints_sha256'] != source.payload_hash([r[:2] for r in s['rows']]):
            raise ValueError('LESSON21_ENDPOINT_DIGEST')
        if (s['contract'], s['rank1_on_day'], s['frequency'], s['end']) != (CONTRACT, CONTRACT, freq, DAY+' 15:00'):
            raise ValueError('LESSON21_SCOPE')
    keys = _match_day(minute['rows'], five['rows'])
    frames = chart.inspect_prefix(five, keys)
    # Match the cursor's minute by displayed close and volume. The panel label
    # uses minute start. A 14:14 display cannot establish a 14:14 decision.
    mapping = []
    for second, label, close, volume in ((1059, '10:06', '2025.5', 744), (1065, '14:14', '2027.5', 273)):
        t = datetime.fromisoformat(DAY + 'T' + label + ':00+08:00')
        same = [r for r in minute['rows'] if 0 <= (datetime.fromisoformat(r[0])-t).total_seconds() <= 60
                and D(r[5]) == D(close) and D(r[6]) == volume]
        if len(same) != 1:
            raise ValueError('LESSON21_MINUTE_SCREEN')
        mapping.append(dict(second=second, label=label, bar_end=_key(same[0]), close=close, volume=volume))
    cursor = frames['1124 14:15']
    if (cursor['close'], cursor['volume'], round(cursor['sma21'], 2),
            round(cursor['dif'], 2), round(cursor['dea'], 2)) != (D('2027.5'), 983, D('2020.10'), 2.48, 2.18):
        raise ValueError('LESSON21_5M_SCREEN')
    morning = [k for k in keys if '1124 09:00' < k <= '1124 11:30']
    after = [k for k in keys if k > '1124 13:30']
    peak = max(D(frames[k]['high']) for k in morning)
    first_over = next(k for k in after if frames[k]['close'] > peak)
    for through in ('1124 10:05', '1124 14:15', first_over):
        clipped = five['rows'][:len(five['rows']) - len(keys) + keys.index(through) + 1]
        sub = five | dict(rows=clipped, endpoints_sha256=source.payload_hash([r[:2] for r in clipped]))
        subset = keys[:keys.index(through)+1]
        if chart.inspect_prefix(sub, subset) != {k: frames[k] for k in subset}:
            raise ValueError('LESSON21_REPAINT')
    return source._wire(dict(contract=CONTRACT, day=DAY, minute_count=len(minute['rows']), video_sha256=video_sha,
                             market_sha256=pin, cursor_alignment=mapping, chart_second=1030, chart=cursor,
                             morning_high=peak, first_pm_close_over_morning_high=first_over,
                             over_adjacent=[k for k in keys if frames[k]['over_previous_high']],
                             rows=frames, label='CLASSROOM_RETROSPECTIVE_ONLY', independent_score=None,
                             entry_at=None, management_frequency=None, reduction_at=None, clearance_at=None,
                             actual_fills=None, orders=[]))


if __name__ == '__main__':
    if sys.argv[1:] == ['--capture']:
        capture()
    elif not sys.argv[1:]:
        result = replay()
        packed = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
        if not REPORT.exists():
            publish(REPORT, packed)
        if REPORT.read_bytes() != packed:
            raise ValueError('LESSON21_REPORT')
        print(sha256(packed).hexdigest(), result['morning_high'], result['first_pm_close_over_morning_high'])
    else:
        sys.exit('expected --capture or no arguments')
