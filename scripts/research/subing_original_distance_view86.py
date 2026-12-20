"""Render the 30 reviewed examples, with no new market query or strategy calculation."""
from bisect import bisect_left
from datetime import timedelta, timezone
from decimal import Decimal as D
from fractions import Fraction

from scripts.research import subing_original_anchors86 as anchors
from scripts.research import subing_original_distance86 as distance

LABELS = {'NEAR':'近零','FAR':'偏远','UNPROVEN':'待证','CONFLICT':'证据冲突'}
MODES = {distance.DAY:'排除同日',distance.EARLY:'只看更早日',
         distance.OTHER:'排除同日和本合约',distance.BOTH:'只看更早日和其他合约'}
BJ = timezone(timedelta(hours=8))


def local(s):
    return anchors.at(s).astimezone(BJ)


def plot(rows,case):
    end = rows[-1]
    distance.check(len(rows)>=2 and end['source']==case['source'] and
                   D(end['close'])==D(case['close']) and anchors.at(end['bar_end'])==anchors.at(case['at']),
                   'PLOT_TARGET')
    dif,dea = ([D(str(r[k])) for r in rows] for k in ('dif','dea'))
    spread0,spread1 = dif[-2]-dea[-2],dif[-1]-dea[-1]
    weight = spread0/(spread0-spread1)
    h = D(case['height'])
    distance.check(0<=weight<=1 and abs(dif[-2]+weight*(dif[-1]-dif[-2])-h)<D('0.000001'),'INTERSECTION')
    lo,hi = min(*dif,*dea,D(0)),max(*dif,*dea,D(0))
    x = lambda i: 64+D(i)*624/(len(rows)-1)
    y = lambda p: 18+(hi-p)*172/(hi-lo)
    parts = ['<svg viewBox="0 0 728 226" role="img" aria-label="MACD 双线及最后交点">',
             f'<path d="M64 {y(0):.3f}H698" stroke="#76868e" stroke-dasharray="5 4"/>',
             f'<text x="48" y="{y(0)+5:.3f}">0</text>']
    for tick in (hi,lo):
        if abs(y(tick)-y(0))>18:
            parts.append(f'<text x="1" y="{y(tick)+5:.2f}">{tick:.2f}</text>')
    for line,color in ((dif,'#124b98'),(dea,'#ce6c21')):
        coords = ' '.join(f'{x(i):.3f},{y(v):.3f}' for i,v in enumerate(line))
        parts.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2.6"/>')
    parts.append(f'<circle cx="{x(len(rows)-2+weight):.3f}" cy="{y(h):.3f}" r="5.5" fill="#162838" stroke="#fff" stroke-width="2"/>')
    for i,anchor in [(0,'start'),(len(rows)-1,'end')]:
        stamp = local(rows[i]['bar_end'])
        parts.append(f'<text text-anchor="{anchor}" x="{x(i)}" y="219">{stamp:%m-%d %H:%M}</text>')
    return ''.join(parts)+'</svg>'


def sections(result,library):
    records = result['assessment']['geometry']
    def key(r):
        return (r['product'],r['contract'],r['frequency'],r['day'],r['at'],r['side'])
    catalog = anchors.cohort.rank59.transfer._features_catalog([key(r) for r in records])
    for case in sorted(records,key=lambda r:(r['frequency'],r['product'],r['at'])):
        name = case['name']
        row, = (v for v in library['rows'] if v['case']==name)
        bars, = (series for identity,series in catalog[key(case)[:3]] if identity==row['market_sha256'])
        idx = bisect_left([anchors.at(b['bar_end']) for b in bars],anchors.at(case['at']))
        target = bars[idx]
        window = []
        for bar in reversed(bars[max(0,idx-31):idx+1]):
            if (not bar['completed'] or bar['quality']!='VERIFIED' or bar['epoch']!=target['epoch']
                    or bar['dif'] is None or bar['dea'] is None or not bar['source']
                    or anchors.at(bar['confirmed_at'])>anchors.at(target['confirmed_at'])):
                break
            window.append(bar)
        distance.check(len(window)>=2 and window[1]['source']==row['market']['previous_source'],'PLOT_PREFIX')
        side = '金叉' if case['side']=='LONG' else '死叉'
        meta = f'{case["contract"]} · {case["frequency"]} · {local(case["at"]):%Y-%m-%d %H:%M}'
        title = f'{name}　{meta}　{side} {D(case["height"]):+.4f}'
        chart = plot(window[::-1],case)
        body = []
        for mode,text in MODES.items():
            v = case['decisions'][mode]
            def edge(col):
                if v[col+'_bound'] is None:
                    return '—'
                ratio = Fraction(v[col+'_bound'])
                return f'{D(ratio.numerator)/D(ratio.denominator):.5f} · {", ".join(v[col+"_by"])}'
            label = LABELS[v['geometry']]
            evidence = ', '.join(v['near']+v['far']) or '—'
            body.append(f'<tr><td>{text}</td><td>{edge("near")}</td><td>{edge("far")}</td>'
                        f'<td>{label}</td><td>{evidence}</td></tr>')
        opened = ' open' if name=='A33' else ''
        yield (f'<details id="{name}"{opened}><summary>{title}　<b>人工{LABELS[case["answer"]]}</b></summary>'
               f'<div class="meta">收盘 {D(case["close"]):.2f}　·　{len(window)} 根完成线　·　'
               '<span>DIF</span>　<em>DEA</em>　● 交点</div>'+chart+
               '<div class="scroll"><table><tr><th>校准图来源</th><th>近例上限 · 定界图</th>'
               '<th>远例下限 · 定界图</th><th>复算</th><th>全部支持图</th></tr>'+
               ''.join(body)+'</table></div></details>')


def render():
    distance.protocol()
    anchors.check_plan()
    library = anchors.read(distance.LIBRARY)
    result = distance.read(distance.OUTPUT,distance.RESULT)
    distance.check(result['library']==distance.LIBRARY and result['protocol']==distance.PLAN and
                   len(anchors.load(distance.LIBRARY))==len(result['assessment']['geometry'])==30,'VIEW')
    cards = ''.join(sections(result,library))
    return PAGE.replace('@cards',cards).replace('@result',distance.RESULT)


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>苏冰 · 近零证据逐图对照</title>
<style>
body{font:16px/1.65 system-ui;margin:3em auto;padding:0 4vw;max-width:960px;background:#f1f4f6;color:#182f42}
h1{font-size:clamp(24px,4vw,36px);margin:.3em 0}details{background:white;border:1px solid #cedde2;margin:.55em 0;border-radius:10px;padding:13px 17px}
summary,button{cursor:pointer}b{color:#136351}small,p,.meta{color:#456175}
.meta{margin:14px 0 0}span{color:#124b98}em{color:#ac5217;font-style:normal}
svg{width:100%;max-height:290px}text{font-size:14px;fill:#485f70}
.scroll{overflow:auto}table{width:100%;min-width:720px;border-collapse:collapse;text-align:left;font-size:14px}
th,td{padding:8px;border-top:1px solid #e3e9ec}th{color:#476979}button{font:inherit;border:1px solid #889eaa;color:inherit;background:white;padding:4px 14px;border-radius:5px}
</style>
<small>苏冰 ORIGINAL　/　86　·　历史校准　·　北京时间</small>
<h1>哪些交点能用其他图来判断？</h1>
<p>30 张图，排除同日后 18 张能判定，再排除同一实月后剩 9 张。点开逐图查看。蓝橙双线只画到判断当根，各图纵轴独立缩放，虚线为零轴。图中正负号表示交点位置，表中上下限均为到零轴的绝对距离。</p>
<p>按该图收盘价同时比较点数和相对价格。破折号表示没有同组依据。定界图给出该侧边界，只有实际支持本图的例子才列入末栏。表格为事后对照，所有图都排除目标交易日。未判断开平仓，也未用作盲验。</p>
<button onclick="document.querySelectorAll('details').forEach(d=>d.open=true)">全部展开</button>
<button onclick="document.querySelectorAll('details').forEach(d=>d.open=false)">全部收起</button>
@cards<p><a href="@result.json">核对完整分数、证据来源和实量对照</a></p></html>"""


if __name__=='__main__':
    path = distance.OUTPUT/'index.html'
    path.write_text(render(),encoding='utf-8')
    print(path)
