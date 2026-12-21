"""Replay one causal price and participation diagnostic around the frozen Original answers."""
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256

from app.market_data.aggregation import SessionWindow, bucket_window_for_bar
from app.market_data.domain import BarFrequency, SeriesKind, SeriesQuery
from app.market_data.research_inputs import _wire, payload_hash, validate_series
from scripts.research import subing_adaptive_adjacent60 as previous

s = previous.decisions
W = previous.W
PLAN = '9f86adbca8d0e8d1d5eb63fbf9e330f37b8dc5e13274d09a7cefae1821da5d97'
POLICY = 'subing_adaptive61_reclaimed_local_average_and_minute_volume_v1'
SOURCE = 'b3033bc1ea867418e556d2a5dff1996b26c8409862932adc1fd3e56db4e3344b'
BOX = 'aa51aa540905b2a588976e56cf59fd751e252ae675ee9c42554e8447a6a6e420'
REVIEW03 = '79a506c6cd63d5fb3071cb5463f636f9cdb236a0a5d6930719af82b0ca8054c4'
QUESTION03 = '81cfe31ba6290d127c6462b52de3ca15ee33b916a2e35c8f770173ab96c8cf2c'
OUT = previous.OUTPUT.parent.parent / 'subing-adaptive-61/volume'
TRACKS = ('a23_priority', 'historical_price_volume')
SA_DURATION = 'b0d2eaab4836a99e6786981011c4b2af7107afde061c6e679713e081772026bd'


def check(ok, key):
    if not ok:
        raise ValueError('VOLUME61_' + key)


def compare(base, market, supplied_volume, duration):
    """Evaluate a synthetic or real quantity on the same confirmed price and clock facts."""
    side = market['side']; sign = 1 if side == 'LONG' else -1
    check(side in ('LONG','SHORT') and all(v.is_finite() for v in (
        supplied_volume, market['previous_volume'], market['slope'], market['close_minus_ema'],
        market['previous_close_minus_ema'])) and supplied_volume >= 0 and market['previous_volume'] >= 0,
        'MARKET_SHAPE')
    newly_reclaimed = sign * market['previous_close_minus_ema'] <= 0 < sign * market['close_minus_ema']
    raw_ratio = Fraction(supplied_volume) / Fraction(market['previous_volume']) if market['previous_volume'] else None
    normalized = None
    if duration and raw_ratio is not None:
        last_minutes, current_minutes = duration['minutes']
        check(type(last_minutes) is type(current_minutes) is int and 0 < last_minutes <= int(market['frequency'][:-1])
              and 0 < current_minutes <= int(market['frequency'][:-1]), 'DURATION')
        normalized = raw_ratio * last_minutes / current_minutes
    technically_open = base['action'] == 'OPEN_'+side
    if not technically_open:
        reason = 'EXISTING_TECHNICAL_GATE'
    elif base['geometry'] != 'NEAR' or sign * market['slope'] <= 0:
        reason = 'INDEPENDENT_GEOMETRY_OR_SLOPE_MISSING'
    elif not newly_reclaimed:
        reason = 'NO_FRESH_LOCAL_EMA_RECLAIM'
    elif normalized is None:
        reason = 'MINUTE_VOLUME_UNPROVEN'
    elif normalized < 1:
        reason = 'FRESH_RECLAIM_WITH_LOWER_MINUTE_VOLUME'
    else:
        reason = 'FRESH_RECLAIM_WITHOUT_LOWER_MINUTE_VOLUME'
    alternative = base.copy()
    if reason == 'FRESH_RECLAIM_WITH_LOWER_MINUTE_VOLUME':
        alternative.update(action='OBSERVE', category='WAIT', first=reason)
    check(not alternative['action'].startswith('OPEN_') or alternative['action'] == base['action'], 'PRESERVE_NO_OPEN')
    return dict(a23_priority=base.copy(), historical_price_volume=alternative, reason=reason,
                fresh_reclaim=newly_reclaimed, raw_ratio=str(raw_ratio) if raw_ratio is not None else None,
                minute_ratio=str(normalized) if normalized is not None else None,
                supplied_volume=supplied_volume, volume_proof=duration)


def _market(record, catalog):
    product, contract, frequency, day, stamp, side = record['key']
    bars, = (bars for digest,bars in catalog[product,contract,frequency] if digest==record['market'])
    at = previous.transfer._at(stamp)
    ends = {previous.transfer._at(b['bar_end']):i for i,b in enumerate(bars)}
    index = ends[at]
    check(index >= 1,'PREDECESSOR')
    prior, target = bars[index-1:index+1]
    facts = record['facts']
    prior_known, known = (previous.transfer._at(r['confirmed_at']) for r in (prior,target))
    check(prior['completed'] and target['completed'] and prior['quality']==target['quality']=='VERIFIED' and
          prior['epoch']==target['epoch'] and prior['source']==record.get('proof60',{}).get('previous_source') and
          target['phase']=='OWNED' and (target['source'],target['trading_day'])==(facts['source'],day) and
          previous.transfer._at(prior['bar_end']) <= prior_known < at <= known == previous.transfer._at(facts['known']),
          'MANIFEST_TARGET')
    actual, last = D(target['volume']), D(prior['volume'])
    current_ema, prior_ema = D(target['ema']), D(prior['ema'])
    check((actual,last,current_ema-prior_ema)==(D(facts['volume']),D(facts['previous_volume']),D(facts['local_slope'])),
          'MARKET_PARITY')
    return dict(key=tuple(record['key']),product=product,contract=contract,frequency=frequency, side=side,
                at=at,known=known,source=target['source'],previous_source=prior['source'],
                previous_at=previous.transfer._at(prior['bar_end']),previous_day=prior['trading_day'],
                previous_known=prior_known, volume=actual,previous_volume=last, slope=current_ema-prior_ema,
                close_minus_ema=D(target['close'])-current_ema, previous_close_minus_ema=D(prior['close'])-prior_ema)


def _legacy_durations(archive, markets):
    result = {}
    for name, row in archive['shorts']['charts'].items():
        if not isinstance(row.get('facts'),dict) or not row['facts']['duration_pair']:
            continue
        raw = row['facts']
        key = s.a._old_key(raw,'SHORT')
        if key not in markets:
            continue
        market = markets[key]
        stats = raw['duration_pair']
        check((D(raw['volume']),D(raw['previous_volume']),previous.transfer._at(raw['previous_end']))==
              (market['volume'],market['previous_volume'],market['previous_at']), 'DURATION_27_MARKET')
        result[key] = dict(minutes=stats[:2], source=s.a.archive.SOURCES[27][1], evidence='VERIFIED_27_PHYSICAL_BUCKETS',
                           id=name, normalized_ohlcv=False)
    return result


def _archived_durations(available, digest, archive, source_kind):
    verdicts = {}
    by_day = {(key[1],key[3]) for key in available} | {(key[1],f['previous_day']) for key,f in available.items()}
    clocks = {(row.contract,str(row.sessions[0].trading_day)):row.sessions for row in archive.calendar
              if (row.contract,str(row.sessions[0].trading_day)) in by_day}
    minutes = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m.execution.bar.volume for m in archive.minutes
               if (m.execution.bar.physical_contract,str(m.execution.bar.trading_day)) in by_day}
    for key,fact in available.items():
        proofs = []
        for day, at, volume in ((fact['previous_day'],fact['previous_at'],fact['previous_volume']),
                                (key[3],fact['at'],fact['volume'])):
            sessions = clocks.get((key[1],day),())
            matches = [w for w in sessions if w.start < at <= w.end]
            if len(matches)!=1:
                break
            w, = matches
            bucket = bucket_window_for_bar(SessionWindow(w.start,w.end),key[2],at)
            count = int((bucket.end-bucket.start)/timedelta(minutes=1))
            quantities = [minutes.get((key[1],bucket.start+timedelta(minutes=j))) for j in range(1,count+1)]
            check(bucket.end==at and w.known_at<at and all(q is not None for q in quantities) and
                  sum(quantities)==volume, 'ARCHIVED_BUCKET_IDENTITY')
            proofs.append(dict(minutes=count, start=bucket.start, end=bucket.end, session=w.source_identity))
        if len(proofs)==2:
            verdicts[key] = dict(minutes=[p['minutes'] for p in proofs],source=digest,
                                 evidence=source_kind,buckets=proofs)
    return verdicts


def _fold_durations(markets):
    result = {}
    for n, (_, first, last) in W.tapes.WINDOWS.items():
        available = {key: fact for key,fact in markets.items() if key[0]=='jm' and key[2]=='15m' and first<=s.e.DAY(key[3])<=last}
        if not available:
            continue
        digest = W.TERMS[n]
        result.update(_archived_durations(available,digest,W.execution.read_fold(digest),
                                          'VERIFIED_51_AGGREGATED_PHYSICAL_MINUTE_VOLUME'))
    return result


def _sa_targets(markets):
    return {key: r for key,r in markets.items() if (key[0],key[1],key[2])==('sa','SA2305','30m') and
            key[3] in ('2023-01-03','2023-01-10')}


def capture_sa_readback():
    """Read the four already opened SA 1m buckets with exact bounds, never later bars."""
    parent = s.a.archive._read(f'output/subing-adaptive-60/adjacent/{SOURCE}.json',SOURCE)
    _,_,catalog,_,_ = s.inputs()
    items = {tuple(row['key']):_market(row,catalog) for row in parent['answered']['rows']
             if row['cases'] in (['V05'],['V06'])}
    targets = _sa_targets(items)
    check(len(targets)==2, 'SA_READBACK_SCOPE')
    results = []
    with s.e.universe.local_market() as market:
        for key, fact in sorted(targets.items()):
            proof = []
            for stamp, at, volume in ((fact['previous_day'],fact['previous_at'],fact['previous_volume']),
                                      (key[3],fact['at'],fact['volume'])):
                day = s.e.DAY(stamp)
                windows = [w for w in market.session_windows(symbol='sa',trading_day=day) if w.start<at<=w.end]
                window, = windows
                bucket = bucket_window_for_bar(window,'30m',at)
                expected = market.expected_contract_replay_endpoints(symbol='sa',contract=key[1],frequency='1m',
                    trading_day=day,since=day,after=bucket.start,cutoff=at)
                count = int((bucket.end-bucket.start)/timedelta(minutes=1))
                check(bucket.end==at and expected==tuple((bucket.start+timedelta(minutes=i),day)
                                                         for i in range(1,count+1)), 'SA_ENDPOINTS')
                rows = market.query(SeriesQuery(SeriesKind.CONTRACT,'sa',BarFrequency.M1,bucket.start,at,contract=key[1]))
                validate_series(rows,product='sa',contract=key[1],frequency=BarFrequency.M1,expected=expected)
                check(sum(b.volume for b in rows.bars)==volume,'SA_BUCKET_PENETRATION')
                proof.append(dict(minutes=count,start=bucket.start,end=bucket.end,session=[window.start,window.end],
                                  minute_sha256=payload_hash([b.as_record() for b in rows.bars]),volume=volume))
            results.append(dict(key=key,buckets=proof,target_source=fact['source'],previous_source=fact['previous_source']))
    return s.e.store(OUT/'sources',dict(protocol=PLAN,scope='SA2305_V05_V06_CANONICAL_1M_ONLY',rows=results))


def _sa_durations(markets):
    frozen = s.a.archive._read(f'output/subing-adaptive-61/volume/sources/{SA_DURATION}.json',SA_DURATION)
    targets = _sa_targets(markets)
    check(frozen['protocol']==PLAN and {tuple(r['key']) for r in frozen['rows']}==targets.keys(),'SA_EVIDENCE')
    result = {}
    for row in frozen['rows']:
        key = tuple(row['key']); m = markets[key]; prior,current = row['buckets']
        check((row['target_source'],row['previous_source'],previous.transfer._at(prior['end']),
               previous.transfer._at(current['end']),D(prior['volume']),D(current['volume']))==
              (m['source'],m['previous_source'],m['previous_at'],m['at'],m['previous_volume'],m['volume']), 'SA_BINDING')
        result[key] = dict(minutes=[prior['minutes'],current['minutes']],source=SA_DURATION,
                           evidence='VERIFIED_SA_2023_CANONICAL_MINUTE_VOLUME',buckets=row['buckets'])
    return result


def _source_rows(keys):
    lookup = s.a.original_answers(keys)
    prior, charts, reviewed = (s.a.archive._read(*s.a.archive.SOURCES[i]) for i in (27,37,39))
    equal = defaultdict(list)
    def add(key, name, action, batch):
        if key in keys and action:
            equal[key].append(dict(case=name,batch=batch,action=action,source=s.a.archive.SOURCES[batch][1]))
    for name,row in prior['shorts']['charts'].items():
        if row['owner_equal']:
            add(s.a._old_key(row['facts'],'SHORT'),name,row['owner_equal'],27)
    for name,row in charts['cases'].items():
        key = s.a._old_key(row['market'],row['group'].split(':')[-2])
        for lane,data in row['actions'].items():
            if lane!='actual' and data['original_action'] and Fraction(data['volume']['raw_ratio'])==1:
                add(key,name,data['original_action'],37)
    for name,row in reviewed['items'].items():
        check(row['answers']['equal']['status']=='SCORED','V_EQUAL')
        add(s.a._old_key(row,'SHORT'),name,row['answers']['equal']['human'],39)
    return {k: [dict(item,source=s.a.archive.SOURCES[item['batch']][1]) for item in rs] for k,rs in lookup.items()}, equal, prior


def _technical_score(rows):
    groups = {'all': rows, 'jm15': [r for r in rows if r['key'][2]=='15m'],
              'other': [r for r in rows if r['key'][2]!='15m'], 'v':[r for r in rows if r['cases'] in [[f'V{i:02}'] for i in range(1,7)]]}
    report = {}
    for group,cases in groups.items():
        report[group] = {}
        for era in ('original','revised'):
            report[group][era] = {}
            for lane in ('actual','equal'):
                decided = []
                for row in cases:
                    human = row['human'][era][lane]
                    if human is not None:
                        decided.append(dict(row,**{lane:human},**{k:row['volume_model'][lane][k] for k in TRACKS}))
                report[group][era][lane] = {k:s.score(decided,k,lane) for k in TRACKS}
    return report


def _boxes(rows):
    box = s.a.archive._read(f'output/subing-adaptive-60/box/{BOX}.json',BOX)
    row, = (r for r in rows if r['cases']==['A12b'])
    target, = (r for r in box['targets'] if r['at']==row['key'][4] and r['contract']==row['key'][1])
    old, = (r for r in box['labels']['items'] if r['key']==row['key'])
    check(target['verdict']=='WAIT_NATIVE_CONFIRMED_BOX' and target['p17']=='P17_RANGE_EXIT_CONFIRMED' and
          all(d=={'after':'WAIT_R5_V2_BOX','before':'OPEN_LONG'} for d in target['decisions'].values()) and
          old['human']=='WAIT' and row['human']['original']=={'actual':'OBSERVE','equal':'OPEN_LONG'},'A12B_BOX')
    question = s.a.archive._read('output/subing-original-owner-review/03/question-lock.json',QUESTION03)['charts']['A12b']
    approval = s.a.archive._read('output/subing-original-owner-review/owner-review-03.json',REVIEW03)['answers']['A12']
    check(question['original_answer']=='算0轴，会先观察，成交量一样我会直接开多' and
          previous.transfer._at(question['cutoff'])==previous.transfer._at(target['at']) and
          row['market']['volume']==D(24675) and row['market']['previous_volume']==D(37711), 'A12B_ORIGINAL')
    return dict(source60=BOX, case=row['key'], original_quote=question['original_answer'],
                owner_seal_sha256=question['owner_seal_sha256'], question_sha256=question['question_sha256'],
                approved_followup=approval, followup_sha256=REVIEW03, volume=row['market']['volume'],
                previous_volume=row['market']['previous_volume'], raw_box_predicates=target['decisions'],
                before_both='OPEN_LONG', after_both='WAIT_R5_V2_BOX', before_matching_lane='equal',
                after_matching_lane='actual', explicit_equal_60_score=False)


def _historical_lanes(rows):
    rank = s.a.archive._read(f'output/subing-adaptive-59/rank/{s.SOURCE}.json',s.SOURCE)
    cases = {name:r for r in rows for name in r['cases']}
    lanes, scores = [], {variant: {k:Counter() for k in TRACKS} for variant in ('original','revised')}
    for item in rank['historical_volume']['lanes']:
        row = cases[item['case']]
        market = row['market']; volume = market['volume'] if item['lane']=='actual' else D(item['lane'])
        base = dict(row['adjacent60'],geometry=item['geometry'],action=item['projected_action'])
        base['category'] = s.a.action_class(base['action'])
        check(base['category'] and (not base['action'].startswith('OPEN_') or base['action']=='OPEN_'+market['side']), 'LANE_ACTION')
        projected = compare(base,market,volume,row['duration'])
        for k,source in [('original','original_early'),('revised','original_revised')]:
            for variant in TRACKS:
                val = projected[variant]['action']
                scores[k][variant][s.a.archive._grade(item[source],'UNPROVEN' if val=='WAIT_EVIDENCE' else val)] += 1
        lanes.append(dict(item,model61=projected))
    check(len(lanes)==23,'OLD_LANE_SCOPE')
    return dict(lanes=lanes,scores=scores)


def report():
    root = s.e.universe.ROOT
    raw = (root/'docs/research/subing-adaptive-volume61.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')
    parent = s.a.archive._read(f'output/subing-adaptive-60/adjacent/{SOURCE}.json',SOURCE)
    check(parent['protocol']==previous.PLAN and len(parent['answered']['rows'])==35,'SCOPE')
    _,_,catalog,_,_ = s.inputs()
    parents = parent['answered']['rows']
    markets = {tuple(row['key']):_market(row,catalog) for row in parents}
    actual, equal, legacy = _source_rows(set(markets))
    saved = _legacy_durations(legacy,markets)
    early_jm = {key:m for key,m in markets.items() if key not in saved and key[0]=='jm' and key[3].startswith('2023-')}
    early = {}
    if early_jm:
        digest = W.base.YEAR
        early = _archived_durations(early_jm,digest,W.base.inputs.read_jm(digest,window='2023'),
                                    'VERIFIED_47_JM_2023_PHYSICAL_MINUTE_VOLUME')
    durations = saved | early | _fold_durations(markets) | _sa_durations(markets)
    rows = []
    for row in parents:
        key = tuple(row['key']); prove_actual,prove_equal = actual[key],equal[key]
        check({r['action'] for r in prove_actual}=={row['actual']} and
              {r['action'] for r in prove_equal}==({row['equal']} if row['equal'] else set()),'ANSWER_PARITY')
        market, proof = markets[key], durations.get(key)
        models = {name:compare(row['adjacent60'],market,volume,proof) for name,volume in (
            ('actual',market['volume']),('equal',market['previous_volume'])) if row[name] is not None}
        rows.append(dict(row,market=market,duration=proof,volume_model=models,
                         raw_provenance=dict(actual=prove_actual,equal=prove_equal),
                         human=dict(original=dict(actual=row['actual'],equal=row['equal']),
                                    revised=dict(actual=row['revised_actual'],equal=row['revised_equal']))))
    check(len(rows)==35 and sum(bool(r['human']['original']['equal']) for r in rows)==32,'ANSWER_TOTALS')
    historical = _historical_lanes(rows)
    scores = _technical_score(rows)
    check(scores['all']['original']['actual']['a23_priority']['exact']==22 and
          scores['all']['original']['equal']['a23_priority']['exact']==21,'A23_PRIORITY_REFERENCE')
    return dict(protocol=PLAN,policy=POLICY,source60=SOURCE,independent_score=None,rows=rows,scores=scores,
                historical_volume=historical,box_a12b=_boxes(rows),a23=parent['notes']['A23'],
                durations_proven=len(durations),conflicts=parent['answered']['volume'])


def study(output=OUT):
    return s.e.store(output,report())


if __name__=='__main__':
    print(study())
