"""Audit newly identified weak-volume lesson cursors without passing in lecture actions."""

from datetime import datetime
import gzip
from hashlib import file_digest, sha256
import json
from pathlib import Path
import sys

from scripts.research import subing_original_course14 as original
from scripts.research import subing_original_course14_inputs as inputs


OUTPUT = inputs.OUT.parent / 'subing-original-evidence-15/entry'
MARKET_SHA256 = '56eca0fbc84e23c4f0bb4c57ae01f8ed57a3017e9c8c08900cbae604c1c92411'
VIDEOS = {
    '001.2023年7月29日课程2核心交易逻辑 .mp4': 'dad86276365643e59446a643bd6e207eac693ecbe50023d85c754b742f8c3541',
    **original.VIDEOS,
}
REQUESTS = (
    ('i', 'I2401', '5m', '2023-10-12 14:20'),
    ('i', 'I2401', '15m', '2023-10-12 14:15'),
    ('sa', 'SA2309', '5m', '2023-07-20 11:30'),
)
CURSORS = {
    ('I2401', '5m'): ('1012 13:35', '1012 13:40', '1012 13:45', '1012 13:50', '1012 13:55', '1012 14:00',
                    '1012 14:05', '1012 14:10', '1012 14:15', '1012 14:20'),
    ('I2401', '15m'): ('1012 11:30', '1012 13:45', '1012 14:00', '1012 14:15'),
    ('SA2309', '5m'): ('0720 11:10', '0720 11:15', '0720 11:20', '0720 11:25', '0720 11:30'),
}
TRANSCRIPTS = ('001-3300.json', '001-3600.json', '005-300.json', '005-1800.json', '009-0.json',
               '009-600.json', '009-1200.json', '009-2100.json', '009-2400.json')
source = inputs.source


def _encode(value):
    return json.dumps(source._wire(value), ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(',', ':')).encode() + b'\n'


def collect():
    config, _ = source.load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(config['GUIYI_CANONICAL_DATA_ROOT'])
    engine = source.create_engine(source.normalize_database_url(config['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with source.Session(engine, autoflush=False) as db, source.readonly_transaction(db, timeout_seconds=90):
            market = source.MarketDataService(source.MarketCatalog(db, root), source.CanonicalMonthlyStore(root))
            return [inputs.read(market, *request) for request in REQUESTS]
    finally:
        engine.dispose()


def _relation(facts):
    if facts['volume_ratio'] is None or not facts['volume']:
        return 'UNPROVEN'
    return ('GROWN' if facts['volume_ratio'] > 1 else 'SHRUNK' if facts['volume_ratio'] < 1 else 'EQUAL')


def inspect(series, cursors):
    facts = original.inspect_prefix(series, cursors)
    # Compare actual truncation at every previously selected cursor, not merely an earlier as_of.
    for i, focus in enumerate(cursors):
        cutoff = facts[focus]['local_end']
        rows = [row for row in series['rows'] if datetime.fromisoformat(row[0]) <= cutoff]
        truncated = series | {'rows': rows, 'endpoints_sha256': source.payload_hash([r[:2] for r in rows])}
        if original.inspect_prefix(truncated, cursors[:i+1]) != {k: facts[k] for k in cursors[:i+1]}:
            raise ValueError('ENTRY15_PREFIX_MISMATCH')
    return {key: values | {'adjacent_volume': _relation(values)} for key, values in facts.items()}


def replay(payload):
    if sha256(payload).hexdigest() != MARKET_SHA256:
        raise ValueError('ENTRY15_MARKET_HASH_CHANGED')
    market = {}
    for series, (_, contract, frequency, end) in zip(json.loads(payload), REQUESTS, strict=True):
        if (series['contract'], series['frequency'], series['end']) != (contract, frequency, end):
            raise ValueError('ENTRY15_SOURCE_SCOPE')
        market[f'{contract}/{frequency}'] = {'rows': len(series['rows']), 'endpoints_sha256': series['endpoints_sha256'],
                                             'mds_proof_sha256': series['proof_sha256'],
                                             'facts': inspect(series, CURSORS[contract, frequency])}
    higher = tuple(market['I2401/15m']['facts'].values())
    for local in market['I2401/5m']['facts'].values():
        known = [high for high in higher if high['local_end'] < local['local_end']]
        if known:
            prior = known[-1]
            local['strict_prior_15m'] = {k: prior[k] for k in ('local_end', 'close', 'sma21', 'below_sma', 'cross')}

    video_root = inputs.OUT.parents[2] / '期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）'
    for name, expected in VIDEOS.items():
        with (video_root / name).open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError('ENTRY15_SOURCE_VIDEO_CHANGED')

    return {'scope': 'NEW_COURSE_CURSOR_MARKET_FACTS_ONLY', 'source_sha256': MARKET_SHA256, 'video_sha256': VIDEOS,
            'transcript_sha256': {name: sha256((inputs.OUT / 'course-index' / name).read_bytes()).hexdigest()
                                  for name in TRANSCRIPTS},
            'formula': 'EXISTING_THS12_26_9_AND_SIMPLE_MA21', 'market': market,
            'action': None, 'human_score': None, 'intent': None}


def main():
    if sys.argv[1:] not in ([], ['--capture']):
        sys.exit('Expected --capture or no arguments')
    path = OUTPUT / 'market.json.gz'
    if sys.argv[1:] == ['--capture']:
        try:
            raw = _encode(collect())
        except source.SQLAlchemyError:
            sys.exit('ENTRY15_CATALOG_UNAVAILABLE')
        except source.MarketDataError as exc:
            sys.exit(f'ENTRY15_MDS {exc.code}')
        OUTPUT.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            inputs.publish(path, gzip.compress(raw, mtime=0))
        elif gzip.decompress(path.read_bytes()) != raw:
            sys.exit('ENTRY15_INPUT_CHANGED')
    raw = gzip.decompress(path.read_bytes())
    report = _encode(replay(raw))
    dest = OUTPUT / 'report.json'
    if not dest.exists():
        inputs.publish(dest, report)
    if dest.read_bytes() != report:
        sys.exit('ENTRY15_REPORT_DRIFT')
    print(sha256(raw).hexdigest(), sha256(report).hexdigest())


if __name__ == '__main__':
    main()
