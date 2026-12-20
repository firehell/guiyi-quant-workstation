"""Reconcile overlapping real simulated holdings and render the fixed comparison offline."""
from datetime import timedelta
from decimal import Decimal as D
from fractions import Fraction

from scripts.research import subing_original_compare98 as page
from scripts.research import subing_original_fence100 as f

PIN = '9e9fe011ffe9228be7350d41de30bfcabda89e102603c99b5db6c4cd900e2530'
REVIEW = '3e527beb11141fc28dd798a6bda9c776a6fee44ba1c32a5402a9a25645fa4585'
NAMES = {'rank59':'历史中位数','fence':'箱线图上界'}
GROUPS = {'rank59':'仅基线持仓','fence':'仅候选持仓','same':'同一交点同净额','mixed':'两账持仓重叠'}
money, table = page.money, page.table


def components(intervals):
    """Sweep half-open [physical fill, clearance) intervals. No imputed rejected trades."""
    block, end = [], None
    for row in sorted(intervals,key=lambda r:r['start']):
        f.check(row['start'] < row['end'], 'INTERVAL')
        if block and row['start']>=end:
            yield block
            block = []
        end = max(end, row['end']) if block else row['end']
        block.append(row)
    if block:
        yield block


def classify(block):
    arms = {r['arm'] for r in block}
    if len(arms)==1:
        return next(iter(arms))
    a,b = block[:2]
    if len(block)==2 and a['key']==b['key'] and a['net']==b['net']:
        return 'same'
    return 'mixed'


def overlap(books):
    rows = []
    for arm,book in books.items():
        paths = f.prior.latest.concentration.Ledger(book).rounds.values()
        floating = D(book['daily'][-1]['equity'])-D(book['daily'][-1]['cash'])
        for path in paths:
            end = f.ref.at(path.closed['exit']) if path.closed else f.ref.at(book['daily'][-1]['at'])+timedelta(microseconds=1)
            net = sum((D(r['gross'])-D(r['fee']) for r in (path.opening,*path.exits)),D(0))
            rows.append(dict(arm=arm,start=path.entered,end=end,open_end=not path.closed,
                             key=(path.contract,path.side,path.signal_at),net=net if path.closed else net+floating))
    episodes = []
    for block in components(rows):
        totals = {arm:sum((r['net'] for r in block if r['arm']==arm),D(0)) for arm in NAMES}
        episodes.append(dict(group=classify(block),legs=block,delta=totals['fence']-totals['rank59'],**totals))
    for arm,book in books.items():
        f.check(sum(e[arm] for e in episodes)==D(book['settled_net']), 'EPISODE_ACCOUNT')
    summary = {g:dict(count=sum(e['group']==g for e in episodes),
                      delta=sum((e['delta'] for e in episodes if e['group']==g),D(0))) for g in GROUPS}
    return dict(episodes=episodes,summary=summary)


def chart(books):
    dates = [r['day'] for r in books['rank59']['daily']]
    f.check(len(dates)==783 and dates==[r['day'] for r in books['fence']['daily']], 'PLOT_SCOPE')
    curves = [[D(r['equity'])-1_000_000 for r in b['daily']] for b in books.values()]
    low,high = min(0,*map(min,curves)),max(0,*map(max,curves))
    def y(v):
        return 18+160*(high-v)/(high-low)
    parts = ['<svg viewBox="0 0 865 210" role="img" aria-label="两账户按交易日累计结算净额，元">']
    for v in (low,0,high):
        parts.append(f'<path d="M80 {y(v)}h770" stroke="#c9d3d2"/><text x="73" y="{y(v)+4}" text-anchor="end">{v:,.0f}</text>')
    for offset in (0,260,520,782):
        parts.append(f'<text x="{80+offset*770/782}" y="201" text-anchor="middle">{dates[offset]}</text>')
    for series,color in zip(curves,('#2457a5','#bd491b'),strict=True):
        points = ' '.join(f'{80+i*770/782:.2f},{y(v):.2f}' for i,v in enumerate(series))
        parts.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="1.65"/>')
    return ''.join(parts)+'</svg>'


def write():
    f.protocol()
    result = f.ref.read(f.OUTPUT,PIN)
    review = f.ref.read(f.OUTPUT/'review',REVIEW)
    f.check(result['protocol']==review['protocol']==f.PLAN and
            result['signals']==review['signals']==f.SIGNALS, 'PAGE_SOURCES')
    parts = ['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>焦煤 · 近零放宽后，哪些交易变了</title>
<style>
*{box-sizing:border-box}body{max-width:1080px;margin:auto;padding:3% 5%;font:16px/1.65 system-ui,sans-serif;background:#f4f6f8;color:#132d41}
h1{font-size:clamp(25px,4vw,38px);line-height:1.3;margin:.3em 0}h2{margin:1.8em 0 .5em}
small,footer{color:#536b7c}svg,div{background:white;border-radius:10px;margin:12px 0;width:100%}svg{font:12px system-ui;fill:#50657b}
div{overflow:auto;max-height:520px}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;white-space:nowrap}
td,th{text-align:right;padding:9px 14px;font-size:14px;border-bottom:1px solid #e1eaf3}
th{position:sticky;top:0;background:#e5ecf2}summary,a{color:#125f66;cursor:pointer}details{margin:1em 0}
nav{display:flex;gap:1.2em;flex-wrap:wrap}b{color:#2457a5}strong{color:#bd491b}
</style><body><small>苏冰研究　/　100　/　JM 15 分钟　/　开发回放</small>
<h1>放宽近零范围，多出的开仓值得吗？</h1>
<p>按历史交点的箱线图上界划分远近，新增 166 个开仓申请。两档滑点下，候选的净额均下降。以下分别对照人工判断和账户，保留未成交、期末余仓和交易路径差异。</p>
<nav><a href="#charts">看 54 张旧图</a><a href="#t1">单边一跳</a><a href="#t2">单边两跳</a></nav>
<h2 id="charts">近例更容易认出，远例漏掉了多少？</h2>''']
    captions = {'NEAR':'近','FAR':'远','UNPROVEN':'待证'}
    counts = []
    for key,label in (('rank59','历史中位数'),('verdict','箱线图上界'),('all_near','全部判近')):
        row = review['scores']['all'][key]
        counts.append((label,str(row['correct'])+'/54',row['recall']['NEAR'],row['recall']['FAR'],
                       f"{float(Fraction(row['balanced'])):.1%}"))
    parts.append(table(['方法','同判','近例召回率','远例召回率','两类平均召回率'],counts))
    items = []
    for r in review['rows']:
        _,contract,period,_,at,side = r['key']
        decision = r['decision']
        items.append(('/'.join(r['case_ids']),contract,period,'多' if side=='LONG' else '空',
                      f"{D(decision['height']):+.3f}",f"{float(Fraction(decision['limit'])):.3f}",
                      *(captions[r[k]] for k in ('human','rank59','verdict'))))
    parts.append('<details><summary>展开已答图的交点和各自上界，单位为点</summary>'+
                 table(['编号','实月','周期','方向','交点','上界','原答','中位数','箱线图'],items)+'</details>')
    evidence = {}
    for t in ('1','2'):
        books = {name:f.ref.read(root/'accounts',result['accounts'][name][t])
                 for name,root in (('rank59',f.ref.OUTPUT),('fence',f.OUTPUT))}
        sections = overlap(books)
        evidence[t] = sections
        parts.append(f'<section id="t{t}"><h2>单边 {t} 跳 · 结算净额（元）</h2>'
                     '<b>━ 历史中位数</b>　<strong>━ 箱线图上界</strong>　<small>初始各 100 万元，783 个交易日</small>')
        parts.append(chart(books))
        parts.append(table(['方法','申请','开仓成交轮','手续费','净额','分钟最大回撤','盈利季度'],
            [(label,r['requests'],r['rounds'],f"{D(r['fees']):,.2f}",money(r['net']),
              f"{D(r['drawdown']):,.2f}",str(r['positive_quarters'])+'/13')
             for name,label in NAMES.items() for r in [result['summary'][name][t]]]))
        diff = result['changes'][t]
        a,b = (D(diff['differing'][k]['net_delta']) for k in ('ADDED','SHARED'))
        f.check(a+b==sum(r['delta'] for r in sections['episodes']), 'CHANGE_BRIDGE')
        parts.append(f'<p>新增申请贡献 {money(a)} 元，共同申请成交变化贡献 {money(b)} 元，合计 {money(a+b)} 元。</p>')
        parts.append('<details><summary>换个角度，按实际持仓时间重叠分组</summary><p>只合并持仓时段有交集的交易，含传递重叠。此表与上面的差额是同一笔钱，不能相加。</p>')
        parts.append(table(['类别','组数','净额差（元）'],[(GROUPS[k],r['count'],money(r['delta']))
                       for k,r in sections['summary'].items()])+'</details>')
        states = [page.admission(book) for book in books.values()]
        trades = []
        for r in sorted(diff['records'],key=lambda r:-abs(D(r['delta']))):
            k,side,stamp = r['identity']
            local = f.ref.at(stamp).astimezone(page.LOCAL).strftime('%Y-%m-%d %H:%M')
            trades.append((local,k,'多' if side=='LONG' else '空',*[v[stamp] for v in states],
                           money(r['baseline']),money(r['fence']),money(r['delta'])))
        parts.append('<details><summary>按差额绝对值展开新增或净额变化的申请</summary><p>— 表示该账户没有开仓成交。排队后仍可能未成交。</p>'+
                     table(['北京时间','实月','方向','基线状态','候选状态','基线净额','候选净额','差额'],trades)+'</details>')
        parts.append(f'<a href="accounts/{f.PINS[int(t)]}.json">候选判断、成交和日结原件</a></section>')
    saved = f.ref.store(f.OUTPUT/'overlap',dict(report=PIN,paths=evidence))
    parts.append(f'<footer><p>四本研究账期末均有 3 手余仓，按当日结算价计入浮盈。旧图仅用于回看。开发窗没有独立样本外结论。</p><a href="overlap/{saved.name}">持仓重叠分组原件</a></footer></body></html>')
    path = f.OUTPUT/'index.html'
    path.write_text(''.join(parts),encoding='utf-8')
    return path,saved


if __name__=='__main__':
    print(*write())
