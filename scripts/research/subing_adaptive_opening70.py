"""Account-level test of two P18 interpretations on frozen physical JM data."""
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_combined68 as parent
from scripts.research import subing_adaptive_discipline49 as rule
from scripts.research import subing_adaptive_discipline69 as review
from scripts.research import subing_adaptive_pause70 as pause
from scripts.research import subing_adaptive_recheck70 as recheck

p, j, grid = parent.pair, parent.j, parent.grid
ROOT = grid.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-70/opening'
PLAN = '43409b21d0fea89dc7a3c400ed1db3230c11b26927672fea045fab9d61b543e7'
SOURCE = '73ea545061d214469fdbf2123e396421c737abb86b0a91cd91546bd8f9b63ebc'
BACKGROUNDS = ('base', 'stall')
POLICIES = ('strength', 'price')
PRICE = 'PRICE_ONLY_RECHECK70'
STRONG = 'VWAP_STRENGTH_RECHECK'
RECHECK = 'd4ef802e4ab915afb2fccf48d7afffaa5a1577241c528b61487b75f8ee2830b9'


def check(ok, reason):
    if not ok:
        raise ValueError('OPENING70_' + reason)


def promote_review(row, opinion, policy):
    """Consider only a currently blocked, otherwise admissible long in the opening range."""
    check(policy in POLICIES, 'POLICY')
    check((row['at'], row['confirmed_at'], row['contract'], row['side'], row['range_reason']) ==
          (opinion['at'], opinion['known_at'], opinion['contract'], opinion['side'], opinion['p17_reason']),
          'IDENTITY')
    if row['action'] != 'WAIT_OPENING_RANGE' or row['range_reason'] != 'P18_UNPROVEN':
        return row
    if row['side'] != 'LONG' or opinion['price_delta'] is None or opinion['price_delta'] <= 0:
        return row
    check(row['frequency'] == '15m' and row['before_range'] == 'OPEN_LONG' and row['geometry'] == 'NEAR'
          and row['aligned'] is True and opinion['vwap_delta'] is not None and opinion['source']
          and opinion['checked'][0] < opinion['checked'][1] == row['at']
          and opinion['known_at'] == row['at'] + rule.TICK and opinion['first_exit_at'] is None, 'PROOF')
    strong = opinion['reason'] == STRONG
    check(strong == opinion['allow'] and (strong or opinion['reason'] == 'STILL_IN_RANGE_WITHOUT_STRENGTH'),
          'STRENGTH')
    if not strong and policy == 'strength':
        return row
    reason = STRONG if strong else PRICE
    return dict(row, action='OPEN_LONG', range_reason=reason, opening_source=opinion['source'],
                evidence=p.w.payload_hash((PLAN, reason, row['evidence'], opinion['source'])))


def freeze(run, waits, opinions):
    blocked = parent.stall.blocked()
    baseline = j.filt.filtered(run.rows, waits)
    arms = {'base': baseline, 'stall': parent.apply_stall(baseline, blocked, parent.BOX)}
    proof = {}
    for policy in POLICIES:
        qualified = {at: promote_review(row, opinions[at], policy) for at, row in run.rows.items()}
        changed = {at for at in qualified if qualified[at] != run.rows[at]}
        check(len(changed) == (13 if policy == 'strength' else 17), 'ADDITIONS')
        proof[policy] = sorted(changed)
        for name in BACKGROUNDS:
            excluded = set(waits) | (blocked if name == 'stall' else set())
            updated = dict(arms[name])
            for at in changed - excluded:
                check(updated[at] == run.rows[at], 'PRIOR_WAIT')
                updated[at] = qualified[at]
            arms[name + '_' + policy] = updated
    check(set(proof['strength']) < set(proof['price']), 'NESTED')
    seal = p.store(OUTPUT, dict(protocol=PLAN, scale=run.scale_hash, box=parent.BOX,
                               source=run.source, added=proof,
                               rows={k: list(v.values()) for k,v in arms.items()}))
    return arms, run.scale_hash, seal.stem


def setup():
    raw = (ROOT / 'docs/research/subing-adaptive-opening70.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PLAN')
    rule.check_plan()

    prepared, market, late, previous, run, waits, _ = p.setup(lambda r, w: (r, w, None))
    physical = run.physical
    check(p.w.payload_hash({k: t.identity for k, t in physical.items()}) == parent.level.coverage.PHYSICAL,
          'TAPES')
    opinions = rule.checked_opinions(prepared[0], [t.item for t in physical.values()],
                                     {k:t.identity for k,t in physical.items()})
    arms, scale, proof = freeze(run, waits, opinions)
    previous = {('base', t): previous['joint', t] for t in p.COSTS}
    frozen = p.read(OUTPUT, proof)
    reviewed = p.read(review.OUTPUT, SOURCE)
    check(reviewed['protocol'] == review.PLAN and reviewed['snapshot'] == prepared[0].sources, 'SOURCE')
    for policy in POLICIES:
        field = 'action' if policy == 'strength' else 'price_candidate'
        check(frozen['added'][policy] == [r['at'] for r in reviewed['crossings']
              if r['p17_action'] == 'WAIT_OPENING_RANGE' and r[field] == 'OPEN_LONG'], 'PARITY')
    report = p.read(parent.OUTPUT, parent.FIRST)
    check(report['protocol'] == parent.PLAN, 'COMPARISON')
    for t in p.COSTS:
        refs = report['results'][str(t)]['accounts']
        digest = refs['stall']['account']
        previous['stall', t] = digest, p.read(parent.OUTPUT/'accounts', digest)
        for name in BACKGROUNDS:
            key, book = previous[name, t]
            check(refs[name]['account'] == key and book['scale'] == scale and book['slippage_ticks'] == t
                  and book['signal_decisions'] == frozen['rows'][name], 'BASELINE')
    return prepared, market, late, previous, arms, scale, proof


def trial(label):
    return p.Trial(OUTPUT, PLAN, 'opening70_' + label, p.h.rank.POLICY, rule.POLICY, label)


def build(context, background, policy, ticks):
    prepared, _, late, previous, arms, scale, proof = context
    label = background + '_' + policy
    return p.replay(prepared, late, 'joint', ticks, previous[background,ticks][0],
                    arms[label], scale, proof, trial=trial(label))


def compare(earlier, later, market, ticks, metrics):
    from scripts.research import subing_adaptive_concentration59 as concentration

    old, new = earlier[0], later[0]
    added = []
    for a, b in zip(old['signal_decisions'], new['signal_decisions'], strict=True):
        if a == b:
            continue
        check(a['action'] == 'WAIT_OPENING_RANGE' and b['action'] == 'OPEN_LONG'
              and b['range_reason'] in (STRONG, PRICE) and a['range_reason'] == 'P18_UNPROVEN'
              and all(a[k] == b[k] for k in ('source','contract','at','confirmed_at','geometry','side')),
              'INDEPENDENT_CHANGE')
        added.append((b['contract'], b['side'], j.AT(b['at'])))
    check(added and len(added) == len(set(added)), 'DIFFERENCES')
    cutoff = added[0][2] + rule.TICK
    for label in ('fills','order_events','attempts','daily','management','switches','recoveries','day_loss_triggers'):
        def prefix(report):
            return j.c.short.neutral(concentration.prior(report, label, cutoff), report['run_id'])
        check(prefix(old) == prefix(new), 'PRIOR_' + label)
    delta = parent.attribute(earlier, later, market, ticks)
    check([row['key'] for row in delta['rows'] if row['kind'] == 'ADDED'] == added
          and all(row['kind'] != 'REMOVED' for row in delta['rows']), 'ADDED')
    quarters = p.quarter_deltas(*(item['quarters'] for item in metrics))
    check(delta['net'] == sum(quarters['deltas']), 'QUARTERS')
    changes = [r for r in delta['rows'] if r['kind'] not in ('NEITHER','SAME')]
    return dict(**delta, first_confirmed=cutoff, quarters=quarters, economic_changes=len(changes))


def occupied(report, at):
    position = None
    for fill in report['fills']:
        if j.AT(fill['fill_at']) > at:
            break
        if fill['action'] == 'OPEN':
            check(position is None, 'DUPLICATE_POSITION')
            position = dict(opened=fill['fill_at'], contract=fill['contract'], side=fill['side'],
                            lots=fill['quantity'], receipt=fill['fill_id'])
        else:
            check(position and fill['contract'] == position['contract'] and fill['side'] == position['side']
                  and 0 < fill['quantity'] <= position['lots'], 'POSITION')
            position['lots'] -= fill['quantity']
            if position['lots'] == 0:
                position = None
    return position


def trace(added, book, market, ticks, denied):
    report, paths = book
    snap = grid.snapshot(report)
    out = []
    for signal in added:
        at, contract = j.AT(signal['at']), signal['contract']
        key = contract, 'LONG', at
        path = paths.get(key)
        attempt = snap[0].get(key)
        check((attempt is None) == (at in denied), 'DENIAL')
        known = j.AT(signal['confirmed_at'])
        first = market.candidate_after(contract, known)
        if not attempt:
            status = 'PRIOR_RESTRICTION'
        elif not path:
            status = grid.no_attempt_reason(key, snap, market, ticks, ticks)[0]
        else:
            status = 'FILLED'
            check(first == j.AT(path.legs[0]['fill_at']) > known and
                  path.legs[0]['quantity'] == attempt['planned'], 'OPENING')
        request = attempt.get('request_id') if attempt else None
        orders = snap[1][request] if request else []
        held = []
        if path:
            start = j.AT(path.legs[0]['fill_at'])
            end = j.AT(path.legs[-1]['fill_at']) if path.path.closed else None
            held = [x for x in report['management'] if x['contract'] == contract
                    and start <= j.AT(x['at']) and (not end or j.AT(x['at']) < end)]
        out.append(dict(key=key, first=first, range_review=signal['range_reason'], status=status,
                        position_at_signal=occupied(report, at),
                        attempt=attempt, orders=orders, management=held,
                        legs=path.legs if path else [], settled=path.settled if path else None))
    return out


def evidence_check(points, policy, signal, minute):
    point = points.get(signal['at'])
    if not point or not point['price'] or policy not in POLICIES:
        return False
    bar = minute.execution.bar
    return (signal['range_reason'] == (STRONG if point['double'] else PRICE)
            and (policy == 'price' or point['double'])
            and point['source'] == signal['source'] and point['contract'] == signal['contract'] == bar.physical_contract
            and point['day'] == str(bar.trading_day) and point['p17'] == 'P18_UNPROVEN'
            and j.AT(point['at']) == bar.bar_end and point['before_range'] == signal['action'] == 'OPEN_LONG')


def audit(context, ids, name, ticks, minute_market, points):
    prepared, market, _, previous, arms, scale, proof = context
    digest, reference = previous[name,ticks]
    frozen = p.read(OUTPUT, proof)
    stats, books = {}, {}
    for policy in ('control', *POLICIES):
        control = policy == 'control'
        label = name if control else name + '_' + policy
        key = digest if control else ids[f'{name}_{ticks}_{policy}']
        account = reference if control else p.read(OUTPUT/'accounts', key)
        if not control:
            check((account['protocol'], account['proof'], account['parent'], account['arm'],
                   account['slippage_ticks'], D(account['fee_factor'])) ==
                  (PLAN, proof, digest, trial(label).label + '_joint', ticks, 1), 'ACCOUNT')
        check(account['scale'] == scale and frozen['rows'][label] == p.wire(list(arms[label].values())), 'SEAL')
        j.verify_report(account, reference, frozen['rows'][label], market)
        rounds = grid.audit_rounds(account, market, D(1), ticks)
        j.boundary.boundary_check(account, market, rounds)
        plans = parent.legs.check_plans(account, market, (ticks,ticks))
        risk = parent.legs.frag.recognize_risk(account, rounds)
        independent = pause.audit(account, minute_market,
                                  opening_check=lambda s, m: evidence_check(points, policy, s, m))
        check(len(independent['halts']) == len(risk['halts']) and
              len(independent['reviews']) == len(risk['recoveries']), 'PAUSE')
        metrics = j.timing.metrics(account, prepared[0], market)
        stats[policy] = dict(account=key, **metrics, filled=len(rounds), attempts=len(account['attempts']),
                             p6=plans, pauses=len(risk['halts']), reviews=len(risk['recoveries']),
                             pause_proof=p.w.payload_hash(independent), paused_counts=independent['counts'])
        books[policy] = account, rounds
    changes, rechecks = {}, {}
    for a, b in (('control','strength'), ('control','price'), ('strength','price')):
        changes[a + '_' + b] = compare(books[a], books[b], market, ticks, (stats[a], stats[b]))
    for policy in POLICIES:
        added = [x for x in frozen['rows']['base_' + policy] if x['range_reason'] in (STRONG,PRICE)]
        denied = {j.AT(x['at']) for x in added if arms[name + '_' + policy][j.AT(x['at'])]['action'] != 'OPEN_LONG'}
        rechecks[policy] = trace(added, books[policy], market, ticks, denied)
    check(changes['control_strength']['net'] + changes['strength_price']['net']
          == changes['control_price']['net'], 'NET_BRIDGE')
    return dict(stats=stats, changes=changes, rechecks=rechecks)


SEAL = '42b771e65f5cb84ca7c6311d7b2fb96ed5747e660bd0d4f774b318ecd39ce9a0'
ACCOUNTS = {
    'base_1_strength': '875773c005998d83188278eeb8558eb8b5aa7babb0043a062d882e5d7b999d39',
    'base_1_price': '1c26e213a7de0e5db614ea15fb42fe04d524e0b52113b142edb83be13fc734f6',
    'base_2_strength': '63b974637b293f8f071f16c07c3ad1852aed7b7fca2d294690bdae7668ee51d2',
    'base_2_price': '74cb4514a004fa7ba3ae1e4ab563b8a8d24b48ed0e7ba6262c37785374393778',
    'stall_1_strength': '079b977fea360e4487be505784e157fa9917a784c54fa5f4ef89fda2d4b12f14',
    'stall_1_price': '69ac9e9dd07b80574b7e839a883ae5068e9b4aa4eb621bda9092789513ff9306',
    'stall_2_strength': '2a8786e20030fb140f09bb11c9b6b5b4375a49ed848a0d8ff7bfc72d6edb7843',
    'stall_2_price': '62bfc4cb47c77a2e1075e2877802def6f11b5ca3812b3283ce568dd2e3ee4fdd',
}


def study(*, rerun=False):
    context = setup()
    check(context[-1] == SEAL, 'SIGNAL_DRIFT')
    verified = p.read(ROOT / 'output/subing-adaptive-70/recheck', RECHECK)
    check(verified['protocol'] == recheck.PLAN and verified['reference'] == SOURCE
          and verified['snapshot'] == context[0][0].sources, 'INDEPENDENT_MINUTES')
    points = {x['at']: x for x in verified['points']}
    check(len(points) == 17 and sum(x['double'] for x in points.values()) == 13, 'RECHECK_SET')
    minute_market = pause.s57.Market(context[0][0])
    result = {}
    for name in BACKGROUNDS:
        for ticks in p.COSTS:
            if rerun:
                for policy in POLICIES:
                    check(build(context, name, policy, ticks) == ACCOUNTS[f'{name}_{ticks}_{policy}'], 'DRIFT')
            result[f'{name}_{ticks}'] = audit(context, ACCOUNTS, name, ticks, minute_market, points)
            print(name, ticks, 'verified', flush=True)
    return p.store(OUTPUT, dict(protocol=PLAN, proof=SEAL, reference=SOURCE, parent=parent.FIRST,
                                results=result, recheck=RECHECK, pause=pause.PLAN, original_score=None))


if __name__ == '__main__':
    from argparse import ArgumentParser
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--rerun', action='store_true')
    print(study(rerun=parser.parse_args().rerun))
