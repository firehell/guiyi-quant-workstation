"""Portable drill-down for the two fixed candidate books and their reference."""
from decimal import Decimal as D
from html import escape
from zoneinfo import ZoneInfo

from scripts.research import subing_original_replay98 as run

PIN = '48c9a6a912712dcf2ee7279f4387ac1aa7c23cd1731c6fc1cf85fd33b1516239'
NAMES = dict(rank59='中位数 · 基线',rms92='收盘波动',rank96='同侧排序',vote='两票一致')
LOCAL = ZoneInfo('Asia/Shanghai')


def money(x):
    return '—' if x is None else f'{D(x):+,.2f}'


def table(titles,rows):
    head = ''.join(f'<th scope="col">{t}</th>' for t in titles)
    body = ''.join('<tr>'+''.join(f'<td>{escape(str(x))}</td>' for x in row)+'</tr>' for row in rows)
    return f'<div><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def admission(book):
    def label(r):
        if r['action'].startswith('OPEN_'):
            return None
        return {'DO_NOT_OPEN':'拒开','WAIT_EVIDENCE':'待证','WAIT_OPENING_RANGE':'等出箱'}[r['action']]
    decisions = {r['at']:label(r) for r in book['signal_decisions']}
    actual = {r['at']:r['status'] for r in book['attempts']}
    reasons = {r['at']:r['verdict'] for r in book['preflight']}
    for stamp,status in actual.items():
        decisions[stamp] = ('恢复申请' if reasons[stamp]=='P7_REVIEW_RECOVERY_OPPORTUNITY' else
            {'QUEUED':'已排队','P7_PRODUCT_NET_LOSS_STREAK':'连亏暂停',
             'SAME_CLOCK_CHANGE_OR_OCCUPIED':'已有仓位或同刻变化'}[status])
    run.check(all(decisions.values()),'DISPLAY')
    return decisions


def write():
    data = run.ref.read(run.OUTPUT,PIN)
    run.check(data['signal']==run.SIGNALS and data['protocol']==run.PLAN,'REPORT')
    parts = ['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>焦煤 · 近零判断与账户差异</title>
<style>
body{margin:3em auto;padding:0 5%;max-width:990px;color:#1d3546;background:#f5f6f4;font:16px/1.6 system-ui,sans-serif}
h1{font-size:clamp(24px,4vw,38px);line-height:1.2}h2{margin:2em 0 .25em}a,small{color:#146563}
div{overflow:auto;background:white;border:1px solid #d9e0de;border-radius:9px;margin:12px 0}
table{border-collapse:collapse;white-space:nowrap;font-size:14px;font-variant-numeric:tabular-nums;width:100%}
td,th{text-align:right;border-bottom:1px solid #e8eeea;padding:10px}th{color:#47605d;background:#ecf2f1}
td:first-child,th:first-child{text-align:left}tbody tr:last-child{color:#005851;font-weight:650}
tbody tr:hover{background:#fcf3e0}summary{cursor:pointer;font-weight:600;color:#125c56}
details{padding:1em 0}section{border-top:1px solid #cad5d0;margin-top:1.5em}p{max-width:52em}
</style><body><small>苏冰 Candidate　/　焦煤实月　/　15 分钟　/　开发回放</small>
<h1>两票一致少了六次申请，收益没有提高</h1>
<p>2023-01-03 至 2026-03-31，每个账户独立从 100 万元起步。成交按单边一跳或两跳计滑点，手续费按原账扣除。以下为研究模拟，未用作样本外验收。</p>
<p><a href="#t1">一跳账</a>　<a href="#t2">两跳账</a>　<a href="'''+PIN+'''.json">完整核验</a></p>''']
    for t in ('1','2'):
        summaries = [(label,data['summary'][key][t]) for key,label in NAMES.items()]
        parts.append(f'<section id="t{t}"><h2>单边{t}跳</h2>')
        parts.append(table(['判断方式','申请','开仓','结算净额（元）','分钟回撤（元）','盈利季','去最大赢家（元）'],
            [(label,r['requests'],r['rounds'],money(r['net']),f"{D(r['drawdown']):,.2f}",
              f"{r['positive_quarters']} / 13",money(r['ex_best'])) for label,r in summaries]))
        comp = data['changes']['rank59'][t]
        a,b = (comp['differing'][k]['net_delta'] for k in ('REMOVED','SHARED'))
        run.check(D(a)+D(b)==D(summaries[-1][1]['net'])-D(summaries[0][1]['net']),'DELTA')
        parts.append(f'<p>相对基线变化 <b>{money(D(a)+D(b))} 元</b>。撤回申请贡献 {money(a)} 元，共同申请后续成交变化贡献 {money(b)} 元。</p>')
        states = [admission(run.ref.read(root/'accounts',data['accounts'][key][t]))
                  for root,key in ((run.ref.OUTPUT,'rank59'),(run.OUTPUT,'vote'))]
        items = []
        for r in comp['records']:
            contract,side,stamp = r['identity']
            time = run.ref.at(stamp).astimezone(LOCAL).strftime('%Y-%m-%d %H:%M')
            items.append((time,contract,'多' if side=='LONG' else '空',states[0][stamp],states[1][stamp],
                          money(r['baseline']),money(r['vote']),money(r['delta'])))
        parts.append('<details open><summary>逐笔核对撤回和共同申请的净额变化</summary>')
        parts.append(table(['北京时间','合约','方向','基线','两票','基线净额','两票净额','差额'],items))
        parts.append('<small>破折号表示没有开仓成交。没有申请和排队后未成交分别保留。表内金额按分展示，合计使用未舍入值。</small></details>')
        parts.append('<details><summary>展开十三个季度的结算变化（元）</summary>')
        parts.append(table(['季度',*NAMES.values()],[(f'{2023+i//4} Q{i%4+1}',*[money(s['quarterly'][i]) for _,s in summaries]) for i in range(13)]))
        parts.append('</details>')
        parts.append(f'<a href="accounts/{data["accounts"]["vote"][t]}.json">查看两票账户、实际模拟成交与日结原件</a></section>')
    parts.append('<p>八个账户期末均有 3 手余仓，已计结算浮盈。去最大赢家只做算术扣除，不推算删除交易后的新路径。</p></body></html>')
    path = run.OUTPUT/'index.html'
    path.write_text(''.join(parts),encoding='utf-8')
    return path


if __name__=='__main__':
    print(write())
