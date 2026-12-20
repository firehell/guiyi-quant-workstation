"""Local reader for common50. It only follows content addresses from the audited comparison."""
from decimal import Decimal as D
from html import escape
from os.path import relpath

from scripts.research import subing_adaptive_common50 as study

f = study.f
table, cash = f.matched.table, f.matched.cash


def render(digest):
    current = f.matched.read(study.OUTPUT, digest)
    study.check((current['protocol'], current['market'], current['parent']) ==
                (study.PLAN, study.MARKET, study.PARENT), 'REPORT')
    out = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>苏冰 · 焦煤跨月学习复核</title>
<style>
body{background:#f4f6f5;color:#183333;font:16px/1.65 system-ui;margin:auto;max-width:1060px;padding:4%}
h1{font-size:clamp(25px,4vw,39px);line-height:1.3;margin:.5em 0}
h2{font-size:22px}h3{font-size:17px}section{background:white;margin:24px 0;padding:3%;border-radius:14px}
.scroll{overflow:auto}table{font-variant-numeric:tabular-nums;width:100%;white-space:nowrap;border-collapse:collapse}
th,td{text-align:right;padding:8px 12px;border-bottom:1px solid #d9e3df;font-size:14px}
th{background:#edf5f1}td:first-child,th:first-child{text-align:left}
summary,a{color:#00685b;font-weight:600;cursor:pointer}
details{padding:12px 0;border-bottom:1px solid #def}a{margin-right:18px}
small{font-weight:600;color:#6a5946}
</style><body><small>苏冰研究　 /　焦煤 15 分钟　 /　第 49–50 批</small>
<h1>跨月学习，还是恰好避开了亏损？</h1>
<p>每个账户单独从 100 万元开始。表内为历史开发回放的净额，单位元，含研究费率与不利滑点。
窗口彼此独立。共同条件仅要求跨月算法有足够历史，无法在近、远间确定的交叉仍保留比较。</p>
<p>原参照按本合约交点判断。同条件参照只在缺跨月计算依据时拦住开仓。学习组 A 换成早先其他实月的波幅归一尺度。
B 调整空头连续第二次收破前高，C 增加开盘区间内多头均价复核。下表的分类差等于学习组减同条件参照。</p>"""
    for w, label in f.matched.WINDOWS.items():
        groups = current['results'][w]
        rows, details = [], ''
        for arm, target in study.PAIRS.items():
            for cost, title in f.matched.COST.items():
                pair = groups[cost]['pairs'][arm]
                link, runs = '', []
                for key, name in [('old', '原参照'), ('control', '同条件参照'), ('target', '学习组')]:
                    folder = study.OUTPUT if key == 'control' and not pair['reused'] else f.OUTPUT
                    d = pair[key]
                    runs.append(f.matched.read(folder/'accounts', d))
                    path = relpath(folder/'accounts'/(d+'.json'), study.OUTPUT)
                    link += f'<a href="{escape(path)}">{name}账本</a>'
                for k,v in study.compare(*runs).items():
                    study.check(f.baseline.entry.universe._bytes(v) ==
                                f.baseline.entry.universe._bytes(pair[k]), 'REPORT_SUM')
                base, common, alt = (f.matched.rounds(r) for r in runs)
                group = ('单独 A' if arm=='ref' else f'{arm} → {target}')
                amounts = [sum(x.values(), D(0)) for x in (base, common, alt)]
                rows.append((group, title, *(cash(v) for v in amounts),
                             cash(amounts[1]-amounts[0]), cash(amounts[2]-amounts[1])))
                if arm != 'ref':
                    continue
                data = []
                for k in sorted(base.keys() | common.keys() | alt.keys(), key=lambda t:t[2]):
                    notes = []
                    if (k in base) != (k in common):
                        notes.append('资格改变路径')
                    if (k in common) != (k in alt):
                        notes.append('学习新增' if k in alt else '学习未做')
                    elif k in alt:
                        notes.append('共同' if common[k] == alt[k] else '共同但净额变动')
                    data.append((k[0], f.matched.local(k[2]), '多' if k[1]=='LONG' else '空',
                                 *(cash(r.get(k)) for r in (base, common, alt)), '、'.join(notes)))
                details += f'<details><summary>{title}　单独 A 逐笔核对</summary><p>{link}</p>'
                details += table(['实月','信号时间 · 北京','方向','原参照','同条件参照','学习组','变化'], data)+'</details>'
        pair = groups['base']['pairs']['ref']
        change = pair['classification']
        out += f"""<section><h2>{label}</h2>
<p>原成本下，缺历史等条件拦住 {pair['withheld']} 个开仓信号。单独 A 与同条件参照共有 {change['shared']} 笔，
少做 {change['lost']} 笔，新增 {change['added']} 笔，净差 {cash(D(change['difference']))} 元。</p>"""
        out += table(['比较','费率与滑点','原参照','同条件参照','学习组','资格差','分类差'], rows)
        out += '<h3>成交配对</h3>'+details+'</section>'
    return out+f"""<p>逐笔按原始信号时刻、实月和方向匹配。破折号表示无此整笔，净额为该轮所有成交扣费后合计。
后续暂停与恢复会影响交易集合。未决的持仓规则继续沿用已成立的退出义务。
历史数据已经用于研究，无法证明独立样本表现。未改变 Original 或运行策略。</p>
<a href="{escape(digest)}.json">查看全部配对和账户摘要</a></body></html>"""


def write(digest):
    path = study.OUTPUT/(digest+'.html')
    text = render(digest)
    path.write_text(text, encoding='utf-8')
    return path


if __name__ == '__main__':
    from sys import argv
    print(write(argv[1]))
