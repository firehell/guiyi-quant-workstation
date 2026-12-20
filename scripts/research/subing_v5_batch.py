"""Bind verified original V5 inputs to the existing Backtest Center dispatcher."""
import argparse
from datetime import timezone
from decimal import Decimal as D, localcontext
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import sysconfig
import traceback

from app.backtest_center.codec import digest, encode
from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.plus_bundle_access import bundle_access
from scripts.research import subing_v5_transfer as transfer
from scripts.research.subing_v5_universe import OUT, DAY, check, scope, seal


def native_facts(product, day, packet, costs):
    from guiyi_quant.paper import FeeSchedule
    from guiyi_quant.subing_inputs import ExecutionFacts
    spec = GUIDED_PRODUCTS[product]
    row = costs.rows[day]
    daily = packet.days[day]
    identity = digest([packet.slice_hash, costs.rows_sha256, str(day)])
    check(row['commission_type'] in ('by_money','by_volume'), 'FEE_TYPE')
    rates = [D(row[k]) for k in ('open_commission','close_commission','close_commission_today')]
    pairs = tuple(x for fee in rates for x in ((fee,D(0)) if row['commission_type']=='by_money' else (D(0),fee)))
    return ExecutionFacts(costs.contract,day,execution_tick(product,day),D(spec.multiplier),daily.previous_settlement,
                          D(row['long_margin_ratio']),D(row['short_margin_ratio']),daily.limit_up,daily.limit_down,
                          FeeSchedule(*pairs,source_id=identity),identity)


def attach(product, item, specs, rank, *, directory=OUT, expected_days=300):
    from guiyi_quant.subing_original_risk23 import InstrumentDay, SessionProof
    from guiyi_quant.subing_original.account import ExecutionMinute
    from guiyi_quant.subing_inputs import ExecutionBar, StrategyBar
    from scripts.research.subing_adaptive_management47 import PhysicalEvidence
    from app.market_data.research_inputs import payload_hash
    manifest = json.loads((directory/'inputs'/(product+'.json')).read_bytes())
    owners = {DAY(d['trading_day']): d['contract'] for d in rank}
    check(manifest['rank']==item['rank'] and set(manifest['pins'])==set(owners.values()), 'RANK_CHANGED')
    minutes,calendar,physical,minute_pins = {},[],{},{}
    for cfg,packet,costs in specs:
        key = cfg.contract
        pin = manifest['pins'][key]
        raw = gzip.decompress((directory/'segments'/(pin+'.gz')).read_bytes())
        check(sha256(raw).hexdigest()==pin,'FACTORS_CHANGED')
        data = json.loads(raw)
        check(data['product']==product and data['physical_contract']==key,'FACTOR_CONTRACT')
        part = object.__new__(PhysicalEvidence)
        part._index(data,pin,data['frequencies'])
        check(not part.missing and key not in physical,'FACTOR_SEGMENT')
        physical[key] = part
        sessions = {}
        for session in packet.sessions:
            if session.day < cfg.start:
                continue
            sessions.setdefault(session.day,[]).append(session)
        facts = {}
        for day, windows in sessions.items():
            known = windows[0].start.astimezone(timezone.utc)
            calendar.append(InstrumentDay(key,tuple(SessionProof(day,w.start.astimezone(timezone.utc),
                        w.end.astimezone(timezone.utc),known,packet.slice_hash) for w in windows)))
            if owners.get(day)==key:
                facts[day] = native_facts(product,day,packet,costs)
        rows = []
        for minute in packet.minutes.values():
            day = minute.session.day
            if day not in facts:
                continue
            at = minute.end.astimezone(timezone.utc)
            windows = sessions[day]
            prices = (minute.open,minute.high,minute.low,minute.close)
            # MarketDataService stores prices in decimal(38,18). Only pad exact decimals for digest comparison.
            normalized = tuple(x.quantize(D('1e-18')) for x in prices)
            check(normalized==prices, 'PRICE_PRECISION')
            rows.append((at,day,*normalized))
            bar = StrategyBar(product,key,'1m',at,day,*prices,D(minute.volume),
                              D(minute.open_interest) if minute.open_interest is not None else None,
                              packet.slice_hash+':'+at.isoformat(),at,
                              session_open_at=minute.session.start.astimezone(timezone.utc),
                              session_close_at=windows[-1].end.astimezone(timezone.utc))
            lower,_,upper=costs.minimum_market_bounds[day]
            minutes[key,at]=ExecutionMinute(ExecutionBar(bar,facts[day]),at,windows[0].start.astimezone(timezone.utc),
                                            True,lower,upper)
        minute_pins[key]=payload_hash(rows)
        check(minute_pins[key]==data['minute_prices'],'MINUTE_MISMATCH_'+key)
    check(len(owners)==len(rank)==expected_days and len(physical)==len(specs),'ACCOUNT_SCOPE')
    return minutes,tuple(calendar),physical,minute_pins


def execute(product, item, bundle, args):
    check(item['status'] in ('PRECHECK','PINNED'), 'INELIGIBLE_SOURCE')
    directory = OUT
    if args.revision:
        from scripts.research.subing_v5_revision import REV, VERIFIED
        directory = REV
        item = dict(item, revision=VERIFIED)
    specs,segments,rank = transfer.inputs(product,bundle,selected=item)
    print(product,'verified native legs',len(specs),flush=True)
    minutes,calendar,physical,pins=attach(product,item,specs,rank,directory=directory)
    print(product,'matched minutes',len(minutes),flush=True)
    context = dict(item, minutes=pins, batch_sha256=sha256(Path(__file__).read_bytes()).hexdigest())
    ticks = transfer.slippage_scenarios(args)
    receipts = transfer.dispatch(product, specs, segments, rank, minutes, calendar, physical, args,
                                 universe=context)
    if not args.check:
        check(set(receipts) == {('V5', t) for t in ticks}, 'NATIVE_SCENARIO_INCOMPLETE')
        runs = {str(t): receipts['V5', t] for t in ticks}
        seal(directory/'receipts'/(product+'-'+digest(runs)+'.json'), encode(runs).encode())


if __name__=='__main__':
    if '--native' not in sys.argv:
        from app.api.workstation_settings import PLUS,PROFILE,profile
        from app.runtime_handover import runtime_directory
        values,_=profile(runtime_directory()/PROFILE)
        exe=values['GUIYI_BACKTEST_PLUS_PYTHON']
        os.execve(exe,[exe,'-B','-u',__file__,'--native',*sys.argv[1:]],
                  {**os.environ,**{k:values[k] for k in PLUS},'V5_API_LIB':sysconfig.get_path('purelib')})
    sys.path.append(os.environ['V5_API_LIB'])
    parser=argparse.ArgumentParser()
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--revision',action='store_true')
    parser.add_argument('--native',action='store_true')
    transfer.add_stress_option(parser)
    parser.set_defaults(directions=False)
    parser.add_argument('products',nargs='+',choices=scope())
    args=parser.parse_args()
    bundle=Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']).parent/'.guiyi-plus-previous'
    if args.revision:
        from scripts.research.subing_v5_revision import BUNDLE
        bundle = BUNDLE
    failed=[]
    with bundle_access(bundle):
        for p in args.products:
            try:
                # Plus changes the thread's decimal context. Never carry it over to the next product.
                with localcontext() as ctx:
                    ctx.prec = 28
                    execute(p,scope()[p],bundle,args)
            except Exception as exc:
                failed.append(p)
                tail=traceback.extract_tb(exc.__traceback__)[-1]
                print('BLOCK',p,type(exc).__name__,Path(tail.filename).name,tail.lineno,
                      getattr(exc,'code','') or (str(exc)[:88] if type(exc) in (KeyError,ValueError,TypeError,AttributeError) else ''))
    if failed:
        raise SystemExit('INCOMPLETE '+','.join(failed))
