"""Separate the same-session cutoff from the fixed one-minute execution delay."""
from dataclasses import replace
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.subing_original.account import _direction
from scripts.research import subing_adaptive_timing61 as timing

base, history, friction, w, c = timing.base, timing.history, timing.friction, timing.w, timing.c
AT = timing.AT
PLAN = '168ae3c42833c2526e094965e929efd2184e9789d0cad3431950ddc0526f3fb7'
SOURCE = 'c398cdfd6a8c8587d1aa9d129665a2122aba5ec5270b0446da2707c8f7426a48'
OUTPUT = timing.OUTPUT.parent/'boundary'


def check(ok, key):
    if not ok:
        raise ValueError('BOUNDARY61_' + key)


def protocol():
    raw = (friction.ROOT/'docs/research/subing-adaptive-boundary61.md').read_bytes()
    body, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(body).hexdigest()==PLAN,'PLAN')
    refs,late = timing.protocol()
    package = friction.holding.read(timing.OUTPUT,SOURCE)
    check(package['protocol']==timing.PLAN and (package['origin'],package['stress'])==(refs[1][0],refs[2][0]),'SOURCES')
    delayed = {}
    for ticks,(parent,report) in refs.items():
        candidate = package['candidates'][str(ticks)]
        other = friction.holding.read(timing.OUTPUT/'accounts',candidate['account'])
        check((other['protocol'],other['parent'],other['slippage_ticks'],D(other['fee_factor'])) ==
              (timing.PLAN,parent,ticks,1) and all(other[k]==report[k] for k in ('signals','scale','terms','factors',
              'signal_decisions','minute_count')), 'DELAY')
        delayed[ticks] = candidate['account'],other
    return refs,late,delayed


class Account(base.p9.Account):
    def _fill_open(self, row, received):
        bar = row.execution.bar
        request = self.pending_opens[bar.physical_contract]
        if self._eligible(row,request.confirmed_at) and not self._gate(request.product) and (
                (bar.close-request.risk_stop)*_direction(request.side)>0):
            basis,_ = self.plans[request.decision_id]
            window = self._active_session(bar)
            if not (row.active_rank1 and self.rank1.get(request.product)==request.contract and
                    timing.fits(window,basis.bar_end,bar.bar_end)):
                del self.pending_opens[request.contract]
                self._event(request.decision_id,request.contract,received,'EXPIRED',timing.OUTSIDE)
                return
        super()._fill_open(row,received)


class Replay(history.Replay):
    def __init__(self, prepared, late, ticks, parent):
        super().__init__(prepared,'rank59','base',late)
        check(ticks in (1,2) and c.short._wire(list(self.rows.values()))==parent['signal_decisions'] and
              self.scale_hash==parent['scale'],'SIGNALS')
        book = self.book
        self.profile = friction.key(D(1),ticks)
        self.policy += ':' + PLAN
        identity = w.payload_hash((book.run_id,self.policy,parent['run_id'],self.profile))
        self.book = Account(identity,replace(book.policy,slippage_ticks=ticks),calendar=book.calendar)


def boundary_check(report, market, rounds):
    attempts,events,requests = friction.retry.attempts(report)
    rows = []
    for anchor,attempt in attempts.items():
        if attempt['status']!='QUEUED':
            continue
        contract,side,stamp = anchor
        signal = AT(stamp)
        ident = attempt['request_id']
        request = requests[ident]
        terminal = next((e for e in reversed(events[ident]) if e['status'] in timing.TERMINAL),None)
        first = market.candidate_after(contract,AT(request['confirmed_at']))
        if not terminal:
            check(first is None and any(x.get('decision_id')==ident for x in report['pending']),'MISSING_TERMINAL')
            rows.append(dict(anchor=(contract,side,signal),first=None,result='PENDING'))
            continue
        if terminal['status']=='CANCELLED':
            check(anchor[:2]+(signal,) not in rounds and first is None and
                  terminal['contract']==contract and terminal['reason']=='NO_LONGER_RANK1','CANCELLED_FILL')
            at = AT(terminal['at'])
            switches = [x for x in report['switches'] if AT(x['at'])==at and x['previous']==contract]
            check(len(switches)==1 and signal<AT(request['confirmed_at'])<at,'CANCELLED_CLOCK')
            target = switches[0]['current']
            before, after = market.rows[contract,signal],market.rows[target,at]
            check(before.active_rank1 and after.active_rank1 and target!=contract and
                  market.active[contract][-1]==signal and market.active[target][0]==at and
                  all(market.execution.rank1_by_day[m.execution.bar.trading_day]==name
                      for m,name in ((before,contract),(after,target))) and
                  not any(x['decision_id']==ident for x in report['fills']), 'CANCELLED_RANK')
            rows.append(dict(anchor=(contract,side,signal),first=None,result=terminal['reason'],
                             cancelled_at=at,next_contract=target,source=before.execution.bar.source_identity,
                             next_source=after.execution.bar.source_identity))
            continue
        check(first is not None and first==AT(terminal['at']) and
              all(e['reason']!=timing.TIMING_WAIT for e in events[ident]), 'FIRST_MINUTE_NO_DELAY')
        minute = market.rows[contract,first]
        bar = minute.execution.bar
        end = market.sessions[contract,bar.trading_day,bar.session_open_at]
        inside = bar.session_open_at<signal<first and first+timing.MINUTE<=end
        if terminal['reason']==timing.OUTSIDE:
            check(not inside and terminal['status']=='EXPIRED','BOUNDARY_NOT_BINDING')
        elif terminal['status']=='FILLED':
            check(inside and AT(rounds[contract,side,signal].legs[0]['fill_at'])==first,'BOUNDARY_FILL')
        elif not inside:
            check(terminal['reason']=='P6_STOP_ALREADY_REACHED' or terminal['reason'].startswith('P7'),'OTHER_GATE')
        if inside:
            target = market.rows[contract,first+timing.MINUTE]
            q = target.execution.bar
            check(target.active_rank1 and (q.physical_contract,q.trading_day,q.session_open_at)==
                  (contract,bar.trading_day,bar.session_open_at),'NO_ADJACENT_MARKET_IDENTITY')
        rows.append(dict(anchor=(contract,side,signal),first=first,session_start=bar.session_open_at,
                         session_end=end,source=bar.source_identity,inside=inside,result=terminal['reason']))
    check(len(rows)==sum(x['status']=='QUEUED' for x in report['attempts']),'QUEUED_COVERAGE')
    return rows


def summarize(refs, delayed, candidate_ids, prepared):
    ex = prepared[0]
    market = friction.retry.Market(ex)
    result = {}
    for ticks,(original_id,original) in refs.items():
        delayed_id,late = delayed[ticks]
        middle_id = candidate_ids[ticks]
        middle = friction.holding.read(OUTPUT/'accounts',middle_id)
        check((middle['protocol'],middle['parent'],middle['slippage_ticks'],D(middle['fee_factor']))==
              (PLAN,original_id,ticks,1) and all(middle[k]==original[k] for k in ('terms','factors','signals','scale',
              'signal_decisions','minute_count')), 'CANDIDATE')
        books = original,middle,late
        a,b,d = (friction.audit_rounds(r,market,D(1),ticks) for r in books)
        proof = boundary_check(middle,market,b)
        edge1 = timing.compare(original,middle,a,b,market,ticks,ticks)
        edge2 = timing.compare(middle,late,b,d,market,ticks,ticks)
        stats = [timing.metrics(r,ex,market) for r in books]
        deltas = [stats[i+1]['net']-stats[i]['net'] for i in (0,1)]
        check(sum(deltas)==stats[2]['net']-stats[0]['net'] and
              [sum(r['delta'] for r in e['rows']) for e in (edge1,edge2)]==deltas,'BRIDGE')
        result[str(ticks)] = dict(original=original_id,boundary=middle_id,delayed=delayed_id,
                                  stats=stats,delta=deltas,proof=proof,edges=[edge1,edge2])
    return dict(protocol=PLAN,parent=SOURCE,results=result)


def study():
    refs,late,delayed = protocol()
    prepared = history.prepare()
    accounts = {}
    for ticks,(parent,report) in refs.items():
        run = Replay(prepared,late,ticks,report).drive()
        body = c.audited_report(run)
        body.update(protocol=PLAN,parent=parent,fee_factor=D(1),slippage_ticks=ticks)
        digest = base.entry.store(OUTPUT/'accounts',body).stem
        accounts[ticks] = digest
        print('boundary',ticks,digest,body['settled_net'],flush=True)
    return base.entry.store(OUTPUT,summarize(refs,delayed,accounts,prepared))


if __name__=='__main__':
    print(study())
