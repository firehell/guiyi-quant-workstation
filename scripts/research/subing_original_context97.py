"""Test the previous confirmed EMA21 trend as an independent geometry explanation."""

from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_adaptive_bracket74 as data
from scripts.research import subing_adaptive_transfer52 as archive
from scripts.research import subing_adaptive_visible70 as comparable


MARKET74 = 'cb9b74d9961b8470ece8f6d272e24749092e1dc77e4f9ce5c02fbc24b32d7937'
VISIBLE70 = '6068c86ee426e276b401bb6a721662a0b52fbb23d6007741d6a5759fac42ed9d'
POLICY = 'subing_original97_strict_prior_ema21_run_v1'
FEATURES = ('absolute', 'price_ratio', 'run_ratio')
AT = archive._at


def check(condition, reason):
    if not condition:
        raise ValueError(f'CONTEXT97_{reason}')


def _sign(value):
    return (value > 0) - (value < 0)


def _eligible(row):
    return (row['completed'] is True and row['factor_ready'] is True and row['quality'] == 'VERIFIED'
            and row['source'] and row['epoch'] is not None and row['ema'] is not None
            and AT(row['bar_end']) <= AT(row['confirmed_at']))


def _linked(left, right):
    return (left['epoch'] == right['epoch'] and _eligible(left) and _eligible(right)
            and AT(left['confirmed_at']) < AT(right['bar_end']))


def ema_run(rows, index):
    """Use the last strict same-sign sequence of EMA movements before the target."""
    check(0 <= index < len(rows), 'INDEX')
    last = index-1
    if last < 1 or not _linked(rows[last], rows[index]):
        return dict(status='PRIOR_LINE_UNPROVEN', movement=None)
    stop = last
    direction = None
    while stop > 0:
        older, newer = rows[stop-1:stop+1]
        if not _linked(older, newer):
            break
        sign = _sign(Fraction(newer['ema'])-Fraction(older['ema']))
        if direction is None:
            if not sign:
                return dict(status='FLAT', movement=None)
            direction = sign
        elif sign != direction:
            start, end = rows[stop], rows[last]
            signed = Fraction(end['ema'])-Fraction(start['ema'])
            check(_sign(signed) == direction, 'RUN_SIGN')
            return dict(status='VERIFIED', movement=str(abs(signed)), direction=direction, moves=last-stop,
                        start_at=start['bar_end'], end_at=end['bar_end'], last_known=end['confirmed_at'],
                        start_ema=start['ema'], end_ema=end['ema'],
                        start_source=start['source'], end_source=end['source'],
                        stop_source=older['source'], stop_at=older['bar_end'],
                        stop_direction=sign, roots_to_target=index-stop+2)
        stop -= 1
    return dict(status='RUN_START_UNPROVEN', movement=None)


def _feature(row, bars, index):
    p, contract, f, day, stamp, side = row['key']
    check(index > 0, 'TARGET_PREDECESSOR')
    prior, current = bars[index-1:index+1]
    height = Decimal(row['height'])
    point = cross_point((float(prior['dif']), float(prior['dea'])), float(current['dif']), float(current['dea']))
    expected = 'GOLDEN' if side == 'LONG' else 'DEATH'
    check(_linked(prior, current) and current['source'] == row['source'] and current['trading_day'] == day
          and AT(current['bar_end']) == AT(stamp) and AT(current['confirmed_at']) == AT(row['known_at'])
          and point.cross == expected and Decimal(str(point.height)) == height
          and abs(Fraction(height)) == Fraction(row['absolute']) and _sign(height) == row['sign'], 'CASE_BIND')
    run = ema_run(bars, index)
    check(run == ema_run(bars[:index+1], index)
          and (not run['movement'] or AT(run['last_known']) < AT(stamp)), 'PREFIX')
    absolute, close = Fraction(row['absolute']), Fraction(current['close'])
    check(close > 0 and Fraction(current['volume']) >= 0 and Fraction(prior['volume']) >= 0, 'OHLCV')
    prev_vol = Fraction(prior['volume'])
    ratio = absolute/Fraction(run['movement']) if run['movement'] and row['sign'] else None
    return dict(key=(p, contract, f, day, stamp, side), source=row['source'], prefix_source=row['market'],
                known_at=row['known_at'], axis=row['sign'], absolute=str(absolute), price_ratio=str(absolute/close),
                run_ratio=str(ratio) if ratio is not None else None, run=run,
                close=current['close'], ema=current['ema'], price_minus_ema=str(close-Fraction(current['ema'])),
                volume=current['volume'], prior_volume=prior['volume'],
                volume_ratio=str(Fraction(current['volume'])/prev_vol) if prev_vol else None)


def market():
    """Return source-bound market features without opening the annotation bank."""
    original = data.anchor67.read(data.OUTPUT/'market', MARKET74)
    keys = [tuple(row['key']) for row in original['rows']]
    check(original['protocol'] == data.PLAN and len(keys)==len(set(keys))==54
          and all(key[3]<='2026-03-31' for key in keys), 'MARKET_SCOPE')
    tapes = archive._features_catalog(keys)
    cache, result = {}, []
    for row,key in zip(original['rows'],keys,strict=True):
        pin = row['market']
        index_key = key[:3], pin
        if index_key not in cache:
            bars, = (bars for identity, bars in tapes[key[:3]] if identity==pin)
            order = [AT(bar['bar_end']) for bar in bars]
            check(order == sorted(set(order)), 'PHYSICAL_ORDER')
            cache[index_key] = bars, {at:i for i,at in enumerate(order)}
        bars, offsets = cache[index_key]
        result.append(_feature(row,bars,offsets[AT(key[4])]))
    shown = data.anchor67.read(comparable.OUTPUT,VISIBLE70)
    view = {tuple(x['key']):x['visible'] for x in shown['rows'] if x['name'] in ('A33','A29','A34')}
    check(shown['protocol']==comparable.PLAN and len(view)==3, 'VISIBLE_SCOPE')
    for row in result:
        chart = view.get(row['key'])
        if chart is None:
            continue
        run = row['run']
        check(chart['last']==row['key'][4] and chart['known']==row['known_at']
              and chart['target']['source']==row['source'] and chart['width']==32, 'VISIBLE_IDENTITY')
        row['display'] = dict(first=chart['first'], width=chart['width'], source=chart['source'],
                              includes_run_proof=bool(run['movement'] and run['roots_to_target']<=chart['width']
                                                      and AT(chart['first'])<=AT(run['stop_at'])))
    return dict(policy=POLICY, inputs=MARKET74, visible=VISIBLE70, rows=result)


def group(row):
    return row['key'][0],row['key'][2],row['key'][-1],row['axis']


def _contract(row):
    return row['key'][1].partition('.')[0]


def _name(row):
    return '/'.join(row['case_ids'])


def ordering(rows, metric, *, same_month):
    families = defaultdict(list)
    for row in rows:
        if row[metric] is not None:
            families[(group(row),_contract(row) if same_month else None)].append(row)
    edges, witness = defaultdict(list), []
    pairs = 0
    comparable_cases = set()
    for candidates in families.values():
        near = [r for r in candidates if r['human']=='NEAR']
        far = [r for r in candidates if r['human']=='FAR']
        for a in near:
            for b in far:
                pairs += 1
                comparable_cases.update((_name(a), _name(b)))
                if Fraction(a[metric]) >= Fraction(b[metric]):
                    edges[_name(a)].append(_name(b))
                    witness.append(dict(near=_name(a), far=_name(b), near_value=a[metric], far_value=b[metric],
                                        shared_trend=a['run'].get('direction') == b['run'].get('direction')
                                        and a['run'].get('direction') is not None))
    disjoint = comparable._matching(edges)
    coverage = sum(map(len,families.values()))
    return dict(coverage=coverage,pairs=pairs,comparable_cases=len(comparable_cases),inversions=witness,
                shared_trend_inversions=sum(row['shared_trend'] for row in witness),
                disjoint=disjoint,min_errors=len(disjoint),max_matching_labels=coverage-len(disjoint))


def leave_month(row, rows, metric):
    eligible = [r for r in rows if r[metric] is not None and _contract(r)!=_contract(row)
                and group(r)==group(row) and r['source']!=row['source'] and r['key'][3]!=row['key'][3]]
    values = {label:[(Fraction(r[metric]),_name(r)) for r in eligible if r['human']==label]
              for label in data.LABELS}
    evidence = data.bracket(Fraction(row[metric]) if row[metric] is not None else None,values['NEAR'],values['FAR'])
    return dict(evidence, donors={k:[name for _,name in a] for k,a in values.items()})


def _report(rows, metrics=FEATURES):
    result = {}
    for metric in metrics:
        ratings = [row['holdout'][metric] for row in rows]
        verdicts = Counter(row['human']+'/'+rating['verdict'] for row,rating in zip(rows,ratings,strict=True))
        result[metric] = dict(same_month=ordering(rows,metric,same_month=True),
                              same_group=ordering(rows,metric,same_month=False),
                              leave_month=verdicts,reasons=Counter(r['reason'] for r in ratings))
    return result


def study():
    market_only = market()
    market_pin = payload_hash(market_only)
    bank = data.anchor67.read(data.anchor67.bounds57.OUTPUT,data.anchor67.ANSWER57)
    labels = {tuple(x['key']):x for x in bank['cases']}
    check(bank['protocol']==data.anchor67.bounds57.PLAN and len(labels)==54
          and labels.keys()=={r['key'] for r in market_only['rows']}, 'LABEL_JOIN')
    rows = [dict(row,human=labels[row['key']]['human'],case_ids=labels[row['key']]['case_ids'])
            for row in market_only['rows']]
    check(all(r['human'] in data.LABELS for r in rows) and len({_name(r) for r in rows})==54, 'LABEL_IDENTITY')
    for r in rows:
        r['holdout'] = {metric:leave_month(r,rows,metric) for metric in FEATURES}
    return dict(policy=POLICY,market=market_pin,answers=data.anchor67.ANSWER57,rows=rows,
                cohort=_report(rows),common=_report([r for r in rows if r['run_ratio'] is not None]),
                jm15=_report([r for r in rows if r['key'][0]=='jm' and r['key'][2]=='15m']),
                groups={'/'.join(map(str,key)):_report([r for r in rows if group(r)==key])
                        for key in sorted({group(r) for r in rows})})


if __name__=='__main__':
    print(json.dumps(_wire(study()),ensure_ascii=False,sort_keys=True,indent=2))
