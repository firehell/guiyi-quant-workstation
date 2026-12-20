"""Recover earlier 15m crossings from the exact input hashes behind four already answered charts."""
from datetime import date, datetime
from hashlib import sha256
import json

from app.market_data.domain import BarFrequency
from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_blind as blind
from scripts.research import subing_original_entry_study as study
from scripts.research import subing_original_full_blind_holding as archive


CASES = (
    ('A12a', 'FEB10_FIFTH_01', 'subing-original-blind-v1/case-01'),
    ('A12b', 'FEB12_SIXTH_01', 'subing-original-batch6/blind/case-01'),
    ('A12c', 'A6_FEB13_SIXTH_02', 'subing-original-batch6/blind/case-02'),
    ('MAR02', 'A6_MAR02_FULL_BLIND_01', 'subing-original-full-blind/case-2026-03-02'),
)
OUTPUT = study.ROOT / 'output/subing-original-evidence-32'
SHA = 'fcf8a090a0e80a54243abda0c67961c7750848adc390dfcfb2fbc0de7e2b53fb'


def _charts():
    old = study._checked(study.OWNER / '02/replay/entry-v6.json', study.V6_REPLAY_SHA)['earlier_opened_calibration']
    result = {}
    for key, label, path in CASES:
        parent = study.ROOT / 'output'
        seal = study._checked(parent / (path + '-owner-seal.json'), old[label]['owner_seal_sha256'])
        chart = study._checked(parent / (path + '.json'), seal['case_sha256'])
        if (chart['contract'], chart['frequency'], chart['provenance']['rank1']) != ('JM2605', '15m', 'JM2605'):
            raise ValueError('PREFIX32_CHART_SCOPE')
        result[key] = chart
    return result


def recover():
    charts = _charts()
    end = charts['MAR02']
    day, cutoff = date.fromisoformat(end['trading_day']), datetime.fromisoformat(end['cutoff'])
    freq = BarFrequency.M15
    with archive.readonly_source(archive.ARCHIVE) as source:
        previous = source.market.previous_trading_day('jm', day)
        warm = blind.history(source.market, freq, source.fact.listed_date, previous, source.schedule(previous)[0][-1].end)
        windows, rank = source.schedule(day)
        if rank != 'JM2605' or cutoff != datetime.fromisoformat('2026-03-02T11:30:00+08:00'):
            raise ValueError('PREFIX32_WINDOW')
        bars, _ = source.query(freq, windows[0].start, cutoff, source.endpoints(freq, day, cutoff=cutoff))
        tape = tuple(warm) + tuple(bars)
        if tape[-1].bar_end != cutoff:
            raise ValueError('PREFIX32_CUTOFF')
        records = [b.as_record() for b in tape]
        for key, chart in charts.items():
            stop = datetime.fromisoformat(chart['cutoff'])
            count = next(i for i, bar in enumerate(tape, 1) if bar.bar_end == stop)
            if payload_hash(records[:count]) != chart['provenance']['m15_prefix_source_sha256']:
                raise ValueError('PREFIX32_ORIGINAL_TAPE_' + key)
        rows = []
        for bar, factor in blind.run_factors(freq, tape):
            if bar.trading_day < date(2026, 2, 5):
                continue
            if not factor.ready or not factor.valid or source.schedule(bar.trading_day)[1] != 'JM2605':
                raise ValueError('PREFIX32_FACTOR_OR_RANK')
            rows.append(_wire(blind.factors_row(bar, factor)))
    for key, chart in charts.items():
        prefix = [r for r in rows if r['bar_end'] <= chart['cutoff']]
        if prefix[-28:] != chart['context']:
            raise ValueError('PREFIX32_FACTOR_CONTEXT_' + key)
    body = json.dumps(rows, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
    digest = sha256(body).hexdigest()
    if digest != SHA:
        raise ValueError('PREFIX32_REBUILT_SOURCE_CHANGED')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    path = OUTPUT / (digest + '.json')
    if not path.exists():
        with path.open('xb') as stream:
            stream.write(body)
    if path.read_bytes() != body:
        raise ValueError('PREFIX32_EVIDENCE_DRIFT')
    return digest, len(rows)


def earlier(targets):
    from scripts.research import subing_original_entry32 as local

    rows = study._checked(OUTPUT / (SHA + '.json'), SHA)
    result = {}
    for key, chart in _charts().items():
        at = datetime.fromisoformat(chart['cutoff'])
        limited = tuple(r for r in rows if datetime.fromisoformat(r['bar_end']) <= at)
        if list(limited[-28:]) != chart['context']:
            raise ValueError('PREFIX32_VISIBLE_CONTEXT')
        if not any(name == key for name, _ in targets.get(('JM2605', at), ())):
            continue
        digest = chart['provenance']['m15_prefix_source_sha256']
        found = local._clockwise(limited, 'JM2605', digest, targets)
        if key not in found:
            raise ValueError('PREFIX32_CHART_CROSS_' + key)
        result[key] = found[key]
    return result
