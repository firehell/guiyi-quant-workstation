"""Preselect V5's original 15m universe and verify inputs before native execution."""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import date
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from app.backtest_center.codec import digest, encode
from app.backtest_center.native_products import GUIDED_PRODUCTS, index_combination_admitted
from app.market_data.operational_universe import load_active_products, load_operational_products
from scripts.research.newow_jm60_five import DB, ROOT

OUT = ROOT / 'output/subing-v5-universe'
INDEX = OUT / 'scope.json'
ORIGINAL = ('cj','fg','jm','ma','oi','sa','ta','ur','v')
DAY = date.fromisoformat


def check(ok, code):
    if not ok:
        raise ValueError(code)


def seal(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as f:
            f.write(raw)
    check(path.read_bytes() == raw, 'PIN_DRIFT')


def select():
    products = load_operational_products()
    check(set(products) == set(load_active_products()) == set(GUIDED_PRODUCTS), 'UNIVERSE')
    by = defaultdict(list)
    with closing(sqlite3.connect(DB.as_uri() + '?mode=ro', uri=True)) as db:
        for uid, raw in db.execute("SELECT run_id,submission_identity FROM bt_runs WHERE status='SUCCEEDED' ORDER BY run_id"):
            proof = json.loads(raw).get('selection_proof') or {}
            if 'rollover' not in proof:
                continue
            legs = proof['rollover']['legs']
            cfg = legs[0]['config']
            p = cfg['product']
            if (p in products and cfg['strategy_id']=='newow_trend' and cfg['signal_frequency']=='15m'
                    and legs[-1]['config']['end']=='2026-12-02'):
                by[p].append((cfg['start'],uid,proof))
        result = {}
        for p in products:
            item = result[p] = dict(label=GUIDED_PRODUCTS[p].label, exchange=GUIDED_PRODUCTS[p].exchange)
            if not by[p]:
                item['status'] = 'NO_NATIVE_SOURCE'
                continue
            start,uid,proof = min(by[p], key=lambda z:(z[0],z[1]))
            snapshot, report = db.execute('SELECT snapshot,report FROM bt_runs WHERE run_id=?',(uid,)).fetchone()
            check(digest(proof['rollover']) == json.loads(snapshot)['input_sha256'], 'SOURCE_SNAPSHOT')
            rank = proof['rank1_proof'][:300]
            check(len(rank)==300 and rank[0]['trading_day']==start and
                  [d['trading_day'] for d in rank]==sorted(set(d['trading_day'] for d in rank)), 'DAY_SCOPE')
            end = rank[-1]['trading_day']
            profiles = json.loads(report)['dated_cost_profiles']
            policies = sorted({profiles[d['contract']].get('order_policy') or 'ordinary' for d in rank})
            status = 'PINNED' if p in ORIGINAL else 'PRECHECK'
            if any('limit_' in policy for policy in policies):
                status = 'LIMIT_ONLY'
            if not index_combination_admitted(p,'subing15_V5','15m'):
                status = 'INDEX_NOT_ADMITTED'
            item.update(uid=uid,start=start,end=end,status=status,rank=digest(rank),policies=policies)
    seal(INDEX,encode(result).encode())
    return result


def scope():
    result = json.loads(INDEX.read_bytes())
    check(set(result)==set(load_operational_products())==set(load_active_products()),'SCOPE_CHANGED')
    return result


def source(p, item):
    with closing(sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True)) as db:
        raw,snap,report = db.execute("SELECT submission_identity,snapshot,report FROM bt_runs WHERE run_id=? AND status='SUCCEEDED'",
                                     (item['uid'],)).fetchone()
    proof = json.loads(raw)['selection_proof']
    rank = proof['rank1_proof'][:300]
    snapshot = json.loads(snap)
    check(proof['rollover']['legs'][0]['config']['product']==p and digest(rank)==item['rank']
          and digest(proof['rollover'])==snapshot['input_sha256'], 'SOURCE_DRIFT')
    return rank, proof, snapshot, json.loads(report)['dated_cost_profiles']


def factors(p, item, *, market_context=None, destination=OUT):
    rank, _, _, _ = source(p, item)
    return factors_for_rank(p, item, rank, market_context=market_context, destination=destination)


def factors_for_rank(p, item, rank, *, market_context, destination):
    from scripts.research import subing_adaptive_universe47 as u
    from app.market_data.domain import BarFrequency
    check(digest(rank) == item['rank'] and (rank[0]['trading_day'],rank[-1]['trading_day']) ==
          (item['start'],item['end']), 'FACTOR_RANK_SCOPE')
    days = defaultdict(list)
    for d in rank:
        days[d['contract']].append(DAY(d['trading_day']))
    pins = {}
    with (market_context or u.local_market)() as m:
        owners = u.phase2.ActualDominantResearchSegmentLoader(m).owner_segments(
            symbol=p, since=DAY(item['start']), through=DAY(item['end']))
        for key, owned in days.items():
            for day in owned:
                check([s.contract for s in owners if s.start_trading_day <= day <= s.end_trading_day] == [key],
                      'RANK1_DISAGREEMENT_'+str(day))
        for key, owned in days.items():
            first,last = owned[0],owned[-1]
            span = m.catalog.trading_days(p,first,last)
            owned_days = set(owned)
            fact = m.catalog.contract_fact(p,key)
            check(fact.listed_date<=first<=last<fact.expired_date,'CONTRACT_LIFECYCLE')
            series = {}
            for freq in u.FREQUENCIES:
                stream = u._frequency(m,p,key,freq,fact.listed_date,first,last,u.payload_hash(span),None)
                check(stream.get('owned_status')=='VERIFIED',f'FACTOR_{key}_{freq}_'+str(stream.get('owned_failure') or stream['status'])[:80])
                bars = stream['bars']
                breaks = [i for i,b in enumerate(bars) if not b['completed'] or b['quality']!='VERIFIED']
                if breaks:
                    check(freq=='1d' and all(x['phase']=='LISTING_PREFIX' for x in bars[:breaks[-1]+1])
                          and sum(x['phase']=='LISTING_PREFIX' for x in bars[breaks[-1]+1:])>=120,
                          f'WARMUP_{key}_{freq}')
                    stream['bars'] = bars[breaks[-1]+1:]
                # Keep continuous physical history through a temporary loss of rank one.
                for b in stream['bars']:
                    if b['phase']=='OWNED' and b['trading_day'] not in owned_days:
                        b['phase']='NON_DOMINANT'
                series[freq]=stream
            crosses = {f:u._crosses(p,key,f,series) for f in u.FREQUENCIES}
            minutes = m.query_contract_trading_days(u.phase2.ContractTradingDayQuery(p,key,BarFrequency('1m'),first,last))
            cutoff = max(w.end for w in m.session_windows(symbol=p,trading_day=last))
            expected = m.expected_contract_replay_endpoints(symbol=p,contract=key,frequency=BarFrequency('1m'),
                          trading_day=last,cutoff=cutoff,since=first)
            u.phase2.validate_series(minutes,product=p,contract=key,frequency=BarFrequency('1m'),expected=expected)
            check(tuple(dict.fromkeys(b.trading_day for b in minutes.bars))==tuple(span),'MINUTE_DAYS')
            data=dict(product=p,physical_contract=key,owned_since=first,owned_through=last,listed=fact.listed_date,
                      frequencies=series,crossings=crosses,minute_prices=u.payload_hash([
                      (b.bar_end,b.trading_day,b.open,b.high,b.low,b.close) for b in minutes.bars
                      if b.trading_day in owned_days]))
            raw=u._bytes(data)
            pin=sha256(raw).hexdigest()
            seal(destination/'segments'/(pin+'.gz'),gzip.compress(raw,mtime=0))
            pins[key]=pin
            print(p,key,'factors',len(crosses['15m']),flush=True)
    seal(destination/'inputs'/(p+'.json'),encode(dict(rank=item['rank'],pins=pins)).encode())


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--inventory',action='store_true')
    parser.add_argument('products',nargs='*',choices=None)
    args=parser.parse_args()
    chosen=select() if args.inventory else scope()
    for p in args.products or chosen:
        item=chosen[p]
        if args.inventory:
            print(p,item['status'],item.get('start','-'),item.get('end','-'),item.get('policies','-'))
        elif item['status'] in ('PRECHECK','PINNED'):
            try:
                factors(p,item)
            except Exception as exc:
                import traceback
                frame=traceback.extract_tb(exc.__traceback__)[-1]
                print('BLOCK',p,type(exc).__name__,Path(frame.filename).name,frame.lineno,
                      str(exc)[:115] if type(exc) in (KeyError,ValueError,TypeError,AttributeError) else '',flush=True)
