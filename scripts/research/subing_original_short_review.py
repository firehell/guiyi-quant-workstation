"""Public review of short-side charts. Only sealed, verified market inputs reach the renderer."""
from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
import json
import sys

from scripts.research import subing_original_short_comparison as run

PUBLIC = run.OUT / 'public'
PAGE = PUBLIC / 'review-05.html'
RECEIPT = PUBLIC / 'receipt.json'
TZ = timezone(timedelta(hours=8))


def time_text(row):
    return run.DT(row['bar_end']).astimezone(TZ).strftime('%Y-%m-%d %H:%M')


def svg_chart(rows):
    """A local chart, drawn with only the visible completed candles, volume and MACD."""
    n = len(rows)
    step = 824 / n
    x = [80 + (i + .5) * step for i in range(n)]
    up, down, navy, amber = '#c7433b', '#068270', '#2256aa', '#ab6512'
    view = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 930 504" '
            'font-family="system-ui,sans-serif" font-size="13" fill="#455364">',
            '<rect width="930" height="504" fill="white"/>',
            f'<rect x="{904-step:.2f}" y="30" width="{step:.2f}" height="435" fill="#fff4cf"/>']

    def text(x0, y0, label, align='start', color='#455364'):
        view.append(f'<text x="{x0:.2f}" y="{y0:.2f}" text-anchor="{align}" fill="{color}">{label}</text>')

    def line(x1, y1, x2, y2, color, width=1):
        view.append(f'<path d="M{x1:.2f},{y1:.2f} L{x2:.2f},{y2:.2f}" stroke="{color}" stroke-width="{width}"/>')

    def values(key):
        return [float(r[key]) for r in rows]

    def panel(top, bottom, low, high, divisions=2):
        spread = max(high - low, .00001)

        def y(value):
            return bottom - (value - low) / spread * (bottom - top)

        for i in range(divisions + 1):
            v = low + (high - low) * i / divisions
            line(80, y(v), 904, y(v), '#dae2e9' if v else '#8e9aa7')
            text(72, y(v) + 4, f'{v:.2f}' if top != 389 else f'{v/1000:.1f}k', 'end')
        return y

    def curve(field, y, color):
        points = ' '.join(f'{xi:.2f},{y(v):.2f}' for xi, v in zip(x, values(field), strict=True))
        view.append(f'<polyline points="{points}" stroke="{color}" stroke-width="1.9" fill="none"/>')

    low, high = min(values('low') + values('ema21')), max(values('high') + values('ema21'))
    margin = (high - low) * .04
    price = panel(32, 221, low - margin, high + margin, 4)
    limit = max(abs(v) for key in ('dif', 'dea', 'histogram') for v in values(key)) * 1.06
    osc = panel(261, 351, -limit, limit)
    volume = panel(389, 465, 0, max(values('volume')) * 1.06)
    for xi, r in zip(x, rows, strict=True):
        start, end = float(r['open']), float(r['close'])
        color = up if end >= start else down
        line(xi, price(float(r['high'])), xi, price(float(r['low'])), color, 1.5)
        line(xi, price(start), xi, price(end) if end != start else price(end) + 1, color, step * .53)
        hist = float(r['histogram'])
        line(xi, osc(0), xi, osc(hist), up if hist > 0 else down, 3)
        line(xi, volume(0), xi, volume(float(r['volume'])), color, step * .53)
    for field, y, color in [('ema21', price, navy), ('dif', osc, navy), ('dea', osc, amber)]:
        curve(field, y, color)
    for i in [0, n // 4, n // 2, 3 * n // 4, n - 1]:
        text(x[i], 490, time_text(rows[i])[5:], 'middle')
    last = rows[-1]
    text(80, 17, '   '.join(f'{k} {float(last[key]):.1f}' for k, key in zip('开高低收', ('open', 'high', 'low', 'close'))))
    text(904, 17, f"EMA21  {float(last['ema21']):.2f}", 'end', navy)
    text(80, 246, f"DIF  {float(last['dif']):+.3f}", color=navy)
    text(205, 246, f"DEA  {float(last['dea']):+.3f}", color=amber)
    text(80, 377, '成交量（手）')
    text(904, 377, '前一根 {:,.0f}　 当前 {:,.0f}'.format(*values('volume')[-2:]), 'end')
    return 'data:image/svg+xml;base64,' + base64.b64encode((''.join(view) + '</svg>').encode()).decode()


def card(event):
    rows = event['context']
    asset = '焦煤' if event['product'] == 'jm' else '纯碱'
    facts = event['facts']
    backgrounds = []
    for freq in ('1d', '60m'):
        bars = event['higher'].get(freq)
        if not bars:
            continue
        r = bars[-1]
        if freq == '1d' and r['trading_day'] != event['prior_trading_day']:
            raise ValueError('SHORT09_MISSING_PRIOR')
        backgrounds.append(dict(name='日线' if freq == '1d' else '60 分钟', time=time_text(r),
                                close=f"{Decimal(r['close']):.2f}",
                                ema=' → '.join('缺' if b['ema21'] is None else f"{Decimal(b['ema21']):.2f}" for b in bars)))
    return dict(title=f"{asset}  {event['contract']}  ·  {event['frequency'][:-1]} 分钟",
                end=time_text(rows[-1]), day=event['trading_day'], backgrounds=backgrounds,
                cross=f"{Decimal(facts['height_points']):+.3f}", ratio=f"{Decimal(facts['volume_ratio']):.3f}",
                image=svg_chart(rows))


def build(lock, events):
    cards = [card(e) for e in events]
    if not cards:
        raise ValueError('SHORT09_EMPTY')
    data = json.dumps(cards, ensure_ascii=False, allow_nan=False).replace('<', r'\u003c')
    return HTML.replace('@LOCK@', lock).replace('@CARDS@', data).encode()


def main():
    if sys.argv[1:] not in (['--render'], ['--verify']):
        raise SystemExit('choose --render or --verify')
    lock, stamp, events = run.verify()
    raw = build(lock, events)
    proof = dict(lock=lock, page=run.digest(raw), count=len(events), sealed_at=stamp.isoformat())
    if sys.argv[1:] == ['--render']:
        PUBLIC.mkdir(exist_ok=False)
        run.publish(PAGE, raw)
        run.publish(RECEIPT, run.encoded(dict(**proof, rendered_at=datetime.now(UTC).isoformat())))
    result = json.loads(RECEIPT.read_bytes())
    when = run.DT(result.pop('rendered_at'))
    if not stamp < when <= datetime.now(UTC) or result != proof or raw != PAGE.read_bytes():
        raise ValueError('SHORT09_PUBLIC_DRIFT')
    print(proof)


HTML = r"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<title>苏冰 Original · 空头图例 05</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#eef2f4;color:#162f40;font:15px/1.55 system-ui,sans-serif}
main{max-width:1380px;margin:auto;padding:18px}header,.row,nav{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
header{padding:2px 0 12px}strong{font-weight:670}small,p{color:#506579}p{margin:6px 0 12px}
h1{font-size:22px;margin:0}h2{font-size:18px;margin:0}b{color:#007665}#grid{display:grid;grid-template-columns:minmax(0,1fr) 355px;gap:16px}
section,aside,details{background:white;border-radius:14px;border:1px solid #d9e2e7;padding:18px}
img{width:100%;display:block;margin:6px 0}#charts{overflow:auto}.row span{font-variant-numeric:tabular-nums}
#daily>div{display:flex;justify-content:space-between;gap:6px;flex-wrap:wrap;padding:7px 0;border-top:1px solid #e7ebef;font-size:14px}
fieldset{border:0;padding:0;margin:13px 0;display:flex;gap:5px;flex-wrap:wrap}legend{padding:0 0 6px;font-weight:600}
input{accent-color:#007665;margin:0 5px 0 0}label,button{cursor:pointer;background:#edf2f6;padding:8px 9px;border-radius:8px;font-size:14px}
label:has(:checked){color:#07534e;background:#d9f2ed}button{border:none;color:#243f54;font-weight:560}
button.primary{background:#006c5e;color:white}button:disabled{opacity:.46;cursor:default}
textarea{font:inherit;width:100%;border:1px solid #c8d4da;border-radius:9px;padding:8px;resize:vertical}
details{margin-top:14px}summary{cursor:pointer}#preview{margin:12px 0}#memo{min-height:54px}code{overflow-wrap:anywhere;font-size:12px}
[hidden]{display:none!important}@media(max-width:1060px){#grid{grid-template-columns:minmax(0,1fr)}img{min-width:730px}main{padding:10px}section,aside{min-width:0;padding:13px}}
</style>
<main><header><strong>归一量化　 /　苏冰 Original　 /　空头历史对照 05</strong><b id="progress"></b></header>
<div id="grid"><section><div class="row"><h1 id="title"></h1><span id="when"></span></div>
<div class="row"><b id="facts"></b><small>北京时间　·　右侧浅黄色为当前完成线</small></div>
<div id="charts"><img id="chart" alt="截至当前完成根的价格、EMA21、MACD 及成交量"></div>
<div id="daily"></div></section>
<aside><h2>假定空仓，独立看这一根</h2><p>按当时图形判断。仅改变本根量的选项与实量分开记录。确认或跳过后不能回改。</p>
<form id="form"></form>
<textarea id="memo" aria-label="补充说明" placeholder="可补充理由，也可注明此前见过此图"></textarea>
<p><label><input id="seen" type="checkbox">之前已判断过这张图</label></p>
<nav><button id="skip">跳过本题</button><button class="primary" id="next" disabled>确认并继续</button></nav>
<p id="confirm" hidden>这题将保留为未审。<button id="cancel">取消</button> <button id="pass">确认跳过</button></p>
</aside></div>
<details id="export"><summary>汇总已确认的答案</summary><textarea id="preview" readonly rows="7" aria-label="答案汇总"></textarea>
<nav><span id="notice">完成后复制，粘回对话即可。</span><button id="copy" class="primary" disabled>复制汇总</button></nav></details>
<p><small id="saved"></small></p>
<small>已开放的 2023 年历史资料 · 仅供研究 · 本地封存摘要 <code>@LOCK@</code></small></main>
<script>
'use strict';
const cards=@CARDS@, key='subing05-@LOCK@', el=id=>document.getElementById(id);
const action=['开空','观察','放弃','不确定'], sets=[['交点算近零吗？',['近零','偏远','不确定']],['按实际成交量，你会怎么做？',action],['只将本根量改为与前根持平呢？',action]];
const f=el('form'), make=t=>document.createElement(t);
for (const [i,[question,options]] of sets.entries()){
 const group=make('fieldset'), name=make('legend');name.textContent=question;group.append(name);
 for(const option of options){
 const label=make('label'),radio=make('input');radio.type='radio';radio.name='q'+i;radio.value=option;label.append(radio,option);group.append(label)}
 f.append(group)
}
let answers=[];
try{const stored=JSON.parse(localStorage.getItem(key)||'[]');if(Array.isArray(stored)&&stored.length<=cards.length)answers=stored}catch{}
function update(){
 let i=answers.length,c=cards[i],finished=!c;
 el('progress').textContent=finished?'已完成 '+i+' 张':'第 '+(i+1)+' 张 / 共 '+cards.length+' 张';
 el('preview').value=i?['苏冰 Original · 空头历史对照 05 · '+key.slice(-64,-52),...answers].join('\n'):'';
 el('copy').disabled=!i;el('confirm').hidden=true;el('grid').hidden=finished;
 if(finished){el('export').open=true;return}
 el('export').open=false;el('title').textContent=c.title;el('when').textContent=c.end+'　交易日 '+c.day;
 el('facts').textContent='死叉交点 '+c.cross+' 点　 ·　 量比 '+c.ratio+' 倍';
 el('chart').src=c.image;el('daily').replaceChildren();
 for(const b of c.backgrounds){const row=make('div');for(const item of [b.name+'  '+b.time,'收盘 '+b.close,'EMA21  '+b.ema]){
 const s=make('span');s.textContent=item;row.append(s)}el('daily').append(row)}
 f.reset();el('seen').checked=false;el('memo').value='';el('next').disabled=true; el('next').textContent=i+1===cards.length?'确认并汇总':'确认并继续';
 el('charts').scrollLeft=el('charts').scrollWidth;window.scrollTo(0,0)
}
el('chart').onload=()=>el('charts').scrollLeft=el('charts').scrollWidth;
function record(skip){
 let i=answers.length;if(i>=cards.length)return;
 const choices=Array.from(new FormData(f).values());
 if(!skip&&choices.length!==3)return;
 const note=el('memo').value.trim().replace(/\s+/g,' ');
 answers.push('[K'+String(i+1).padStart(2,'0')+'] '+(skip?'未审':choices.join(' / '))+(el('seen').checked?' · 已见':'')+(note?' ｜'+note:''));
 try{localStorage.setItem(key,JSON.stringify(answers));el('saved').textContent='已保存在此浏览器。'}catch{el('saved').textContent='浏览器未能保存，请先复制当前汇总。'}
 update()
}
f.oninput=()=>{el('next').disabled=Array.from(new FormData(f).values()).length!==3;el('confirm').hidden=true};
f.onsubmit=e=>e.preventDefault();el('next').onclick=()=>record(false);el('skip').onclick=()=>el('confirm').hidden=false;
el('cancel').onclick=()=>el('confirm').hidden=true;el('pass').onclick=()=>record(true);
el('copy').onclick=async()=>{const p=el('preview');try{await navigator.clipboard.writeText(p.value);el('notice').textContent='已复制，请粘回对话'}catch{p.select();el('notice').textContent='已选中，请手动复制'}};
update()
</script></html>"""


if __name__ == '__main__':
    main()
