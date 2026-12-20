"""Evaluate the fixed A24 library on separately answered, already opened short charts."""

from base64 import b64decode
from bisect import bisect_left
from collections import Counter
from dataclasses import replace
from decimal import Decimal as D
from hashlib import sha256
import json
from zoneinfo import ZoneInfo

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_evidence90 as audit90
from scripts.research import subing_original_periods90 as periods


ROOT = audit90.ROOT
cohort = audit90.frontier.anchors
distance = periods.distance
PLAN = '5aa3f8030618e40a69d8bf9e7ac196235dfe45de964ce78f4feb24173db30607'
POLICY = 'subing_original91_fixed_external_short_a24_v1'
MARKET90 = '33ffb89a4382cff8466712a40c427d4a08ada333c9c457949ed9fa0b375e61b4'
PAGES = {
    'K': ('output/subing-original-short-09/public/review-05.html',
          'bc43824d7f32c4a4578ea9c5c87304c18a9717455776aa82d22eb99661e55b1b', 8),
    'U': ('output/subing-original-evidence-23/short/public/review-10.html',
          'f7cc2908f990f323c06cf56d819e617caceb5288ac163d274282865e66a05a2b', 6),
    'V': ('output/subing-original-evidence-35/short/public/review-35.html',
          '0567646d4a76f184c04f71db39cef9af344090744c5b918e422f8421a01f0f26', 6),
}
V_LOCK = '69fa6734ffa773cae21ed737f7fc94906548c5e1252acbd8e812247c0656e807'
REVISION = '207f744004685dc796a3d63ef70d2bbe8395236c00b702e6a756abac198d8f40'
SCOPES = {('jm','30m'),('jm','60m'),('sa','30m')}
MODES = (distance.DAY,distance.EARLY,distance.OTHER,distance.BOTH,distance.LIVE)
TZ = ZoneInfo('Asia/Shanghai')
ROUNDING = D('.001')


def require(ok, reason):
    if not ok:
        raise ValueError('TRANSFER91_'+reason)


def check_plan():
    raw = (ROOT/'docs/research/subing-original-transfer91.md').read_bytes()
    head, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(head).hexdigest()==PLAN,'PLAN')


def pages():
    result = {}
    for arm,(path,pin,count) in PAGES.items():
        _,sep,body = audit90.checked(path,pin).decode().partition('const cards=')
        require(sep,'PAGE_CARDS')
        cards,_ = json.JSONDecoder().raw_decode(body)
        require(len(cards)==count,'PAGE_COUNT')
        for number,card in enumerate(cards,1):
            prefix, encoded = card['image'].split(',',1)
            require(prefix=='data:image/svg+xml;base64','FIGURE')
            image = b64decode(encoded,validate=True)
            require(image.startswith(b'<svg'),'SVG')
            result[f'{arm}{number:02}'] = (card,pin,sha256(image).hexdigest())
    return result


def check_figure(case, card, market, adjacent):
    actual, pin, svg = card
    title = actual['title']
    shown = (('焦煤' if market.product=='jm' else '纯碱'), market.contract,
             market.frequency[:-1]+' 分钟')
    require(all(t in title for t in shown) and actual['day']==str(market.trading_day)
            and actual['end']==market.bar_end.astimezone(TZ).strftime('%Y-%m-%d %H:%M')
            and D(actual['cross'])==market.height.quantize(ROUNDING)
            and D(actual['ratio'])==(market.volume/market.previous_volume).quantize(ROUNDING),
            case+'_PUBLIC_FACTS')
    name = '日线' if adjacent.average.bar.frequency=='1d' else '60 分钟'
    visible, = (row for row in actual['backgrounds'] if row['name']==name)
    require(visible['time']==adjacent.average.bar.bar_end.astimezone(TZ).strftime('%Y-%m-%d %H:%M'),
            case+'_PUBLIC_UPPER_CLOCK')
    return dict(page=pin,figure=svg,adjacent_display=visible)


def physical_key(market):
    return market.product, market.contract.split('.')[0], market.frequency, market.bar_end


def deduplicate(rows):
    unique, duplicates = {}, []
    for record in rows:
        facts, reviewed = record['facts'], record['reviewed']
        market = facts.market
        key = physical_key(market)
        if key not in unique:
            unique[key] = record
            continue
        same = unique[key]
        require(same['facts']==facts and same['reviewed']==reviewed,'CONFLICTING_DUPLICATE')
        duplicates.append(dict(duplicate=record['case'],retained=same['case']))
    return list(unique.values()), duplicates


def _tape_cache(keys, cohort_by_case):
    identities = set()
    for key in keys.values():
        upper = '1d' if key[2]=='60m' else '60m'
        identities.update((key[0],key[1],freq) for freq in ('15m',key[2],upper))
    features = cohort.cohort.rank59.transfer._features_catalog(identities)
    cache = {}
    for case, key in keys.items():
        pin = cohort_by_case[case]['market']
        upper = '1d' if key[2]=='60m' else '60m'
        tag = key[0],key[1],key[2],pin
        if tag not in cache:
            streams = {}
            for f in ('15m',key[2],upper):
                bars, = (bars for digest,bars in features[key[0],key[1],f] if digest==pin)
                streams[f] = dict(bars=bars)
            cache[tag] = periods.adm.TAPE(dict(product=key[0],physical_contract=key[1],frequencies=streams))
    return cache


def inputs():
    inventory = audit90.inventory()['rows']
    cards = pages()
    added = {r['case']:r for r in inventory}
    require(cards.keys()<=added.keys(),'APPROVED_CASES')
    excluded = [dict(case=r['case'],group=r['group'],reason='OTHER_DIRECTION' if r['group'][2]=='LONG'
                     else 'NONINDEPENDENT_HISTORICAL_CALIBRATION') for r in inventory if r['case'] not in cards]
    data85 = cohort.cohort.archive.anchor67.read(cohort.cohort.OUTPUT,cohort.COHORT)
    targets = {r['case_ids'][0]:r for r in data85['rows'] if r['case_ids'][0] in cards}
    keys = {case:tuple(r['key']) for case,r in targets.items()}
    require(len(cards)==len(keys)==20,'CASE_SCOPE')
    tapes = _tape_cache(keys,targets)
    report27 = json.loads(audit90.checked('output/subing-original-evidence-27/entry/report-v2.json',
                                        audit90.CERTIFIED27))
    old = report27['shorts']['charts']
    report39 = json.loads(audit90.checked('output/subing-original-evidence-39/short/report.json',
                                        audit90.CERTIFIED39))
    v39 = report39['items']
    v35 = json.loads(audit90.checked('output/subing-original-evidence-35/short/private/predictions.json',
                                    V_LOCK))['data']['records']
    a25 = audit90.checked('output/subing-original-owner-review/'+REVISION+'.txt',REVISION).decode()
    require(any(line.startswith('[A25]') and '不应该开空' in line for line in a25.splitlines()),'A25_REVISION')
    frozen = periods.chain.read(periods.OUTPUT/'signals',MARKET90)
    require(frozen['summary']['library']==periods.adm.LIBRARY and len(frozen['rows'])==2555,'MARKET90')
    jm = {(x['contract'],x['frequency'],periods.AT(x['at'])):x for x in frozen['rows']}
    result = []
    for case in cards:
        product, contract, freq, day, clock, side = key = keys[case]
        require((product,freq) in SCOPES and side=='SHORT' and day<='2026-03-31',case+'_SCOPE')
        receipt = targets[case]
        pin = receipt['market']
        tape = tapes[product,contract,freq,pin]
        at = periods.AT(clock)
        previous,current = tape.pair(freq,at)
        market = cohort.physical(key,receipt,previous,current)
        cross = dict(current,product=product,physical_contract=contract,frequency=freq,direction=side,
                     height=market.height)
        bound = periods.gate.inputs(tape,cross)
        require(bound==periods.gate.inputs(periods.prefix(tape,cross),cross),case+'_CAUSAL_PREFIX')
        facts,adjacent,_,upper = bound
        require(facts.market==replace(market,daily_regime='UNKNOWN'),case+'_PHYSICAL_BIND')
        require(adjacent is not None and adjacent.average.bar.confirmed_at<market.bar_end,case+'_ADJACENT')
        page = check_figure(case,cards[case],market,adjacent)
        upper_f = adjacent.average.bar.frequency
        _,upper_bar = tape.pair(upper_f,at,earlier=True)
        page_upper = page['adjacent_display']
        require(D(page_upper['close'])==D(upper_bar['close']).quantize(D('.01'))
                and D(page_upper['ema'].split(' → ')[-1])==D(upper_bar['ema']).quantize(D('.01')),
                case+'_UPPER_FIGURE')
        period90 = None
        if product=='jm':
            saved = jm[contract,freq,at]
            require((saved['source'],saved['previous_source'],saved['side'],periods.AT(saved['confirmed_at']),
                     D(saved['height']),D(saved['close'])) ==
                    (market.source,market.previous_source,side,market.confirmed_at,market.height,market.close)
                    and saved['upper']==_wire(upper),case+'_PERIODS90')
            period90 = dict(action=saved['action'],reason=saved['reason'])
        reviewed = added[case]['label']
        if case.startswith('V'):
            known = v39[case]
            sealed = v35[case]
            require(sealed['input_sha256']==known['input_sha256'] and D(known['local_ema_delta'])==market.slope
                    and known['answers']['near']['status']=='SCORED' and known['answers']['near']['human']==reviewed
                    and known['answers']['actual']['status']==known['answers']['equal']['status']=='SCORED',
                    case+'_V_SOURCE')
            actual,equal = (known['answers'][field]['human'] for field in ('actual','equal'))
            originals = dict(answer=report39['source_sha256'], question_lock=V_LOCK, input=sealed['input_sha256'])
        else:
            known = old[case]
            require(D(known['facts']['close'])==market.close and D(known['facts']['volume'])==market.volume
                    and D(known['facts']['previous_volume'])==market.previous_volume
                    and periods.AT(known['facts']['previous_end'])==market.previous_end
                    and known['owner_geometry']==reviewed,case+'_KU_SOURCE')
            actual,equal = known['owner_actual'],known['owner_equal']
            originals = dict(answer=report27['answer_sources']['K' if case.startswith('K') else '10'])
        corrected = ('DO_NOT_OPEN','DO_NOT_OPEN') if case=='U01' else (actual,equal)
        result.append(dict(case=case,facts=facts,adjacent=adjacent,reviewed=reviewed,
                           original=(actual,equal), corrected=corrected, market_sha256=pin,
                           figure=page, upper=upper, evidence=added[case]['source'],
                           original_sources=originals, correction=REVISION if case=='U01' else None,
                           period90=period90, prefix_verified=True))
    unique, duplicates = deduplicate(result)
    return unique, excluded, duplicates


def predict(facts, library, mode):
    selected = distance.selection(facts, library, mode)
    proof = distance.explain(facts,selected)
    return {key:proof[key] for key in ('geometry','near','far')} | dict(
        eligible=tuple(sorted(r.anchor.identity for r in selected)),
        classes=sorted({r.anchor.geometry for r in selected}))


def grade(expected, observed):
    if observed['geometry']=='CONFLICT':
        return 'CONFLICT'
    if observed['geometry']=='UNPROVEN':
        return 'ABSTAIN'
    return 'MATCH' if observed['geometry']==expected else 'ERROR'


def review(records, library):
    evaluated = {physical_key(row['facts'].market) for row in records}
    anchors = {physical_key(label.anchor.market) for label in library}
    require(evaluated.isdisjoint(anchors), 'LIBRARY_OVERLAP')
    scored = []
    for row in records:
        facts = row['facts']
        m = facts.market
        decisions = {mode:predict(facts,library,mode) for mode in MODES}
        require(not decisions[distance.LIVE]['eligible'],'HISTORICAL_ACTIVATION')
        original = distance.entry.evaluate_entry(facts,(),as_of=m.confirmed_at,adjacent=row['adjacent'])
        require(original.intent is None and original.geometry=='UNPROVEN','DIRECTION_SCOPE')
        if row['period90'] is not None:
            require(row['period90']==dict(action=original.action,reason=original.reason),'PERIOD90_DIRECTION')
        veto = original.action=='DO_NOT_OPEN'
        direction = dict(action=original.action,reason=original.reason,
                         original_open_conflict=veto and row['original'][0]=='OPEN_SHORT',
                         corrected_open_conflict=veto and row['corrected'][0]=='OPEN_SHORT',
                         original_equal_open_conflict=veto and row['original'][1]=='OPEN_SHORT',
                         corrected_equal_open_conflict=veto and row['corrected'][1]=='OPEN_SHORT',
                         original_observe_difference=veto and row['original'][0]=='OBSERVE')
        scored.append({k:v for k,v in row.items() if k not in ('facts','adjacent')} | dict(
            contract=m.contract,product=m.product,frequency=m.frequency,side=facts.side,day=m.trading_day,
            at=m.bar_end,confirmed_at=m.confirmed_at,height=m.height,close=m.close,local_slope=m.slope,
            source=m.source,previous_source=m.previous_source,decisions=decisions,direction=direction))
    return scored


def abstention(observed):
    categories = {
        (): 'NO_SAME_SCOPE_DONOR',
        ('NEAR',): 'NO_FAR_DONOR',
        ('FAR',): 'NO_NEAR_DONOR',
        ('FAR','NEAR'): 'TWO_DISTANCES_UNPROVEN',
    }
    return categories[tuple(observed['classes'])]


def summarize(rows):
    groups = {'all':rows}
    groups.update({f'{p}:{f}':[r for r in rows if (r['product'],r['frequency'])==(p,f)] for p,f in sorted(SCOPES)})
    result = {}
    for name,charts in groups.items():
        result[name] = {}
        for mode in MODES:
            findings = [(r['reviewed'],r['decisions'][mode]) for r in charts]
            outcomes = [(grade(geometry,d),d) for geometry,d in findings]
            result[name][mode] = dict(n=len(charts), outcomes=Counter(outcome for outcome,_ in outcomes),
                abstention_causes=Counter(abstention(d) for outcome,d in outcomes if outcome=='ABSTAIN'))
    return result


def study():
    check_plan()
    raw, excluded, duplicates = inputs()
    library = distance.load_library(periods.adm.LIBRARY)
    require(len(library)==30,'LIBRARY_SCOPE')
    scored = review(raw,library)
    return dict(protocol=PLAN,policy=POLICY,market90=MARKET90,library=periods.adm.LIBRARY,
                rows=scored,excluded=excluded,duplicates=duplicates,summary=summarize(scored),
                sha256=payload_hash(scored))


if __name__ == '__main__':
    print(json.dumps(_wire(study()),ensure_ascii=False,sort_keys=True))
