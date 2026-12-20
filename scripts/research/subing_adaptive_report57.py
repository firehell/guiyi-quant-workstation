"""View the three predeclared entry policies with and without the cost-distance filter."""
from hashlib import sha256

from scripts.research import subing_adaptive_distance57 as d

SUMMARY = '32f08b7342508fa4a820a56c990247e803c2185cdc5253350436bf2d668b12bb'


def build():
    table = d.read(d.OUTPUT,SUMMARY)
    baseline = d.protocol()
    d.check(table['protocol']==d.PLAN and len(table['results'])==9 and
            {(x['arm'],x['cost']) for x in table['results']}==set(baseline),'REPORT')
    lines = []
    for g in table['results']:
        prior = baseline[g['arm'],g['cost']]
        d.check(prior['account']==g['parent'],'REPORT_REFERENCE')
        r = d.read(d.OUTPUT/'accounts',g['account'])
        quarters = d.c.quarterly(r,[x['end'] for x in prior['quarters']])
        maximum = max(d.D(x['net']) for x in r['closed'])
        lines.append((dict(prior,label='对照'),d.c.OUTPUT,'../../subing-adaptive-56/continuous/accounts/'))
        lines.append((dict(g,label='距离筛选',quarters=quarters,mode='distance',best=maximum),d.OUTPUT,'accounts/'))
    labels = dict(BATCH='第 57 批',TITLE='均线距离与交易成本',CHART='筛选前后的累计结算净额',
                  TIP='每一对采用相同的空头二破管理。距离筛选只保留开仓时收盘价到均线的距离大于预计往返成本的信号。',
                  NOTE='距离门槛在各档均按原费率、每腿一跳估计。',FOLDER='')
    return d.report.render(lines,SUMMARY,labels)


def save():
    raw = build().encode()
    path = d.OUTPUT/(sha256(raw).hexdigest()+'.html')
    if not path.exists():
        path.write_bytes(raw)
    d.check(path.read_bytes()==raw,'HTML')
    return path


if __name__=='__main__':
    print(save())
