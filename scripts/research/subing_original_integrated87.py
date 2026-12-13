"""Fixed JM account comparison. Only the candidate can use the alternative S2 gate."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_original_distance86 as distance
from scripts.research import subing_original_management84 as original
from scripts.research import subing_original_replay84 as base

chain = base.chain
read, store, wire, digest = base.read, base.store, base.wire, base.digest
PLAN = '337fc99f02e404eb0880cb14ef9f0de12d7441bcee039938101bb40726efd9b0'
OUTPUT = chain.ROOT/'output/subing-original-87/integrated'
VERSION = 'subing_integrated87_v1'
CLOCKED = 'original_clocked86'


def check(ok, reason):
    if not ok:
        raise ValueError('INTEGRATED87_'+reason)


def protocol():
    distance.protocol()
    head, sep, _ = (chain.ROOT/'docs/research/subing-original-integrated87.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    check(sep and sha256(head).hexdigest()==PLAN, 'PROTOCOL')


def preactivation(rows):
    check(len(rows)==1379 and Counter(r['action'] for r in rows)==
          {'DO_NOT_OPEN':726,'WAIT_EVIDENCE':653}, 'PREACTIVATION')
    check(all(r['geometry']=='UNPROVEN' and r['at']<r['confirmed_at'] for r in rows), 'FUTURE_LABEL')


def inputs(q):
    from scripts.research import subing_original_admission87 as admission
    protocol()
    rows = admission.build(q)
    preactivation(list(rows.values()))
    seal = store(OUTPUT/'signals',dict(protocol=PLAN,arm=CLOCKED,original=chain.original.SEALED,
        geometry=distance.VERSION,scale=distance.LIBRARY,rows=list(rows.values()))).stem
    return rows,distance.LIBRARY,seal


class Clocked(base.Replay):
    runs = ((CLOCKED,1),)
    directory = OUTPUT
    protocol = PLAN
    version = VERSION
    probes = {CLOCKED:distance.VERSION}

    def attempt(self,minute,row,changed):
        raise ValueError('INTEGRATED87_PREACTIVATION_ORDER')


def build(q,arm,ticks,bundle):
    protocol()
    check((arm,ticks) in base.RUNS,'ARM')
    if arm==chain.STRICT:
        check(bundle[1]==distance.LIBRARY, 'LIBRARY')
        preactivation(list(bundle[0].values()))
        run = Clocked(q,CLOCKED,ticks,bundle)
        policy = original.POLICY
    else:
        from scripts.research import subing_original_management87 as candidate
        run = base.Replay(q,arm,ticks,bundle)
        run.policy = ':'.join((VERSION,PLAN,run.policy))
        candidate.install(run)
        policy = candidate.POLICY
    run.mode = VERSION
    check(policy in run.policy and PLAN in run.policy,'POLICY')
    report = chain.h.c.audited_report(run.drive())
    check(len(run.reviews)==len(run.attempts),'PREFLIGHT')
    report.update(protocol=PLAN,proof=run.proof,management_policy=policy,
                  discipline=base.discipline.PLAN,preflight=run.reviews,fee_factor=D(1),
                  slippage_ticks=ticks,dif_overrides=getattr(run,'dif_overrides',[]))
    return store(OUTPUT/'accounts',report).stem


def matched(old,new,arm,ticks):
    check(new['arm']==(CLOCKED if arm==chain.STRICT else arm) and
          new['mode']==VERSION and new['protocol']==PLAN and not new['withheld'] and
          new['run_id']!=old['run_id'] and new['slippage_ticks']==ticks and
          new['signals']==digest(new['signal_decisions']),'IDENTITY')
    check(all(old[k]==new[k] for k in ('discipline','fee_factor','costs','terms','factors','window',
        'slippage_ticks','minute_count')) and len(new['daily'])==783 and
        all((x['day'],x['at'],x['settlement'])==(y['day'],y['at'],y['settlement'])
            for x,y in zip(old['daily'],new['daily'],strict=True)) and
        all((x['at'],x['previous'],x['current'])==(y['at'],y['previous'],y['current'])
            for x,y in zip(old['switches'],new['switches'],strict=True)), 'MARKET')
    if arm==chain.STRICT:
        rows = new['signal_decisions']
        preactivation(rows)
        check(new['scale']==distance.LIBRARY and not new['dif_overrides'] and
              read(OUTPUT/'signals',new['proof'])==dict(protocol=PLAN,arm=CLOCKED,
                original=chain.original.SEALED,geometry=distance.VERSION,scale=distance.LIBRARY,rows=rows),
              'LIBRARY_SEAL')
        for a,b in zip(old['signal_decisions'],rows,strict=True):
            check(all(a[k]==b[k] for k in ('contract','source','frequency','side','day','at',
                  'confirmed_at','higher','range_reason','range_exit','action','reason'))
                  and D(a['height'])==D(b['height']),'ORIGINAL_PARITY')
        check(all(old[k]==new[k] for k in ('management_policy','preflight','daily','ledger_commands',
              'fills','attempts','positions','pending','management','closed','ending_lots',
              'order_events','pending_orders','settled_net')),'ORIGINAL_BOOK')
    else:
        from scripts.research import subing_original_management87 as candidate
        check(new['management_policy']==candidate.POLICY and all(old[k]==new[k] for k in
              ('signals','signal_decisions','proof','scale')),'CANDIDATE_STREAM')


def contribution(old,new):
    years = Counter()
    changes = {}
    previous = D(0)
    for a,b in zip(old['daily'],new['daily'],strict=True):
        day = a['day']
        check(day==b['day'] and (not changes or day>next(reversed(changes))), 'DAY')
        delta = D(b['equity'])-D(a['equity'])
        changes[day] = delta-previous
        years[day[:4]] += changes[day]
        previous = delta
    check(changes and sum(years.values())==previous==D(new['settled_net'])-D(old['settled_net']), 'BRIDGE')
    peak = max(changes,key=changes.get)
    return dict(delta=previous,annual=dict(years),changed=sum(v!=0 for v in changes.values()),
                best_day=peak,best=changes[peak],excluding_best=previous-changes[peak])


def rebuild(q):
    result = {(chain.STRICT,1):build(q,chain.STRICT,1,inputs(q))}
    signals = base.signal_inputs(q,chain.PROBE)
    for ticks in (1,2):
        result[chain.PROBE,ticks] = build(q,chain.PROBE,ticks,signals)
    return result


PINS = {
    0:'1cd5b67596ac9230b6a79aff45dad737eb9d00ab3361d98d33ec3d12a86a0468',
    1:'245eedabd5066fe2d42e918b71a4c2bf470e646d8e7ce8e2fe79d22259032fce',
    2:'ad572cf2588c0b443705b95eeecbb5752ec6ce95bc4dbfa72b20c0115c221291',
}


def money(report):
    closed = sum((D(x['net']) for x in report['closed']),D(0))
    cash = D(report['daily'][-1]['cash'])-1_000_000
    floating = D(report['daily'][-1]['equity'])-D(report['daily'][-1]['cash'])
    check(cash==D(report['gross'])-D(report['fees']) and cash+floating==D(report['settled_net']),
          'SETTLEMENT')
    return dict(net=D(report['settled_net']),closed=closed,unfinished_booked=cash-closed,
                floating=floating,drawdown=D(report['minute_drawdown']),fees=D(report['fees']),
                opened=sum(x['action']=='OPEN' for x in report['fills']),rounds=len(report['closed']),
                legs=len(report['fills']),lots=report['ending_lots'])


def compare(prepared,market,key):
    arm,t = (chain.PROBE,key) if key else (chain.STRICT,1)
    old = base.paired(arm,t)[1]
    new = read(OUTPUT/'accounts',PINS[key])
    matched(old,new,arm,t)
    proof = base.continuous(prepared,market,arm,t,old,new)
    proof.update(account=PINS[key],prior=base.PINS[arm,t],prior_money=money(old),money=money(new))
    if key:
        from scripts.research import subing_original_verify87 as audit
        review = audit.verify(old,new,prepared=prepared)
        check([x['p9_receipt'] for x in new['dif_overrides']]==
              [x['receipt'] for x in review['dif_overrides']], 'AUDITED_RECEIPTS')
        bridge = contribution(old,new)
        check(all(sum(D(v) for k,v in review['quarter_delta'].items() if k[:4]==year)==net
              for year,net in bridge['annual'].items()),'QUARTER_RECONCILIATION')
        proof.update(bridge=bridge,review=review)
    return proof


RESULT = 'edcba565e086d0279f905f829d40a8af3529b450589e11de8f179524ad214206'
COST = 'c324cde9f82aee10551e476fa9a261f40842e1ce6dd43e4eaf7514de9e3d22e3'


def cost_bridge(market):
    from scripts.research import subing_adaptive_exits71 as trace
    a,b = (read(OUTPUT/'accounts',PINS[t]) for t in (1,2))
    bridge = trace.attribute(a,b,market)
    check(store(OUTPUT/'costs',bridge).stem==COST,'COST_TRACE')


def sensitivity(trace,group):
    """Describe concentration in an observed attribution group, without refitting any rule."""
    from statistics import median
    rows = [r for r in trace['rows'] if r['group']==group]
    values = [D(r['net']) for r in rows]
    check(values and sum(values)==D(trace['groups'][group]['net']),'GROUP')
    return dict(count=len(values),positive=sum(x>0 for x in values),median=median(values),
                excluding_best=sum(values)-max(values),worst_five=sum(sorted(values)[:5]))


def rejected_paths(costs,paths):
    """Join one-tick management to the very same opportunities rejected at two ticks."""
    by_key = {tuple(p['anchor']):p for p in paths}
    check(len(by_key)==len(paths),'DUPLICATE_PATH')
    rows = [r for r in costs['rows'] if r['group']=='BASE_ONLY:OPEN_QUOTE']
    amounts = {True:[],False:[]}
    for r in sorted(rows,key=lambda item:D(item['net'])):
        p = by_key[tuple(r['anchor'])]
        wait = p['first_wait'] is not None
        check(r['after_open']['status']=='SLIPPAGE_OUTSIDE_BAR' and
              p['category']==('closed_wait' if wait else 'closed_no_wait') and
              D(p['settled'])==-D(r['net']),'REJECTION_PATH')
        amounts[wait].append(D(p['settled']))
    return {key:(len(values),sum(values,D(0))) for key,values in amounts.items()}


def study(*,rerun=True):
    protocol()
    prepared = chain.h.prepare(market_only=True)
    if rerun:
        pins = rebuild(prepared)
        check(pins=={(chain.STRICT,1):PINS[0],(chain.PROBE,1):PINS[1],(chain.PROBE,2):PINS[2]},
              'REPRODUCIBILITY')
    market = chain.grid.retry.Market(prepared[0])
    books = [compare(prepared,market,key) for key in (0,1,2)]
    cost_bridge(market)
    return store(OUTPUT,dict(protocol=PLAN,library=distance.LIBRARY,original=books[0],
                             candidates=books[1:])).stem


def render(pin):
    """Static, local drill-down. Deltas include the downstream entry and pause effects."""
    from datetime import timedelta, timezone
    from html import escape
    labels = {
        'MANAGEMENT_OBLIGATION_CHANGED':'持仓退出条件变化',
        'BASE_ONLY:OCCUPIED_OR_SAME_CLOCK':'仅旧账开仓 · 新账已有仓或同钟变化',
        'REPLAY_ONLY:OCCUPIED_OR_SAME_CLOCK':'仅新账开仓 · 旧账已有仓或同钟变化',
        'BASE_ONLY:P7':'仅旧账开仓 · 新账暂停',
        'REPLAY_ONLY:P7':'仅新账开仓 · 旧账暂停',
    }
    result = read(OUTPUT,pin)
    check(pin==RESULT and result['protocol']==PLAN and result['original']['account']==PINS[0], 'VIEW')
    items = ['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>苏冰 · 空头交接对照</title><style>
body{font:16px/1.65 system-ui;margin:3vw auto;padding:0 16px;max-width:1000px;color:#172f42;background:#f3f6f7}
article{background:white;border:1px solid #dce5e8;padding:18px;margin:20px 0;border-radius:14px;overflow:auto}
h1,h2{line-height:1.3} a,summary{cursor:pointer;color:#00695b} table{width:100%;border-collapse:collapse}
td,th{font-size:14px;white-space:nowrap;text-align:right;padding:7px;font-variant-numeric:tabular-nums;border-bottom:1px solid #edf0f0}
th:first-child,td:first-child{text-align:left}
svg{width:100%;display:block}details{padding:10px 0}small{color:#506070}b{color:#00695b}
</style><main><small>归一量化　/　苏冰研究　/　第 87 批</small>
<h1>空头交接时，上级 MACD 还需同向吗？</h1>
<p>焦煤实月　2023-01-03 至 2026-03-31　初始 100 万元　开发窗 · 无样本外结论</p>
<p>Original 按当时可用批注复算，726 次拒开、653 次待证，无成交。以下两组均用 Rank59 候选入场，
仅调整空头六根后交接时的上级 DIF 条件。比较同一滑点下的前后两本完整研究账，金额单位为元。</p>''']
    for t,case in enumerate(result['candidates'],1):
        check(case['account']==PINS[t] and case['prior']==base.PINS[chain.PROBE,t], 'VIEW_ACCOUNT')
        proof = case['review']
        a,b = case['prior_money'],case['money']
        diff = case['bridge']
        old = read(base.OUTPUT/'accounts',case['prior'])
        new = read(OUTPUT/'accounts',case['account'])
        check(wire(contribution(old,new))==diff, 'VIEW_CONTRIBUTION')
        line = [D(y['equity'])-D(x['equity']) for x,y in zip(old['daily'],new['daily'],strict=True)]
        size = max(map(abs,line)) or D(1)
        path = ' '.join(f'{i},{93-v*80/size:.3f}' for i,v in enumerate(line))
        items.append(f'''<article><h2>单边 {t} 跳　净额变化 {D(diff["delta"]):+,.2f}</h2>
<table><tr><th>交接约束</th><th>开仓 / 平完</th><th>整笔平仓净额</th><th>未平轮已入账</th>
<th>浮盈亏</th><th>结算净额</th><th>分钟最大回撤</th></tr>''')
        for title,v in [('保留 DIF',a),('移除 DIF',b)]:
            items.append(f'<tr><td>{title}</td><td>{v["opened"]} / {v["rounds"]}</td>'+
                ''.join(f'<td>{D(v[k]):,.2f}</td>' for k in
                        ('closed','unfinished_booked','floating','net','drawdown'))+'</tr>')
        items.append(f'''</table><p>逐日结算权益差　<b>移除后减移除前</b>　范围 {min(line):,.2f} 至 {max(line):,.2f}</p>
<svg viewBox="0 0 782 186" role="img" aria-label="相同成本下的累计权益差">
<path d="M0 93H782" stroke="#a1b4be" stroke-dasharray="4 4"/>
<polyline fill="none" stroke="#00796b" stroke-width="2" points="{path}"/></svg>
<small>横轴按 783 个交易日排列，虚线为零。最大正贡献日 {diff["best_day"]}，
扣除这一天的增量后差额为 {D(diff["excluding_best"]):+,.2f}。各档纵轴独立缩放。</small>''')
        items.append('<p>分年增量　'+'　'.join(
            f'{year if year!="2026" else "2026 Q1"}　{D(v):+,.2f}' for year,v in diff['annual'].items())+'</p>')
        rows = [r for r in proof['bridge']['rows'] if D(r['net'])]
        check(sum(D(r['net']) for r in rows)==D(diff['delta']),'VIEW_BRIDGE')
        direct = sensitivity(proof['bridge'],'MANAGEMENT_OBLIGATION_CHANGED')
        items.append(f'''<p>同一开仓、退出条件变化的 {direct["count"]} 笔中，{direct["positive"]} 笔改善。
每笔差额中位数 {direct["median"]:+,.2f} 元。扣除贡献最大的单笔后，这组差额为
{direct["excluding_best"]:+,.2f} 元。</p>''')
        items.append(f'<details><summary>展开 {len(rows)} 笔净额有变化的入场机会，按影响绝对值排序</summary>'
                     '<table><tr><th>信号时间（北京）</th><th>合约</th><th>方向</th><th>差异来源</th><th>净额变化</th></tr>')
        for r in sorted(rows,key=lambda x:abs(D(x['net'])),reverse=True):
            contract,side,at = r['anchor']
            when = base.AT(at).astimezone(timezone(timedelta(hours=8)))
            label = labels[r['group']]
            items.append(f'<tr><td>{when:%Y-%m-%d %H:%M}</td><td>{escape(contract)}</td>'
                         f'<td>{"多" if side=="LONG" else "空"}</td><td>{label}</td><td>{D(r["net"]):+,.2f}</td></tr>')
        items.append(f'</table></details><a href="accounts/{PINS[t]}.json">新账成交、结算与审批原件</a></article>')
    costs = read(OUTPUT/'costs',COST)
    path = sum(D(group['residual']) for group in costs['groups'].values())
    delta = D(costs['net'])
    rejected = sensitivity(costs,'BASE_ONLY:OPEN_QUOTE')
    paths = rejected_paths(costs,result['candidates'][0]['coverage']['paths'])
    check(delta==D(result['candidates'][1]['money']['net'])-D(result['candidates'][0]['money']['net']),
          'VIEW_COST')
    items.append(f'''<article><h2>滑点从一跳变成两跳</h2>
<p>新账净额减少 {-delta:,.2f} 元。其中，同一时点同手数成交的价格和手续费合计影响
{delta-path:+,.2f} 元。剩下 {path:+,.2f} 元涉及无法逐腿配对的交易，包括报价未能成交、
延迟退出、后续占仓和暂停开仓等变化。两档是不同的完整路径。</p>
<p>{rejected["count"]} 笔一跳开仓在两跳下因报价超出当分钟高低价而未成交。这一组里，
{rejected["positive"]} 笔因此避开亏损，但错过的最大五笔盈利合计 {-rejected["worst_five"]:,.2f} 元。
按一跳的持仓记录分组，出现待证的 {paths[True][0]} 笔合计 {paths[True][1]:+,.2f} 元，
无待证的 {paths[False][0]} 笔合计 {paths[False][1]:+,.2f} 元。持仓时间越长，遇到待证的机会也越多。
此处分解已有结果，没有按事后盈亏筛选信号或重跑账户。</p>
<a href="costs/{COST}.json">跨成本逐笔分解</a></article>
<a href="{pin}.json">完整归因与复核依据</a></main></html>''')
    return ''.join(items)


if __name__=='__main__':
    check(study()==RESULT,'RESULT')
    (OUTPUT/'index.html').write_text(render(RESULT),encoding='utf-8')
    print(RESULT)
