"""Portable local result reader. Embed audited summaries only. Do not load remote assets."""
from html import escape
import json

from app.backtest_center.codec import digest


def render(result):
    payload = json.dumps(result, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
    extended = 'hour' in result
    page = PAGE.replace('@@HOUR@@', HOUR if extended else '')
    page = page.replace('@@MORE@@', MORE if extended else '').replace('@@LINK@@', LINK if extended else '')
    page = page.replace('@@DEFAULT@@', 'rules' if extended else 'joint')
    return page.replace('@@HASH@@', escape(digest(result))).replace('@@DATA@@', payload)


HOUR = '''<p>表末三组另做 60 分钟独立开仓，在查看多周期结果后提出。只改变开仓周期，其余持仓管理和成交条件不变。详情中的原始交叉仍含三个周期。<a href="index.html">查看原始对照</a></p>'''
MORE = ",hour_rules:'单独 60 分钟 · 共同规则',hour_resonance:'单独 60 分钟 · 四项共振',hour_discretion:'单独 60 分钟 · 例外试单'"
LINK = "arm.startsWith('hour_')?'hour/':"


PAGE = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>苏冰逐课复核 · 回测中心</title>
<style>
:root{color-scheme:light;--muted:#526373;--teal:#006459;--line:#dce4e5}
*{box-sizing:border-box}body{margin:0 auto;max-width:1380px;padding:30px 4%;font:15px/1.65 system-ui;color:#193042;background:#f6f8f8}
header,section,details{background:white;border:1px solid var(--line);border-radius:14px;padding:16px 22px;margin:16px 0}
h1{font-size:clamp(24px,4vw,36px);margin:2px 0}h2,summary{font-size:19px;font-weight:650;margin:5px 0}
label{font-size:14px;display:inline-block;margin-right:12px}summary,select,button{cursor:pointer}
a,button{color:var(--teal)}select,button{background:#fff;border:1px solid #a4b9be;padding:7px 10px;border-radius:6px;font:inherit}
button{padding:3px 7px}small,p{color:var(--muted)}p{margin:6px 0 12px}
.scroll{overflow:auto;max-height:80vh}table{border-collapse:collapse;width:100%;white-space:nowrap;font-variant-numeric:tabular-nums;font-size:14px}
td,th{text-align:right;border-bottom:1px solid var(--line);padding:9px 10px}th{background:#edf2f3;position:sticky;top:0}
td:first-child,th:first-child{text-align:left}tr.mark,tbody tr:hover{background:#e9f6f2}
#cards td{text-align:left;white-space:normal;min-width:114px}#cards td:last-child{min-width:270px}
#cards td:nth-child(2){min-width:175px}.plus{color:#a2331f}.minus{color:#007355}
#evidence{overflow-wrap:anywhere}b{font-weight:650}.tag{color:var(--teal);font-weight:700;letter-spacing:.08em}
@media(max-width:600px){body{padding:12px}section,details,header{padding:12px}td,th{padding:7px}label{margin:4px 0}}
</style>
<header><div class="tag">归一量化　/　回测中心　/　苏冰</div>
<h1>逐课复核与跨品种检验</h1>
<p>两段历史都已用于研究。下表按实月成交回执扣除手续费与滑点，将首次开仓至完全平仓合为一轮。未平仓计入权益，暂不计胜负。</p>
<a href="lessons.md">逐课出处与差异</a>　<a href="../subing-breadth-20261222/reviewed/index.html">原批注与图</a>　
<a href="../../docs/research/subing-relearn.md">实验约定</a>　<a href="study-@@HASH@@.json">汇总原件</a>@@HOUR@@</header>
<section><label>历史窗口　<select id="window"><option value="universe">前窗　2023.01.03 – 2024.03.29</option>
<option value="forward" selected>后窗　2024.07.01 – 2026.06.30</option></select></label>
<label>单边滑点　<select id="ticks"><option value="1">一跳</option><option value="2">两跳</option></select></label>
<h2>同一组 20 个独立账户</h2><p>每品种初始 100 万元。净额合计仅展示分布，不能当成共用 100 万的组合收益。点击规则名称查看该组每个品种。</p>
<p>原始成交额有缺证，无法参与的机会可能造成零成交，不能据此判为保本或优胜。价量边界及其后三项统一用分钟量和高低价证明分时方向，无法确定就放弃，不补造均价。</p>
<div class="scroll" id="totals"></div></section>
<section><label>规则　<select id="arm"></select></label><label>归因　<select id="freq"><option value="">全部</option>
<option>15m</option><option>30m</option><option>60m</option></select></label>
<h2 id="focus"></h2><p id="facts"></p><p id="checks"></p>
<details><summary>从交叉到盈利，全部入场周期</summary>
<p>每次交叉可等后续确认。同刻多周期按规则筛选后，已有持仓、风险限额和执行限制都可能减少实际成交。胜率只按已平仓轮次计算。</p>
<div class="scroll" id="flow"></div><p id="losses"></p><p id="votes"></p></details>
<p>分周期只按首次入场归因，各周期共用该品种的资金、持仓和风险约束。回撤和费用按整个账户列示。金额单位为元。</p>
<div class="scroll" id="accounts"></div><p id="proof"></p></section>
<details><summary>两窗、两档成本一起看</summary><p>综合改善要求胜率、净额、盈利品种数同时高于原基准，且账户最大回撤中位数不恶化。括号内为四组中最小的平仓轮次，少量交易不能认定适配。</p>
<div class="scroll" id="robust"></div></details>
<details><summary>已答图回归</summary><p>显示当前所选规则在后窗一跳的决定。只比较同一根同一方向。持仓图须匹配同一入场时刻、成交价、持仓量与第一次管理。筛选未通过或没有对应仓位不补造判断。旧答案已参与研究，只算回归。</p>
<div class="scroll" id="review"></div></details>
<details><summary>第三期 132 张规则卡</summary><p id="scope"></p><label>筛选　<select id="status"></select></label><div class="scroll" id="cards"></div></details>
<small id="evidence">仅离线研究，未切换 Paper。结果摘要 @@HASH@@</small>
<script type="application/json" id="data">@@DATA@@</script>
<script>
const $=id=>document.getElementById(id), result=JSON.parse($('data').textContent);
const nameOf={daily:'原基准',rules:'共同规则',price:'价格比例',probe:'放量一手',resonance:'四项共振',flex:'短线兑现',active:'频繁上榜',tempo:'第八根检查',line:'原始成交额 · 缺证',bounds:'价量边界',joint:'五项共振',discretion:'例外试单',fast:'五分钟确认'@@MORE@@};
const products={ap:'苹果',c:'玉米',cf:'棉花',cj:'红枣',fg:'玻璃',i:'铁矿石',j:'焦炭',jm:'焦煤',lh:'生猪',m:'豆粕',ma:'甲醇',oi:'菜油',p:'棕榈油',pk:'花生',pp:'聚丙烯',sa:'纯碱',sr:'白糖',ta:'PTA',ur:'尿素',v:'PVC'};
const action={NEAR:'近',FAR:'远',UNPROVEN:'未证',OPEN:'开仓',OBSERVE:'观察',SKIP:'放弃',HOLD:'持有',HANDOVER:'交接',ADD:'加仓',CLEAR:'清仓',REDUCE:'减仓'};
const arms=Object.keys(nameOf).filter(a=>a in result.comparison);
function cell(tag,value,where){let el=document.createElement(tag);if(value instanceof Node)el.append(value);else el.textContent=value;where.append(el);return el}
function grid(id,heads,rows){let root=$(id);root.replaceChildren();let t=cell('table','',root);let r=cell('tr','',cell('thead','',t));
heads.forEach(h=>cell('th',h,r));let b=cell('tbody','',t);rows.forEach(v=>{let row=cell('tr','',b);v.forEach(x=>cell('td',x,row))})}
function num(n){return Number(n).toLocaleString('zh-CN',{maximumFractionDigits:0})}
function pct(n){return n==null?'—':Number(n).toFixed(2)+'%'}
function cash(n){let el=document.createElement('span');el.textContent=(n>0?'+':'')+num(n);el.className=n>0?'plus':n<0?'minus':'';return el}
function option(id,k,v){let o=cell('option',v,$(id));o.value=k}
arms.forEach(a=>option('arm',a,nameOf[a]));$('arm').value='@@DEFAULT@@';
function draw(){
const w=$('window').value, tick=$('ticks').value, arm=$('arm').value, f=$('freq').value;
const rows=result.tables[w][tick], group=rows[arm], v=group.total;
grid('totals',['规则','净赢 / 平仓','净胜率','未平轮','净额合计','盈利品种','零交易','净额中位','回撤中位','最深回撤','扣除最优品种'],arms.map(a=>{
let x=rows[a].total,btn=document.createElement('button');btn.textContent=nameOf[a];btn.onclick=()=>{$('arm').value=a;draw()};
return [btn,x.wins+' / '+x.closed,pct(x.rate),x.open_rounds,cash(x.net),x.positive,x.idle,cash(x.median),pct(x.median_dd),pct(x.worst_dd),cash(x.without_best)]}));
$('totals').querySelectorAll('tbody tr')[arms.indexOf(arm)].className='mark';
$('focus').textContent=nameOf[arm]+' · '+(f||'全部入场周期');
$('facts').textContent='全部周期的三段净额依次为 '+v.thirds.map(num).join(' / ')+' 元。每轮净赢平均 '+(v.average_win==null?'—':num(v.average_win))+' 元，未赢轮次平均损失 '+(v.average_nonwin==null?'—':num(v.average_nonwin))+' 元。实际追加 '+v.additions+' 次。';
const checks=Object.values(group.checks), sum=k=>checks.reduce((s,r)=>s+(r[k]||0),0);
$('checks').textContent=arm!=='daily'?'全部周期首仓 '+sum('openings')+' 笔，其中轻仓 '+sum('light')+' 笔。交接 '+sum('transfers')+' 次。'+
('five' in checks[0]?'五项全中且允许入场 '+sum('five')+' 次，其中入选 '+sum('five_selected')+' 次、成交 '+sum('five_filled')+' 次。':''):'';
const flow=group.flow;
grid('flow',['原始交叉','准许开仓','同刻入选','排队','首仓成交','已平轮次','净盈利轮次'],
[[flow.crosses,flow.eligible,flow.selected,flow.queued,flow.opened,flow.closed,flow.wins]]);
$('losses').textContent='未净赢 '+(flow.closed-flow.wins)+' 轮。首次加减仓或平仓前，管理记录中见过毛浮盈 '+(flow.positive||0)+' 轮，未见毛浮盈 '+(flow.nonpositive||0)+' 轮，缺少观察 '+(flow.unobserved||0)+' 轮。另按费用看，有 '+(flow.fees_erased||0)+' 轮成交已有毛利，扣手续费后未净赢。两种统计有重叠，观察到浮盈也不代表能以该价成交。';
$('votes').textContent='five' in checks[0]?'按入场时有证据支持的项数分组，净赢 / 平仓为 '+[0,1,2,3,4,5].map(n=>n+' 项 '+(flow['wins_'+n]||0)+' / '+(flow['votes_'+n]||0)).join('，')+'。缺证的项不计支持。':'';
grid('accounts',['品种','净赢 / 平仓','胜率','净额','全账户费用','全账户回撤','三段全账户净额','原生记录'],Object.entries(group.accounts).sort().map(([p,a])=>{
let x=f?a.frequency[f]:a;let link=document.createElement('a');link.textContent=a.run_id.slice(0,10);link.title=a.run_id;
link.href=(arm==='daily'?'../subing-dynamic-20261222/':(@@LINK@@'five' in group.checks[p]?'joint/':''))+w+'/'+p+'/'+a.run_id+'.json';
return [p.toUpperCase()+' · '+products[p],x.wins+' / '+x.closed,pct(x.closed?100*x.wins/x.closed:null),cash(x.net),num(a.fees),pct(a.drawdown_pct),a.thirds.map(num).join(' / '),link]}));
const entries=result.review.filter(x=>x.arm===arm).sort((a,b)=>a.case.localeCompare(b.case));
grid('review',['案例','批注','复核决定','选中','首仓成交','原因'],entries.map(r=>[r.case,(action[r.expected]||'')+' '+action[r.target],
(action[r.geometry]||'')+' '+action[r.prediction],r.selected==null?'—':r.selected?'是':'否',r.filled==null?'—':r.filled?'是':'否',String(r.reason)]));
$('proof').textContent=arm==='daily'?'原基准的 14 张图见页首原批注。':'按持仓图严格匹配的案例数为 '+entries.filter(r=>r.case.startsWith('H')).length+' / 2。';
}
grid('robust',['规则','综合改善组数','两窗两档均正品种','15 分钟','30 分钟','60 分钟'],arms.filter(a=>a!=='line').map(a=>{
const r=result.comparison[a];return [nameOf[a],r.improved+' / 4',r.both.join(' ').toUpperCase()||'—',...['15m','30m','60m'].map(f=>Object.entries(r.intervals[f]).map(([p,n])=>p.toUpperCase()+'('+n+')').join(' ')||'—')]}));
const deck=result.cards;
$('scope').textContent='已核对 '+result.notes.pages+' 页笔记、'+result.notes.checks+' 个对照项。卡片会重述同一动作，数量不代表完成度。';
option('status','','全部');[...new Set(deck.map(r=>r.status))].forEach(s=>option('status',s,s));
function cards(){grid('cards',['编号','教学主题','性质','适用范围'],deck.filter(r=>!$('status').value||r.status===$('status').value).map(r=>[r.id,r.title,r.status,r.detail]))}
$('status').onchange=cards;['window','arm','freq','ticks'].forEach(k=>$(k).onchange=draw);cards();draw()
</script></html>"""
