"""Post-answer A16/A23 check. Never used by the locked blind model or holding path."""
from dataclasses import asdict
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import json

from app.market_data.domain import BarFrequency
from scripts.research import subing_original_owner28 as owner

e = owner.entries
h = e.h
STORE = owner.intake.ROOT / 'subing-original-evidence-28/upper.json'
SIGNALS = ((e.w.OUTPUT, '2026-04-14', e.owner.LONG),
           (e.continuation.OUT / owner.review.PARENT, '2026-04-15', owner.OPENING.case_sha256))


def _case(root, key, seal):
    chart = json.loads(e._pinned(root / 'blind' / (key + '.json'), seal))['input']
    if (chart['case'], chart['contract'], chart['frequency'], chart['trading_day']) != (key, h.CONTRACT, '15m', key):
        raise ValueError('RECHECK28_IDENTITY')
    return chart


def capture():
    result = {}
    with h.readonly_source(h.ARCHIVE) as source:
        for root, key, seal in SIGNALS:
            chart = _case(root, key, seal)
            cutoff = datetime.fromisoformat(chart['cutoff']) - timedelta(minutes=1)
            rows = {}
            for freq in (BarFrequency.M30, BarFrequency.H1):
                day = date.fromisoformat(key)
                context, proof = source.context(freq, day, cutoff)
                if (proof['rank1'] != h.CONTRACT or not datetime.fromisoformat(context[-2]['bar_end'])
                        < datetime.fromisoformat(context[-1]['bar_end']) <= cutoff):
                    raise ValueError('RECHECK28_PRIOR')
                rows[freq.value] = dict(proof=proof, pair=context[-2:])
            result[seal] = rows
    return e.continuation._once(STORE, h.encoded(result))


UPPER_SHA = 'f038df09621331b2d8e561689ea206069d016df33dde0f5d894118184bf81f90'


def replay():
    from scripts.research import subing_original_entry28 as entry

    uppers = json.loads(e._pinned(STORE, UPPER_SHA))
    base = json.loads(entry.cmp.checked('output/subing-original-evidence-27/entry/report-v2.json', entry.BASE27_SHA))
    anchors = tuple(entry.GeometryAnchor(k, facts.market, 'LONG', label)
                    for k, facts, label, *_ in entry._old_long_cards(base['a19']['charts'])
                    if label in ('NEAR', 'FAR'))
    results = {}
    for root, key, seal in SIGNALS:
        chart = _case(root, key, seal)
        last, row = chart['context'][-2:]
        at, prev = (datetime.fromisoformat(r['bar_end']) for r in (row, last))
        if at != datetime.fromisoformat(chart['cutoff']) or chart['status'] != 'FIRST_COMPLETED_GOLDEN_CROSS':
            raise ValueError('RECHECK28_CUTOFF')
        market = entry.ShortFacts('jm', h.CONTRACT, '15m', date.fromisoformat(key), at, at, prev, prev,
                                  seal, seal + ':previous', D(chart['cross_height']), D(row['close']),
                                  D(str(row['ema21'])), D(str(last['ema21'])), 'SEALED_PRIOR_DAILY',
                                  D(row['volume']), D(last['volume']))
        prior = []
        for freq in ('30m', '60m'):
            upper = uppers[seal][freq]
            a, b = upper['pair']
            end = datetime.fromisoformat(b['bar_end'])
            if upper['proof']['rank1'] != market.contract or not datetime.fromisoformat(a['bar_end']) < end < at:
                raise ValueError('RECHECK28_STRICT_BEFORE')
            fact = entry.PeriodFact('jm', market.contract, freq, end, end, upper['proof']['prefix_sha256'],
                                    None, 'EMA_SIDE')
            prior.append(entry.PriorAverage(fact, D(str(b['ema21'])) - D(str(a['ema21']))))
        facts = entry.EntryFacts(market, 'LONG', 'EMA21', tuple(prior))
        results[key] = dict(seal=seal, slope=str(market.slope), upper=[str(p.slope) for p in prior],
                            scenarios={name: asdict(entry.evaluate_entry(
                                facts, anchors, as_of=at, hypothetical_volume=qty, before_target_day=True))
                                for name, qty in (('actual', None), ('equal', market.previous_volume))})
    return dict(after_answers=results, independent_score=None, intent=None)
