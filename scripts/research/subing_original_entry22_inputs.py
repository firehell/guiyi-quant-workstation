"""Capture only the strict pre-09:15 upper periods of the answered 04 first case."""

from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import gzip
import json
from pathlib import Path

from scripts.research import subing_original_batch6 as archive
from scripts.research import subing_original_review04 as review
from scripts.research import subing_original_short_course as mds
from guiyi_quant.indicators.subing_ths import SubingThs15mKernel
from guiyi_quant.subing_original_entry22 import UpperSlope22
from guiyi_quant.subing_original_period_review import PeriodFact


AT = datetime.fromisoformat('2026-04-14T09:15:00+08:00')
UPPER_CUTOFF = AT - timedelta(microseconds=1)
PRODUCT, CONTRACT = 'jm', 'JM2605'
OUTPUT = review.window.ROOT / 'output/subing-original-evidence-22/entry'
MARKET = OUTPUT / 'first04-upper.json.gz'
FREQUENCIES = ('30m', '60m')
MARKET_SHA256 = '43efffdae7210d6b2eb4ea614aba7be5d43fbf951f8fdcaa1f2a6a4f78c6a15d'


def _series(market, frequency):
    args = dict(symbol=PRODUCT, contract=CONTRACT, frequency=mds.BarFrequency(frequency))
    day = AT.date()
    scheduled = market.expected_contract_replay_endpoints(**args, trading_day=day, cutoff=UPPER_CUTOFF)
    chunks = tuple(market.iter_contract_replay_chunks(**args, through=day, cutoff=UPPER_CUTOFF))
    bars = tuple(bar for chunk in chunks for bar in chunk.bars)
    got = tuple((bar.bar_end, bar.trading_day) for bar in bars)
    if len(bars) < 36 or got != scheduled or got[-1][0] > UPPER_CUTOFF or any(chunk.source_quality for chunk in chunks):
        raise ValueError('ENTRY22_04_UPPER_PREFIX_UNVERIFIED')
    data = tuple((bar.bar_end, bar.trading_day, bar.close) for bar in bars)
    source = market.contract_source_evidence(**args, before=AT)
    return dict(frequency=frequency, rows=data, rows_sha256=mds.payload_hash(data),
                endpoints_sha256=mds.payload_hash(scheduled), lineage_sha256=mds.payload_hash(source))


def capture():
    settings, _ = mds.load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = mds.create_engine(mds.normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with mds.Session(engine, autoflush=False) as db, mds.readonly_transaction(db, timeout_seconds=90):
            market = mds.MarketDataService(mds.MarketCatalog(db, root), mds.CanonicalMonthlyStore(root))
            _, _, metadata = review.window.blind.metadata(market, AT.date())
            data = [_series(market, freq) for freq in FREQUENCIES]
            raw = archive.encoded(mds._wire(dict(product=PRODUCT, contract=CONTRACT, cutoff=UPPER_CUTOFF,
                                                  first04_seal=review.check.BLIND_FIRST, metadata=metadata, series=data)))
    finally:
        engine.dispose()
    MARKET.parent.mkdir(parents=True, exist_ok=True)
    if MARKET.exists():
        if gzip.decompress(MARKET.read_bytes()) != raw:
            raise ValueError('ENTRY22_04_UPPER_ARCHIVE_CONFLICT')
    else:
        archive.publish(MARKET, gzip.compress(raw, mtime=0))
    return sha256(raw).hexdigest()


def load():
    raw = gzip.decompress(MARKET.read_bytes())
    if sha256(raw).hexdigest() != MARKET_SHA256:
        raise ValueError('ENTRY22_04_UPPER_ARCHIVE_DIGEST')
    data = json.loads(raw)
    if ((data['product'], data['contract'], datetime.fromisoformat(data['cutoff']), data['first04_seal'],
         data['metadata']['rank1']) != (PRODUCT, CONTRACT, UPPER_CUTOFF, review.check.BLIND_FIRST, CONTRACT)
            or tuple(series['frequency'] for series in data['series']) != FREQUENCIES):
        raise ValueError('ENTRY22_04_UPPER_ARCHIVE_IDENTITY')
    points, detail = [], {}
    for series in data['series']:
        rows = series['rows']
        times = tuple(datetime.fromisoformat(row[0]) for row in rows)
        if (len(rows) < 36 or any(at.utcoffset() is None or at >= AT for at in times)
                or any(a >= b for a, b in zip(times, times[1:])) or mds.payload_hash(rows) != series['rows_sha256']
                or mds.payload_hash([row[:2] for row in rows]) != series['endpoints_sha256']):
            raise ValueError('ENTRY22_04_UPPER_ARCHIVE_PREFIX')
        kernel = SubingThs15mKernel(frequency=series['frequency'])
        state = kernel.initial_state()
        prior = previous = None
        for (end, _, close) in rows:
            state, current = kernel.step(state, float(close), bar_end=end)
            prior, previous = previous, current
        freq = series['frequency']
        ema, previous_ema = Decimal(str(previous.ema21)), Decimal(str(prior.ema21))
        close = Decimal(rows[-1][-1])
        a, b = times[-2:]
        identity = series['lineage_sha256']
        bar = PeriodFact(PRODUCT, CONTRACT, freq, b, b, f'{identity}:{b.isoformat()}',
                         'LONG' if close > ema else 'SHORT' if close < ema else None, 'EMA_SIDE')
        points.append(UpperSlope22(bar, a, a, f'{identity}:{a.isoformat()}', ema, previous_ema))
        detail[freq] = dict(rows=len(rows), current_end=b, previous_end=a, close=close, ema21=ema,
                            previous_ema21=previous_ema, change=ema-previous_ema, rows_sha256=series['rows_sha256'],
                            endpoints_sha256=series['endpoints_sha256'], lineage_sha256=identity)
    return tuple(points), dict(artifact_sha256=MARKET_SHA256, exclusive_upper_bound=AT,
                               rank1_sha256=data['metadata']['rank1_hash'],
                               confirmation_basis='HISTORICAL_COMPLETED_BAR_END_PROXY', periods=detail)


if __name__ == '__main__':
    try:
        print(capture())
    except Exception as error:
        raise SystemExit(f'ENTRY22_04_UPPER_MDS_READ_UNAVAILABLE:{type(error).__name__}') from None
