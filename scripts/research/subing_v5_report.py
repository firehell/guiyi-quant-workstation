"""Read only the pinned V5 universe runs, including non-returning combinations."""
from collections import Counter
import csv
from decimal import Decimal as D, localcontext, ROUND_HALF_UP
import gzip
from hashlib import sha256
import json
import argparse

from scripts.research.subing_v5_audit import load, reconcile
from scripts.research.subing_v5_directions import DIRECTIONS, OUT as PRIOR, rows, match_control
from scripts.research.subing_v5_universe import check, digest, OUT, ROOT, scope

PINS = ROOT / 'docs/research/subing-v5-universe.csv'


def prepare_sessions():
    """Resolve the authoritative local session proof for minimum-size native configs."""
    from app.backtest_center.selection import _dated_sessions
    from app.backtest_center.codec import encode
    from scripts.research.subing_adaptive_universe47 import local_market
    from scripts.research.subing_v5_universe import DAY, source, seal

    for p,item in scope().items():
        if item['status'] not in ('PINNED', 'PRECHECK'):
            continue
        _,proof,_,_=source(p,item)
        legs=[leg['config'] for leg in proof['rollover']['legs'] if leg['config']['start']<=item['end']]
        if not any(c['parameters'].get('minimum_order_size') for c in legs):
            continue
        with local_market() as market:
            start=min(DAY(c['warmup_start']) for c in legs)
            days=market.catalog.trading_days(p,start,DAY(item['end']))
            sessions={str(day):_dated_sessions(market,p,day) for day in days}
            seal(OUT/'sessions'/(p+'.json'),encode(sessions).encode())


def verify_rank(p, prior, result):
    """Recreate legacy 10-digit and isolated 28-digit rank digests from sealed indicators."""
    from scripts.research import subing_original_replay89 as ref
    old, new = [{x['at']:x['rank'] for x in r['report']['filters']} for r in (prior,result)]
    check(old.keys()==new.keys(),'SIGNAL_TIMES')
    manifest = json.loads((OUT/'inputs'/(p+'.json')).read_bytes())
    for precision, target in ((28,new), (10 if old!=new else 28,old)):
        with localcontext() as ctx:
            ctx.prec=precision
            seen=set()
            for key,pin in manifest['pins'].items():
                raw=gzip.decompress((OUT/'segments'/(pin+'.gz')).read_bytes())
                check(sha256(raw).hexdigest()==pin,'FACTOR_DIGEST')
                data=json.loads(raw)
                idx=ref.chain.h.rank.RankTape(data['frequencies']['15m']['bars'],contract=key,frequency='15m')
                for cross in data['crossings']['15m']:
                    at=cross['bar_end']
                    if at in target:
                        score=idx.evaluate(cross)
                        check(score['source']==target[at] and score['verdict']=='NEAR' and at not in seen,'RANK59')
                        seen.add(at)
            check(seen==set(target),'RANK59_SCOPE')
    return len(new)


def parity(old, new):
    # The rank digest is audited independently. Retain every account-facing field.
    def project(result):
        report = dict(result['report'])
        for key in ('filters','applications'):
            report[key]=[{k:v for k,v in row.items() if k!='rank'} for row in report[key]]
        return dict(result,report=report)
    match_control(project(old),project(new))


def fmt(n):
    return str(D(n).quantize(D('0.01'),rounding=ROUND_HALF_UP))


def audit(*, revision=False, strategy_export=False):
    check(not strategy_export or revision, 'STRATEGY_EXPORT_REQUIRES_REVISION')
    archive = []
    previous={(r['product'],int(r['ticks'])):r['V5'] for r in rows(DIRECTIONS) if r['days']=='300'}
    pins=rows(PINS)
    if revision:
        from scripts.research.subing_v5_revision import PRODUCTS, VERIFIED
        additions = json.loads(PINS.with_name('subing-v5-revision.json').read_bytes())
        check(set(additions)==set(PRODUCTS)=={r['product'] for r in pins if r['status']=='PRICE_MISMATCH'},
              'REVISION_SCOPE')
        for row in pins:
            if row['product'] in additions:
                ids = additions[row['product']]
                row.update(status='COMPLETE',detail='',tick1=ids['1'],tick2=ids['2'])
            if row['status']=='NO_DATED_TERMS':
                row.update(status='ORDER_RULES_UNVERIFIED',detail='历史费率覆盖 300 日，缺回测中心核验的市价委托规则')
    selected=scope()
    check(len(pins)==len(selected) and {r['product'] for r in pins}==set(selected),'UNIVERSE')
    stats=Counter()
    policies=set()
    centers=set()
    out=[]
    for row in pins:
        p,status=row['product'],row['status']
        meta=selected[p]
        check(row['source']==meta.get('uid',''),'SOURCE')
        stats[status]+=1
        values=[meta['label'],status,row['start'],row['end'],row['detail']]
        entry = dict(product=p, label=meta['label'], start=row['start'], end=row['end'], status=status)
        archive.append(entry)
        if status!='COMPLETE':
            if status=='ROLL_EXIT_UNFILLED':
                for t in (1,2):
                    pin=row['tick'+str(t)]
                    failure=json.loads((OUT/'blocked'/(pin+'.json')).read_bytes())
                    check(failure['run_id']==pin==digest(failure['snapshot']) and
                          failure['snapshot']['slippage_ticks']==t and failure['contract']=='LC2401' and
                          failure['failure']=='ROLLOVER_OLD_CLOSE_UNFILLED','FAILED_RUN')
                    orders=failure['attempts'][-1]['orders']
                    check(all(o['filled']==0 for o in orders) and Counter(o['candidate_guard'] for o in orders)==
                          {'FIRST_CANDIDATE_AT_LIMIT':176,'FIRST_CANDIDATE_ZERO_VOLUME':45},'LC_ORDERS')
            else:
                check(not row['tick1'] and not row['tick2'] and row['detail'],'BLOCKED_ROW')
            values.extend(['']*16)
        else:
            paired=set()
            for t in (1,2):
                uid=row['tick'+str(t)]
                s,r=load(uid,OUT/'runs')
                check((s['variant'],s['product'],s['source'],s['rank'],s['slippage_ticks'],s['start'],s['end'])==
                      ('V5',p,row['source'],meta['rank'],t,row['start'],row['end']),'RUN_SCOPE')
                check(s['study']=='subing-v5-universe-v1' and
                      s['money_policy']==dict(initial='1000000',commission='dated',slippage_ticks=t)
                      and s['decision_policy']=='subing15_V5','MONEY_POLICY')
                paired.add((s['input_sha256'],digest(r['report']['filters'])))
                check(s['universe'].get('revision') == (VERIFIED if revision and p in PRODUCTS else None),
                      'INPUT_REVISION')
                centers.add((s['adapter'],s['execution'],s['rollover']))
                policies.add(tuple(s[k] for k in ('research','adapter','runner','execution','rollover'))+
                             (s['universe']['batch_sha256'],))
                account,trades,apps=reconcile(r,'V5')
                daily=r['report']['native_settlements']
                check(daily[0]['trading_day']==row['start'] and daily[-1]['trading_day']==row['end'],'DAYS')
                stats.update(fills=len(r['report']['native_fills']),days=len(daily),runs=1)
                if (p,t) in previous:
                    _,prior=load(previous[p,t],PRIOR/'directions')
                    if t==1:
                        stats.update(ranks=verify_rank(p,prior,r))
                    parity(prior,r)
                    stats.update(controls=1)
                amounts=[x for x,done,_ in trades.values() if done]
                wins=sum(x>0 for x in amounts)
                entry['primary' if t == 1 else 'stress'] = dict(
                    run_id=uid, slippage_ticks=t, closed=len(amounts), open=len(trades)-len(amounts),
                    net_pnl=fmt(account['net']), max_drawdown_pct=fmt(account['dd_pct']))
                best=max([D(0),*amounts])
                values.extend([len(apps),len(amounts),len(trades)-len(amounts),wins,
                               fmt(D(wins)*100/len(amounts)) if amounts else '',fmt(account['net']),
                               fmt(account['dd_pct']),fmt(account['net']-best)])
            check(len(paired)==1,'SLIPPAGE_INPUT')
        out.append([*values,row['source'],row['tick1'],row['tick2']])
    check(len(centers)==1 and len(policies)==(2 if revision else 1) and stats['controls']==len(previous),'CONSISTENCY')
    headers=['品种','状态','起始交易日','截止交易日','未完成原因（价格为行情中心 / 回测中心）']
    headers.extend(f'{t}跳{label}' for t in (1,2) for label in
                   ('申请','已平','未平','盈利笔数','已平胜率%','净损益元','最大回撤%','扣除最大盈利单后元（静态）'))
    headers.extend(('历史输入Run','一跳Run','两跳Run'))
    check(all(len(x)==len(headers) for x in out),'CSV_FIELDS')
    name = 'V5-43品种核验-复核后.csv' if revision else 'V5-43品种核验.csv'
    with (OUT/name).open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.writer(f)
        writer.writerow(headers)
        writer.writerows(out)
    if strategy_export:
        check(stats['COMPLETE'] == 21 and len(archive) == 43, 'V5_ARCHIVE_SCOPE')
        payload = dict(study='subing-v5-universe-v1', decision_policy='subing15_V5', items=archive)
        raw = (json.dumps(payload, ensure_ascii=False, indent=2) + '\n').encode()
        (OUT/'subing_v5_results.json').write_bytes(raw)
        print('archive', sha256(raw).hexdigest())
    print(stats)
    for r in sorted((x for x in out if x[1]=='COMPLETE'),key=lambda x:-D(x[10])):
        print(r[0],*r[6:13],*r[18:21])


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--prepare-sessions',action='store_true')
    group.add_argument('--revision',action='store_true')
    parser.add_argument('--strategy-export', action='store_true')
    args=parser.parse_args()
    if args.strategy_export and not args.revision:
        parser.error('--strategy-export requires --revision')
    if args.prepare_sessions:
        prepare_sessions()
    else:
        audit(revision=args.revision, strategy_export=args.strategy_export)
