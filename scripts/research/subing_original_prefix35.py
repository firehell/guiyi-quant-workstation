"""Rebuild the market-only JM2605 history to the last answered J chart, including pre-rank warming."""
from bisect import bisect_left
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import json

from app.market_data.domain import BarFrequency
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_entry34 as swing
from guiyi_quant.subing_original_entry32 import CrossPrefix
from guiyi_quant.subing_original_entry33 import evaluate_background_prefix
from scripts.research import subing_original_entry33 as entry
from scripts.research import subing_original_prefix32 as prior
from scripts.research import subing_original_training_chain as training

END = datetime.fromisoformat('2026-03-17T09:45:00+08:00')
OUTPUT = prior.study.ROOT / 'output/subing-original-evidence-35/prefix'
DT = datetime.fromisoformat


def save(data):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
    digest = sha256(raw).hexdigest()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    path = OUTPUT / (digest + '.json')
    if not path.exists():
        with path.open('xb') as handle:
            handle.write(raw)
    if path.read_bytes() != raw:
        raise ValueError('PREFIX35_EVIDENCE_DRIFT')
    return digest


def capture():
    day, freq = END.date(), BarFrequency.M15
    _, saved, since, _ = training.load_inputs()
    with prior.archive.readonly_source(prior.archive.ARCHIVE) as source:
        before = source.market.previous_trading_day('jm', day)
        warm = prior.blind.history(source.market, freq, source.fact.listed_date, before, source.schedule(before)[0][-1].end)
        windows, owner = source.schedule(day)
        if owner != 'JM2605':
            raise ValueError('PREFIX35_RANK')
        bars, _ = source.query(freq, windows[0].start, END, source.endpoints(freq, day, cutoff=END))
        tape = tuple(warm) + tuple(bars)
        if tape[-1].bar_end != END or any(source.schedule(d)[1] != 'JM2605'
                                         for d in sorted({b.trading_day for b in tape if b.trading_day >= since})):
            raise ValueError('PREFIX35_CUTOFF_OR_RANK')
        rows = []
        for bar, factor in prior.blind.run_factors(freq, tape):
            row = _wire(prior.blind.factors_row(bar, factor))
            row['ema'] = row.pop('ema21')
            if not (factor.ready and factor.valid):
                if bar.trading_day >= since:
                    raise ValueError('PREFIX35_WARMUP')
                continue
            rows.append(row)
    by_end = {DT(row['bar_end']): row for row in rows}
    old = [r for r in saved['15m'] if DT(r['bar_end']) >= DT(rows[0]['bar_end'])]
    for block in (old, *(chart['context'] for chart, _ in entry.entry24._j_charts().values())):
        for r in block:
            if entry.entry24._row_identity(r) != entry.entry24._row_identity(by_end[DT(r['bar_end'])]):
                raise ValueError('PREFIX35_ORIGINAL_CHART_MISMATCH:' + r['bar_end'])
    if len(old) != sum(DT(row['bar_end']) <= DT(old[-1]['bar_end']) for row in rows):
        raise ValueError('PREFIX35_TRAINING_GAP')
    return save(dict(raw_sha256=payload_hash([b.as_record() for b in tape]), raw_bars=len(tape),
                     verified_training=len(old), warm_only_before=since.isoformat(), bars=rows))


ARCHIVE = '0def551ceea247d95e58ff409bbe6b39ec95d611eb9a2327cfeb57f43cfec8cc'


def prefix_for(facts, points, ends):
    m = facts.market
    index = bisect_left(ends, m.bar_end)
    target = points[index]
    if (target.side, target.market.contract, target.market.bar_end, target.market.previous_end,
        target.market.height, target.market.close, target.market.volume) != (
            facts.side, m.contract, m.bar_end, m.previous_end, m.height, m.close, m.volume):
        raise ValueError('PREFIX35_WRONG_CROSS')
    seen = points[max(0, index - 20):index]
    if len(seen) != 20 or any(p.market.confirmed_at >= m.bar_end for p in seen):
        raise ValueError('PREFIX35_UNPROVEN_BACKGROUND')
    return CrossPrefix('jm', 'JM2605', '15m', m.previous_end, ARCHIVE, seen)


def replay():
    from scripts.research import subing_original_combined31 as combined

    source = prior.study._checked(OUTPUT / (ARCHIVE + '.json'), ARCHIVE)
    rows = source['bars']
    if DT(rows[-1]['bar_end']) != END or any(DT(a['bar_end']) >= DT(b['bar_end']) for a, b in zip(rows, rows[1:])):
        raise ValueError('PREFIX35_CLOCK')
    points = tuple(entry._crosses(rows, 'JM2605', ARCHIVE))
    ends = [p.market.bar_end for p in points]
    training_rows, cases, counts = [], {}, Counter()
    work = combined.risk.OpeningRangeReplay()
    for facts, adjacent in combined._inputs(work):
        at = facts.market.bar_end
        prefix = prefix_for(facts, points, ends)
        # A truncated stream must generate the identical predecessors without any later price.
        index = bisect_left(ends, at)
        if prefix != prefix_for(facts, points[:index+1], ends[:index+1]):
            raise ValueError('PREFIX35_FUTURE_DEPENDENCY')
        evidence, decision = evaluate_background_prefix(facts, prefix, as_of=facts.market.confirmed_at, adjacent=adjacent)
        training_rows.append(dict(at=at, side=facts.side, action=decision.action, geometry=asdict(evidence)))
    previous = entry.entry32.replay()
    for key, row in previous['cases'].items():
        facts = entry.entry29._restore(row)
        m = facts.market
        if m.contract != 'JM2605':
            continue
        prefix = prefix_for(facts, points, ends)
        adjacent = entry.entry30._adjacent(row['adjacent'])
        background, decision = evaluate_background_prefix(facts, prefix, as_of=m.confirmed_at, adjacent=adjacent)
        recent, _, checked = swing.evaluate_entry(facts, prefix, as_of=m.confirmed_at, adjacent=adjacent)
        if decision.intent or checked.intent or decision.counterfactual or checked.counterfactual:
            raise ValueError('PREFIX35_OFFLINE_ONLY')
        answer = row['human_geometry']
        if answer:
            for method, result in [('median', background), ('swing', recent)]:
                grade = 'ABSTAIN' if result.geometry == 'UNPROVEN' else 'MATCH' if result.geometry == answer else 'DIFFERENCE'
                counts[f'{method}:{facts.side}:{grade}'] += 1
        cases[key] = dict(at=m.bar_end, side=facts.side, original=answer, median=asdict(background),
                          swing=asdict(recent), median_result=asdict(decision), swing_result=asdict(checked))
    return _wire(dict(archive=ARCHIVE, raw_bars=source['raw_bars'], usable=len(rows), total_crosses=len(points),
                      verified_training=source['verified_training'], counts=counts, training=training_rows,
                      cases=cases, independent_score=None))


if __name__ == '__main__':
    report = replay()
    print(save(report), report['counts'])
