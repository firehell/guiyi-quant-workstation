"""One offline course study with paired controls. Only native Backtest Center executions."""
import argparse
from collections import defaultdict
from dataclasses import replace
from datetime import timezone
from decimal import Decimal as D, localcontext
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import sysconfig

from app.backtest_center.codec import digest, encode
from scripts.research.subing_course_holding import HoldingPolicy, VERSION
from scripts.research.subing_course_market import OUTPUT, check

STUDY = 'subing_course_v1'
PROTOCOL = Path(__file__).resolve().parents[2] / 'docs/research/subing-course-replication.md'


def calendar(specs):
    from guiyi_quant.subing_original_risk23 import InstrumentDay, SessionProof

    result = []
    for cfg, packet, _ in specs:
        sessions = defaultdict(list)
        for session in packet.sessions:
            if session.day >= cfg.start:
                sessions[session.day].append(session)
        for day, windows in sessions.items():
            known = windows[0].start.astimezone(timezone.utc)
            result.append(InstrumentDay(cfg.contract, tuple(
                SessionProof(day, w.start.astimezone(timezone.utc), w.end.astimezone(timezone.utc),
                             known, packet.slice_hash) for w in windows)))
    return tuple(result)


class Policy(HoldingPolicy):
    def __init__(self, uid, specs, physical, selected, ticks):
        from scripts.research.subing_course_receipts import ReceiptState
        from guiyi_quant.subing_original.account import ResearchPolicy

        risk = ResearchPolicy((specs[0][0].product,), slippage_ticks=ticks)
        self.book = ReceiptState(uid, risk, calendar=calendar(specs))
        self.rows, self.physical = selected, physical
        self.managed, self.attempts = [], []
        self.init_holding()

    def attempt(self, minute, row, changed):
        b = self.book
        status = ('SAME_CLOCK_CHANGE_OR_OCCUPIED' if changed or b.positions or b.pending_opens or b.pending_exits
                  else self.request(minute, row))
        self.attempts.append(dict(status=status))

    def request(self, minute, signal):
        from guiyi_quant import subing_original_risk23 as p7, subing_original_risk27 as p9
        from guiyi_quant.subing_original.account import OpenRequest, SubmitOpenings
        from guiyi_quant.subing_original.entry import EntryIntent

        b, bar = self.book, minute.execution.bar
        key, at, day = bar.physical_contract, bar.bar_end, bar.trading_day
        freq, side, stamp = signal['frequency'], signal['side'], at + p9.TICK
        _, current = self.physical[key].pair(freq, at)
        check(minute.active_rank1 and key == signal['contract'] and current.source == signal['source']
              and current.known_at <= stamp and current.close == bar.close and current.trading_day == day, 'BASIS')
        source = digest([signal, current.source])
        basis = p9.Basis(key, side, freq, at, current.ema, source)
        plan = b.estimate(basis)
        if plan.status != 'P6_RISK_ESTIMATED':
            return plan.status
        halted = dict(b.risk.halted_products).get(bar.product)
        session = b._active_session(bar)
        if halted and halted < day and stamp <= session.end and b._gate(bar.product) == p7.STREAK:
            clock = p7.rules.Completion(key, freq, at, stamp, session)
            b.apply(p7.ReviewOpportunity(p7.rules.Opportunity(key, day, at, stamp, source, True, clock)))
        if gate := b._gate(bar.product):
            return gate
        request = OpenRequest(f'{b.run_id}:{source}', bar.product, key, side, plan.target_lots,
                              stamp, plan.formula_price, source, True)
        b.apply(basis)
        b.apply(SubmitOpenings(stamp, (request,)))
        if key not in b.pending_opens:
            return b.order_events[-1].reason
        self.managers[key].queue(EntryIntent(request.decision_id, bar.product, key, side, stamp, freq, at, day))
        return 'QUEUED'


def fingerprint(window, product, inputs, events, attention, loader, *, proof=None):
    from app.backtest_center import subing_jm_native as native
    from scripts.research.subing_course_receipts import RECEIPTS
    from scripts.research.subing_course_verify import calendar as ownership, minute_proof
    from app.backtest_center.provenance import code_digest
    from app.backtest_center.rollover_identity import rollover_code_digest

    specs, segments, rank, minutes, physical = inputs
    scripts = Path(__file__).resolve().parent
    core = scripts.parents[1] / 'packages/quant-core/guiyi_quant'
    modules = [Path(__file__), Path(native.__file__), Path(loader.__file__)]
    modules.extend(scripts / f'subing_{suffix}.py' for suffix in (
        'course_signals', 'course_holding', 'course_receipts',
        'adaptive_entry47', 'adaptive_rank59', 'adaptive_quartile56',
        'adaptive_management47', 'v5_batch', 'v5_transfer', 'jm_v257', 'course_market'))
    modules.extend(core.glob('subing_original/*.py'))
    modules.extend(core.glob('subing_original_*.py'))
    protocol = PROTOCOL.read_bytes().split('\n## 结果'.encode(), 1)[0]
    if proof is None:
        owners, opens, _ = ownership(product, specs, segments, rank, attention)
        proof = minute_proof(product, specs, owners, opens, minutes)
    frozen = dict(receipt_policy=RECEIPTS, risk_minutes=proof, segments=digest(segments),
                  study=STUDY, window=window, product=product, holding=VERSION,
                  rank=digest(rank), start=rank[0]['trading_day'], end=rank[-1]['trading_day'],
                  physical_contracts=list(physical), factors={k: p.identity for k, p in physical.items()},
                  engine=specs[0][1].snapshot()['engine'], execution=code_digest('signed_futures'),
                  rollover=rollover_code_digest(), minutes=len(minutes), filters=digest(events),
                  preopen=digest(attention), protocol=sha256(protocol).hexdigest(),
                  modules={p.name: sha256(p.read_bytes()).hexdigest() for p in modules},
                  files=[[c.contract, p.slice_hash, t.artifact_sha256, t.rows_sha256] for c, p, t in specs])
    frozen['input_sha256'] = digest(frozen)
    return frozen


def seal(path, data):
    raw = encode(data)
    check(path.resolve() == path, 'ARCHIVE_FILE')
    if not path.exists():
        with path.open('x') as f:
            f.write(raw)
    check(path.read_text() == raw, 'ARCHIVE')


def variants(labels):
    return ('course', 'attention') if labels is not None else ('course', 'immediate', 'fixed15', 'confirmed')


def snapshot(frozen, variant, ticks, selected):
    return dict(frozen, variant=variant, ticks=ticks, selected=digest(selected),
                decision_policy=f'{STUDY}_{variant}', slippage_ticks=ticks,
                money_policy=dict(initial='1000000', commission='dated', slippage_ticks=ticks),
                availability_policy='completed_strict_before_plus_2s_native_next_bar_open')


def replay(frozen, inputs, events, variant, ticks, folder):
    from scripts.research.subing_course_receipts import CourseRun
    from app.backtest_center.native_plus import run_engine
    from scripts.research.subing_course_signals import schedule
    from scripts.research.subing_course_audit import audit

    specs, segments, rank, minutes, physical = inputs
    selected = schedule(events, variant)
    snap = snapshot(frozen, variant, ticks, list(selected.values()))
    uid = digest(snap)
    path = folder / (uid + '.json')
    print('START', frozen['window'], frozen['product'], variant, ticks, len(selected), uid, flush=True)
    check(path.resolve() == path, 'ARCHIVE_FILE')
    if not path.exists():
        legs = [(replace(c, initial_capital=D('1000000'), slippage_ticks=ticks,
                         strategy_id=snap['decision_policy']), p, cost) for c, p, cost in specs]
        cfg = replace(legs[0][0], end=legs[-1][0].end)
        run = CourseRun(cfg, uid, legs, {c.contract: cost for c, _, cost in legs}, segments, rank, snap, lambda _: None)
        run.policy = Policy(uid, legs, physical, selected, ticks)
        run.schedule, run.filters, run.minutes, run.applications = selected, events, minutes, []
        result = run_engine(run)
        result['report']['management'] = run.policy.managed
        seal(path, dict(run_id=uid, snapshot=snap, result=result, result_sha256=digest(result)))
    record = json.loads(path.read_bytes())
    result = record['result']
    check(digest(record['snapshot']) == record['run_id'] == uid and digest(result) == record['result_sha256']
          and result['report']['filters'] == events and [
              {k: v for k, v in a.items() if k != 'status'} for a in result['report']['applications']
          ] == list(selected.values()), 'RUN')
    stats = audit(result, specs, rank, ticks)
    seal(folder / (uid + '.audit'), dict(run_id=uid, result_sha256=record['result_sha256'], **stats))
    print('AUDITED', uid[:12], stats['closed'], stats['wins'], stats['net'], stats['open_qty'], flush=True)


def execute(window, product, inputs, labels, loader):
    from scripts.research.subing_course_signals import observations
    folder = OUTPUT / window / product
    check(folder.resolve() == folder, 'ARCHIVE_PATH')
    folder.mkdir(parents=True, exist_ok=True)
    events = observations(inputs[-1], inputs[2], labels)
    frozen = fingerprint(window, product, inputs, events, labels, loader)
    for variant in variants(labels):
        for ticks in (1, 2):
            with localcontext() as ctx:
                ctx.prec = 28
                replay(frozen, inputs, events, variant, ticks, folder)
            gc.collect()
    from scripts.research.subing_course_verify import verify
    verify(window, product, inputs, labels, loader)


def dispatch(window, product, current, action):
    from app.backtest_center.plus_bundle_access import bundle_access

    if window in ('development', 'holdout'):
        from scripts.research import subing_atr_validation as loader
        check(product == 'jm', 'JM_ONLY')
        dev = window == 'development'
        bundle = current.parent / '.guiyi-plus-step2-20261203-9j9bq2bb' / 'bundle' if dev else current
        with bundle_access(bundle):
            load = loader.load_development if dev else loader.load_history
            inputs = load(bundle, loader.reference(window, 1)['snapshot'])[:5]
            action(window, product, inputs, None, loader)
    else:
        if window == 'universe':
            from scripts.research import subing_course_market as loader
        else:
            from scripts.research import subing_course_forward as loader
        bundle = loader.bundle_for(product, current)
        with bundle_access(bundle):
            action(window, product, loader.load(product, bundle), loader.attention(product), loader)


def main(action=execute, script=__file__):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('window', choices=('development', 'holdout', 'universe', 'forward'))
    parser.add_argument('products', nargs='+')
    parser.add_argument('--native', action='store_true')
    args = parser.parse_args()
    if not args.native:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        settings, _ = profile(runtime_directory() / PROFILE)
        exe = settings['GUIYI_BACKTEST_PLUS_PYTHON']
        os.execve(exe, [exe, '-B', '-u', script, '--native', *sys.argv[1:]],
                  {**os.environ, **{k: settings[k] for k in PLUS}, 'V5_API_LIB': sysconfig.get_path('purelib')})
    sys.path.append(os.environ['V5_API_LIB'])
    import hdf5plugin  # noqa: F401
    for product in args.products:
        with localcontext() as ctx:
            ctx.prec = 28
            dispatch(args.window, product, Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']), action)
        gc.collect()


if __name__ == '__main__':
    main()
