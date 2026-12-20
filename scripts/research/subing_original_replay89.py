"""Continuous JM experiment isolating P3 after a long handover to 60 minutes."""
from collections import defaultdict
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_original_protection88 as low
from scripts.research import subing_original_stress88 as stress

chain, base, prior, manager = stress.chain, stress.base, stress.prior, stress.manager
read, store, digest, wire, at = stress.read, stress.store, stress.digest, stress.wire, stress.at
OUTPUT = chain.ROOT/'output/subing-original-89/quarter'
PLAN = 'c90f03848d4a5f7d33410ad6b9244451e734130d785c6a8a4b09e37b84ae0066'
VERSION = 'subing_candidate89_quarter_replay_v1'


def check(ok,why):
    if not ok:
        raise ValueError('REPLAY89_'+why)


def protocol():
    stress.protocol()
    head,sep,_ = (chain.ROOT/'docs/research/subing-original-replay89.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    check(sep and sha256(head).hexdigest()==PLAN,'PLAN')


def build(q,t,bundle):
    from scripts.research import subing_original_quarter89 as quarter
    protocol()
    check(t in (1,2),'COST')
    run = base.Replay(q,chain.PROBE,t,bundle)
    run.mode = VERSION
    run.policy = ':'.join((VERSION,PLAN,quarter.POLICY,prior.VERSION,prior.PLAN,run.policy))
    # The 87 installer binds the whole version chain into the empty native ledger's ID.
    manager.install(run)
    quarter.install(run)
    check(quarter.POLICY in run.policy and manager.POLICY in run.policy and not run.book.tape,'POLICY')
    report = chain.h.c.audited_report(run.drive())
    check(len(run.reviews)==len(run.attempts)==341,'PREFLIGHT')
    report.update(protocol=PLAN,proof=run.proof,management_policy=quarter.POLICY,
                  discipline=base.discipline.PLAN,preflight=run.reviews,fee_factor=D(1),slippage_ticks=t,
                  dif_overrides=run.dif_overrides,quarter_reviews=run.quarter_reviews)
    return store(OUTPUT/'accounts',report).stem


def rebuild(q):
    bundle = base.signal_inputs(q,chain.PROBE)
    pins = {}
    for t in (1,2):
        pins[t] = build(q,t,bundle)
        print(t,pins[t],flush=True)
    return pins


FIRSTS = 'd0b4e7c0189b88056a96a82f681c062069dbc2803a6289d33a993ac03379f451'


def firsts(t):
    frozen = read(low.OUTPUT,FIRSTS)
    source = frozen['results'][str(t)]
    check(frozen['protocol']==low.PLAN and source['account']==prior.PINS[t],'FIRSTS')
    result = {}
    for x in source['firsts']:
        key,side,time = x['anchor']
        anchor = key,side,at(time)
        check(side=='LONG' and anchor not in result and x['ordinal']==1 and
              at(x['known'])==at(x['at'])+stress.TICK and
              D(x['previous_low'])>D(x['close'])>D(x['ema']) and
              x['disposition']['conditional_ordinary_p3']==x['qty']//4,'ELIGIBILITY')
        result[anchor] = x
    return result


def timeline(book,path,known):
    check(path.closed is not None and path.entered<known<at(path.closed['exit']),'BOUNDARY')
    orders = {x['intent_id']:x for x in book[2][path.position]}
    after = []
    for leg in path.exits:
        if at(leg['fill_at'])<=known:
            continue
        o = orders[leg['decision_id']]
        check(known<=at(o['confirmed_at'])<at(leg['fill_at']) and o['position_id']==path.position,'EXIT')
        after.append(dict(known=o['confirmed_at'],fill=leg['fill_at'],reasons=o['reasons'],
                          price=leg['price'],lots=leg['quantity'],action=leg['action'],fee=leg['fee']))
    check(sum(x['lots'] for x in after)==path.quantity(known-stress.TICK),'REMAINDER')
    return dict(net=D(path.closed['net']),after=after)


def compare_paths(t,account_pin):
    transfer = low.transfer
    check(account_pin==PINS[t],'COST_PIN')
    left,quarter,full = books = [
        transfer.read_book(folder/'accounts',pin) for folder,pin in (
            (prior.OUTPUT,prior.PINS[t]),(OUTPUT,account_pin),(stress.OUTPUT,stress.PINS[t]))]
    check(quarter[0]['protocol']==PLAN and quarter[0]['mode']==VERSION
          and full[0]['protocol']==stress.PLAN and left[0]['protocol']==prior.PLAN
          and all(b[0]['slippage_ticks']==t and
                  all(b[0][k]==left[0][k] for k in ('costs','terms','factors','signals','fee_factor'))
                  for b in books),'MATCHED_INPUTS')
    cases = []
    for anchor,hit in firsts(t).items():
        known = at(hit['known'])
        before = transfer.state_prefix(left,left[3][anchor],known)
        entry = dict(anchor=anchor,known=known,lots=hit['qty'],bar_minutes=hit['raw_current']['minutes'],
                     close=hit['close'],ema=hit['ema'],low=hit['previous_low'])
        for label,book in zip(('baseline','quarter','full'),books,strict=True):
            path = book[3].get(anchor)
            if path is None:
                entry[label] = dict(reason='ABSENT')
                continue
            gap = transfer.first_difference(before,transfer.state_prefix(book,path,known))
            if gap:
                entry[label] = dict(reason='PREFIX_CHANGED',gap=gap)
                continue
            check(path.quantity(known-stress.TICK)==hit['qty'] and
                  book[1].closes[path.contract,known-stress.TICK]['source_identity']==hit['source'],'STATE')
            entry[label] = timeline(book,path,known)
        if all('net' in entry[k] for k in ('baseline','quarter','full')):
            entry['relative'] = {k:entry[k]['net']-entry['baseline']['net'] for k in ('quarter','full')}
        cases.append(entry)
    return cases


def effect(bridge,anchor):
    check(len(bridge['rows'])==len({tuple(r['anchor']) for r in bridge['rows']}),'DUPLICATE')
    focus, = [r for r in bridge['rows'] if r['anchor']==wire(anchor)]
    impact = D(focus['net'])
    direct = sum((D(r['net']) for r in bridge['rows']
                  if r['group']=='MANAGEMENT_OBLIGATION_CHANGED'),D(0))
    total = sum(D(r['net']) for r in bridge['rows'])
    check(total==D(bridge['net']),'DELTA')
    return dict(delta=total,common_exit_change=direct,other=total-direct,
                focal=impact,without_focal=total-impact,focal_case=focus['group'])


PINS = {1:'c38ef3629ba43e29bcf65ea69c081d68fbc92a15f7f8acc3d450cf1d8af5b6b0',
        2:'4cbec966b0b342a74cbde6a6bb7c2255618ef16a7d9d0f57a4e6764d92010c39'}


def pair(t):
    from scripts.research import subing_original_quarter89 as quarter
    before = read(prior.OUTPUT/'accounts',prior.PINS[t])
    after = read(OUTPUT/'accounts',PINS[t])
    check(before['arm']==chain.PROBE and after['mode']==VERSION and
          after['protocol']==PLAN and after['management_policy']==quarter.POLICY and
          after['run_id']!=before['run_id'] and not after['withheld'] and
          after['slippage_ticks']==t and len(after['attempts'])==341 and
          all(before[k]==after[k] for k in ('terms','factors','window','signals','scale','proof',
              'signal_decisions','discipline','minute_count','fee_factor','slippage_ticks','costs','arm')),'PAIR')
    return before,after


def compare(q,market,t):
    before,after = pair(t)
    proof = base.continuous(q,market,chain.PROBE,t,before,after)
    proof['account'] = PINS[t]
    bridge = stress.trace.attribute(before,after,market)
    cases = compare_paths(t,PINS[t])
    change = effect(bridge,low.ANCHOR)
    comparable = [r for r in cases if 'relative' in r]
    matched = {tuple(wire(r['anchor'])):r for r in comparable}
    for x in bridge['rows']:
        if case := matched.get(tuple(x['anchor'])):
            check(case['relative']['quarter']==D(x['net']),'CASE_NET')
    check(change['delta']==proof['delta'] and len(matched)==len(comparable),'NET')
    return dict(baseline=prior.PINS[t],account=PINS[t],proof=proof,matched=cases,
                comparison=change,bridge=store(OUTPUT/'bridges',bridge).stem,
                prior_money=prior.money(before),money=prior.money(after),
                contribution=prior.contribution(before,after))


def reconcile(case,audit):
    check(audit['accounts']==[case['baseline'],case['account']],'IDENTITY')
    reviews = {tuple(r['anchor']):r for r in audit['quarter_reviews']}
    check(len(reviews)==len(audit['quarter_reviews']) and set(reviews)==
          {tuple(wire(r['anchor'])) for r in case['matched']},'FIRST_SCOPE')
    for path in case['matched']:
        row = reviews[tuple(wire(path['anchor']))]
        check(row['quantity']==path['lots'] and row['requested']==path['lots']//4 and
              at(row['known_at'])==path['known'],'REQUESTED')
        if 'relative' in path:
            check(path['baseline']['net']==D(row['old_closed_net']) and
                  path['quarter']['net']==D(row['closed_net']) and
                  at(path['full']['after'][0]['known'])==path['known'] and
                  path['full']['after'][0]['lots']==path['lots'],'MATCH')
            if row['requested']==0:
                check(path['quarter']==path['baseline'],'ZERO_ORDER')
            else:
                step = path['quarter']['after'][0]
                check(at(step['known'])==path['known'] and step['action']=='REDUCE'
                      and step['lots']==row['requested'],'ORDER')


def study(*,rerun=True):
    from scripts.research import subing_original_verify89 as audit
    from scripts.research import subing_original_frontier89 as frontier
    protocol()
    q = chain.h.prepare(market_only=True)
    if rerun:
        check(rebuild(q)==PINS,'REPLAY')
    market = chain.grid.retry.Market(q[0])
    results = []
    for t in (1,2):
        case = compare(q,market,t)
        independent = audit.verify(*pair(t),prepared=q)
        reconcile(case,independent)
        results.append(dict(ticks=t,**case,audit=independent))
    # Retrospective classifications never enter the technical or execution tapes.
    coverage = frontier.study(q)
    check(coverage['market']==read(prior.OUTPUT/'accounts',prior.PINS[0])['signals'],'ENTRY_SCOPE')
    return store(OUTPUT,dict(plan=PLAN,firsts=FIRSTS,results=results,diagnostic=coverage)).stem


RESULT = 'a6a424d3281bf1496c250cdb002bc0eb238b108c60a3691f4b96a89fcb8241c8'


def render():
    """Compare the three matched branches and preserve actual fills as drill-downs."""
    from datetime import timedelta,timezone
    from html import escape
    from scripts.research.subing_original_quarter89 import REDUCE
    report = read(OUTPUT,RESULT)
    check(report['plan']==PLAN,'DISPLAY')
    clock = lambda text:at(text).astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M')
    titles = {'baseline':'第 87 批原处理','quarter':'余仓四分之一','full':'未决破位全平'}
    page = ['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>苏冰研究 · 首次破位后保留余仓</title>
<style>body{background:#f0f5f6;color:#142f44;max-width:1100px;margin:auto;padding:20px;font:16px/1.65 system-ui}
article{overflow:auto;background:white;border-radius:14px;padding:18px;margin:16px 0}small{color:#53697c}
summary,a{color:#006c60;cursor:pointer}summary{font-weight:650}h1,h2{line-height:1.25}
details{border-top:1px solid #dbe8ea;padding:10px 0}th,td{white-space:nowrap;font-size:14px;
font-variant-numeric:tabular-nums;padding:8px;border-bottom:1px solid #e7eef0;text-align:right}
th:first-child,td:first-child{text-align:left}table{border-collapse:collapse;width:100%}
strong{color:#006856}tr.key{background:#ecfaf6}</style>
<main><small>归一量化　/　苏冰研究　/　第 89 批</small>
<h1>交给 60 分钟后，首次收破前低减几手？</h1>
<p>本次试验按实际余仓除以四向下取整。4 手减 1，3 手只记触发。之后遇主管死叉仍可再减，
收破主管均线时按剩余手数平仓。共 9 个独立案例，实际减仓的只有 3 个。结果仅用于开发研究。</p>
<small>焦煤实月　2023-01-03 至 2026-03-31　每账 100 万元　含费用和未平仓结算损益　金额为元　北京时间</small>''']
    for case in report['results']:
        t,comp = case['ticks'],case['comparison']
        a,b = case['prior_money'],case['money']
        check(case['account']==PINS[t] and D(b['net'])-D(a['net'])==D(comp['delta']),'DISPLAY_ACCOUNT')
        page.append(f'''<article><h2>单边 {t} 跳　结算净额 {D(b["net"]):+,.2f} 元</h2>
<p>同一开仓的退出变化贡献 <strong>{D(comp["common_exit_change"]):+,.2f}</strong> 元，
其余路径变化 {D(comp["other"]):+,.2f} 元。较第 87 批整账 {D(comp["delta"]):+,.2f} 元。</p>
<table><tr><th>首破日与合约</th><th>当时余仓</th><th>首减</th><th>原处理净额</th>
<th>四分之一净额</th><th>全平净额</th><th>四分之一相对原处理</th></tr>''')
        details = []
        for p in case['matched']:
            check('relative' in p,'MATCH_REQUIRED')
            key,side,signal = p['anchor']
            tag = escape(key)+'　'+clock(p['known'])
            reduce = p['lots']//4
            css = 'key' if reduce else ''
            page.append(f'<tr class="{css}"><td>{tag}</td><td>{p["lots"]}</td><td>{reduce}</td>'+
                        ''.join(f'<td>{D(p[k]["net"]):,.2f}</td>' for k in titles)+
                        f'<td>{D(p["relative"]["quarter"]):+,.2f}</td></tr>')
            details.append(f'<details><summary>{tag}　{reduce} 手首减　查看后续成交</summary>'
                           f'<p>入场信号 {clock(signal)}，主管本根 {p["bar_minutes"]} 分钟。前低 {D(p["low"]):.1f}，'
                           f'收盘 {D(p["close"]):.1f}，EMA21 为 {D(p["ema"]):.4f}。</p>'
                           '<table><tr><th>处理方式</th><th>信号完成</th><th>成交</th><th>动作</th><th>手数</th><th>成交价</th><th>手续费</th></tr>')
            for name,label in titles.items():
                for leg in p[name]['after']:
                    reasons = leg['reasons']
                    reason = '首减' if REDUCE in reasons else '压力全平' if stress.REASON in reasons else (
                        '均线全平' if any('EMA21' in x for x in reasons) else
                        '死叉减仓' if any('A20' in x for x in reasons) else '其他退出')
                    details.append(f'<tr><td>{label}</td><td>{clock(leg["known"])}</td><td>{clock(leg["fill"])}</td>'
                                   f'<td title="{escape(", ".join(reasons))}">{reason}</td><td>{leg["lots"]}</td>'
                                   f'<td>{D(leg["price"]):.1f}</td><td>{D(leg["fee"]):.4f}</td></tr>')
            details.append('</table></details>')
        page.append('</table><p>表内为整轮净额。只对齐从同一入场至触发前状态相同的轮次。全平列取第 88 批同一轮次，不合计成另一本账户。</p>')
        page.extend(details)
        page.append(f'<a href="accounts/{PINS[t]}.json">压力与费用核验所用研究账</a>　'
                    f'<a href="bridges/{case["bridge"]}.json">逐笔差异</a></article>')
    page.append(f'<a href="{RESULT}.json">独立核验与近零覆盖明细</a></main></html>')
    return ''.join(page)


if __name__=='__main__':
    check(study()==RESULT,'RESULT')
    (OUTPUT/'index.html').write_text(render(),encoding='utf-8')
    print(RESULT)
