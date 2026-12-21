"""Factorial same-session and confirmed-box lower-volume test on frozen JM."""
from collections import Counter
from dataclasses import replace
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.aggregation import SessionWindow
from scripts.research import subing_adaptive_boundary61 as boundary
from scripts.research import subing_adaptive_box61 as box
from scripts.research import subing_adaptive_filter61 as filt
from scripts.research import subing_adaptive_timing61 as timing
from scripts.research.subing_adaptive_levers52 import split

base, history, friction, w, c = timing.base, timing.history, timing.friction, timing.w, timing.c
AT = timing.AT
PLAN = '030ef1890e1bbf12424ea93f2edb4f005646d8313791633b95c2cf211ee29207'
BOUNDARY = '766558cba268da77f72bb458b908cec6b00ffbcd3317cddd34716aa34a838779'
BOX_VOLUME = 'cc264fa867efafe8aa3e693cae5c9ad7b212c8ae80b675d4c1e577fa321235b3'
OUTPUT = timing.OUTPUT.parent.parent/'subing-adaptive-62/joint'
ARMS = ('original','session','box_volume','joint')


def check(ok, key):
    if not ok:
        raise ValueError('JOINT62_' + key)


def protocol():
    raw = (friction.ROOT/'docs/research/subing-adaptive-joint62.md').read_bytes()
    body, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(body).hexdigest()==PLAN,'PLAN')
    refs,late,_ = boundary.protocol()
    sess = friction.holding.read(boundary.OUTPUT,BOUNDARY)
    narrow = friction.holding.read(filt.OUTPUT,BOX_VOLUME)
    check((sess['protocol'],sess['parent'])==(boundary.PLAN,boundary.SOURCE) and
          (narrow['protocol'],narrow['source'],narrow['box'],narrow['main'])==
          (filt.NARROW,history.SUMMARY,box.PLAN,filt.MAIN),'PARENT')
    return refs,late,sess,narrow


def same_session(window, at, first):
    return window is not None and window.start < at < first <= window.end


def geometry(r):
    return {AT(x['at']):dict(x,at=AT(x['at'])) for x in r['signal_decisions']}


def read_clock(data, market):
    rows = {}
    for sig in data.values():
        contract,at,known = sig['contract'],sig['at'],AT(sig['confirmed_at'])
        source = market.rows[contract,at]
        b = source.execution.bar
        check(source.active_rank1 and b.physical_contract==contract and b.bar_end==at and
              known==at+base.p9.TICK and market.execution.rank1_by_day[b.trading_day]==contract,'SIGNAL_MINUTE')
        first = market.candidate_after(contract,known)
        if first is None:
            rows[at] = dict(contract=contract,at=at,known=known,side=sig['side'],first=None,day=b.trading_day,
                            source=b.source_identity,same=False,prior_rule=False,reason='NO_FURTHER_ACTIVE_MINUTE')
            continue
        accepted = market.rows[contract,first]
        m = accepted.execution.bar
        session_end = market.sessions[contract,m.trading_day,m.session_open_at]
        window = SessionWindow(m.session_open_at,session_end)
        same = (b.trading_day,b.session_open_at)==(m.trading_day,m.session_open_at)
        check(same==same_session(window,at,first) and accepted.active_rank1 and
              first>max(known,accepted.facts_known_at),'SESSION_IDENTITY')
        original = timing.fits(window,at,first)
        rows[at] = dict(contract=contract,at=at,known=known,side=sig['side'],first=first,source=b.source_identity,
                        first_source=m.source_identity,day=b.trading_day,first_day=m.trading_day,
                        session=b.session_open_at,first_session=m.session_open_at,first_session_end=session_end,
                        same=same,prior_rule=original,
                        reason='SAME_SESSION' if same else 'SESSION_CHANGED')
    check(len(rows)==len(data),'CLOCK_COVERAGE')
    return rows


def prove_filter(prepared, source, narrow):
    selected,volume = filt.subset(prepared,box.waits(prepared))
    rows = filt.filtered(source,selected)
    removed = {(r['contract'],r['side'],r['at']) for r in rows.values() if r['action']==filt.WAIT}
    changed = {at for at in rows if rows[at]!=source[at]}
    check(c.short._wire(volume)==narrow['volume'] and len(volume)==49 and len(selected)==20 and
          changed=={k[2] for k in removed} and len(removed)==narrow['waited']==10 and
          sum(r['action'].startswith('OPEN_') for r in rows.values())==331,'FILTER_PARITY')
    return selected,rows,removed


class SameSession(base.p9.Account):
    def _fill_open(self, row, received):
        bar = row.execution.bar
        order = self.pending_opens[bar.physical_contract]
        allowed = _has_original_context(self,row,order)
        if allowed and not same_session(self._active_session(bar),self.plans[order.decision_id][0].bar_end,bar.bar_end):
            del self.pending_opens[order.contract]
            self._event(order.decision_id,order.contract,received,'EXPIRED',timing.OUTSIDE)
            return
        super()._fill_open(row,received)


def _has_original_context(book,row,order):
    bar = row.execution.bar
    return (book._eligible(row,order.confirmed_at) and not book._gate(order.product) and row.active_rank1 and
            book.rank1.get(order.product)==order.contract and
            (bar.close-order.risk_stop)*(1 if order.side=='LONG' else -1)>0)


def replay(prepared, late, ticks, parent, waits, equivalent):
    # Reuse the old native boundary implementation only on a clock universe
    # proven equivalent before these accounts read any execution prices.
    run = history.Replay(prepared,'rank59','base',late)
    check(c.short._wire(list(run.rows.values()))==parent['signal_decisions'] and run.scale_hash==parent['scale'],'SIGNALS')
    book = run.book
    run.rows = filt.filtered(run.rows,waits)
    run.signal_hash = w.payload_hash(list(run.rows.values()))
    run.policy += ':' + PLAN
    run.profile = friction.key(D(1),ticks)
    run.arm = 'rank59_joint62' if waits else 'rank59_session62'
    factory = boundary.Account if equivalent else SameSession
    identity = w.payload_hash((book.run_id,run.policy,parent['run_id'],run.profile,run.signal_hash))
    run.book = factory(identity,replace(book.policy,slippage_ticks=ticks),calendar=book.calendar)
    new = c.audited_report(run.drive())
    new.update(protocol=PLAN,parent=parent['run_id'],fee_factor=D(1),slippage_ticks=ticks)
    return base.entry.store(OUTPUT/'accounts',new).stem


def check_session(report, proofs, rounds, market, equivalent):
    if equivalent:
        return boundary.boundary_check(report,market,rounds)
    attempts,events,requests = friction.retry.attempts(report)
    result = []
    for anchor,attempt in attempts.items():
        if attempt['status']!='QUEUED':
            continue
        contract,side,stamp = anchor
        clock = proofs[AT(stamp)]
        ident = attempt['request_id']
        check(AT(requests[ident]['confirmed_at'])==clock['known'],'OPENINTENT_TIME')
        end = next((e for e in reversed(events[ident]) if e['status'] in timing.TERMINAL),None)
        if end is not None and end['status']!='CANCELLED':
            check(clock['first']==AT(end['at']),'OPENBOUND_TIME')
            if end['status']=='FILLED':
                check(clock['same'] and (contract,side,AT(stamp)) in rounds,'SESSION_FILL')
            elif end['reason']==timing.OUTSIDE:
                check(not clock['same'],'SESSION_EXPIRY')
        result.append(dict(clock,terminal=end))
    return result


def effects(values):
    r = split(*values)
    return dict(session_only=r['fee_only'],box_only=r['tick_only'],interaction=r['interaction'],
                session_allocated=r['fee_effect'],box_allocated=r['tick_effect'],joint=r['change'])


def verify_report(r, source, expected_signals, market):
    check(r['signal_decisions']==expected_signals and len(expected_signals)==1379 and
          r['signals']==w.payload_hash(expected_signals) and
          all(r[k]==source[k] for k in ('scale','terms','factors','mode','window','minute_count','costs')) and
          [x['at'] for x in expected_signals if x['action'].startswith('OPEN_')]==[x['at'] for x in r['attempts']] and
          [x['day'] for x in r['daily']]==list(map(str,sorted(market.execution.rank1_by_day))), 'ACCOUNT_PARITY')
    submissions = {x['at']:x for x in r['attempts']}
    commands = [item for item in r['ledger_commands'] if item['command']['kind']=='ReviewOpportunity']
    recoveries = [x['evidence'] for x in r['projections']['recoveries']]
    check([item['command']['value']['evidence'] for item in commands]==recoveries,'P7_LEDGER')
    for item,record in zip(commands,recoveries,strict=True):
        contract,at = record['contract'],AT(record['bar_end'])
        bar = market.rows[contract,at].execution.bar
        session = record['completion']['session']
        position = at==market.execution.minutes[item['after']-1].execution.bar.bar_end
        check(position and record['independently_qualified'] and record['day']==str(bar.trading_day) and
              submissions[record['bar_end']]['contract']==contract and record['known_at']==submissions[record['bar_end']]['known_at'] and
              AT(session['start'])==bar.session_open_at and AT(session['end'])==market.sessions[contract,bar.trading_day,bar.session_open_at],
              'P7_MARKET_CLOCK')


def corner_accounts(ticks, ref, session, narrow, proof, ids):
    name = friction.key(D(1),ticks)
    filtered, = (r for r in narrow['results'] if r['cost']==name)
    r = friction.holding.read(filt.OUTPUT/'accounts',filtered['account'])
    check(filtered['parent']==ref[0] and (r['protocol'],r['parent'],r['slippage_ticks'],D(r['fee_factor']))==
          (filt.NARROW,ref[0],ticks,1),'FILTER_ACCOUNT')
    if proof:
        old = session['results'][str(ticks)]
        q = friction.holding.read(boundary.OUTPUT/'accounts',old['boundary'])
        check(old['original']==ref[0] and (q['protocol'],q['parent'],q['slippage_ticks'],D(q['fee_factor']))==
              (boundary.PLAN,ref[0],ticks,1),'SESSION_ACCOUNT')
        pair = old['boundary'],q
    else:
        digest = ids['session',ticks]
        pair = digest,friction.holding.read(OUTPUT/'accounts',digest)
    digest = ids['joint',ticks]
    return dict(zip(ARMS,(ref,pair,(filtered['account'],r),
                          (digest,friction.holding.read(OUTPUT/'accounts',digest))),strict=True))


def compare_corners(reports, expected, removed, proof, market, ticks, equivalent):
    raw = {k:r for k,(_,r) in reports.items()}
    check(len({r['run_id'] for r in raw.values()})==4,'UNIQUE_BOOKS')
    for name,r in raw.items():
        base_rows = raw['original']['signal_decisions'] if name in ('original','session') else expected
        verify_report(r,raw['original'],base_rows,market)
    for name in ('joint',*(() if equivalent else ('session',))):
        r = raw[name]
        check((r['protocol'],r['parent'],r['slippage_ticks'],D(r['fee_factor']))==
              (PLAN,raw['original']['run_id'],ticks,1),'CANDIDATE_IDENTITY')
    rounds = {k:friction.audit_rounds(r,market,D(1),ticks) for k,r in raw.items()}
    facts = {k:check_session(raw[k],proof,rounds[k],market,equivalent) for k in ('session','joint')}
    status = {k:dict(account=reports[k][0],**timing.metrics(r,market.execution,market)) for k,r in raw.items()}
    paired = {}
    for left,right in (('original','session'),('box_volume','joint')):
        paired[left+':'+right] = timing.compare(raw[left],raw[right],rounds[left],rounds[right],market,ticks,ticks)
    for left,right in (('original','box_volume'),('session','joint')):
        paired[left+':'+right] = filt.pair(rounds[left],rounds[right],removed,raw[left],raw[right],market,ticks)
    changes = {key:effects([status[k][key] for k in ARMS]) for key in ('net','realized','floating','fees')}
    quarters = [dict(end=group[0]['end'],**effects([r['net'] for r in group]))
                for group in zip(*(status[k]['quarters'] for k in ARMS),strict=True)]
    check(all(sum(q[k] for q in quarters)==changes['net'][k] for k in changes['net']) and
          all(changes['realized'][k]+changes['floating'][k]==changes['net'][k] for k in changes['net']), 'BRIDGE')
    return dict(accounts=status,attribution=changes,quarters=quarters,edges=paired,session_receipts=facts)


def study(account_digests=None):
    refs,late,session,narrow = protocol()
    prepared = history.prepare()
    market = friction.retry.Market(prepared[0])
    signals = geometry(refs[1][1])
    proof = read_clock(signals,market)
    mismatches = [p for p in proof.values() if p['same']!=p['prior_rule']]
    equivalent = not mismatches
    print('clock',equivalent,Counter(p['reason'] for p in proof.values()),flush=True)
    waits,modified,removed = prove_filter(prepared,signals,narrow)
    expected = c.short._wire(list(modified.values()))
    ids = dict(account_digests) if account_digests is not None else {}
    required = {(name,ticks) for name in (('joint',) if equivalent else ('session','joint')) for ticks in refs}
    if account_digests is None:
        for ticks,(_,r) in refs.items():
            if not equivalent:
                ids['session',ticks] = replay(prepared,late,ticks,r,{},equivalent)
            digest = replay(prepared,late,ticks,r,waits,equivalent)
            ids['joint',ticks] = digest
            print('joint',ticks,digest,flush=True)
    check(ids.keys()==required,'CANDIDATE_MATRIX')
    results = {}
    for ticks,ref in refs.items():
        accounts = corner_accounts(ticks,ref,session,narrow,equivalent,ids)
        results[str(ticks)] = compare_corners(accounts,expected,removed,proof,market,ticks,equivalent)
    return base.entry.store(OUTPUT,dict(protocol=PLAN,sources=[BOUNDARY,BOX_VOLUME],equivalent=equivalent,
                                        clocks=list(proof.values()),mismatches=mismatches,removed=sorted(removed),results=results))


if __name__=='__main__':
    print(study())
