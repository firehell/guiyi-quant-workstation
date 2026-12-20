"""Replay same-clock MACD collisions from the two opened physical-market sources."""

from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal as D
from hashlib import file_digest, sha256
import json
from pathlib import Path
from subprocess import run

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators.ema import initial_ema_state, step_ema
from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original_period16 import POLICY, review_period_collision
from guiyi_quant.subing_original_period_review import PeriodFact
from guiyi_quant.subing_original_period_sequence import SequenceFact
from guiyi_quant.subing_original_priority14 import EndpointFinalization, PriorityCursor, observation
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research import subing_original_period_sequence as jm
from scripts.research import subing_original_seed15 as seed
from scripts.research.subing_original_batch6 import encoded, publish


OUTPUT = jm.ROOT / 'output/subing-original-evidence-16/period'
COURSE_INDEX = OUTPUT.parent / 'course-index'
COURSE_ROOT = Path('/Volumes/扩展盘/期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）')
COURSE_WINDOWS = {'010-1800.json': (1979, 1999), '010-2100.json': (2203, 2230),
                  '019-0.json': (39, 249), '019-2100.json': (2140, 2257), '019-2700.json': (2722, 2748),
                  '020-1200.json': (1378, 1425),
                  '020-1800.json': (1953, 1979), '020-2100.json': (2184, 2201),
                  '020-2400.json': (2498, 2517)}
FRAME_SECONDS = {'010-1800.json': (2030,), '019-2100.json': (2145, 2181), '019-2700.json': (2731,),
                 '020-1800.json': (1958, 1973), '020-2400.json': (2507,)}


def _course_sources():
    files = {}
    videos = set()
    for name, (left, right) in COURSE_WINDOWS.items():
        path = COURSE_INDEX / name
        raw = path.read_bytes()
        doc = json.loads(raw)
        source = (doc['video'], doc['source'])
        if source not in videos:
            with (COURSE_ROOT / source[0]).open('rb') as stream:
                if file_digest(stream, 'sha256').hexdigest() != source[1]:
                    raise ValueError('PERIOD16_COURSE_VIDEO_CHANGED')
            videos.add(source)
        excerpts = [dict(start=doc['start']+row['start'], end=doc['start']+row['end'], transcript=row['text'])
                    for row in doc['segments'] if left < doc['start']+row['end'] and doc['start']+row['start'] < right]
        if not excerpts:
            raise ValueError('PERIOD16_COURSE_EXCERPT_MISSING')
        frames = {}
        for second in FRAME_SECONDS.get(name, ()):
            decoded = run(('/opt/homebrew/bin/ffmpeg', '-loglevel', 'error', '-ss', str(second), '-i',
                           str(COURSE_ROOT / source[0]), '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
                           'pipe:1'), check=True, capture_output=True).stdout
            if not decoded:
                raise ValueError('PERIOD16_FRAME_MISSING')
            frames[str(second)] = sha256(decoded).hexdigest()
        files[name] = dict(video=source[0], video_sha256=source[1], transcript_sha256=sha256(raw).hexdigest(),
                           excerpts=excerpts, frame_rgb24_sha256=frames,
                           basis='ARCHIVED_MACHINE_TRANSCRIPTION_PLUS_CHECKED_ORIGINAL_FRAMES')
    return files


def _record(product, contract, segment, frequency, row, prior, height, cross, ema, received, source):
    close = D(row['close'])
    day = date.fromisoformat(row['trading_day'])
    end = datetime.fromisoformat(row['bar_end'])
    high_side = None if ema is None or close == D(str(ema)) else 'LONG' if close > D(str(ema)) else 'SHORT'
    tag = f'{source}:{segment}:{frequency}:{end.isoformat()}'
    spot = SequenceFact(PeriodFact(product, contract, frequency, end, received, tag, high_side, 'EMA_SIDE'), day)
    event = SequenceFact(PeriodFact(product, contract, frequency, end, received, tag,
                                    'LONG' if cross == 'GOLDEN' else 'SHORT', 'MACD_CROSS'), day) if cross in seed.CROSSES else None
    geometry = {'height': height, 'close': close, 'ema21': ema, 'dif': row['dif'], 'dea': row['dea'],
                'actual_volume': D(row['volume']), 'previous_volume': D(prior['volume']) if prior else None,
                'previous_end': prior['bar_end'] if prior else None}
    return spot, event, geometry


def _first_fold():
    sealed = (seed.OUTPUT / 'inputs-seal.json').read_bytes()
    if sha256(sealed).hexdigest() != seed.INPUTS_SHA256:
        raise ValueError('PERIOD16_FIRST_FOLD_SEAL_CHANGED')
    manifest = json.loads(sealed)
    training, _ = seed.read_training(seed.TRAINING)
    if training['training_hash'] != seed.TRAINING_SHA256 or set(manifest) != set(TRADING_PRODUCTS):
        raise ValueError('PERIOD16_FIRST_FOLD_SCOPE')
    for product in TRADING_PRODUCTS:
        archive, seal = seed.read_product(product)
        original = training['training_source'][product]
        if (manifest[product] != seal or archive['source_hash'] != payload_hash(original)
                or archive['event_hash'] != training['event_hashes'][product] or archive['gaps']):
            raise ValueError('PERIOD16_FIRST_FOLD_SOURCE')
        canonical_blocks = {(v['segment_id'], v['frequency']): v for v in original}
        groups, warm = defaultdict(lambda: defaultdict(dict)), defaultdict(dict)
        seen = set()
        for block in archive['blocks']:
            proof = block['source']
            segment, freq, contract = (proof[k] for k in ('segment_id', 'frequency', 'contract'))
            if canonical_blocks.get((segment, freq)) != proof or (segment, freq) in seen or proof['status'] != 'VERIFIED':
                raise ValueError('PERIOD16_DUPLICATE_OR_UNPROVEN_SERIES')
            seen.add((segment, freq))
            rows = seed._rows(block)
            old = None
            ema_state = initial_ema_state(21, seed_policy='sma_window', round_digits=6)
            for row, lines, cross in seed.seed14.events(rows, 'sma_window'):
                if (lines != (row['dif'], row['dea'], row['histogram']) or seed._side(cross) != row['cross']
                        or seed._height(cross) != row['crossing_height']):
                    raise ValueError('PERIOD16_BASELINE_CROSS_CHANGED')
                ema_state, ema = step_ema(ema_state, float(row['close']), bar_end=row['bar_end'])
                at = datetime.fromisoformat(row['bar_end'])
                item = _record(product, contract, segment, freq, row, old, row['crossing_height'], row['cross'],
                               ema.value, at, seal['payload_sha256'])
                old = row
                if row['owned']:
                    groups[segment][at][freq] = item
                else:
                    warm[segment][freq] = item[0]
        if seen != set(canonical_blocks):
            raise ValueError('PERIOD16_FIRST_FOLD_BLOCK_COVERAGE')
        for segment, data in groups.items():
            yield segment, data, warm[segment], {}


def _jm2605():
    groups, seeds, days, hashes, model, _ = jm._read_inputs()
    result = {}
    segment = 'jm:JM2605:2025-12-05'
    for at, by_period in groups.items():
        cells = {}
        for frequency, (prior, row) in by_period.items():
            raw = jm._cross(frequency, prior, row, hashes)
            direction = None if raw is None else 'GOLDEN' if raw.fact.side == 'LONG' else 'DEATH'
            cross = None if raw is None else jm.cross_point((prior['dif'], prior['dea']), row['dif'], row['dea'])
            cells[frequency] = _record('jm', 'JM2605', segment, frequency, row, prior,
                                       seed._height(cross), direction, row['ema'], at+jm.TICK, hashes[f'{frequency}.json'])
        result[at] = cells
    warm = {frequency: jm._ema(frequency, row, hashes) for frequency, row in seeds.items()}
    forecasts = {datetime.fromisoformat(item['bar_end']): item['signal']['status'] for item in model['candidates']}
    if len(days) != 43:
        raise ValueError('PERIOD16_JM_SCOPE')
    yield segment, result, warm, forecasts


def _analyze(batches):
    counts, pair_counts, upper_relations = Counter(), Counter(), Counter()
    overlaps = []
    for segment, grouped, recent, forecasts in batches:
        for at, records in sorted(grouped.items()):
            counts['completed_endpoints'] += 1
            current = tuple(item[0] for item in records.values())
            anchors = tuple(item[1] for item in records.values() if item[1] is not None)
            if anchors:
                counts['cross_endpoints'] += 1
                counts['raw_crosses'] += len(anchors)
                base = current[0].fact
                day = current[0].trading_day
                cursor = PriorityCursor(base.product, base.contract, segment)
                state = DecisionState(base.product, base.contract)
                known = max(item.fact.confirmed_at for item in current)
                incoming = (*current, *anchors)
                inventory = tuple(observation(item) for item in incoming)
                receipt = EndpointFinalization(base.product, base.contract, segment, at, day, known,
                                               payload_hash([asdict(item) for item in inventory]), inventory)
                daily = recent.get('1d')
                prior_day = daily.trading_day if daily and daily.trading_day < day else None
                expected = tuple((at, frequency, prior.fact.bar_end) for frequency, prior in recent.items()
                                 if frequency != '1d')
                options = dict(segment=segment, incoming=incoming, background=tuple(recent.values()),
                               endpoint=at, as_of=known, trading_day=day, expected_frequency=frozenset(records),
                               prior_trading_day=prior_day, prior_endpoints=expected, finalization=receipt)
                review = review_period_collision(cursor, state, **options)
                if review.independent_relation != 'NONE' or review.finalized.sequence.entry.status != 'WAIT_EVIDENCE':
                    raise ValueError('PERIOD16_RAW_CROSS_PROMOTED')
                counts[review.cross_relation] += 1
                if len(anchors) > 1:
                    replay = review_period_collision(review.finalized.cursor, state,
                                                     **(options | {'incoming': tuple(reversed(incoming))}))
                    if replay.finalized.status != 'REPLAY_NO_CHANGE' or replay.cross_relation is not None:
                        raise ValueError('PERIOD16_REPEAT_REISSUED')
                    seq = review.finalized.sequence
                    pair_counts['+'.join(sorted(fact.frequency for fact in seq.crosses))+':'+review.cross_relation] += 1
                    upper_relations.update(f'{v.signal.frequency}->{v.frequency}:{v.relation}' for v in seq.comparisons)
                    overlaps.append(dict(product=base.product, contract=base.contract, segment=segment, trading_day=day,
                                         endpoint=at, confirmed_at=known, relation=review.cross_relation,
                                         independent_relation=review.independent_relation, entry_status=seq.entry.status,
                                         crosses=[asdict(f) | {'geometry': records[f.frequency][2]} for f in seq.crosses],
                                         strict_prior=[asdict(c) for c in seq.comparisons],
                                         source_finalization_sha256=receipt.source_identity,
                                         separate_jm_training_forecast=forecasts.get(at)))
            recent.update({item.fact.frequency: item for item in current})
    return dict(counts=dict(counts), grouped_periods=dict(pair_counts), strict_prior_relations=dict(upper_relations),
                overlaps=overlaps)


def replay():
    first = _analyze(_first_fold())
    second = _analyze(_jm2605())
    if ((first['counts']['raw_crosses'], first['counts']['cross_endpoints'], len(first['overlaps'])) != (4692, 4520, 171)
            or (second['counts']['raw_crosses'], len(second['overlaps'])) != (138, 5)):
        raise ValueError('PERIOD16_DENOMINATOR_DRIFT')
    return _wire(dict(policy=POLICY, first_fold=first, jm_opened_training=second, first_fold_input_sha256=seed.INPUTS_SHA256,
                      code_sha256={'core': sha256(Path(review_period_collision.__code__.co_filename).read_bytes()).hexdigest(),
                                   'replay': sha256(Path(__file__).read_bytes()).hexdigest()},
                      courses=_course_sources(), approved_scope_sources=jm._source_notes(),
                      executable=False, independent_action_conflicts_verified=0, independent_score=None))


def main():
    report = encoded(replay())
    OUTPUT.mkdir(parents=True, exist_ok=True)
    path = OUTPUT / 'report.json'
    if path.exists() and path.read_bytes() != report:
        raise ValueError('PERIOD16_REPORT_CHANGED')
    if not path.exists():
        publish(path, report)
    print(sha256(report).hexdigest(), path)


if __name__ == '__main__':
    main()
