"""Read back fixed classroom cursors without supplying labels to indicator computation."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json
from pathlib import Path

from guiyi_quant.subing_original_short_course import SubingThs15mKernel, cross_point
from scripts.research.subing_original_course14_inputs import INPUT, OUT, REQUESTS, publish, source

OUTPUT = OUT / 'alignment.json'
DIGEST = 'ad6f20568c264a54c2569a1917c7150e480a5899997c13dc7e6eb23d26f6231a'
VIDEOS = {
    '005.1均线交易系统开仓标准 .mp4': 'c96f571afa5d56b61194f37dab7b6020a85858c790fbcbcb060b9a30813798b2',
    '009.2进场条件10 .14.mp4': 'dbf0fd6aebe0a3f90895a43418a402720030c480f248d88f1d1861354708a79a',
}
# Local times are bar ends, not the left edge of a chart tooltip.
CURSORS = {
    ('I2309', '5m'): ('0728 09:40', '0728 09:45', '0728 09:50'),
    ('I2309', '15m'): ('0728 09:15', '0728 09:30', '0728 09:45'),
    ('SA2309', '15m'): ('0703 14:00', '0703 15:00', '0703 21:15', '0704 14:00', '0704 14:15',
                         '0707 23:00', '0710 09:15'),
    ('LC2407', '15m'): ('1206 09:15', '1206 09:30', '1206 09:45', '1206 10:00'),
    ('LC2407', '1d'): ('1205 15:00', '1206 15:00', '1207 15:00'),
}


def classify(cross, above, below, volume, prior):
    """Only observable components. Near-zero and material volume have no universal cutoff."""
    if cross not in ('DEATH', 'GOLDEN'):
        return 'NO_FRESH_CROSS'
    if not (below if cross == 'DEATH' else above):
        return 'DIRECTION_NOT_ALIGNED'
    if volume <= 0 or prior <= 0:
        return 'COMPARISON_UNAVAILABLE'
    return 'ALIGNED_AND_VOLUME_GREW' if volume > prior else 'NO_EXPANSION_VS_PREVIOUS'


def inspect_prefix(series, target):
    rows = series['rows']
    if source.payload_hash([r[:2] for r in rows]) != series['endpoints_sha256']:
        raise ValueError('COURSE14_ENDPOINT_DRIFT')
    kernel = SubingThs15mKernel(frequency=series['frequency'])
    state = kernel.initial_state()
    previous = None
    closes = []
    found = {}
    for i, raw in enumerate(rows):
        end = datetime.fromisoformat(raw[0]).astimezone(source.TZ)
        close, volume = D(raw[5]), D(raw[6])
        closes.append(close)
        prior = previous
        state, previous = kernel.step(state, float(close), bar_end=raw[0])
        key = end.strftime('%m%d %H:%M')
        if key not in target:
            continue
        if i < 35 or key in found or not previous.ready or not prior.ready:
            raise ValueError('COURSE14_CURSOR_IDENTITY')
        point = cross_point((prior.dif, prior.dea), previous.dif, previous.dea)
        avg = sum(closes[-21:]) / 21
        prev_avg = sum(closes[-22:-1]) / 21
        old = rows[i - 1]
        prev_vol = D(old[6])
        found[key] = dict(
            local_end=end, day=raw[1], previous_end=old[0], close=close, high=raw[3], previous_high=old[3],
            over_previous_high=close > D(old[3]), under_previous_low=close < D(old[4]),
            sma21=avg, previous_sma21=prev_avg, ema21=previous.ema21, above_sma=close > avg,
            below_sma=close < avg, fresh_below=close < avg and D(old[5]) >= prev_avg,
            fresh_above=close > avg and D(old[5]) <= prev_avg, dif=previous.dif, dea=previous.dea,
            cross=point.cross, height=point.height, volume=volume, previous_volume=prev_vol,
            volume_ratio=volume / prev_vol if prev_vol > 0 else None,
            facts=classify(point.cross, close > avg, close < avg, volume, prev_vol),
        )
        if len(found) == len(target):
            break
    if tuple(found) != tuple(target):
        raise ValueError('COURSE14_MISSING_CURSOR')
    return found


def replay():
    raw = gzip.decompress(INPUT.read_bytes())
    if sha256(raw).hexdigest() != DIGEST:
        raise ValueError('COURSE14_UNSEALED_INPUT')
    root = OUT.parents[2] / '期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）'
    for name, sha in VIDEOS.items():
        if sha256((root / name).read_bytes()).hexdigest() != sha:
            raise ValueError('COURSE14_VIDEO_CHANGED')
    snapshots = {}
    for series, request in zip(json.loads(raw), REQUESTS, strict=True):
        _, contract, freq, end = request
        if (series['contract'], series['frequency'], series['end']) != (contract, freq, end):
            raise ValueError('COURSE14_INPUT_ROLE')
        cursors = CURSORS[contract, freq]
        facts = inspect_prefix(series, cursors)
        # Truncate the physical list, not just the observation clock.
        key = cursors[-2]
        cutoff = facts[key]['local_end']
        truncated = [r for r in series['rows'] if datetime.fromisoformat(r[0]) <= cutoff]
        shorter = dict(series, rows=truncated, endpoints_sha256=source.payload_hash([r[:2] for r in truncated]))
        if inspect_prefix(shorter, cursors[:-1]) != {k: facts[k] for k in cursors[:-1]}:
            raise ValueError('COURSE14_PREFIX_MISMATCH')
        snapshots[contract + '/' + freq] = dict(rows=len(series['rows']), prefix_checked_through=cutoff,
                                                 proof=series['proof_sha256'], facts=facts)
    return source._wire(dict(input_sha256=DIGEST, videos=VIDEOS, snapshots=snapshots, intent=None,
                             human_score=None, scope='CLASSROOM_ALIGNMENT_ONLY',
                             code_sha256=sha256(Path(__file__).read_bytes()).hexdigest()))


if __name__ == '__main__':
    report = json.dumps(replay(), ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode() + b'\n'
    if not OUTPUT.exists():
        publish(OUTPUT, report)
    if OUTPUT.read_bytes() != report:
        raise ValueError('COURSE14_REPORT_DRIFT')
    print(sha256(report).hexdigest())
