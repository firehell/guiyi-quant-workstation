"""Review receipt-backed protection on the frozen independent 82 accounts."""
from collections import Counter, defaultdict
from hashlib import sha256
from types import SimpleNamespace

from app.market_data.research_inputs import _wire
from scripts.research import subing_adaptive_episodes82 as episodes
from scripts.research import subing_original_obligations76 as ob
from scripts.research import subing_original_reductions77 as breaks77
from scripts.research import subing_original_transfer79 as transfer79

AT, TICK = ob.AT, ob.TICK
ROOT = ob.ROOT
OUTPUT = ROOT/'output/subing-original-83/protection'
PLAN = '5f75098843697148cbfe8c179b2350257ed23b98ec7f745662aeb1d0e5a7f3f4'
SOURCE82 = 'b404e3f1c2921df6fb004169b152785c4a30b4fce84ac31649ce79e193295bec'
SOURCE77 = '438f9953479b20872f23e6914fce2226943d523a44673d25b85bb6e41124eb6b'
S1_FOLLOWUP = '067e76eb4f9fa9d51b848cc24d6b184e7a7cdff269ae8bb2255fe1f7a07b6a1e'
S1_MARKERS = frozenset((
    ob.receipts.FIRST, ob.receipts.EARLIER, ob.S1_SECOND, 'S1_FIRST_REDUCTION_NOT_SETTLED',
    'S1_SECOND_HIGH_REMAINING_SIZE_UNCONFIRMED', 'S2_EARLIER_REDUCTION_AWAITS_RECONCILIATION',
))
LAST_LOT_EVIDENCE = S1_MARKERS | {ob.FAR,ob.A20_WAIT,'CONTINUE_ACTIVE_BASIS','KEEP_HOLDING_BASIS'}
GAPS = frozenset((ob.GAP,ob.PENDING))


def require(ok, key):
    if not ok:
        raise ValueError('PROTECTION83_' + key)


def proven_last_short(row, path, ledger, orders):
    """Recognize an inherited S1 last lot from filled 1+2 in one earlier basis.

    The result is a hold diagnosis only. Any live exit, stricter EMA trigger,
    or separate unresolved rule leaves the original classification in place.
    """
    reasons = set(row['reasons'])
    if (path.side != 'SHORT' or (path.opening['quantity'], row['quantity']) != (4,1)
            or row['status'] != 'WAIT_EVIDENCE' or not reasons & S1_MARKERS
            or not reasons <= LAST_LOT_EVIDENCE or row['close'] > row['ema']
            or reasons & {ob.FAR,ob.A20_WAIT} and row['cross'] != 'GOLDEN'):
        return None
    at, known, since = row['at'], row['known_at'], row['basis_since']
    require(at+TICK == known and path.quantity(at)==1, 'HELD_PREFIX')
    if ob.usable(orders,ledger.orders,at,known):
        return None
    handovers = [item for item in ledger.approvals[path.position] if AT(item['approval']['known_at']) < known]
    if not handovers:
        return None
    handover = handovers[-1]
    approval = handover['approval']
    require((AT(approval['known_at']),approval['to_frequency'],approval['position_id'],approval['contract']) ==
            (since,row['frequency'],path.position,path.contract), 'ACTIVE_HANDOVER')
    if AT(handover['target']['confirmed_at']) >= since-TICK:
        return None
    by_intent = defaultdict(list)
    for fill in path.exits:
        if AT(fill['fill_at']) < known:
            if fill['action']!='REDUCE' or AT(fill['fill_at']) >= since:
                return None
            by_intent[fill['decision_id']].append(fill)
    earlier = sorted((order for order in orders if order['intent_id'] in by_intent),key=lambda r:AT(r['confirmed_at']))
    if len(earlier)!=2:
        return None
    first, second = earlier
    if ([first['quantity'],second['quantity']] != [1,2] or
            ob.receipts.S1_FILL not in first['reasons'] or ob.receipts.KEEP_ONE not in second['reasons']
            or first['intent_id'] not in second['evidence_ids']):
        return None
    ordered = [AT(x['confirmed_at']) for x in earlier]
    first_period, second_period = (ledger.period(path,when) for when in ordered)
    if not first_period == second_period or not first_period.active_since < ordered[0] < ordered[1] < since:
        return None
    for order, submitted, finish in zip(earlier,ordered,(ordered[1],since),strict=True):
        fills = by_intent[order['intent_id']]
        require((order['position_id'],order['contract'],order['action'])==(path.position,path.contract,'REDUCE'),
                'REDUCTION_OWNER')
        if (sum(r['quantity'] for r in fills)!=order['quantity'] or
                any(not submitted<AT(r['fill_at'])<finish for r in fills)):
            return None
    return dict(reason='S1_RECEIPTED_LAST_LOT_WAIT_EMA', disposition='HOLD', quantity=1, order=None,
                old_frequency=first_period.active_frequency, old_since=first_period.active_since,
                handover=handover, first=ob.settled_order(first,path), second=ob.settled_order(second,path))


def detail_break(item, peers):
    scope = item['scope']
    return dict(at=item['at'], since=item['since'], period=scope['period'], ordinal=scope['ordinal'],
                handed=item['handover'] is not None,
                initial=scope['initial_lots'], quantity=scope['lots'], close=scope['close'], ema=scope['ema'],
                low=scope['low'], previous_extreme=item['previous_extreme'], source=item['source'],
                previous_source=item['previous_source'], first_at=item['first'], first_receipts=item['first_received'],
                second_receipts=item['second_received'], other_reductions=item['other_reductions'],
                outstanding=item['prior_orders'], verified_action=item['proposed'],
                same_clock_orders=item['observed']['orders'], between=item['between'],
                matches_actual=item['independent_action_matches'], continuous77=peers)


def legacy_points():
    past = ob.replay.read(ROOT/'output/subing-original-77/reductions',SOURCE77)
    require(past['protocol']==breaks77.PLAN,'77_PROTOCOL')
    found = defaultdict(list)
    for group in past['observed']:
        for row in group['rows']:
            key = (*row['anchor'][:2],row['at'],row['scope']['period'])
            found[key].append(dict(ticks=group['ticks'], anchor=row['anchor'], since=row['since'],
                                   ordinal=row['scope']['ordinal'], qty=row['scope']['lots'],
                                   finding=row['proposed']['reason'], source=row['source']))
    return found


def reclassify_gaps(roots, proven):
    """Retire only the matching technical root and keep any next independent gap."""
    removed, left = [], []
    for root in roots:
        if root['technical'] not in GAPS:
            continue
        if witness := proven.get(root['at']):
            removed.append(dict(previous=root,resolution=witness))
        else:
            left.append(root)
    return removed, left


def holder_clock_gap(root, sessions):
    # The next archived session is descriptive. Its receipt cannot enable an earlier handover.
    next_session = min((s for s in sessions if s.start>=root['at']),key=lambda s:s.start,default=None)
    target = root['upper']
    require(target is not None and target['supports_holding'] is True
            and AT(target['confirmed_at'])<root['at'],'P9_CLOCK_SCOPE')
    return dict(at=root['at'], old_frequency=root['frequency'], target=target,
                next_session=_wire(next_session) if next_session is None else _wire({
                    'start':next_session.start,'end':next_session.end,'day':next_session.trading_day,
                    'known_at':next_session.known_at,'source':next_session.source_identity,
                    'known_before_cut':next_session.known_at<=root['known_at']}))


def audit_episode(prepared, minutes_by_day, physical_minutes, market, peers, book, summary, anchor, ticks):
    ledger = ob.replay.Ledger(book)
    path, = ledger.rounds.values()
    require((path.contract,path.side,path.signal_at)==tuple(anchor)
            and book['episode_at']==path.signal_at and book['slippage_ticks']==ticks, 'EPISODE_ANCHOR')
    orders = ob.legs.obligation(ledger,book)
    ob.audit_receipts(path,orders,ledger,physical_minutes,book)
    minutes = tuple(row for d in book['daily'] for row in minutes_by_day[d['day']])
    require(len(minutes)==book['minute_count'],'EXACT_SESSION_SCOPE')
    scope = SimpleNamespace(sources=prepared[0].sources, calendar=prepared[0].calendar,minutes=minutes)
    original = ob.receipts.audit((scope,prepared[1],None),book,ticks)['positions']
    roots = ob.root_map(_wire(dict(positions=original)))
    original = ob.read_round(path,book['management'],ledger,list(orders.values()),market,roots)
    require(_wire(episodes.summarize(original))==summary['path'],'82_FIRST_GAP')
    technical = [r for r in book['management'] if r['status']!='TIME_CLEAR']
    new_proofs = {}
    for r in technical:
        reasons = set(r['reasons'])
        if not reasons & S1_MARKERS or not reasons <= LAST_LOT_EVIDENCE or r['quantity']!=1:
            continue
        clock = AT(r['at'])
        prior, mark, _, cross, _, period = market.proof(r,ledger.closes[path.contract,clock],ledger,path)
        point = dict(r,at=clock,known_at=mark.known_at,basis_since=period.active_since,close=mark.close,
                     ema=mark.ema,cross=cross,source=mark.source,previous_source=prior.source,previous_high=prior.high)
        if fixed := proven_last_short(point,path,ledger,list(orders.values())):
            new_proofs[clock] = dict(point,witness=fixed)
    eliminated, remaining = reclassify_gaps(original['episodes'],new_proofs)
    clock_gaps = [holder_clock_gap(r,market.sessions[path.contract]) for r in remaining
                  if r['category']=='NEXT_FULL_UPPER_CLOCK_UNPROVEN']
    strict = breaks77.inspect_round(path,technical,list(orders.values()),ledger,market)
    details = []
    for r in strict:
        scope = r['scope']
        handed = r['handover'] is not None
        used = scope['ordinal']==1 and handed or scope['lots']==1 or any(
            x['at']==r['at'] for x in (*remaining,*(e['previous'] for e in eliminated)))
        if used:
            key = (path.contract,path.side,r['at'].isoformat(),scope['period'])
            other = peers.get(key,[])
            require(all(p['source']==r['source'] for p in other),'SAME_PHYSICAL_MARK')
            details.append(detail_break(r,other))
    return dict(anchor=anchor, ticks=ticks, account=summary['account'], continuous=summary['continuous'],
                isolated=summary['isolated'], terminal=original['terminal'], closed=original['closed'],
                starting=original['initial_lots'], ending=original['ending_lots'], marks=original['steps'],
                actual_fills=len(book['fills']), first_gap_82=original['first_gap'],
                first_gap_83=remaining[0] if remaining else None, remaining=remaining, eliminated=eliminated,
                held_proofs=len(new_proofs), proved_without_new_root=len(new_proofs)-len(eliminated),
                covered=original['covered'], protection=details, clock_gaps=clock_gaps)


def summarize(group):
    return dict(accounts=len(group), fills=sum(r['actual_fills'] for r in group), marks=sum(r['marks'] for r in group),
                first_82=Counter(r['first_gap_82']['category'] if r['first_gap_82'] else 'NO_GAP' for r in group),
                first_83=Counter(r['first_gap_83']['category'] if r['first_gap_83'] else 'NO_GAP' for r in group),
                proof_roots=sum(len(r['eliminated']) for r in group),
                proof_rows=sum(r['held_proofs'] for r in group),
                next_gaps=[dict(anchor=r['anchor'],before=r['first_gap_82'],after=r['first_gap_83']) for r in group
                           if r['first_gap_82'] != r['first_gap_83']],
                confirmed_after_handover=Counter(p['verified_action']['reason'] for r in group
                    for p in r['protection'] if p['handed'] and p['ordinal']==1 and p['matches_actual']))


def report(prepared):
    raw = (ROOT/'docs/research/subing-original-protection83.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    require(sha256(raw).hexdigest()==PLAN,'PROTOCOL')
    source = ob.replay.read(episodes.OUTPUT,SOURCE82)
    require(source['protocol']==episodes.PLAN and source['index']=={str(k):v for k,v in episodes.PINS.items()},
            '82_IDENTITY')
    owner = transfer79.answers()
    reply = (ROOT/'output/subing-original-owner-review'/(S1_FOLLOWUP+'.txt')).read_bytes()
    require(sha256(reply).hexdigest()==S1_FOLLOWUP and reply.decode().splitlines()[0]=='1. 留一手',
            'S1_FOLLOWUP')
    market = ob.replay.Market(prepared[0],prepared[1])
    days = defaultdict(list)
    physical_minutes = {}
    for row in prepared[0].minutes:
        bar = row.execution.bar
        days[str(bar.trading_day)].append(row)
        physical_minutes[bar.physical_contract,bar.bar_end] = row
    peers = legacy_points()
    groups, summaries = {}, {}
    for ticks,lane in ((1,'one'),(2,'two')):
        index = episodes.index(ticks)
        audited = []
        for row in source['rows']:
            choice = row[lane]
            require(choice['account']==index[AT(row['anchor'][2])],'82_ACCOUNT')
            if choice['isolated']=='FILLED':
                book = ob.replay.read(episodes.OUTPUT/'accounts',choice['account'])
                audited.append(audit_episode(prepared,days,physical_minutes,market,peers,book,choice,row['anchor'],ticks))
        groups[ticks] = audited
        summaries[ticks] = dict(all=summarize(audited),
                                independent_only=summarize([r for r in audited if r['continuous']!='FILLED']),
                                continuous_also=summarize([r for r in audited if r['continuous']=='FILLED']))
    require([(len(groups[k]),summaries[k]['independent_only']['accounts']) for k in groups]==[(317,79),(236,40)],
            'ACCOUNT_SCOPE')
    return dict(protocol=PLAN, source82=SOURCE82, source77=SOURCE77, owner=dict(owner,s1_followup=S1_FOLLOWUP),
                summaries=summaries, accounts=groups)


if __name__=='__main__':
    print(ob.chain.store(OUTPUT,report(ob.chain.h.prepare(market_only=True))))
