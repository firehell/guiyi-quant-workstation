"""Preselected, fixed-parameter transfer study. All accounts run inside Backtest Center."""
import argparse
from bisect import bisect_left
from collections import defaultdict
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal as D
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import sysconfig

from app.backtest_center.codec import digest, encode
from app.backtest_center.errors import BacktestError
from app.backtest_center.native_plus import AVAILABILITY, run_engine
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_costs import DatedCosts, _minimum_order_bounds, _verify_order_budgets, reviewed_cost_path
from app.backtest_center.plus_inputs import NativeConfig, preflight
from app.backtest_center.rollover_trial import _require
from scripts.research.newow_jm60_five import DB, ROOT

OUT = ROOT / 'output/subing-v5-transfer'
START, END = '2023-01-03', '2024-03-29'
COST_ARCHIVE = 'b17bc249239d0234de0640bd5e8fa0dddaee64ce'
SOURCES = dict(cj='de0c9b00bb774fdfaefd31daae1a0164', fg='ca103ec160d3464d9e7fc7682d57adc9',
               i='d763699785814a30a0d0fc89099b4af1', jm='ac121057c29a4db09cf223844667d91a',
               ma='5d5ebd9867d946a2b3fc2e7c9b923e26', oi='1587109c42014a99b70636dd9395fe40',
               rb='6a1c5d84a869414f85708ebbf8d3f33d', sa='ba812a0e714e400bb4223cd25248dec9',
               sc='e93db37cac3b401a94cde6a82abceae9', ta='d071dd86fed347079c798f42c24d8465',
               ur='cb20c4c2845949319d4bb11545ad4f1b', v='b4b60c23b1994356b14e2666a2a03150')
DAY, AT = date.fromisoformat, datetime.fromisoformat


class TransferCosts(DatedCosts):
    """Separate dated minimum OPEN lots from minimum CLOSE lots, and enforce published daily caps."""
    def snapshot(self):
        return dict(super().snapshot(), order_size_policy='subing_p6_dated_minimum_times_four_v1',
                    bounds_digest=digest([(str(d), self.minimum_market_bounds[d], b[2])
                                          for d,b in self.quantity_limits.items()]))

    def order_quantity_admitted(self, day, quantity, *, opening, opened_today):
        lower, close_min, upper = self.minimum_market_bounds[day]
        cap = self.quantity_limits[day][2]
        return ((lower if opening else close_min) <= quantity <= upper
                and (not opening or cap is None or opened_today + quantity <= cap))


def terms(cfg, packet, profile):
    from app.backtest_center.native_products import GUIDED_PRODUCTS
    c = cfg.contract
    sha = profile['cost_artifact_sha256']
    ex = GUIDED_PRODUCTS[cfg.product].exchange.lower()
    _require(ex in ('dce', 'czce', 'gfex'), 'EXCHANGE_ORDER_POLICY')
    path = reviewed_cost_path(c)
    if not path or sha256(path.read_bytes()).hexdigest() != sha:
        path = reviewed_cost_path(c, minimum_order_size=True)
    if not path:
        member = f'services/quant-api/app/backtest_center/inputs/{ex}-{c.lower()}-2023-2026-timeline.json'
        payload = subprocess.check_output(['git', 'show', f'{COST_ARCHIVE}:{member}'], cwd=ROOT)
        _require(sha256(payload).hexdigest() == sha, 'COST_ARCHIVE_CHANGED_' + c)
        path = OUT / 'terms' / (sha + '.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            with path.open('xb') as f:
                f.write(payload)
    data = path.read_bytes()
    _require(sha256(data).hexdigest() == sha, 'COST_HASH_' + c)
    raw = json.loads(data)
    evidence = raw['evidence']
    order = evidence[ex + '_market_order_quantity']
    rows = {DAY(r['trading_date']): r for r in raw['rows'] if r['contract'] == c}
    active = {d: rows[d] for d in packet.days}
    bounds = {d: _minimum_order_bounds(r, order, c, d) for d, r in active.items()}
    budget_rows = active
    if ex == 'dce' and order.get('separate_daily_opening_limit') is not None:
        # Use the separately documented daily cap when the provider column is blank.
        cap = order['separate_daily_opening_limit']
        if isinstance(cap, dict):
            cap = cap[c]
        budget_rows = {d:dict(r, max_order_quantity=r['max_order_quantity'] or cap) for d,r in active.items()}
    _verify_order_budgets(c, budget_rows, order, evidence[ex + '_order_report_fee'], '15m',
                          czce_daily_limit_evidence=evidence.get('czce_daily_opening_limit'),
                          gfex_daily_limit_evidence=evidence.get('gfex_daily_opening_limit'),
                          minimum_market_bounds=bounds, verified_sessions=packet.sessions)
    limits = {}
    for day, r in active.items():
        lower, _, upper = bounds[day]
        cap = D(r['max_order_quantity']) if r['max_order_quantity'] is not None else None
        if ex == 'dce':
            phases = order.get('daily_opening_limit_evidence')
            if phases:
                phase, = [x for x in phases if x['start'] <= str(day) <= x['end']]
                _require(phase['notice'] and phase.get('effective', phase['start']) <= str(day), 'ORDER_PHASE')
                limit = phase['separate_limit']
            else:
                limit = order['separate_daily_opening_limit']
                if isinstance(limit, dict):
                    limit = limit[c]
            if limit is not None:
                cap = min(cap, D(limit)) if cap else D(limit)
            if r['max_order_quantity'] is not None:
                upper = min(upper, int(D(r['max_order_quantity'])))
        limits[day] = (lower, upper, None if cap is None else int(cap))
        bounds[day] = (lower, bounds[day][1], upper)
    changes = {DAY(k): DAY(v) for k, v in raw['effective_at_settlement'].get(c, {}).items() if DAY(k) in active}
    _require(all(profile['margin_change_at_preceding_settlement'].get(str(k)) == str(v) for k,v in changes.items()),
             'MARGIN_CLOCK')
    cost = TransferCosts(path, sha, digest([active[d] for d in active]), active,
                         {d: rows[changes.get(d, d)] for d in active}, c, profile['cost_profile_id'],
                         tuple(profile['cost_effective_evidence']), changes, quantity_limits=limits,
                         minimum_market_bounds=bounds)
    cost.verify_unchanged()
    return cost


def inputs(product, bundle, *, selected=None):
    uid, start, end = ((selected['uid'], selected['start'], selected['end'])
                       if selected else (SOURCES[product], START, END))
    with closing(sqlite3.connect(DB.as_uri() + '?mode=ro', uri=True)) as db:
        identity, snap, report = db.execute(
            "select submission_identity,snapshot,report from bt_runs where run_id=? and status='SUCCEEDED'",
            (uid,)).fetchone()
    proof, snap = json.loads(identity)['selection_proof'], json.loads(snap)
    profiles = json.loads(report)['dated_cost_profiles']
    rank = [r for r in proof['rank1_proof'] if start <= r['trading_day'] <= end]
    _require(not selected or digest(rank) == selected['rank'], 'RANK_PIN')
    _require(len(rank) == 300 and digest(proof['rollover']) == snap['input_sha256'], 'SOURCE_CHANGED')
    _require(not any('limit_one_lot' in p.get('order_policy', '') for p in profiles.values()), 'LIMIT_ONLY')
    native_files = snap['data_files']
    if selected and 'revision' in selected:
        from scripts.research.subing_v5_revision import verified_native
        native_files = verified_native(product, selected, bundle)
    specs, segments = [], []
    for seg, source in zip(proof['segments'], proof['rollover']['legs'], strict=True):
        if seg['start'] > end:
            break
        raw = source['config']
        cfg = NativeConfig.from_effective(dict(raw, end=min(end, raw['end'])))
        _require(cfg.product == product and cfg.signal_frequency == '15m' and cfg.commission_multiplier == 1 and
                 cfg.execution_delay_minutes == 0 and cfg.contract == seg['contract'], 'SOURCE_CONFIG')
        sessions = None
        if cfg.minimum_order_size and selected:
            path = ROOT / 'output/subing-v5-universe/sessions' / (product+'.json')
            sessions = {d:w for d,w in json.loads(path.read_bytes()).items()
                        if str(cfg.warmup_start) <= d <= str(cfg.end)}
        packet = preflight(cfg, bundle, sessions=sessions)
        costs = terms(cfg, packet, profiles[cfg.contract])
        files = packet.snapshot()['data_files']
        _require(all(native_files[k] == v for k,v in files.items()), 'BUNDLE_CHANGED_' + cfg.contract)
        _require(snap['data_files'][cfg.contract+'.dated_cost_profile.json'] == costs.artifact_sha256,
                 'COST_CHANGED_' + cfg.contract)
        specs.append((cfg, packet, costs))
        segments.append(dict(seg, end=min(seg['end'], end)))
    return specs, segments, rank


def market(product, specs, rank):
    from scripts.research import subing_original_minutes98 as m, subing_original_shared99 as shared
    from scripts.research import subing_original_replay89 as ref
    from guiyi_quant.subing_original_risk23 import InstrumentDay, SessionProof
    lib = ref.chain.base
    universe = lib.entry.universe
    parts, minutes, calendar = defaultdict(list), {}, []
    days = {DAY(r['trading_day']):r['contract'] for r in rank}
    packets = {c.contract:(p,t) for c,p,t in specs}
    idx, _ = m.inv.sources(ROOT)
    for window, pin in m.PINS.items():
        manifest = m.inspect(pin)
        for receipt in idx['windows'][window]['receipts']:
            if receipt['receipt'].split('/')[1] != product:
                continue
            path = universe.OUTPUT / receipt['receipt']
            item = universe.load_segment(path)
            _require(sha256(universe._bytes(item)).hexdigest() == receipt['sha256'], 'FACTOR_DIGEST')
            for freq, series in item['frequencies'].items():
                bars = series['bars']
                gaps = [i for i,b in enumerate(bars) if not b['completed']]
                if gaps:
                    _require(freq == '1d' and all(r['phase']=='LISTING_PREFIX' for r in bars[:gaps[-1]+1])
                             and sum(b['phase']=='LISTING_PREFIX' for b in bars[gaps[-1]+1:]) >= 120, 'PREFIX_GAP')
                    series['bars'] = bars[gaps[-1]+1:]
            part = object.__new__(lib.management.PhysicalEvidence)
            part._index(item, receipt['sha256'], item['frequencies'])
            _require(not part.missing and part.identity == receipt['sha256'] and part.product == product, 'TAPE')
            parts[part.contract].append(part)
        archive = m.inv.load_archive(m.inv.roll.ARCHIVE, (product,), *map(DAY, m.WINDOWS[window]))
        for item in manifest['entries']:
            target = item['target']
            if target['product'] != product or target['role'] != 'rank1':
                continue
            key = target['contract']
            packet, costs = packets[key]
            body = m.load(m.OUTPUT/'segments', item['payload'], compressed=True)
            _require(body['target'] == target and all(item[k] == v for k,v in m.validate(body).items()), 'MINUTES')
            for record in body['days']:
                day = DAY(record['day'])
                typed = m.typed_day(record)
                _require(days[day] == key == archive.owners[product,day], 'RANK')
                sessions = typed['sessions']
                calendar.append(InstrumentDay(key, tuple(SessionProof(day, s.start, s.end, sessions[0].start,
                                                                     item['payload']) for s in sessions)))
                term = archive.terms[key,day]
                lower, _, upper = costs.minimum_market_bounds[day]
                daily = packet.days[day]
                _require((term.settlement, term.facts.limit_up, term.facts.limit_down) ==
                         (daily.settlement, daily.limit_up, daily.limit_down), 'SETTLEMENT_'+key+'_'+str(day))
                term = replace(term, minimum_qty=lower, maximum_qty=upper)
                for minute in shared.native_day(typed, product, key, True, item['payload'], term):
                    b = minute.execution.bar
                    native = packet.minutes[b.bar_end]
                    _require(native.session.day == day and (native.open,native.high,native.low,native.close) ==
                             (b.open,b.high,b.low,b.close), 'PRICE_'+key+'_'+str(b.bar_end))
                    minutes[key,b.bar_end] = minute
    _require(len(calendar) == len(days) and set(parts) == set(packets) and
             len(minutes) == sum(m.session.day in days and days[m.session.day] == c.contract
                                 for c,p,_ in specs for m in p.minutes.values()), 'MINUTE_COVERAGE')
    # A roll exit, if needed, receives its own physical contract's native session.
    for (cfg, packet, _), (next_cfg, _, _) in zip(specs, specs[1:]):
        day = next_cfg.start
        _require(cfg.end == day, 'OLD_LEG_DAY')
        sessions = tuple(w for w in packet.sessions if w.day == day)
        calendar.append(InstrumentDay(cfg.contract, tuple(
            SessionProof(day, w.start.astimezone(timezone.utc), w.end.astimezone(timezone.utc),
                         sessions[0].start.astimezone(timezone.utc), packet.slice_hash) for w in sessions)))
    physical = {}
    for key, chain in parts.items():
        chain.sort(key=lambda p:p.item['owned_since'])
        item = dict(product=product, physical_contract=key, owned_since=chain[0].item['owned_since'],
                    owned_through=chain[-1].item['owned_through'], frequencies={}, crossings={})
        for freq in chain[0].data:
            bars, crosses = [], []
            for part in chain:
                ref.chain.h.append_bars(bars, part.data[freq])
                crosses.extend(part.item['crossings'][freq])
            item['frequencies'][freq] = dict(bars=bars)
            item['crossings'][freq] = crosses
        merged = object.__new__(lib.management.PhysicalEvidence)
        merged._index(item, sha256(universe._bytes(item)).hexdigest(), {f:dict(owned_status='VERIFIED') for f in chain[0].data})
        physical[key] = merged
    return minutes, tuple(calendar), physical


def events(physical, specs, *, stop=None):
    """Project the unchanged Rank59/P17 rules without importing owner labels for other products."""
    from guiyi_quant.newow.trend_band import _page_average
    from scripts.research import subing_original_replay89 as ref, subing_candidate_trend102 as trend
    from scripts.research.phase1_newow_prefix import group_signal_bars
    stop = stop or trend.STOP
    out = {}
    for cfg, packet, _ in specs:
        key = cfg.contract
        part = physical[key]
        tape = ref.chain.base.entry.Tape(part.item)
        estimator = ref.chain.h.rank.RankTape(tape.rows['15m'], contract=key, frequency='15m')
        histories = []
        for freq in ('30m', '60m'):
            history = trend._history(key, freq, physical[key].data[freq], stop=stop)
            histories.append(([b.known for b, _, _ in history], history))
        prices, times, colors = [], [], []
        for payload in group_signal_bars(packet.minutes, replace(cfg, signal_frequency='60m'), packet.slice_hash):
            bar = payload.bar.bar
            prices.append((float(bar.close) + float(bar.high) + float(bar.low)) / 3)
            if len(prices) >= 10:
                times.append(bar.bar_end + AVAILABILITY)
                colors.append('LONG' if float(bar.close) >= _page_average(tuple(prices[-10:])) else 'SHORT')
        for cross in part.item['crossings']['15m']:
            at, side = AT(cross['bar_end']), cross['direction']
            entry = tape.judge(cross)
            scale = estimator.evaluate(cross)
            thirty = tape.pair('30m', at, earlier=True)
            sixty = tape.pair('60m', at, earlier=True)
            _require(thirty and sixty and cross['source'] == entry['source'], 'PRIOR_EMA')
            a, b = thirty
            x, y = sixty
            # Entry28 A16 long slope agreement and Entry29 A27 adjacent short price veto.
            upper = ((D(b['ema']) - D(a['ema'])) * (D(y['ema']) - D(x['ema'])) > 0
                     if side == 'LONG' else D(b['close']) < D(b['ema']))
            eligible = (entry['aligned'] and upper and scale['verdict'] == 'NEAR' and
                        tape.opening(cross).reason == 'P17_RANGE_EXIT_CONFIRMED')
            if cfg.product == 'jm':
                original = ref.chain.h.w.f.apply_rules(entry, cross, scale=scale)
                _require(eligible == original['action'].startswith('OPEN_'), 'JM_BASELINE_SIGNAL')
            if not eligible:
                continue
            l, h = [trend._prior(*hist, at, stop=stop) for hist in histories]
            if not trend._allow(side, l[1].direction, h[1].direction, l[2].regime, h[2].regime, False)['V2']:
                continue
            j = bisect_left(times, at) - 1
            _require(j >= 0 and at not in out and times[j] < at, 'COLOR_CLOCK')
            out[at] = dict(origin=at.isoformat(), at=at.isoformat(), contract=key, side=side, wait=0,
                           known60=times[j].isoformat(), color=colors[j], v2=True, source=cross['source'],
                           state30=l[2].regime, state60=h[2].regime, rank=scale['source'])
    return out


def decisions(uid, product, ticks, calendar, physical, schedule, quarter, management):
    from guiyi_quant.subing_original.account import ResearchPolicy
    from app.backtest_center.subing_jm_native import DecisionState, queue_entry
    from scripts.research import subing_original_replay89 as ref

    class Policy(ref.base.Replay):
        def __init__(self):
            self.policy, self.arm = 'subing-v5-transfer-v1', ref.chain.PROBE
            self.attempts, self.managed, self.reviews = [], [], []
            self.book = DecisionState(uid, ResearchPolicy((product,), slippage_ticks=ticks), calendar=calendar)
            self.segments = {k:(ref.chain.base.entry.Tape(p.item),p) for k,p in physical.items()}
            self.managers = {k:management.ManagementReplay(product, k, tuple(
                s for item in calendar if item.contract == k for s in item.sessions), require_p9_handover=True)
                for k in physical}
            self.rows = schedule

        def attempt(self, minute, row, changed):
            b = self.book
            status = ('SAME_CLOCK_CHANGE_OR_OCCUPIED' if changed or b.positions or b.pending_opens or b.pending_exits
                      else queue_entry(self, minute, row))
            self.attempts.append(dict(status=status))

        def drive(self):
            raise RuntimeError('NATIVE_ONLY')

        advance = drive

    policy = Policy()
    ref.manager.install(policy)
    from scripts.research.subing_v5_holding import transfer_manager
    quarter.install(policy, manager_factory=transfer_manager(quarter.ManagementReplay))
    return policy


def entry_schedule(candidates, variant):
    """Select technical applications before the account sees them. Never gate an exit."""
    _require(variant in ('V2', 'V5', 'V5_LONG', 'V5_SHORT'), 'ENTRY_VARIANT')
    allowed = {'V5_LONG': 'LONG', 'V5_SHORT': 'SHORT'}.get(variant)
    return {at: x for at, x in candidates.items()
            if (allowed is None or x['side'] == allowed)
            and (variant == 'V2' or x['side'] == 'LONG' or x['color'] == 'SHORT')}


def slippage_scenarios(args):
    return (1, 2) if args.stress else (1,)


def add_stress_option(parser):
    parser.add_argument('--stress', action='store_true', help='在每边 1 跳主回测之外，另跑每边 2 跳压力测试')


def dispatch(product, specs, segments, rank, minutes, calendar, physical, args, *, universe=None):
    # Load the policy modules before computing the first input identity.
    from scripts.research import subing_original_quarter89 as quarter, subing_original_management84 as management
    from scripts.research.subing_v5_holding import v5_holding_study
    from app.backtest_center import subing_jm_native as native
    from app.backtest_center.provenance import code_digest
    from app.backtest_center.rollover_identity import rollover_code_digest
    from scripts.research import subing_original_minutes98 as m
    # Scope the research cutoff to the sealed trading-day endpoint. No change to earlier studies.
    from guiyi_quant.subing_original_risk27 import TICK
    stop = max(b.execution.bar.bar_end for b in minutes.values()) + TICK if universe else None
    candidates = events(physical, specs, stop=stop)
    source = universe['uid'] if universe else SOURCES[product]
    frozen = dict(study='subing-v5-transfer-v1', source=source, product=product, rank=digest(rank),
                  start=START, end=END, signals=digest(list(candidates.values())), minutes=m.PINS,
                  physical_contracts=list(physical), factors={k:p.identity for k,p in physical.items()},
                  engine=specs[0][1].snapshot()['engine'], execution=code_digest('luyao_mechanical'),
                  rollover=rollover_code_digest(), runner=sha256(Path(__file__).read_bytes()).hexdigest(),
                  research=digest({name:sha256(Path(mod.__file__).read_bytes()).hexdigest()
                                   for name,mod in list(sys.modules.items())
                                   if name.startswith('scripts.research.subing_') and getattr(mod,'__file__',None)}),
                  adapter=sha256(Path(native.__file__).read_bytes()).hexdigest(),
                  files=[(c.contract,p.slice_hash,t.artifact_sha256,t.rows_sha256) for c,p,t in specs])
    if universe:
        frozen.update(study='subing-v5-universe-v1', start=universe['start'], end=universe['end'],
                      minutes=universe['minutes'], universe=universe)
    frozen['input_sha256'] = digest(frozen)
    variants = ('V5', 'V5_LONG', 'V5_SHORT') if args.directions else ('V2', 'V5')
    output = OUT / 'directions' if args.directions else OUT
    if universe:
        variants = ('V5',)
        output = ROOT / 'output/subing-v5-universe/runs'
    receipts = {}
    for variant in variants:
        schedule = entry_schedule(candidates, variant)
        print(product, variant, 'technical', len(schedule), flush=True)
        for ticks in slippage_scenarios(args):
            if args.check:
                continue
            snapshot = dict(frozen, variant=variant, slippage_ticks=ticks, decision_policy='subing15_'+variant,
                            money_policy=dict(initial='1000000', commission='dated', slippage_ticks=ticks),
                            availability_policy='completed_strict_before_plus_2s_native_next_bar_open')
            uid = digest(snapshot)
            dest = output / (uid+'.json')
            if dest.exists():
                saved = json.loads(dest.read_bytes())
                _require(saved['run_id'] == uid == digest(saved['snapshot']) and
                         digest(saved['result']) == saved['result_sha256'], 'RUN_CHANGED')
            else:
                legs = [(replace(c, initial_capital=D(1000000), slippage_ticks=ticks,
                                 strategy_id='subing15_'+variant), p,t) for c,p,t in specs]
                cfg = replace(legs[0][0], end=legs[-1][0].end)
                terms_by_key = {c.contract:t for c,p,t in legs}
                with v5_holding_study(product, physical):
                    run = native.SubingRun(cfg, uid, legs, terms_by_key, segments, rank, snapshot, lambda _: None)
                    run.policy = decisions(uid, product, ticks, calendar, physical, schedule, quarter, management)
                    run.schedule, run.filters, run.minutes, run.applications = schedule, list(candidates.values()), minutes, []
                    try:
                        result = run_engine(run)
                    except BacktestError as exc:
                        if not universe or exc.code != 'ROLLOVER_OLD_CLOSE_UNFILLED':
                            raise
                        # A failed roll has no return. Retain the native evidence
                        # and let the independent second cost scenario finish.
                        leg = run.legs[run.active]
                        trace = dict(run_id=uid, snapshot=snapshot, failure=exc.code,
                                     contract=leg.contract, attempts=leg.attempts[-1:], fills=leg.fills[-2:])
                        failure = output.parent / 'blocked' / (uid+'.json')
                        failure.parent.mkdir(parents=True, exist_ok=True)
                        if not failure.exists():
                            with failure.open('x') as f:
                                f.write(encode(trace))
                        print(product, variant, ticks, uid, exc.code, leg.contract, flush=True)
                        continue
                saved = dict(run_id=uid, snapshot=snapshot, result=result, result_sha256=digest(result))
                output.mkdir(parents=True, exist_ok=True)
                with dest.open('x') as f:
                    f.write(encode(saved))
            print(product, variant, ticks, uid, 'fills', len(saved['result']['report']['native_fills']), flush=True)
            receipts[variant,ticks] = uid
    return receipts


def main(args):
    bundle = Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']).parent / '.guiyi-plus-previous'
    with bundle_access(bundle):
        failed = []
        for product in args.products:
            try:
                specs, segments, rank = inputs(product, bundle)
                print(product, 'native inputs ok', flush=True)
                minutes, calendar, physical = market(product, specs, rank)
                print(product, 'market', len(minutes), flush=True)
                dispatch(product, specs, segments, rank, minutes, calendar, physical, args)
            except Exception as exc:
                if args.debug:
                    raise
                failed.append(product)
                print(product, type(exc).__name__, str(exc)[:95], flush=True)
        if failed:
            raise SystemExit('INCOMPLETE ' + ','.join(failed))


if __name__ == '__main__':
    if '--native' not in sys.argv:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        values, _ = profile(runtime_directory() / PROFILE)
        exe = values['GUIYI_BACKTEST_PLUS_PYTHON']
        os.execve(exe, [exe, '-B', '-u', __file__, '--native', *sys.argv[1:]],
                  {**os.environ, **{k: values[k] for k in PLUS}, 'V5_API_LIB': sysconfig.get_path('purelib')})
    sys.path.append(os.environ['V5_API_LIB'])
    parser = argparse.ArgumentParser()
    parser.add_argument('--native', action='store_true')
    parser.add_argument('--debug', action='store_true')
    parser.add_argument('--check', action='store_true')
    add_stress_option(parser)
    parser.add_argument('--directions', action='store_true', help='V5 both / long-only / short-only')
    parser.add_argument('products', nargs='+', choices=SOURCES)
    main(parser.parse_args())
