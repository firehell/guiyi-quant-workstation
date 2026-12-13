"""Pair rank59 and contrast72 on the same fixed physical crossover sequences."""
from bisect import bisect_left
from collections import Counter, defaultdict
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256

from scripts.research import subing_adaptive_contrast72 as contrast
from scripts.research import subing_adaptive_profiles58 as profiles

universe = profiles.universe
rank = contrast.gate.h.rank
e = contrast.e
PLAN = '8911907a2dc5dbc833062a52e2f179c3b9775052fccd62ad9fe5fac9768b83fa'
SOURCE_58 = '9d54500ca5d10037b47e1c84ef67b5528cfa54b71fdfeb88d4f1d87d5ba88803'
OUTPUT = universe.ROOT/'output/subing-adaptive-73/inventory'
SEALED = '25327bea98cebe9760b8b1611268d93a95b099670ee661b21b11f9c138f8e29d'
EMA21_ROUNDING_RESIDUAL = D('0.0000105')
SIDES = ('LONG','SHORT')
SLICES = ('all', 'price_aligned', 'slope_aligned', 'local_aligned', 'local_adjacent_aligned')


def require(ok, reason):
    if not ok:
        raise ValueError('INVENTORY73_'+reason)


def protocol():
    doc = (universe.ROOT/'docs/research/subing-adaptive-inventory73.md').read_bytes()
    require(sha256(doc.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN, 'PLAN')
    base = profiles._protocol()
    old = profiles._read(profiles.OUTPUT/(SOURCE_58+'.json'), SOURCE_58)
    require((old['protocol'],old['source_47'],old['crosses'])==(profiles.PLAN,profiles.SOURCE,base['unique_crosses'])
            and len(old['segments'])==82 and len(old['cells'])==60, 'PROFILE58')
    return base, old


def rankings(height, absolute):
    scale = rank._median(sorted(absolute)) if len(absolute)>=rank.MINIMUM else None
    if scale is None:
        result = dict(verdict='UNPROVEN', reason='RANK59_FEWER_THAN_20_PRIOR_CROSSES', scale=None, ratio=None)
    elif scale <= 0:
        result = dict(verdict='UNPROVEN', reason='RANK59_ZERO_REFERENCE_MEDIAN', scale=scale, ratio=None)
    else:
        ratio = Fraction(abs(height))/Fraction(scale)
        verdict, reason = ('NEAR','AT_OR_BELOW_MEDIAN') if ratio<=1 else ('FAR','ABOVE_MEDIAN')
        result = dict(verdict=verdict,reason='RANK59_'+reason,scale=scale,ratio=str(ratio))
    return result, contrast.classify(height, absolute)


def context(tape, cross, bar, previous):
    sign = 1 if cross['direction']=='LONG' else -1
    price = sign*(D(bar['close'])-D(bar['ema']))>0 if bar['ema'] is not None else None
    slope = sign*D(bar['ema_slope'])>0 if bar['ema_slope'] is not None else None
    require((bar['close'],bar['ema'],bar['ema_slope']) == (cross['close'],cross['ema'],cross['ema_slope']),
            'LOCAL_SOURCE')
    if slope is not None:
        require(previous['epoch']==bar['epoch'] and previous['ema'] is not None
                and D(bar['ema'])-D(previous['ema']) == D(bar['ema_slope']), 'LOCAL_SLOPE')
    if cross['frequency'] not in universe.UPPER:
        return dict(price_aligned=price,slope_aligned=slope,adjacent='DAILY_UPPER_NOT_REGISTERED')
    upper = universe.UPPER[cross['frequency']]
    require(cross['adjacent_frequency']==upper, 'ADJACENT_FREQUENCY')
    at = e.AT(cross['bar_end'])
    pair = tape.pair(upper, at, earlier=True)
    adjacent = cross['adjacent']
    if not pair:
        require(adjacent['status']!='VERIFIED', 'ADJACENT_MISSING')
        return dict(price_aligned=price,slope_aligned=slope,adjacent=adjacent['status'])
    a,b = pair
    upper_price, upper_slope = D(b['close'])-D(b['ema']), D(b['ema'])-D(a['ema'])
    require(adjacent['status']=='VERIFIED'
            and (adjacent['source'],adjacent['previous_source'],adjacent['confirmed_at']) ==
            (b['source'],a['source'],b['confirmed_at'])
            and e.AT(a['confirmed_at']) < e.AT(b['bar_end']) <= e.AT(b['confirmed_at']) < at
            and (D(adjacent['close_minus_ema']),D(adjacent['ema_slope'])) == (upper_price,upper_slope),
            'ADJACENT_CLOCK_OR_PRICE')
    return dict(price_aligned=price, slope_aligned=slope,
                adjacent='ALIGNED' if sign*upper_price>0 and sign*upper_slope>0 else 'OTHER')


def slices(flags):
    yield 'all'
    if flags['price_aligned']:
        yield 'price_aligned'
    if flags['slope_aligned']:
        yield 'slope_aligned'
    if flags['price_aligned'] and flags['slope_aligned']:
        yield 'local_aligned'
        if flags['adjacent']=='ALIGNED':
            yield 'local_adjacent_aligned'


def tally():
    return {side:{key:dict(pairs=Counter(),rank59_unproven=Counter(),contrast72_unproven=Counter())
                  for key in SLICES} for side in SIDES}


def add(tallies, row):
    one,two = row['rank59'],row['contrast72']
    for scope in slices(row['context']):
        groups = tallies[row['direction']][scope]
        groups['pairs'][one['verdict']+'/'+two['verdict']]+=1
        for model, finding in (('rank59',one),('contrast72',two)):
            if finding['verdict']=='UNPROVEN':
                groups[model+'_unproven'][finding['reason']]+=1


def scan_frequency(segment, frequency, tape, seen):
    stream = segment['frequencies'][frequency]
    bars, crosses = stream['bars'], segment['crossings'][frequency]
    dates, coverage = profiles._endpoint_metrics(segment, stream)
    product, contract = segment['product'], segment['physical_contract']
    model = rank.q75.CrossTape(bars, contract=contract, frequency=frequency)
    owned = {at for at,row in zip(dates,bars,strict=True) if row['phase']=='OWNED'}
    expected = [at for at in model.targets if at in owned]
    require(expected==[e.AT(cross['bar_end']) for cross in crosses], 'COMPLETE_TARGET_SET')
    counts, contexts = tally(), Counter()
    snapshot = sha256()
    audit, previous_endpoint, first_divergence = [], None, None
    samples = {0,len(crosses)//2,len(crosses)-1} if crosses else set()
    first_result = set()
    for n,cross in enumerate(crosses):
        at = expected[n]
        bar_index = bisect_left(dates,at)
        bar,previous = bars[bar_index],bars[bar_index-1]
        epoch,target = model.targets[at]
        end = bisect_left(model.ends[epoch],at)
        prior = model.crosses[epoch][:end]
        require(bar_index>=1 and target['source']==cross['source']==bar['source']
                and target['previous_source']==previous['source'] and previous['epoch']==bar['epoch']
                and e.AT(previous['confirmed_at'])<at<=e.AT(cross['confirmed_at'])==target['known_at']
                and (cross['product'],cross['physical_contract'],cross['frequency'],cross['trading_day'],cross['direction'])
                ==(product,contract,frequency,bar['trading_day'],target['direction'])
                and D(cross['height']).quantize(rank.transfer.RESOLUTION)==target['height'].quantize(rank.transfer.RESOLUTION),
                'CROSS_IDENTITY')
        identity = product,contract,frequency,at
        require(identity not in seen and all(x['known_at']<at for x in prior), 'PREVIOUS_CLOCK_OR_DUPLICATE')
        seen.add(identity)
        one,two = rankings(target['height'], [abs(x['height']) for x in prior])
        flags = context(tape,cross,bar,previous)
        row = dict(at=at,known_at=target['known_at'],direction=target['direction'],day=cross['trading_day'],
                   source=target['source'],previous_source=target['previous_source'],segment=bar['epoch'],
                   height=target['height'],count=end,last_reference=prior[-1]['known_at'] if prior else None,
                   context=flags,rank59=one,contrast72=two)
        for method in ('rank59','contrast72'):
            if row[method]['verdict']!='UNPROVEN' and method not in first_result:
                samples.add(n)
                first_result.add(method)
        if n in samples:
            # Two independent original implementations are called only on these raw-bar prefixes.
            prefix = bars[:bar_index+1]
            old = rank.RankTape(prefix, contract=contract, frequency=frequency).evaluate(cross)
            new = contrast.ContrastTape(prefix, contract=contract, frequency=frequency).evaluate(cross)
            for calculated,result in ((one,old),(two,new)):
                require(all(calculated[k]==result[k] for k in calculated)
                        and (result['target_source'],result['count'],result['last_reference'])==
                        (row['source'],row['count'],row['last_reference']), 'PREFIX_PARITY')
            audit.append(row)
        snapshot.update(universe._bytes(row)+b'\n')
        add(counts,row)
        contexts[flags['adjacent']]+=1
        if flags['price_aligned'] is None or flags['slope_aligned'] is None:
            contexts['LOCAL_UNPROVEN']+=1
        if first_divergence is None and one['verdict']!=two['verdict']:
            first_divergence=row
        previous_endpoint=row
    coverage['prefix_checks']=len(audit)
    return dict(crosses=len(crosses),coverage=coverage,table=counts,context=contexts,
                cross_projection=snapshot.hexdigest(),last_cross=previous_endpoint,
                first_disagreement=first_divergence,prefix_audit=audit)


def summaries(items):
    table, coverage, gaps, statuses, context_counts = tally(), Counter(), Counter(), Counter(), Counter()
    for item in items:
        context_counts.update(item['context'])
        coverage.update({k:item['coverage'][k] for k in profiles.COVERAGE})
        gaps.update(item['coverage']['quality_gaps'])
        statuses[item['coverage']['source_status']]+=1
        for side in SIDES:
            for scope in SLICES:
                for k, v in table[side][scope].items():
                    v.update(item['table'][side][scope][k])
    for direction in table.values():
        for scope in direction.values():
            pairs = scope['pairs']
            scope.update(total=sum(pairs.values()), disagreements=sum(v for k,v in pairs.items()
                         if k.split('/')[0]!=k.split('/')[1]))
            scope['rank59'] = {x:sum(v for k,v in pairs.items() if k.startswith(x+'/')) for x in profiles.LABELS}
            scope['contrast72'] = {x:sum(v for k,v in pairs.items() if k.endswith('/'+x)) for x in profiles.LABELS}
    return dict(coverage=dict(coverage, quality_gaps=gaps, source_status=statuses), contexts=context_counts,
                directions=table, crosses=sum(item['crosses'] for item in items), segments=len(items))


def build(output=OUTPUT):
    index, old = protocol()
    known = {x['receipt']:x for x in old['segments']}
    summary, members, cells, totals = [], [], defaultdict(list), {}
    seen, prefixes = set(), {}
    for window in profiles.WINDOWS:
        info = index['windows'][window]
        require(not info['missing'] and len(info['receipts'])==info['segments'], 'MEMBERS')
        by_freq = defaultdict(list)
        cross_window_checks = 0
        for link in info['receipts']:
            segment = profiles._local_segment(window, link)
            meta = known[link['receipt']]
            product,contract = segment['product'],segment['physical_contract']
            require((meta['window'],meta['product'],meta['contract'],meta['source_47']) ==
                    (window,product,contract,link['sha256']), 'MATCH58_MEMBER')
            tape = e.Tape(segment)
            all_freq = {}
            for freq in profiles.FREQUENCIES:
                scope = product,contract,freq
                raw = segment['frequencies'][freq]['bars']
                if raw:
                    if scope in prefixes:
                        last,hashcode = prefixes[scope]
                        require(raw[-1]['bar_end']>=last and
                                universe._bar_prefix([r for r in raw if r['bar_end']<=last])==hashcode,
                                'CROSS_WINDOW_PREFIX')
                        cross_window_checks+=1
                    prefixes[scope] = raw[-1]['bar_end'], universe._bar_prefix(raw)
                value = scan_frequency(segment,freq,tape,seen)
                all_freq[freq] = value
                reduced = {k:value[k] for k in ('crosses','coverage','table','context')}
                cells[product,freq].append((window,reduced))
                by_freq[freq].append(reduced)
            identity = dict(meta, source_58=meta['sha256'])
            identity.pop('sha256')
            pin = profiles._store(output/'segments', dict(protocol=PLAN, identity=identity, frequencies=all_freq))
            members.append(dict(identity, sha256=pin))
        require(cross_window_checks==info['cross_window_prefix_checks'], 'CROSS_WINDOW_COUNT')
        totals[window] = {f:summaries(by_freq[f]) for f in profiles.FREQUENCIES}
        for f,result in totals[window].items():
            reference = old['by_window_frequency'][window][f]
            require(result['crosses']==reference['crosses']==info['totals'][f]['crosses']
                    and result['coverage']['owned_complete']==reference['coverage']['owned_complete']
                    and result['coverage']['quality_gaps']==reference['coverage']['quality_gaps'], 'WINDOW_COVERAGE')
    require(len(seen)==12734==old['crosses'] and len(members)==len(known)==82 and len(cells)==60, 'UNIVERSE_TOTALS')
    for product in profiles.PRODUCTS:
        for freq in profiles.FREQUENCIES:
            data = cells[product,freq]
            summary.append(dict(product=product,frequency=freq,total=summaries([x for _,x in data]),
                                windows={w:summaries([x for win,x in data if win==w]) for w in profiles.WINDOWS}))
    return profiles._store(output,dict(protocol=PLAN,basis=(rank.POLICY,contrast.POLICY),
        source47=profiles.SOURCE,source58=SOURCE_58,crosses=len(seen),segments=members,cells=summary,
        by_window_frequency=totals))


def read_index(digest, output=OUTPUT):
    report = profiles._read(output/(profiles._digest(digest)+'.json'),digest)
    require((report['protocol'],report['source47'],report['source58'],report['crosses'])==
            (PLAN,profiles.SOURCE,SOURCE_58,12734) and len(report['cells'])==60 and len(report['segments'])==82,
            'INDEX_IDENTITY')
    return report


def ema21_alignment(price_delta, slope, direction):
    """Compare recorded signs exactly and report the six-decimal EMA error separately."""
    if price_delta is None or slope is None:
        return None
    require(direction in SIDES, 'EMA21_DIRECTION')
    side = 1 if direction=='LONG' else -1
    price_sign, slope_sign = price_delta.compare(0), slope.compare(0)
    # With round-to-six-decimal EMA fields, 11*EMA_t - 10*EMA_prev can err by 21/2 ulps.
    scaled_slope = 10*slope
    return dict(price_aligned=price_sign==side, slope_aligned=slope_sign==side,
                signs_differ=price_sign!=slope_sign, price_delta=price_delta,slope=slope,
                residual=abs(price_delta-scaled_slope),
                near_rounding_boundary=min(abs(price_delta),abs(scaled_slope))<=EMA21_ROUNDING_RESIDUAL)


def _record_alignment(result, maximum, layer, finding):
    if finding is None:
        result[layer]['missing']+=1
        return
    counts = result[layer]
    counts['compared']+=1
    counts['price_aligned']+=finding['price_aligned']
    counts['slope_aligned']+=finding['slope_aligned']
    counts['both_aligned']+=finding['price_aligned'] and finding['slope_aligned']
    counts['sign_mismatches']+=finding['signs_differ']
    counts['direction_mismatches']+=finding['price_aligned']!=finding['slope_aligned']
    counts['near_rounding_boundary']+=finding['near_rounding_boundary']
    counts['residual_above_rounding_bound']+=finding['residual']>EMA21_ROUNDING_RESIDUAL
    maximum[layer] = max(maximum[layer], finding['residual'])


def audit_alignment(digest=SEALED, output=OUTPUT):
    """Read back fixed inputs and check EMA direction facts against the sealed subset totals."""
    index, _ = protocol()
    frozen = read_index(digest, output)
    members = {row['receipt']:row['source_47'] for row in frozen['segments']}
    totals = {layer:Counter(missing=0) for layer in ('local','adjacent')}
    maximum = dict.fromkeys(totals, D(0))
    grouped, mismatches = defaultdict(Counter), []
    for window in profiles.WINDOWS:
        for link in index['windows'][window]['receipts']:
            require(members[link['receipt']]==link['sha256'], 'EMA21_MEMBER')
            part = profiles._local_segment(window, link)
            tape = e.Tape(part)
            for frequency, crosses in part['crossings'].items():
                for cross in crosses:
                    at, side = e.AT(cross['bar_end']), cross['direction']
                    pair = tape.pair(frequency, at)
                    require(pair is not None, 'EMA21_TARGET')
                    previous, bar = pair
                    flags = context(tape, cross, bar, previous)
                    local = ema21_alignment(D(bar['close'])-D(bar['ema']) if bar['ema'] is not None else None,
                                            D(bar['ema_slope']) if bar['ema_slope'] is not None else None, side)
                    upper = cross['adjacent']
                    adjacent = (ema21_alignment(D(upper['close_minus_ema']),D(upper['ema_slope']),side)
                                if upper['status']=='VERIFIED' else None)
                    for layer,finding in (('local',local),('adjacent',adjacent)):
                        _record_alignment(totals,maximum,layer,finding)
                        if finding is not None and finding['signs_differ']:
                            mismatches.append(dict(layer=layer,contract=part['physical_contract'],frequency=frequency,
                                at=at,source=bar['source'] if layer=='local' else upper['source'],**finding))
                    if local is not None:
                        require((local['price_aligned'],local['slope_aligned'])==
                                (flags['price_aligned'],flags['slope_aligned']), 'EMA21_LOCAL_FLAGS')
                    if adjacent is not None:
                        require((adjacent['price_aligned'] and adjacent['slope_aligned'])==
                                (flags['adjacent']=='ALIGNED'), 'EMA21_ADJACENT_FLAGS')
                    grouped[window,frequency,side].update(slices(flags))
    for window,periods in frozen['by_window_frequency'].items():
        for frequency,total in periods.items():
            for side, data in total['directions'].items():
                require(all(grouped[window,frequency,side][scope]==data[scope]['total'] for scope in SLICES),
                        'EMA21_SEALED_SCOPE')
    require(all(counts['compared']+counts['missing']==frozen['crosses'] for counts in totals.values()),
            'EMA21_SCOPE')
    return dict(inventory=digest, residual_rounding_bound=EMA21_ROUNDING_RESIDUAL, mismatches=mismatches,
                **{layer:dict(counts,max_residual=maximum[layer]) for layer,counts in totals.items()})


if __name__ == '__main__':
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit-alignment', action='store_true')
    args = parser.parse_args()
    print(json.dumps(universe._wire(audit_alignment()),ensure_ascii=False,sort_keys=True)
          if args.audit_alignment else build())
