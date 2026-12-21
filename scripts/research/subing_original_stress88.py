"""JM offline measurement of inventory exposed to unresolved management decisions."""
from collections import Counter, defaultdict
from hashlib import sha256
from decimal import Decimal as D

from scripts.research import subing_adaptive_exits71 as trace
from scripts.research import subing_original_integrated87 as prior
from scripts.research import subing_original_management87 as manager

chain, base = prior.chain, prior.base
store, read, digest, wire, at = prior.store, prior.read, prior.digest, prior.wire, base.AT
PLAN = '2d695a7df06eb67a123a4eb2379a621359288e28f53b055fee781c3ea99b8129'
VERSION = 'subing_candidate88_first_unresolved_break_stress_v1'
OUTPUT = chain.ROOT/'output/subing-original-88/stress'
TICK = chain.base.p9.TICK
REASON = 'RESEARCH_STRESS_UNRESOLVED_BREAK_CLEAR'


def check(ok,why):
    if not ok:
        raise ValueError('STRESS88_'+why)


def protocol():
    prior.protocol()
    head,sep,_ = (chain.ROOT/'docs/research/subing-original-stress88.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    check(sep and sha256(head).hexdigest()==PLAN,'PLAN')


def trigger(mark,side,previous,current,pending):
    if mark['status']!='WAIT_EVIDENCE' or mark.get('handover') or pending:
        return False
    check(mark['contract']==previous.contract==current.contract and
          mark['frequency']==previous.frequency==current.frequency and
          previous.end<=previous.known_at<current.end==mark['at'] and current.known_at==current.end+TICK
          and previous.source and current.source and side in ('SHORT','LONG'),'BAR')
    return current.close<previous.low if side=='LONG' else current.close>previous.high


def obligation(mark,side,previous,current,position_id,quantity):
    source = digest((PLAN,VERSION,mark,side,previous.source,current.source))
    return chain.base.ExitObligation(f'{position_id}:{VERSION}:{source}',position_id,current.contract,
                                    'CLEAR',quantity,quantity,current.known_at,(REASON,),
                                    (PLAN,source,previous.source,current.source))


class Stress(base.Replay):
    def __init__(self,q,t,bundle):
        super().__init__(q,chain.PROBE,t,bundle)
        self.mode = VERSION
        self.policy = ':'.join((VERSION,PLAN,prior.VERSION,prior.PLAN,self.policy))
        manager.install(self)
        self.stress = []

    def advance(self,batch):
        offset = len(self.managed)
        super().advance(batch)
        for mark in self.managed[offset:]:
            if mark['status']!='WAIT_EVIDENCE' or mark.get('handover'):
                continue
            key = mark['contract']
            book,owner = self.book,self.managers[key]
            pos = book.positions[key]
            check(pos.quantity==owner.state.quantity==mark['quantity'] and
                  owner.pending==book.pending_exits.get(key) and
                  mark['frequency']==book.management_period(key).active_frequency,'POSITION')
            previous,current = self.segments[key][1].pair(mark['frequency'],mark['at'])
            if not trigger(mark,pos.side,previous,current,owner.pending):
                continue
            order = obligation(mark,pos.side,previous,current,pos.position_id,pos.quantity)
            book.apply(chain.base.SubmitExit(order))
            owner.protect(order)
            check(owner.pending==book.pending_exits[key]==order,'PENDING')
            self.stress.append(dict(mark=mark,side=pos.side,order=order.intent_id,
                                    close=current.close,threshold=previous.low if pos.side=='LONG' else previous.high))


def build(q,t,bundle):
    protocol()
    check(t in (1,2),'COST')
    run = Stress(q,t,bundle).drive()
    result = chain.h.c.audited_report(run)
    check(len(run.reviews)==len(run.attempts),'ADMISSION')
    result.update(protocol=PLAN,proof=run.proof,management_policy=VERSION,
                  discipline=base.discipline.PLAN,preflight=run.reviews,fee_factor=D(1),slippage_ticks=t,
                  dif_overrides=run.dif_overrides,stress=run.stress)
    return store(OUTPUT/'accounts',result).stem


def rebuild(q):
    bundle = base.signal_inputs(q,chain.PROBE)
    pins = {}
    for t in (1,2):
        pins[t] = build(q,t,bundle)
        print(t,pins[t],flush=True)
    return pins


def inventory(legs,side,cut,close,multiplier):
    """Split value only at a completed mark, after receipts at this minute."""
    opening = legs[0]
    check(opening['action']=='OPEN' and side in ('LONG','SHORT') and at(opening['fill_at'])<=cut,
          'OPEN')
    earlier = [leg for leg in legs if at(leg['fill_at'])<=cut]
    quantity = opening['quantity']-sum(x['quantity'] for x in earlier[1:])
    check(quantity>0 and multiplier>0 and close>0,'QUANTITY')
    sign = 1 if side=='LONG' else -1
    booked = sum(D(x['gross'])-D(x['fee']) for x in earlier)
    floating = (close-D(opening['price']))*quantity*sign*multiplier
    return dict(quantity=quantity,booked=booked,floating=floating,marked=booked+floating,
                prior_fills=[x['fill_id'] for x in earlier])


def closes(report):
    keys = {}
    for row in report['ledger_commands']:
        if row['command']['kind']=='ManagementClose':
            item = row['command']['value']
            key = item['contract'],at(item['bar_end'])
            check(key not in keys and at(item['confirmed_at'])==key[1]+TICK,'CLOSE_CLOCK')
            keys[key] = item
    return keys


def summarize(rows):
    marked = [r for r in rows if r['cut'] is not None]
    untouched = sum((r['net'] for r in rows if r['cut'] is None),D(0))
    total = sum((r['net'] for r in rows),D(0))
    end = sum((r['cut']['marked'] for r in marked),D(0))
    post = sum((r['cut']['after'] for r in marked),D(0))
    check(total==untouched+end+post,'DECOMPOSITION')
    return dict(n=len(rows),marked=len(marked),untouched=untouched,at_first=end,after=post,
                gains_after=sum(r['cut']['after']>0 for r in marked),total=total)


def split(report,market,t,rejected):
    rounds = chain.grid.audit_rounds(report,market,D(1),t)
    stamps = closes(report)
    rows = []
    for path in chain.coverage(report,rounds)['paths']:
        key = path['anchor']
        item = rounds[key]
        first = path['first_wait']
        cut = None
        if first is not None:
            stamp = at(first['at'])
            evidence = stamps[key[0],stamp]
            observed = market.rows[key[0],stamp].execution
            px = observed.bar.close
            check(evidence['position_id']==item.path.position and evidence['frequency']==first['frequency']
                  and px==D(evidence['close']),'OWNERSHIP')
            state = inventory(item.legs,key[1],stamp,px,observed.facts.multiplier)
            check(state['quantity']==first['quantity'],'MARK_SIZE')
            cut = dict(**state,mark=first,close=px,after=item.settled-state['marked'],
                       source=evidence['source_identity'],minute=observed.bar.source_identity)
        rows.append(dict(anchor=key,net=item.settled,cut=cut,rejected=key in rejected))
    totals = summarize(rows)
    check(totals['total']==D(report['settled_net']),'TOTAL')
    subset = [r for r in rows if r['rejected']]
    check({r['anchor'] for r in subset}==rejected,'REJECTED_SCOPE')
    largest = sorted(subset,key=lambda x:-x['net'])[:5]
    return dict(rows=rows,all=totals,rejected=summarize(subset),largest=summarize(largest))


def reference(market):
    protocol()
    costs = read(prior.OUTPUT/'costs',prior.COST)
    rejected = {(k,s,at(clock)) for r in costs['rows'] if r['group']=='BASE_ONLY:OPEN_QUOTE'
                for k,s,clock in (r['anchor'],)}
    result = [split(read(prior.OUTPUT/'accounts',prior.PINS[t]),market,t,rejected if t==1 else set())
              for t in (1,2)]
    check(result[0]['rejected']['total']==-D(costs['groups']['BASE_ONLY:OPEN_QUOTE']['net'])
          and len(rejected)==59,'REJECTED_TOTAL')
    return result


PINS = {1:'2f21f5a61ed69e592008c3eb819cb5105549a76b4e59b97998324ec2674f04c9',
        2:'0567bc802ed9e6168d331038728428e2311168c50ba7332912f1731149645c57'}
REFERENCE = '0698f6c86748bc66cdfd71956f1212241bd1a8241ffe658472dd4c8037eecbbe'


def pair(t):
    left = read(prior.OUTPUT/'accounts',prior.PINS[t])
    right = read(OUTPUT/'accounts',PINS[t])
    check(left['run_id']!=right['run_id'] and right['protocol']==PLAN and
          right['management_policy']==right['mode']==VERSION and not right['withheld'] and
          left['slippage_ticks']==t and left['arm']==chain.PROBE and
          all(left[k]==right[k] for k in ('terms','factors','costs','fee_factor','slippage_ticks','scale',
              'proof','signals','signal_decisions','arm','window','minute_count','discipline')),'PAIR')
    return left,right


def normalizer(report):
    """Validate each run-bound handover ID before comparing its evidence across runs."""
    from scripts.research.subing_original_verify87 import normal
    run = report['run_id']
    mapping = {}
    for item in report['dif_overrides']:
        position = item['position_id']
        fields = (manager.POLICY,item['original_approval_basis'],item['manager_bar']['source'],
                  item['upper']['source'],item['upper_predecessor']['source'],item['manager_bar']['end'])
        identity = item['candidate_approval']
        check(position.startswith(run+':') and identity==manager.POLICY+':'+digest((*fields,position))
              and identity==item['p9_receipt']['approval']['evidence_id'],'HANDOVER_ID')
        mapping[identity] = digest((*fields,normal(position,run)))

    def resolve(v):
        if isinstance(v,list):
            return [resolve(x) for x in v]
        if isinstance(v,dict):
            return {k:resolve(x) for k,x in v.items()}
        if isinstance(v,str):
            return mapping.get(v,normal(v,run))
        return v
    return resolve


def prefix(left,right):
    first_book,second_book = map(normalizer,(left,right))
    first = right['stress'][0]
    clock = at(first['mark']['at'])+TICK
    cmds = right['ledger_commands']
    idx = next(i for i,c in enumerate(cmds) if c['command']['kind']=='SubmitExit'
               and c['command']['value']['obligation']['intent_id']==first['order'])
    for r in (left,right):
        check(at(r['ledger_commands'][idx-1]['command']['value']['confirmed_at'])==clock,'FIRST_CLOSE')
    check(left['ledger_commands'][idx]['after']>=cmds[idx]['after'] and
          first_book(left['ledger_commands'][:idx])==second_book(cmds[:idx]),'PREFIX')
    for field,when in [('management','at'),('attempts','known_at'),('preflight','known_at'),
                       ('fills','fill_at'),('order_events','at')]:
        a,b = ([resolve(x) for x in r[field] if at(x[when])<clock]
               for resolve,r in ((first_book,left),(second_book,right)))
        check(a==b,'PREFIX_'+field.upper())
    return dict(commands=idx,first=first,known=clock)


def audit_orders(q,market,report,t):
    from bisect import bisect_right
    from dataclasses import asdict
    from guiyi_quant.subing_original.account import OriginalAccount, _known_bounds, _quote
    stamps = closes(report)
    ledger = chain.grid.holding.Ledger(report)
    orders = [x['command']['value']['obligation'] for x in report['ledger_commands']
              if x['command']['kind']=='SubmitExit' and REASON in x['command']['value']['obligation']['reasons']]
    check([o['intent_id'] for o in orders]==[x['order'] for x in report['stress']] and
          len(orders)==len({o['position_id'] for o in orders}),'ORDER_ID')
    events = defaultdict(list)
    for row in report['order_events']:
        events[row['decision_id']].append(row)
    marks = {(x['contract'],at(x['at'])):x for x in report['management'] if x['status']=='WAIT_EVIDENCE'}
    # In these two fixed runs every unresolved break has an unobstructed exit.
    # Even one earlier pending reduction would require separate reconciliation.
    expected = set()
    for (key,cut),mark in marks.items():
        if mark.get('handover'):
            continue
        path = ledger.rounds[stamps[key,cut]['position_id']]
        prev,cur = q[1][key].pair(mark['frequency'],cut)
        if cur.close<prev.low if path.side=='LONG' else cur.close>prev.high:
            expected.add((path.position,cur.known_at))
    check(expected=={(o['position_id'],at(o['confirmed_at'])) for o in orders} and not any(
          x['status']=='SUPERSEDED' and (stamps[x['contract'],at(x['at'])-TICK]['position_id'],at(x['at'])) in expected
          for x in report['order_events'] if (x['contract'],at(x['at'])-TICK) in stamps),'ALL_BREAKS')
    clocks = defaultdict(list)
    for key,stamp in market.rows:
        clocks[key].append(stamp)
    out = []
    for o,declared in zip(orders,report['stress'],strict=True):
        key,known = o['contract'],at(o['confirmed_at'])
        cut = known-TICK
        path = ledger.rounds[o['position_id']]
        mark = marks[key,cut]
        stamp = stamps[key,cut]
        prev,cur = q[1][key].pair(mark['frequency'],cut)
        side = path.side
        bound = prev.low if side=='LONG' else prev.high
        check(path.position==stamp['position_id'] and stamp['frequency']==mark['frequency']
              and stamp['source_identity']==cur.source and cur.close==D(stamp['close'])==D(declared['close'])
              and bound==D(declared['threshold']) and side==declared['side']
              and not mark['handover'] and mark==declared['mark'] and prev.known_at<cut
              and (cur.close<bound if side=='LONG' else cur.close>bound),'BREAK')
        size = path.quantity(cut)
        check(size==mark['quantity'] and
              wire(asdict(obligation(mark,side,prev,cur,path.position,size)))==o,'SCOPE')
        receipts = events[o['intent_id']]
        check(receipts[0]['status']=='PENDING' and at(receipts[0]['at'])==known,'SUBMISSION')
        times = clocks[key]
        tries = []
        for i in range(bisect_right(times,known),len(times)):
            row = market.rows[key,times[i]]
            if not OriginalAccount._eligible(row,known):
                continue
            price,reason = _quote(row,side,False,t)
            reason = reason or _known_bounds(row,size)
            tries.append(times[i])
            ev = receipts[len(tries)]
            check(at(ev['at'])==times[i] and
                  (ev['status'],ev['reason'])==(('UNFILLED',reason) if reason else ('FILLED','CLEAR')),'RETRY')
            if reason is None:
                check(int(row.execution.bar.volume)>=size,'PARTIAL_REQUIRES_SEPARATE_REVIEW')
                break
        fill, = [leg for leg in path.exits if leg['decision_id']==o['intent_id']]
        check(tries and len(tries)+1==len(receipts) and tries[-1]==at(fill['fill_at'])>known and
              fill['action']=='CLEAR' and D(fill['price'])==price and fill['quantity']==size,'CLEAR')
        out.append(dict(anchor=(key,side,path.signal_at),order=o['intent_id'],known=known,
                        trials=tries,fill=fill['fill_id'],quantity=size,price=price))
    return out


BRIDGES = {1:'931f6396b9938a1649b67f23af6c8d55e0e9be9c6f8946e74acca0d34deace37',
           2:'2d0a520c987a9959f7b5b43b645bc9e36a7e1f36da8a1efea8444594b719b11b'}


def differences(bridge,rejected):
    all_rows = bridge['rows']
    subset = [r for r in all_rows if tuple(r['anchor']) in rejected]
    check(len(subset)==len(rejected),'UNIQUE_ANCHOR')
    groups = {}
    for scope,rows in [('all',all_rows),('rejected',subset)]:
        effect = defaultdict(list)
        for r in rows:
            effect[r['group']].append(D(r['net']))
        groups[scope] = {k:dict(n=len(v),net=sum(v),positive=sum(x>0 for x in v),
                              negative=sum(x<0 for x in v)) for k,v in sorted(effect.items())}
    check(sum(r['net'] for r in groups['all'].values())==D(bridge['net']),'TOTAL_EFFECT')
    return groups


def compare(t,q,market,source):
    left,right = pair(t)
    start = prefix(left,right)
    orders = audit_orders(q,market,right,t)
    proof = base.continuous(q,market,chain.PROBE,t,left,right)
    proof['account'] = PINS[t]
    bridge = trace.attribute(left,right,market)
    check(store(OUTPUT/'bridges',bridge).stem==BRIDGES[t] and D(bridge['net'])==proof['delta'],'BRIDGE')
    groups = differences(bridge,{tuple(wire(r['anchor'])) for r in source['rows'] if r['rejected']})
    return dict(ticks=t,baseline=prior.PINS[t],stress=PINS[t],prior_money=prior.money(left),
                money=prior.money(right),result=proof,prefix=start,orders=orders,groups=groups,
                bridge=BRIDGES[t],annual=prior.contribution(left,right))


def study(*,rerun=True):
    protocol()
    q = chain.h.prepare(market_only=True)
    if rerun:
        check(rebuild(q)==PINS,'REPLAY')
    market = chain.grid.retry.Market(q[0])
    source = reference(market)
    check(store(OUTPUT/'reference',source).stem==REFERENCE,'BASE')
    results = [compare(t,q,market,source[t-1]) for t in (1,2)]
    return store(OUTPUT,dict(plan=PLAN,reference=REFERENCE,results=results)).stem


RESULT = '889b75930b4032d9d51b3c787be57ed8c6c0a63215aef651694e885202efa08f'


def render():
    """Trace the original 59 differences without using those outcomes in the two new accounts."""
    from datetime import timedelta,timezone
    from html import escape
    result = read(OUTPUT,RESULT)
    check(result['reference']==REFERENCE and result['plan']==PLAN,'VIEW')
    source = read(OUTPUT/'reference',REFERENCE)
    parts = ['''<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>苏冰 · 余仓压力测试</title>
<style>body{background:#f1f5f6;color:#152f44;font:16px/1.65 system-ui;max-width:1050px;margin:auto;padding:18px}
article,details{background:white;margin:18px 0;padding:20px;border-radius:14px;overflow:auto}
summary,a,b{color:#006959}summary{cursor:pointer;font-weight:650}h1,h2{line-height:1.33}
table{width:100%;border-collapse:collapse}td,th{white-space:nowrap;text-align:right;padding:8px;
font-size:14px;font-variant-numeric:tabular-nums;border-bottom:1px solid #dce5e7}
th:first-child,td:first-child{text-align:left}small{color:#516777}
meter{width:100%;accent-color:#00786d}</style>
<main><small>归一量化　/　苏冰研究　/　第 88 批</small>
<h1>未决破位时全平，能保住利润吗？</h1>
<p>焦煤实月　2023-01-03 至 2026-03-31　每账初始 100 万元。以下均为 Rank59 开发窗模拟金额，含费用及期末结算浮动。两档结果方向相反，保留原有规则。</p>
<p>压力账仅在主管收盘已破前低或前高、当根判断仍待证、没有交接和在途退出时尝试清余仓。成交须等待可执行的后续分钟。</p>''']
    for t,item in enumerate(result['results'],1):
        check(item['stress']==PINS[t] and item['bridge']==BRIDGES[t],'VIEW_PAIR')
        a,b = item['prior_money'],item['money']
        diff = D(b['net'])-D(a['net'])
        direct = D(item['groups']['all']['MANAGEMENT_OBLIGATION_CHANGED']['net'])
        group = source[t-1]['all']
        parts.append(f'''<article><h2>单边 {t} 跳　结算净额变化 {diff:+,.2f} 元</h2>
<p>同一开仓、退出时点或义务改变的净差为 <b>{direct:+,.2f}</b> 元。后续占仓、停手和恢复路径另贡献 <b>{diff-direct:+,.2f}</b> 元。</p>
<table><tr><th>账户</th><th>开仓</th><th>平完</th><th>已平轮净额</th><th>结算净额</th><th>分钟最大回撤</th></tr>''')
        for name,book in [('第 87 批',a),('破位压力账',b)]:
            parts.append(f'<tr><td>{name}</td><td>{book["opened"]}</td><td>{book["rounds"]}</td>'
                         f'<td>{D(book["closed"]):,.2f}</td><td>{D(book["net"]):,.2f}</td>'
                         f'<td>{D(book["drawdown"]):,.2f}</td></tr>')
        parts.append(f'''</table><p>旧账 {group["marked"]} 轮曾有待证。按各自首次待证根收盘计，共有
{D(group["at_first"]):+,.2f} 元账面损益。随后到实际退出或期末的变动合计 {D(group["after"]):+,.2f} 元。
这些收盘价仅用于盯市。</p><a href="accounts/{PINS[t]}.json">压力账原件</a>　<a href="bridges/{BRIDGES[t]}.json">逐笔对照</a></article>''')
    clock = lambda s:at(s).astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M')
    rows = [r for r in source[0]['rows'] if r['rejected']]
    bridge = read(OUTPUT/'bridges',BRIDGES[1])
    pairs = {tuple(x['anchor']):x for x in bridge['rows']}
    orders = {tuple(o['anchor']):o for o in result['results'][0]['orders']}
    check(len(rows)==59 and len(pairs)==341,'VIEW_COUNT')
    parts.append('''<h2>两跳报价越界的 59 笔，在一跳下发生了什么？</h2>
<p>先看第 87 批一跳的原成交，再按同一个入场信号找到新一跳账。收盘与后来成交分列。
时间为北京时间，金额为元。原账首次待证可早于首次未决破位。连亏暂停可能使新账没有该笔交易。</p>''')
    for show in (True,False):
        subset = [r for r in rows if bool(r['cut'])==show]
        label = '曾经待证' if show else '未遇待证'
        parts.append(f'<details {"open" if show else ""}><summary>{label} · {len(subset)} 笔，原账合计 {sum(D(r["net"]) for r in subset):+,.2f} 元</summary>'
                     '<table><tr><th>合约与信号</th><th>首次待证</th><th>当时账面</th><th>原账最终</th>'
                     '<th>压力账清仓成交或状态</th><th>同信号净差</th></tr>')
        for row in sorted(subset,key=lambda r:-D(r['net'])):
            anchor = tuple(row['anchor'])
            key,side,stamp = anchor
            pair = pairs[anchor]
            first = row['cut']
            mark = clock(first['mark']['at']) if first else '—'
            value = format(D(first['marked']),',.2f') if first else '—'
            if anchor in orders:
                order = orders[anchor]
                outcome = f'{clock(order["trials"][-1])} · {order["quantity"]} 手 @ {D(order["price"]):g}'
                outcome = outcome.rstrip('0').rstrip('.') if '.' in outcome else outcome
            else:
                outcome = {'BASE_ONLY:P7':'暂停，未开仓','SAME_LEG_SCHEDULE':'成交相同'}[pair['group']]
            parts.append(f'<tr><td>{escape(key)} {"多" if side=="LONG" else "空"} · {clock(stamp)}</td>'
                         f'<td>{mark}</td><td>{value}</td><td>{D(row["net"]):,.2f}</td>'
                         f'<td>{outcome}</td><td>{D(pair["net"]):+,.2f}</td></tr>')
        parts.append('</table></details>')
    parts.append(f'<a href="reference/{REFERENCE}.json">原账首次待证分段</a>　<a href="{RESULT}.json">完整核验记录</a></main></html>')
    return ''.join(parts)


if __name__=='__main__':
    check(study()==RESULT,'RESULT')
    (OUTPUT/'index.html').write_text(render(),encoding='utf-8')
    print(RESULT)
