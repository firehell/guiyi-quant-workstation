"""Materialize fixed-window Canonical 1m using the historical S05/47 receipts."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.market_data.aggregation import SessionWindow
from app.market_data.domain import BarFrequency, CanonicalBar, ContractTradingDayQuery
from app.market_data.research_inputs import _wire, payload_hash, validate_series
from sqlalchemy.exc import OperationalError
from scripts.research import subing_original_universe97 as inv

ROOT, KIND, VERSION = inv.ROOT, BarFrequency.M1, 'subing_original98_canonical_minutes_v1'
OUTPUT = ROOT/'output/subing-original-98/minutes'
WINDOWS, PRODUCTS = inv.coverage.WINDOWS, inv.PRODUCTS
PINS = {'2023':'2cb208ad7f090fabec895c5c9c59cdf7b68fa7301393f6f750c18350cb6c1727',
        '2024q1':'51cbdd5bc0587b5b61d9f4a2ef83c764cb07a72bac5ecc5b91ddbe5ddb7033f8'}
MINUTE = timedelta(minutes=1)
PROVEN = ('CANONICAL_MATCH','CANONICAL_NEW_OUTGOING')
PRICE = ('open','high','low','close')
phase2 = inv.coverage.phase2


def check(ok, reason):
    if not ok:
        raise ValueError('MINUTES98_'+reason)


@dataclass(frozen=True)
class Target:
    window: str
    product: str
    contract: str
    days: tuple[date, ...]
    role: str
    reference: str | None
    source: str | None
    count: int | None
    clock: str | None = None
    next_contract: str | None = None
    previous_day: date | None = None

    @property
    def key(self):
        return self.product,self.contract,str(self.days[0]),self.role


def registered(window):
    """Derive the exact target dates from frozen rank1, independently of current Catalog."""
    check(window in WINDOWS,'WINDOW')
    coverage, shared, _, _ = inv.coverage._source(ROOT,window)
    f47, old = inv.sources(ROOT)
    span = tuple(map(date.fromisoformat, WINDOWS[window]))
    archive = inv.load_archive(inv.roll.ARCHIVE,PRODUCTS,*span)
    check(archive.source_hashes==shared['execution_source_hashes'],'TERMS_ARCHIVE')
    frozen47 = {r['receipt']:r['sha256'] for r in f47['windows'][window]['receipts']}
    roll_rows = {(r['product'],r['contract'],r['day']):r for r in old['old_legs'] if r['window']==window}
    targets = []
    for product_row in coverage['products']:
        product = product_row['product']
        facts = shared['minute_evidence'][product]
        rank = {(r['contract'],r['since'],r['through']):r for r in facts if r['rank1']}
        for own in product_row['frequencies']['30m']:
            contract, lo, hi = own['contract'],own['selected_since'],own['selected_through']
            current = rank.pop((contract,lo,hi))
            days = tuple(sorted(d for (p,d),c in archive.owners.items()
                                if p==product and c==contract and lo<=str(d)<=hi))
            path = inv.factors._receipt_path(inv.factors.OUTPUT,window,product,own)
            ref = str(path.relative_to(inv.factors.OUTPUT))
            check(days and (str(days[0]),str(days[-1]))==(lo,hi) and payload_hash(days)==own['trading_days_sha256']
                  and len(days)==own['trading_day_count'] and current['status']=='VERIFIED'
                  and ref in frozen47 and json.loads(path.read_bytes())['sha256']==frozen47[ref], 'FROZEN_RANK')
            targets.append(Target(window,product,contract,days,'rank1',current['bar_sha256'],
                                  current['source_sha256'],current['endpoint_count']))
        check(not rank,'S05_RANK_UNBOUND')
        for row in (r for r in facts if not r['rank1']):
            old_leg = roll_rows.pop((product,row['contract'],row['since']))
            day = date.fromisoformat(old_leg['day'])
            prior = date.fromisoformat(old_leg['previous_rank1_day'])
            new = old_leg['next_rank1_contract']
            check(archive.owners[product,prior]==row['contract'] and archive.owners[product,day]==new and
                  (not old_leg['formal_pass'] or old_leg['canonical_sha256']==row['bar_sha256']), 'FROZEN_OUTGOING')
            targets.append(Target(window,product,row['contract'],(day,),'outgoing',old_leg['canonical_sha256'],
                                  payload_hash(old_leg['canonical_lineage']) if old_leg['formal_pass'] else None,
                                  row.get('endpoint_count'),old_leg['catalog_clock_sha256'],new,prior))
    check(not roll_rows and len({r.key for r in targets})==len(targets) and
          sum(len(r.days) for r in targets if r.role=='rank1')==len(archive.owners),'FROZEN_TARGET_SET')
    return targets,archive


def session_ends(sessions):
    opens = [datetime.fromisoformat(str(r['start'])) for r in sessions]
    closes = [datetime.fromisoformat(str(r['end'])) for r in sessions]
    check(opens and all(a.utcoffset() is not None and b.utcoffset() is not None and
                       a<b and a.second==a.microsecond==b.second==b.microsecond==0 for a,b in zip(opens,closes,strict=True))
          and all(a<=b for a,b in zip(closes,opens[1:])), 'SESSION_CLOCK')
    return tuple(a+i*MINUTE for a,b in zip(opens,closes,strict=True) for i in range(1,(b-a)//MINUTE+1))


def read_target(market, target, archive, calendars, owners):
    """Read one physical segment. Functions below only see the selected execution records."""
    active = owners[target.product]
    expected_contract = target.contract if target.role=='rank1' else target.next_contract
    check(all(active.get(day)==expected_contract for day in target.days),'RANK1_DRIFT')
    if target.previous_day is not None:
        day, = target.days
        check(max(d for d in active if d<day)==target.previous_day and
              active[target.previous_day]==target.contract,'OUTGOING_RANK1_DRIFT')
    sessions,expected = {},[]
    for day in target.days:
        windows = calendars.get((target.product,day))
        if windows is None:
            windows = tuple(_wire(asdict(s)) for s in market.session_windows(symbol=target.product,trading_day=day))
            calendars[target.product,day] = windows
        sessions[day] = windows
        expected.extend((at,day) for at in session_ends(windows))
    check(all(a[0]<b[0] for a,b in zip(expected,expected[1:])),'SEGMENT_CLOCK')
    if target.clock is not None:
        clock = [int(at.astimezone(inv.roll.SHANGHAI).strftime('%Y%m%d%H%M%S')) for at,_ in expected]
        check(payload_hash(clock)==target.clock,'OUTGOING_SESSION_DRIFT')
    if target.count is not None:
        check(len(expected)==target.count,'REFERENCE_COUNT_DRIFT')
    source = market.contract_source_evidence(symbol=target.product,contract=target.contract,frequency=KIND,before=expected[-1][0])
    check(source['contract']==target.contract and source['frequency']==KIND.value and source['partitions'],'SOURCE_IDENTITY')
    result = market.query_contract_trading_days(
        ContractTradingDayQuery(target.product,target.contract,KIND,target.days[0],target.days[-1]))
    validate_series(result,product=target.product,contract=target.contract,frequency=KIND,expected=expected)
    grouped = defaultdict(list)
    for bar in result.bars:
        grouped[bar.trading_day].append(bar.as_record())
    days = [dict(day=day,sessions=sessions[day],bars=grouped[day],
                 terms=asdict(term) if (term:=archive.terms.get((target.contract,day))) else None)
            for day in target.days]
    return dict(schema=VERSION,target=asdict(target),source=source,days=days)


def validate(payload):
    """Validate raw content and independently report retrospective execution gaps."""
    t = payload['target']
    check(payload['schema']==VERSION and t['window'] in WINDOWS and t['product'] in PRODUCTS and
          t['role'] in ('rank1','outgoing') and t['days']==[r['day'] for r in payload['days']] and
          t['days']==sorted(set(t['days'])) and bool(t['days']),'BODY_SCOPE')
    source = payload['source']
    check(source['contract']==t['contract'] and source['frequency']=='1m' and source['partitions'],'SOURCE_IDENTITY')
    all_bars, prior_end = [],None
    gaps = defaultdict(list)
    for day in payload['days']:
        records, key = day['bars'], day['day']
        check(WINDOWS[t['window']][0]<=key<=WINDOWS[t['window']][1] and
              tuple(datetime.fromisoformat(r['bar_end']) for r in records)==session_ends(day['sessions']) and
              all(r['trading_day']==key for r in records),'BODY_CLOCK')
        check(prior_end is None or prior_end<records[0]['bar_end'],'BODY_ORDER')
        prior_end = records[-1]['bar_end']
        all_bars.extend(records)
        term = day['terms']
        if term is None:
            gaps['terms_missing'].append(key)
        else:
            f = term['facts']
            check((f['physical_contract'],f['trading_day'])==(t['contract'],key) and f['source_id']
                  and D(f['limit_down'])<=D(term['settlement'])<=D(f['limit_up']),'TERMS_IDENTITY')
            if term['maximum_qty'] is None:
                gaps['order_maximum_unproven'].append(key)
        for r in records:
            open_price,high,low,close = prices = tuple(D(r[k]) for k in PRICE)
            volume = D(r['volume'])
            check(low>0 and low<=min(open_price,close)<=max(open_price,close)<=high
                  and volume>=0 and volume==volume.to_integral_value(),'BAR_VALUES')
            if term and (not D(f['limit_down'])<=low<=high<=D(f['limit_up']) or
                         any(price%D(f['tick_size']) for price in prices)):
                gaps['price_vs_terms_conflict'].append(r['bar_end'])
    digest = payload_hash(all_bars)
    status = 'CANONICAL_MATCH' if t['reference']==digest else (
        'CANONICAL_NEW_OUTGOING' if t['reference'] is None and t['role']=='outgoing' else 'REFERENCE_BAR_DRIFT')
    clock = [int(datetime.fromisoformat(b['bar_end']).astimezone(inv.roll.SHANGHAI).strftime('%Y%m%d%H%M%S'))
             for b in all_bars] if t['clock'] else None
    check(not t['clock'] or payload_hash(clock)==t['clock'],'BODY_OUTGOING_CLOCK')
    check(t['count'] is None or len(all_bars)==t['count'],'BODY_REFERENCE_COUNT')
    return dict(status=status,bars=len(all_bars),bar_sha256=digest,source_sha256=payload_hash(source),
                source_same=(payload_hash(source)==t['source']) if t['source'] else None,
                gaps=dict(gaps))


def serialize(value):
    return json.dumps(_wire(value),ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()


def save(directory, payload, *, compressed):
    raw = serialize(payload)
    pin = sha256(raw).hexdigest()
    buf = gzip.compress(raw,compresslevel=3,mtime=0) if compressed else raw
    path = directory/(pin+('.json.gz' if compressed else '.json'))
    directory.mkdir(parents=True,exist_ok=True)
    if not path.exists():
        with NamedTemporaryFile(dir=directory, prefix='.segment-',delete=False) as tmp:
            tmp.write(buf)
        Path(tmp.name).replace(path)
    check(sha256((gzip.decompress if compressed else lambda b:b)(path.read_bytes())).hexdigest()==pin,'WRITE_VERIFY')
    return pin


def load(directory, pin, *, compressed):
    check(len(pin)==64 and all(x in '0123456789abcdef' for x in pin),'DIGEST_TOKEN')
    raw = (directory/(pin+('.json.gz' if compressed else '.json'))).read_bytes()
    raw = gzip.decompress(raw) if compressed else raw
    check(sha256(raw).hexdigest()==pin,'ARCHIVE_DRIFT')
    return json.loads(raw)


def gate_maps(market, archive, targets):
    maps = {}
    for product in {t.product for t in targets}:
        desired = {d:c for (p,d),c in archive.owners.items() if p==product}
        lo,hi = min(desired),max(desired)
        days = tuple(d for d,opened in market.calendar_day_facts(symbol=product,since=lo,through=hi) if opened)
        actual = {r.trade_date:r.contract for r in market.main_contracts(symbol=product,since=lo,through=hi)}
        drift = dict(calendar_missing=sorted(set(desired)-set(days)),calendar_extra=sorted(set(days)-set(desired)),
                     mapping=[dict(day=d,reference=desired.get(d),canonical=actual.get(d))
                              for d in sorted(desired.keys()|actual.keys()) if desired.get(d)!=actual.get(d)])
        maps[product] = (actual,drift)
    return maps


def capture(window, *, output=OUTPUT):
    targets,archive = registered(window)
    entries = []
    with inv.factors.local_market() as market:
        maps = gate_maps(market,archive,targets)
        calendars = {}
        owners = {p:r[0] for p,r in maps.items()}
        for target in targets:
            stamp = dict(target=asdict(target),payload=None)
            _,drift = maps[target.product]
            try:
                check(not any(drift.values()),'PRODUCT_CALENDAR_OR_RANK_DRIFT')
                raw = _wire(read_target(market,target,archive,calendars,owners))
                proof = validate(raw)
                if proof['status'] in PROVEN:
                    stamp['payload'] = save(output/'segments',raw,compressed=True)
                stamp.update(proof)
            except phase2.DATA_ERRORS as e:
                stamp.update(status='CANONICAL_UNAVAILABLE',diagnostic=phase2.diagnostic(e))
            except ValueError as e:
                if not str(e).startswith('MINUTES98_'):
                    raise
                stamp.update(status='CONFLICT',diagnostic=dict(code=str(e),mapping=drift))
            finally:
                market.release_decoded_read_caches()
            entries.append(stamp)
            print(window,*target.key,stamp['status'],stamp.get('bars',0),flush=True)
    return save(output,dict(schema=VERSION,window=window,products=PRODUCTS,scope=WINDOWS[window],
                            universe=inv.INDEX,roll=inv.ROLL,s05=inv.coverage.ARCHIVES[window],
                            terms=archive.source_hashes,entries=entries),compressed=False)


def inspect(pin, *, output=OUTPUT):
    report = load(output,pin,compressed=False)
    window = report['window']
    check(report['schema']==VERSION and window in WINDOWS and tuple(report['scope'])==WINDOWS[window]
          and tuple(report['products'])==PRODUCTS and (report['universe'],report['roll'])==(inv.INDEX,inv.ROLL)
          and tuple(report['s05'])==inv.coverage.ARCHIVES[window],'MANIFEST')
    return report


def verify(pin, *, output=OUTPUT):
    report = inspect(pin,output=output)
    targets,archive = registered(report['window'])
    entries = report['entries']
    check(report['terms']==archive.source_hashes and [r['target'] for r in entries]==_wire([asdict(t) for t in targets]),
          'MANIFEST_TARGETS')
    counts,bars,days = Counter(),Counter(),Counter()
    for item in entries:
        role,status = item['target']['role'],item['status']
        counts[role,status] += 1
        if item['payload'] is None:
            check(status not in PROVEN,'MISSING_ACCEPTED_PAYLOAD')
            continue
        check(status in PROVEN,'UNQUALIFIED_PAYLOAD')
        body = load(output/'segments',item['payload'],compressed=True)
        check(body['target']==item['target'] and all(item[k]==v for k,v in validate(body).items()),'MANIFEST_EVIDENCE')
        for member in body['days']:
            term = archive.terms.get((item['target']['contract'],date.fromisoformat(member['day'])))
            check(member['terms']==(_wire(asdict(term)) if term else None),'OFFLINE_TERMS')
        bars[role] += item['bars']
        days[role] += len(item['target']['days'])
    return dict(window=report['window'],counts=[dict(role=r,status=s,count=n) for (r,s),n in sorted(counts.items())],
                verified_bars=dict(bars),verified_contract_days=dict(days))


def read_day(pin, product, trading_day, *, role='rank1', output=OUTPUT):
    """Return one real raw day and its actual sessions/dated terms from the accepted segment."""
    report = inspect(pin,output=output)
    chosen = [r for r in report['entries'] if r['target']['product']==product and r['target']['role']==role and
              str(trading_day) in r['target']['days']]
    check(len(chosen)==1 and chosen[0]['status'] in PROVEN and chosen[0]['payload'],'DAY_NOT_VERIFIED')
    segment = load(output/'segments',chosen[0]['payload'],compressed=True)
    check(segment['target']==chosen[0]['target'] and all(chosen[0][k]==v for k,v in validate(segment).items()),
          'DAY_PROVENANCE')
    return dict(product=product,contract=segment['target']['contract'],role=role,
                segment=chosen[0]['payload'],source_sha256=chosen[0]['source_sha256'],
                **next(r for r in segment['days'] if r['day']==str(trading_day)))


def typed_day(record):
    """Convert one day from an already validated segment without rereading the archive."""
    bars = tuple(CanonicalBar(**(row | dict(bar_end=datetime.fromisoformat(row['bar_end']),
                                         trading_day=date.fromisoformat(row['trading_day']))))
                 for row in record['bars'])
    sessions = tuple(SessionWindow(datetime.fromisoformat(s['start']),datetime.fromisoformat(s['end']))
                     for s in record['sessions'])
    return record | dict(bars=bars,sessions=sessions)


def restore_day(pin, product, trading_day, *, role='rank1', output=OUTPUT):
    """Read and validate a segment, then restore the requested day's native values."""
    return typed_day(read_day(pin,product,trading_day,role=role,output=output))


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('--capture',choices=tuple(WINDOWS)+('both',))
    parser.add_argument('--verify',action='append',default=[])
    args=parser.parse_args()
    if not args.capture and not args.verify:
        parser.error('choose an exact capture window or a frozen manifest')
    try:
        if args.capture:
            for w in (WINDOWS if args.capture=='both' else (args.capture,)):
                print('manifest',w,capture(w),flush=True)
        for pin in args.verify:
            print(json.dumps(verify(pin),sort_keys=True))
    except OperationalError:
        raise SystemExit('MINUTES98_LOCAL_CATALOG_UNAVAILABLE') from None


if __name__=='__main__':
    main()
