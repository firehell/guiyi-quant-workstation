"""Self-contained local view of already verified development ledgers."""
from decimal import Decimal as D
from html import escape
import json
from math import floor,ceil

from scripts.research import subing_original_legs95 as study

PIN = '4d071584847b9f59839ab9ac820e2e457630dd32991a4a4a94f14cb4961b28c9'
TITLES = {'1/1':'入一出一','2/1':'入二出一','1/2':'入一出二','2/2':'入二出二'}
COLORS = ('#00796b','#be4d2c','#3866b8','#794b9b')


def data():
    study.protocol()
    summary = study.ref.read(study.OUTPUT,PIN)
    study.check(summary['protocol']==study.PLAN and summary['version']==study.VERSION,'VIEW')
    days = None
    rows = []
    for name,model in study.MODELS.items():
        for index,(key,title) in enumerate(TITLES.items()):
            account = summary['results'][name]['accounts'][key]
            ticks = tuple(map(int,key.split('/')))
            mixed = ticks in study.MIXED
            pin = study.PINS[name,ticks] if mixed else model.PINS[ticks[0]]
            directory = study.OUTPUT if mixed else model.OUTPUT
            book = study.ref.read(directory/'accounts',pin)
            dates = [r['day'] for r in book['daily']]
            values = [D(r['equity'])-study.blocks.INITIAL for r in book['daily']]
            study.check(account['account']==pin and (days is None or days==dates)
                        and dates==sorted(set(dates)) and len(dates)==783
                        and values[-1]==D(account['net'])==D(book['settled_net'])
                        and D(book['minute_drawdown'])==D(account['drawdown']),'DAILY')
            days = dates
            rows.append(dict(model=name,key=key,title=title,color=COLORS[index],pin=pin,
                             values=values,dd=D(account['drawdown']),rounds=account['rounds']))
    return days,rows


def html(days,rows):
    low = floor(min(min(r['values']) for r in rows)/50000)
    high = ceil(max(max(r['values']) for r in rows)/50000)
    def x(i):
        return 68+906*i/(len(days)-1)

    def y(net):
        return 20+float((high-D(net)/50000)/(high-low))*280

    grid = []
    for i in range(low,high+1):
        h = y(i*50000)
        grid.append(f'<path d="M68 {h} H974" stroke="{"#9eadaf" if i==0 else "#dae2e5"}"/>'
                    f'<text x="57" y="{h+5}" text-anchor="end">{i*5}</text>')
    for i,day in enumerate(days):
        if not i or day[:4]!=days[i-1][:4] or i==len(days)-1:
            grid.append(f'<text x="{x(i)}" y="326" text-anchor="{"end" if i==len(days)-1 else "middle"}">{day[:7]}</text>')
    plots,lines = [],[]
    for i,r in enumerate(rows):
        label = f'{r["model"]} · {r["title"]}'
        points = ' '.join(f'{x(j):.2f},{y(val):.2f}' for j,val in enumerate(r['values']))
        dash = '' if r['model']=='89' else 'stroke-dasharray="6 3"'
        plots.append(f'<polyline id="p{i}" fill="none" stroke="{r["color"]}" {dash} stroke-width="1.9" '
                     f'points="{points}"><title>{label}</title></polyline>')
        lines.append(f'<tr data-model="{r["model"]}"><td><label><input type="checkbox" data-index="{i}" checked>'
                     f'<b style="color:{r["color"]}">{escape(label)}</b></label></td><td id="v{i}"></td>'
                     f'<td>{r["values"][-1]:+,.2f}</td><td>{r["dd"]:,.2f}</td><td>{r["rounds"]}</td>'
                     f'<td><code title="{r["pin"]}">{r["pin"][:9]}</code></td></tr>')
    payload = json.dumps([days,[[f'{v:+,.2f}' for v in r['values']] for r in rows]])
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>焦煤候选 · 滑点与持仓路径</title><style>
*{box-sizing:border-box}body{max-width:1080px;margin:30px auto;padding:0 20px 40px;background:#f4f6f6;color:#173047;
font:15px/1.6 system-ui,sans-serif;font-variant-numeric:tabular-nums}h1{font-size:clamp(24px,4vw,34px);margin:4px 0}h2{font-size:19px}
strong{color:#05695c}section{background:white;padding:18px;margin:14px 0;border:1px solid #dae2e5;border-radius:12px}
svg{display:block;width:100%;fill:#476277;font-size:14px;cursor:crosshair}button{padding:7px 14px;border:1px solid #bcccd3;background:white;
color:inherit;border-radius:6px;cursor:pointer}button[aria-pressed=true]{background:#173e53;color:white}
input{accent-color:#176b68}#day{width:100%;margin:10px 0}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;
white-space:nowrap}th,td{padding:7px 9px;border-bottom:1px solid #e0e6e7;text-align:right}td:first-child,th:first-child{text-align:left}
th,code,small{color:#52677a}label{cursor:pointer}polyline{pointer-events:none}article{display:grid;gap:15px;grid-template-columns:1fr 1fr}
article section{margin:0}@media(max-width:700px){article{grid-template-columns:1fr}section{padding:10px}body{padding:0 10px}svg{font-size:19px}}
</style><body><strong>苏冰研究　/　第 95 批　/　焦煤实月开发回放</strong>
<h1>同一套信号，滑点怎样改变交易路径？</h1>
初始 100 万元，2023 年 1 月 3 日至 2026 年 3 月 31 日。候选 89 的进场一侧解释了两档净额差的
<strong>82.06%</strong>，候选 92 为 <strong>74.40%</strong>，均按两种调整顺序等权分摊。
<section><button data-choice="89">89 · 中位数尺度</button> <button data-choice="92">92 · 波动尺度</button>
<button data-choice="all">同时比较</button>
<p>按交易日累计结算损益（万元）　<small>89 实线，92 虚线。入二出一指进场两跳、退出一跳。</small></p>
<svg viewBox="0 0 1000 340" id="plot" aria-label="八账户累计结算损益曲线">''' + ''.join(grid+plots) + '''
<path id="hair" d="M0 20V300" stroke="#193f52" stroke-dasharray="2 3"/></svg>
<label for="day">拖动或用方向键查看当日累计损益　<strong id="stamp"></strong></label>
<input id="day" type="range" min="0" max="782" value="782">
<div class="scroll"><table><thead><tr><th>候选及滑点</th><th>所选日累计（元）</th><th>期末净额（元）</th><th>分钟最大回撤（元）</th>
<th>开仓轮次</th><th>账本摘要</th></tr></thead><tbody>''' + ''.join(lines) + '''</tbody></table></div>
<p><small>勾选可隐藏或恢复曲线。净额已扣费用，含期末 3 手空头按当日结算价计的浮盈。回撤按分钟权益计算，日期滑块只改变当日累计列。</small></p></section>
<h2>多一跳如何改变持仓</h2><article>
<section><strong>JM2601 多单　·　2025 年 9 月 12 日</strong><p>14:50 收 1144，剩 3 手。入一跳正好持平，入两跳浮亏 90 元，后者触发尾盘清仓，14:51 成交。前者持有至 9 月 18 日。</p>两跳减一跳，整轮少 12,259.43 元。</section>
<section><strong>JM2605 空单　·　2026 年 2 月 13 日</strong><p>10:15 收 1120，剩 4 手。89 入一跳浮盈 120 元，转 60 分钟管理。入两跳持平，仍按 30 分钟管理，11:01 清仓。</p>两跳减一跳，整轮少 3,570.33 元。</section></article>
<p>同一历史开发窗反复回放。滑点同时影响报价可成交性、持仓和风险暂停。原版复刻、独立样本外与真实账户均未采用这些收益。</p>
<script>const [days,values]='''+payload+''';
const by=id=>document.getElementById(id), range=by('day'), chart=by('plot');
const rows=Array.from(document.querySelectorAll('tbody tr')), buttons=Array.from(document.querySelectorAll('button'));
function refresh(){const i=Number(range.value);by('stamp').textContent=days[i];by('hair').setAttribute('transform','translate('+(68+906*i/782)+' 0)');
rows.forEach((tr,j)=>{by('v'+j).textContent=values[j][i];by('p'+j).style.display=tr.hidden||!tr.querySelector('input').checked?'none':''})}
function choose(c){buttons.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.choice===c)));
rows.forEach(tr=>{tr.hidden=c!=='all'&&tr.dataset.model!==c});refresh()}
buttons.forEach(b=>b.onclick=()=>choose(b.dataset.choice));document.oninput=refresh;
chart.onpointermove=e=>{const pt=new DOMPoint(e.clientX,e.clientY).matrixTransform(chart.getScreenCTM().inverse());
range.value=String(Math.max(0,Math.min(782,Math.round((pt.x-68)*782/906))));refresh()};choose('89');
</script></body></html>'''


if __name__=='__main__':
    page = study.OUTPUT/'index.html'
    page.write_text(html(*data()),encoding='utf-8')
    print(page)
