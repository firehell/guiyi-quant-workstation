"""Read-only qualification of the two fixed 15-product development windows."""
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import json
import sys

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_coverage44 as coverage
from scripts.research import subing_adaptive_roll47 as roll
from scripts.research import subing_adaptive_universe47 as factors

ROOT, PRODUCTS, FREQ = coverage.ROOT, coverage.TRADING_PRODUCTS, coverage.FREQUENCIES
INDEX = 'b9734a23084a30a6f119a33586d77524fe82c1912e52eed8821f3366f1c47126'
ROLL = '4956257e69c6a17f86c8cd382ca08c89b02139b6bcd8a14ad457354f01a0974d'
FROZEN_JM = {'2023':'b4143310470e49d0fbc57254cce9b38d318e9b61210604753f90be7f649f206c',
             '2024q1':'f77d3730c8b38ec06d0cf719760f7da254bc938120b91099ea5b01e29c361155'}
MINUTE = timedelta(minutes=1)
TICK = timedelta(microseconds=1)
PRODUCT_ORDER = {p:i for i,p in enumerate(PRODUCTS)}


def check(ok, reason):
    if not ok:
        raise ValueError('UNIVERSE97_' + reason)


def sources(root):
    idx = coverage._checked(root/'output/subing-adaptive-47/universe/index.json',INDEX)
    audit = coverage._checked(root/'output/subing-adaptive-47/roll/audit'/f'{ROLL}.json',ROLL)
    check(idx['protocol']==factors.PLAN and audit['plan']==roll.PLAN and
          set(idx['windows'])==set(audit['windows'])==set(coverage.WINDOWS) and
          not audit['uses_plus_as_canonical'],'SOURCE')
    return idx,audit


def segment_rows(segment, scope, owner, window):
    contract, lo, hi = owner['contract'],owner['selected_since'],owner['selected_through']
    check((segment['window'],segment['product'],segment['physical_contract'],segment['owned_since'],
           segment['owned_through'],segment['source_44'],segment['rank1_sha256'],
           segment['rank1_trading_days_sha256']) ==
          (window,scope['product'],contract,lo,hi,coverage.ARCHIVES[window][0],scope['owner_mapping_sha256'],
           owner['trading_days_sha256']),'SEGMENT_IDENTITY')
    check(set(segment['frequencies'])==set(FREQ),'PERIODS')
    found = {}
    for freq in FREQ:
        evidence = segment['frequencies'][freq]
        rows = evidence['bars']
        scoped = defaultdict(list)
        last = None
        for row in rows:
            day = date.fromisoformat(row['trading_day'])
            at = datetime.fromisoformat(row['bar_end'])
            known = datetime.fromisoformat(row['confirmed_at'])
            check(at.utcoffset() is not None and (last is None or last<at) and known==at+TICK and
                  str(day)<=hi,'FACTOR_CLOCK')
            last = at
            if row['phase']=='OWNED':
                check(lo<=str(day)<=hi and row['completed'] and row['quality']=='VERIFIED' and row['source'],
                      'OWNED_LINE')
                scoped[day].append(row)
            else:
                check(row['phase']=='LISTING_PREFIX' and str(day)<lo and
                      (bool(row['source']) if row['completed'] else row['quality']!='VERIFIED'),'PREFIX_SCOPE')
        check(evidence['owned_status']=='VERIFIED' and
              sum(map(len,scoped.values()))==evidence['owned_complete']==evidence['owned_expected'] and
              len(scoped)==owner['trading_day_count'] and payload_hash(list(scoped))==owner['trading_days_sha256'],
              'PERIOD_COVERAGE')
        found[freq] = dict(scoped)
    keys = found['1d'].keys()
    check(all(v.keys()==keys for v in found.values()) and all(len(v)==1 for v in found['1d'].values()),
          'TRADING_DAY_PARITY')
    return found


def read_window(window, *, root=ROOT):
    """Return immutable-source-derived physical day inputs, independent of entry opinions."""
    check(window in coverage.WINDOWS,'WINDOW')
    idx, audit = sources(root)
    cov, shared, _, _ = coverage._source(root,window)
    span = tuple(map(date.fromisoformat,coverage.WINDOWS[window]))
    from scripts.research.subing_phase2_replay_inputs import load_archive

    archive = load_archive(root/'output/newow-full-execution-inputs-20261202',PRODUCTS,*span)
    check(archive.source_hashes==shared['execution_source_hashes'],'DATED_ARCHIVE')
    old = {(r['product'],date.fromisoformat(r['day'])):r for r in audit['old_legs'] if r['window']==window}
    receipts = {r['receipt']:r['sha256'] for r in idx['windows'][window]['receipts']}
    used, rolls = set(), {}
    by_day, prefixes, last_owner = {}, {}, {}
    rank_minutes = {}
    for scope in cov['products']:
        product = scope['product']
        entries = shared['minute_evidence'][product]
        certified = {(r['contract'],r['since'],r['through']):r for r in entries if r['rank1']}
        product_days = []
        for seg in scope['frequencies']['30m']:
            root47 = root/'output/subing-adaptive-47/universe'
            path = factors._receipt_path(root47,window,product,seg)
            key = str(path.relative_to(root47))
            check(key in receipts and key not in used,'RECEIPT')
            used.add(key)
            receipt, raw = factors._read_segment(path)
            check(receipts[key]==receipt['sha256'],'RECEIPT_HASH')
            segment = json.loads(raw)
            check(segment['schema']==factors.SCHEMA and segment['protocol']==factors.PLAN,'SEGMENT_SCHEMA')
            rows = segment_rows(segment,scope,seg,window)
            contract = seg['contract']
            proof = certified.pop((contract,seg['selected_since'],seg['selected_through']))
            check(proof['status']=='VERIFIED' and not proof['price_fact_conflict_endpoints'] and
                  not proof['execution_days_missing'],'S05_RANK1_CERTIFICATE')
            rank_minutes[product,contract,seg['selected_since']] = proof['endpoint_count']
            missing = set()
            for day in rows['1d']:
                k = product,day
                check(k not in by_day and archive.owners.get(k)==contract and
                      (not product_days or product_days[-1]<day),'DAILY_PRIMARY')
                term = archive.terms.get((contract,day))
                check(term and term.settlement>0 and term.facts.limit_down<=term.settlement<=term.facts.limit_up and
                      term.settlement % term.facts.tick_size == 0 and term.minimum_qty > 0 and
                      (term.maximum_qty is None or term.maximum_qty >= term.minimum_qty) and
                      term.facts.physical_contract==contract and term.facts.trading_day==day,'DATED_TERMS')
                if term.maximum_qty is None:
                    missing.add(str(day))
                by_day[k] = dict(product=product, day=day, contract=contract, terms=term,
                                 day_close=datetime.fromisoformat(rows['1d'][day][0]['bar_end']),
                                 periods={f:rows[f][day] for f in FREQ}, segment=receipts[key])
                previous = last_owner.get(product)
                if previous is not None and previous[0]!=contract:
                    previous_contract, previous_day = previous
                    leg = old.pop(k)
                    check((leg['contract'],leg['previous_rank1_day'],leg['next_rank1_contract'])==
                          (previous_contract,str(previous_day),contract),'OUTGOING_IDENTITY')
                    old_terms = archive.terms.get((previous_contract,day))
                    if old_terms is not None:
                        f = old_terms.facts
                        check((f.limit_down,f.limit_up,old_terms.settlement,f.prev_settlement)==
                              tuple(map(D,leg['dated_archive_prices'][:4])),'OUTGOING_DATED_TERMS')
                    rolls[k] = dict(previous=previous_contract, next=contract, previous_day=previous_day,
                                   canonical=leg['formal_pass'], canonical_sha256=leg['canonical_sha256'],
                                   dated_terms=old_terms is not None,
                                   maximum_per_order=old_terms.maximum_qty if old_terms else None,
                                   latest_old_terms=old_terms)
                last_owner[product] = contract,day
                product_days.append(day)
            check(missing==set(proof['order_upper_days_unproven']),'ORDER_UPPER_DRIFT')
            for f in FREQ:
                prefix_key = product,contract,f
                check(prefix_key not in prefixes,'REPEATED_PHYSICAL_SEGMENT')
                prefixes[prefix_key] = segment['frequencies'][f]['bars']
        check(not certified and set(product_days)=={d for p,d in archive.owners if p==product},
              'FULL_RANK1_DAYS')
    check(not old and used==receipts.keys() and by_day.keys()==archive.owners.keys(),'FULL_WINDOW')
    return dict(window=window,span=span,days=by_day,rolls=rolls,prefixes=prefixes,rank_minutes=rank_minutes,
                receipts=receipts,archive=archive,lc_market_order=audit['lc_market_order_supplement'])


def shared_clock(proof, day):
    """Merge completed decision endpoints by confirmed time, in registered product order."""
    by_clock = defaultdict(list)
    last_day_close = None
    for product in PRODUCTS:
        item = proof['days'].get((product,day))
        if item is None:
            continue
        last_day_close = max(last_day_close,item['day_close']) if last_day_close else item['day_close']
        for period in FREQ:
            for row in item['periods'][period]:
                known = datetime.fromisoformat(row['confirmed_at'])
                by_clock[known].append((product,item['contract'],period,row))
    check(last_day_close is not None and max(by_clock)==last_day_close+TICK,'SETTLEMENT_CLOCK')
    return tuple(sorted(by_clock.items())),last_day_close


def seam(early,late):
    previous = max(d for _,d in early['days'])
    next_day = min(d for _,d in late['days'])
    check(previous<next_day,'WINDOW_ORDER')
    switches = []
    for p in PRODUCTS:
        left,right = early['days'][p,previous],late['days'][p,next_day]
        if left['contract']!=right['contract']:
            switches.append(dict(product=p, previous=left['contract'], next=right['contract'],
                                 needs_previous_contract_day=next_day, status='CROSS_WINDOW_OLD_LEG_UNPROVEN'))
    joins = 0
    for key in early['prefixes'].keys() & late['prefixes'].keys():
        a,b = (q['prefixes'][key] for q in (early,late))
        end = a[-1]['bar_end']
        check(end<b[-1]['bar_end'] and
              factors._bar_prefix(a)==factors._bar_prefix([r for r in b if r['bar_end']<=end]),'PREFIX_SEAM')
        joins += 1
    return dict(previous=previous,next_day=next_day,switches=switches,prefix_checks=joins)


def frozen_jm(proof):
    """Bind all materialized native JM minutes to the same 15-product day registry."""
    window = proof['window']
    package = roll.read_jm(FROZEN_JM[window],window=window)
    expected = {d:r['contract'] for (p,d),r in proof['days'].items() if p=='jm'}
    legacy = {(r['previous'],d) for (p,d),r in proof['rolls'].items() if p=='jm' and r['canonical']}
    check(package.rank1_by_day==expected and
          package.physical_settlement.keys()=={(c,d) for d,c in expected.items()} | legacy,'JM_NATIVE_KEYS')
    observed = defaultdict(list)
    for minute in package.minutes:
        bar,f = minute.execution.bar,minute.execution.facts
        term = proof['archive'].terms[bar.physical_contract,bar.trading_day]
        check((minute.active_rank1,bar.product,f,minute.minimum_order,minute.maximum_order)==
              (expected[bar.trading_day]==bar.physical_contract,'jm',term.facts,term.minimum_qty,term.maximum_qty)
              and minute.received_at==bar.confirmed_at==bar.bar_end and minute.facts_known_at<bar.bar_end and
              package.physical_settlement[bar.physical_contract,bar.trading_day]==term.settlement,'JM_NATIVE_FACT')
        observed[bar.physical_contract,bar.trading_day].append(bar.bar_end)
    for instrument in package.calendar:
        d = instrument.sessions[0].trading_day
        clocks = [s.start+i*MINUTE for s in instrument.sessions for i in range(1,(s.end-s.start)//MINUTE+1)]
        check(observed.pop((instrument.contract,d))==clocks,'JM_NATIVE_CLOCK')
    check(not observed,'JM_NO_UNBOUND_MINUTES')
    return dict(product='jm', snapshot=package.sources['snapshot'], minutes=len(package.minutes),
                rank_days=len(expected), outgoing_days=len(legacy))


def summary(proof):
    days = sorted({d for _,d in proof['days']})
    previous_close = None
    day_clocks = []
    for day in days:
        batches, last_day_close = shared_clock(proof,day)
        check(previous_close is None or previous_close<batches[0][0],'SHARED_DAY_ORDER')
        day_clocks.append(dict(day=day, complete_batches=len(batches), last_day_close=last_day_close,
                              first_known=batches[0][0], active_products=sum((p,day) in proof['days'] for p in PRODUCTS)))
        previous_close = last_day_close
    windows = {}
    for product in PRODUCTS:
        owned = {d:r for (p,d),r in proof['days'].items() if p==product}
        rolls = {d:{k:v for k,v in r.items() if k!='latest_old_terms'}
                 for (p,d),r in proof['rolls'].items() if p==product}
        windows[product] = dict(rank_days=len(owned),period_bars={f:sum(len(r['periods'][f]) for r in owned.values()) for f in FREQ},
                                bounds_missing=[dict(day=d,contract=r['contract']) for d,r in owned.items()
                                                if r['terms'].maximum_qty is None],
                                dated_settlements=len(owned),outgoing=rolls,
                                native_snapshot='VERIFIED' if product=='jm' else 'M1_AND_SESSION_PAYLOAD_NOT_FROZEN',
                                prelisting_days=[d for d in days if d<min(owned)])
    lc = proof['lc_market_order']
    eligible = [(p,d) for (p,d),r in proof['days'].items() if r['contract']==lc['contract'] and str(d) in lc['rows']
                and r['terms'].maximum_qty is None]
    return dict(window=proof['window'],span=proof['span'],trading_days=len(days),day_clocks=day_clocks,
                rank_days=len(proof['days']),rank_minutes_fingerprinted=sum(proof['rank_minutes'].values()),
                segments=len(proof['receipts']),products=windows,
                days_missing_generic_maximum=sum(len(v['bounds_missing']) for v in windows.values()),
                lc_separate_market_order_days=len(eligible),
                old_legs=len(proof['rolls']),old_legs_missing=sum(not v['canonical'] for v in proof['rolls'].values()),
                joint_native_ready=False,availability='RETROSPECTIVE_DATED_TERMS_EFFECTIVE_KNOWLEDGE_UNPROVEN',
                native=frozen_jm(proof))


def study():
    early,late = (read_window(w) for w in ('2023','2024q1'))
    return _wire(dict(windows={q['window']:summary(q) for q in (early,late)}, seam=seam(early,late),
                      sources=dict(universe=INDEX,old_legs=ROLL)))


if __name__=='__main__':
    result = study()
    if sys.argv[1:] != ['--full']:
        for group in result['windows'].values():
            group.pop('day_clocks')
            for p in group['products'].values():
                p['bounds_missing'] = len(p['bounds_missing'])
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
