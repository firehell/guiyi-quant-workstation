"""Single-product SuBing entry attribution through the shared offline replay."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from decimal import Decimal
import fcntl
import gzip
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from app.market_data.actual_dominant_research import ActualDominantResearchSegmentIdentityError
from app.market_data.research_inputs import ResearchInputError, _wire, payload_hash
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research import subing_phase2_replay as engine, subing_phase2_signals as signals
from scripts.research.subing_jm_zero_axis import HORIZONS, group_outcomes, labels
from scripts.research.subing_phase2_coverage import DATA_ERRORS
from scripts.research.subing_phase2_exits import ALL_RULES, BASELINE_RULES, choose_exit, exit_frames
from scripts.research.subing_phase2_replay_inputs import PreparedProduct, load_archive, load_product_minutes
from scripts.research.subing_phase2_shared_study import execution_dependencies
from scripts.research.subing_phase2_signal_study import (
    HISTORY, ROOT, TRAIN, Tape, candidate_identity, load_tape, threshold_cells, verify_history_freeze,
)


VERSION = 'subing_phase2_single_product_entry_attribution_v2'
PAIR_MIN_DAYS = 60
PAIR_MIN_ROUNDS = 30


def comparison_pairs():
    return tuple((f'{variant}_{scale}', 'A' if reference == 'A' else f'{reference}_{scale}')
                 for scale in signals.SCALES for variant, reference in (
                     ('B', 'A'), ('C', 'B'), ('D', 'C'), ('E', 'C'), ('F', 'C'), ('G', 'B'),
                 ))


def comparison_policy():
    return dict(version=VERSION, replay_version=engine.REPLAY_VERSION,
                variants=list(signals.VARIANTS), pairs=[list(pair) for pair in comparison_pairs()],
                frequencies=list(signals.FREQUENCIES), cost_tiers=_wire([asdict(tier) for tier in engine.COST_TIERS]),
                signal_horizons=list(HORIZONS), signal_nonoverlap_horizon=max(HORIZONS),
                baseline_exits=sorted(BASELINE_RULES), full_exits=sorted(ALL_RULES), comparison='settlement_day_return',
                scope=list(TRADING_PRODUCTS), min_paired_days=PAIR_MIN_DAYS, min_closed_rounds=PAIR_MIN_ROUNDS,
                primary_scale='ATR_Q25', starts_flat=True)


def evaluation_identity():
    path = Path(__file__).resolve()
    return {str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest()}


def verify_attribution_freeze(freeze):
    verify_history_freeze(freeze)
    if (freeze['comparison_policy'].get('single_product') != comparison_policy()
            or any(freeze['evaluation_code'].get(path) != digest for path, digest in evaluation_identity().items())
            or any(freeze['execution_code'].get(path) != digest for path, digest in execution_dependencies().items())):
        raise ResearchInputError('SINGLE_PRODUCT_COMPARISON_FREEZE_INVALID')


def entry_timeline(events):
    at = {}
    for event in events:
        key = at.setdefault(event.observed_at, {})
        if event.product in key:
            raise ValueError('ENTRY_TIMELINE_COLLISION')
        key[event.product] = engine.Entry(event.event_id, event.contract, event.side, event.observed_at,
                                          event.factor_frame.atr14, event.confirmed_close, event.frequency)
    return at


def exit_timeline(frames):
    at = {}
    for factor, decision in zip(frames, exit_frames(frames), strict=True):
        if not factor.owned:
            continue
        key = at.setdefault(factor.confirmed_at, {})
        if factor.contract in key:
            raise ValueError('EXIT_TIMELINE_COLLISION')
        key[factor.contract] = decision
    return at


def signal_paths(frames, events):
    """Full descriptive paths and separately thinned 8-bar anchors within each segment."""
    blocks = {}
    for frame in frames:
        if frame.owned:
            blocks.setdefault(frame.segment_id, []).append(frame)
    last_segment = next(reversed(blocks), None)
    described, independent = [], []
    used_through = {}
    for event in events:
        block = blocks[event.segment_id]
        observed = dict(side=event.factor_frame.cross, bar_index=event.bar_index, close=event.confirmed_close,
                        atr14=event.factor_frame.atr14)
        observed['labels'] = labels(observed, block, is_final_segment=event.segment_id == last_segment)
        described.append(observed)
        if (observed['labels'][str(max(HORIZONS))]['status'] == 'LABELED'
                and event.bar_index > used_through.get(event.segment_id, -1)):
            independent.append(observed)
            used_through[event.segment_id] = event.bar_index + max(HORIZONS)
    return {side: dict(
        all_paths=group_outcomes([row for row in described if row['side'] == cross]),
        nonoverlap_8bar_anchors=group_outcomes([row for row in independent if row['side'] == cross]),
    ) for side, cross in (('LONG', 'GOLDEN'), ('SHORT', 'DEATH'))}


def variant_status(product, frequency, variant, thresholds):
    if variant == 'A':
        return 'READY'
    factor, scale = variant.split('_', maxsplit=1)
    if factor == 'E' and not signals.HIGHER[frequency]:
        return 'NO_HIGHER_FREQUENCY'
    if scale != 'FIXED_4' and not thresholds.get((product, frequency), {}).get(scale, {}).get('interval'):
        return 'SAMPLE_INSUFFICIENT'
    return 'READY'


def round_statistics(rounds):
    nets = [row['net'] for row in rounds]
    gains, losses = [value for value in nets if value > 0], [-value for value in nets if value < 0]
    n = len(nets)
    winning_tail = sorted(gains, reverse=True)[:min(3, (n+19)//20)]
    remaining = n-len(winning_tail)
    average_gain = sum(gains)/len(gains) if gains else None
    average_loss = sum(losses)/len(losses) if losses else None
    minutes = sorted(Decimal((row['closed_at']-row['opened_at']).total_seconds())/60 for row in rounds)
    return dict(rounds=n, net=sum(nets, Decimal(0)), wins=len(gains), losses=len(losses), flats=n-len(gains)-len(losses),
                win_rate=Decimal(len(gains))/n if n else None,
                mean_net=sum(nets)/n if n else None, average_gain=average_gain, average_loss=average_loss,
                payoff_ratio=(average_gain/average_loss) if average_gain is not None and average_loss else None,
                profit_factor=(sum(gains)/sum(losses)) if losses else None,
                worst_net_loss=max(losses) if losses else Decimal(0) if n else None,
                holding_elapsed_minutes_p50=minutes[(n+1)//2-1] if n else None,
                removed_top_winners=len(winning_tail),
                mean_net_excluding_top_winners=(sum(nets)-sum(winning_tail))/remaining if remaining else None)


def execution_summary(result):
    if result['replay_version'] != engine.REPLAY_VERSION:
        raise ResearchInputError('SINGLE_PRODUCT_REPLAY_VERSION_MISMATCH')
    opens = {}
    for fill in result['fills']:
        if fill['action'] == 'OPEN':
            identity = (fill['contract'], fill['side'], fill['fill_at'], fill['price'], fill['quantity'], fill['fee'])
            opens.setdefault(fill['decision_id'], []).append(identity)
    sides = {decision_id: legs[0][1] for decision_id, legs in opens.items()}
    rounds = result['closed_rounds']
    daily = {day: row['settlement_equity'] for day, row in result['daily'].items()}
    last_settlement = next(reversed(daily.values()), None)
    return dict(status=result['status'], interruption=result['interruption'], near_signals_seen=result['entries'],
                initial=result['initial'], end_settlement_equity=last_settlement if result['status'] == 'COMPLETE' else None,
                net_settlement=(last_settlement-result['initial'] if result['status'] == 'COMPLETE'
                                and last_settlement is not None else None),
                valuation_days=len(daily), completed_rounds=round_statistics(rounds),
                closed_by_direction={side: round_statistics([row for row in rounds if sides[row['id']] == side])
                                     for side in ('LONG', 'SHORT')},
                replay_version=result['replay_version'], intraday_max_margin=result['intraday_max_margin'],
                max_drawdown_in_minute_equity=result['max_drawdown'], max_margin=result['max_margin'],
                fills=len(result['fills']), opened_intents=len(sides), remaining_positions=len(result['remaining']),
                pending_intents=len(result['pending']), fees=result['fees'], slippage=result['slippage'],
                rejections=result['rejections'], last_trusted_at=result['last_trusted_at'], settlement_daily=daily,
                opens=opens, closed_nets={row['id']: row['net'] for row in rounds})


def exact_open_effect(candidate, reference):
    candidates, references = candidate['opens'], reference['opens']
    agreement_ids = {key for key in candidates.keys() & references.keys() if candidates[key] == references[key]}
    c_net, r_net = candidate['closed_nets'], reference['closed_nets']
    closed = tuple(sorted(agreement_ids & c_net.keys() & r_net.keys()))
    net_delta = sum((c_net[key]-r_net[key] for key in closed), Decimal(0))
    return dict(exact_open_count=len(agreement_ids), closed_on_both=len(closed),
                matched_unclosed=len(agreement_ids)-len(closed), candidate_open_only=len(candidates)-len(agreement_ids),
                reference_open_only=len(references)-len(agreement_ids), closed_delta=net_delta if closed else None,
                mean_closed_delta=net_delta/len(closed) if closed else None, paired_closed_decision_ids=closed)


def paired_effect(candidate, reference, days):
    if candidate['status'] != 'COMPLETE' or reference['status'] != 'COMPLETE':
        return dict(status='PAIR_UNAVAILABLE', candidate_status=candidate['status'], reference_status=reference['status'])
    c_d, r_d = candidate['settlement_daily'], reference['settlement_daily']
    expected = tuple(map(str, days))
    if tuple(c_d) != expected or tuple(r_d) != expected or not expected or any(
            value is None or value <= 0 for value in (*c_d.values(), *r_d.values(), candidate['initial'], reference['initial'])):
        return dict(status='PAIR_DAILY_EQUITY_UNVERIFIED', expected_days=len(expected),
                    candidate_days=len(c_d), reference_days=len(r_d))
    p_c, p_r = candidate['initial'], reference['initial']
    deltas = []
    for day in expected:
        e_c, e_r = c_d[day], r_d[day]
        deltas.append(e_c/p_c-e_r/p_r)
        p_c, p_r = e_c, e_r
    few = (len(deltas) < PAIR_MIN_DAYS or min(candidate['completed_rounds']['rounds'],
                                              reference['completed_rounds']['rounds']) < PAIR_MIN_ROUNDS)
    return dict(status='DESCRIPTIVE_LOW_COUNT' if few else 'DESCRIPTIVE_HISTORICAL',
                paired_days=len(deltas), candidate_rounds=candidate['completed_rounds']['rounds'],
                reference_rounds=reference['completed_rounds']['rounds'], mean_daily_return_delta=sum(deltas)/len(deltas),
                net_settlement_delta=candidate['net_settlement']-reference['net_settlement'],
                minute_max_drawdown_delta=candidate['max_drawdown_in_minute_equity']-reference['max_drawdown_in_minute_equity'],
                exact_open_comparison=exact_open_effect(candidate, reference))


def evaluate_product(tape, prepared, thresholds, persist_run):
    """Evaluate all registered variants; reuse only identical event/exit/cost paths."""
    if tape.product != prepared.product:
        raise ValueError('SINGLE_PRODUCT_TAPE_MISMATCH')
    product = tape.product
    events = signals.classify_events(tape.frames, thresholds)
    outgoing_covered = {(minute.bar.physical_contract, minute.bar.trading_day) for minute in prepared.outgoing}
    source_hash = payload_hash([tape.window, tape.evidence, prepared.evidence])
    cases, paths, pairs = [], [], []
    cache = {}
    for frequency in signals.FREQUENCIES:
        cell_proof = [record['status'] for record in tape.evidence if record['frequency'] == frequency]
        cell_frames = tuple(frame for frame in tape.frames if frame.frequency == frequency)
        cell_events = tuple(event for event in events if event.frequency == frequency)
        eligible = bool(cell_proof) and all(status == 'VERIFIED' for status in cell_proof)
        exits = exit_timeline(cell_frames) if eligible else {}
        cases_by_key = {}
        for variant in signals.VARIANTS:
            rule_status = variant_status(product, frequency, variant, thresholds)
            confirmed = signals.qualified_events(cell_events, variant)
            qualifications = dict(sorted(Counter(event.decisions[variant].status for event in cell_events).items()))
            paths.append(dict(product=product, frequency=frequency, variant=variant, status=rule_status if eligible else 'PRICE_DATA_INSUFFICIENT',
                              all_crosses=len(cell_events), qualification=qualifications,
                              outcomes=signal_paths(cell_frames, confirmed) if eligible and rule_status == 'READY' else None))
            if eligible and rule_status == 'READY' and prepared.status == 'VERIFIED':
                entries = entry_timeline(confirmed)
                event_ids = tuple(event.event_id for event in confirmed)
            for tier in engine.COST_TIERS:
                row = dict(product=product, frequency=frequency, variant=variant, cost=tier.name,
                           qualified_events=len(confirmed) if eligible and rule_status == 'READY' else None)
                if not eligible or prepared.status != 'VERIFIED' or rule_status != 'READY':
                    row['status'] = ('PRICE_DATA_INSUFFICIENT' if not eligible else
                                     rule_status if rule_status != 'READY' else prepared.status)
                else:
                    rules = ALL_RULES if variant.startswith('G_') else BASELINE_RULES
                    key = (frequency, tier.name, tuple(sorted(rules)), event_ids)
                    if key not in cache:
                        run_id = payload_hash([VERSION, engine.REPLAY_VERSION, product, source_hash, key])
                        result = engine.replay([prepared.rank1, prepared.outgoing], products=(product,), entries=entries,
                                               frames=exits, outgoing_covered=outgoing_covered, tier=tier,
                                               choose_exit=choose_exit, enabled=rules, schedules={product: prepared.schedule})
                        cache[key] = run_id, execution_summary(result)
                        persist_run(dict(run_id=run_id, first_variant=variant, frequency=frequency, result=result))
                    run_id, stats = cache[key]
                    row.update(run_id=run_id, **stats)
                cases.append(row)
                cases_by_key[(variant, tier.name)] = row
        for candidate, reference in comparison_pairs():
            for tier in engine.COST_TIERS:
                left, right = (cases_by_key[(name, tier.name)] for name in (candidate, reference))
                pairs.append(dict(product=product, frequency=frequency, candidate=candidate, reference=reference,
                                  cost=tier.name, **paired_effect(left, right, tuple(prepared.owner_days))))
    for row in cases:
        row.pop('opens', None)
        row.pop('closed_nets', None)
    return dict(cases=cases, paths=paths, pairs=pairs, event_hash=payload_hash([asdict(event) for event in events]),
                unique_executed_paths=len(cache), market_provenance=tape.evidence,
                execution_provenance=prepared.evidence, execution_status=prepared.status)


def _read_json(path):
    with path.open(encoding='utf-8') as handle:
        return json.load(handle)


def _write_json(path, value):
    temporary = path.with_name(path.name+'.partial')
    with temporary.open('w', encoding='utf-8') as handle:
        json.dump(_wire(value), handle, ensure_ascii=False, allow_nan=False)
        handle.write('\n')
    temporary.replace(path)


def _product_run(output, product, tape, prepared, candidates):
    raw = output/f'{product}-single-runs.jsonl.gz'
    temporary = raw.with_name(raw.name+'.partial')
    with gzip.open(temporary, 'wt', encoding='utf-8', compresslevel=1) as stream:
        def save(row):
            stream.write(json.dumps(_wire(row), ensure_ascii=False, allow_nan=False)+'\n')
        result = evaluate_product(tape, prepared, candidates, save)
    temporary.replace(raw)
    result.update(product=product, run_file_sha256=sha256(raw.read_bytes()).hexdigest())
    _write_json(output/f'{product}-single-summary.json', result)
    return result


def run(output: Path, archive_path: Path, *, training: dict, freeze: dict | None = None, resume=False):
    if freeze is not None:
        verify_attribution_freeze(freeze)
        if freeze['training'] != training:
            raise ResearchInputError('SINGLE_PRODUCT_TRAINING_FREEZE_CONFLICT')
    elif (training.get('training_hash') != payload_hash({k: v for k, v in training.items() if k != 'training_hash'})
          or training.get('candidate_code') != candidate_identity()):
        raise ResearchInputError('SINGLE_PRODUCT_TRAINING_IDENTITY_CONFLICT')
    evaluation_code = evaluation_identity()
    execution_code = execution_dependencies()
    scope = HISTORY if freeze else TRAIN
    candidates = threshold_cells(training)
    archive = load_archive(archive_path, TRADING_PRODUCTS, *scope)
    if freeze is not None and freeze.get('execution_input_hashes') != archive.source_hashes:
        raise ResearchInputError('SINGLE_PRODUCT_EXECUTION_ARCHIVE_CHANGED')
    output.mkdir(parents=True, exist_ok=resume)
    plan = _wire(dict(version=VERSION, window=scope, sample='HISTORICAL_DESCRIPTIVE' if freeze else 'TRAINING_DIAGNOSTIC',
                      training_hash=training['training_hash'], history_freeze_hash=freeze.get('freeze_hash') if freeze else None,
                      execution_archive_hash=payload_hash(archive.source_hashes), policy=comparison_policy(),
                      evaluation_code=evaluation_code, execution_code=execution_code))
    with (output/'evaluation.lock').open('a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        plan_file = output/'evaluation-plan.json'
        if resume and _read_json(plan_file) != plan:
            raise ResearchInputError('SINGLE_PRODUCT_RESUME_PLAN_MISMATCH')
        if not resume:
            _write_json(plan_file, plan)
        _run_products(output, plan, archive, freeze, candidates, training, scope)


def _run_products(output, plan, archive, freeze, candidates, training, scope):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import MarketCatalog
    from app.market_data.coverage_source import DatabaseCoverageSource
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings

    settings, _ = load_private_readonly_settings(Path.home()/'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    db_engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    product_results = []
    try:
        with Session(db_engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=900):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            market.replay_coverage = DatabaseCoverageSource(db, ROOT/'data/universe/product_window_starts.csv', reuse_session_windows=True)
            for product in TRADING_PRODUCTS:
                marker = output/f'{product}-single-summary.json'
                raw = output/f'{product}-single-runs.jsonl.gz'
                if marker.exists():
                    result = _read_json(marker)
                    if result.get('run_file_sha256') != sha256(raw.read_bytes()).hexdigest():
                        raise ResearchInputError('SINGLE_PRODUCT_RESUME_OUTPUT_CONFLICT')
                    product_results.append(result)
                    print(product, 'REUSED', result['execution_status'], result['unique_executed_paths'], flush=True)
                    continue
                started = monotonic()
                try:
                    tape = load_tape(market, product, history_freeze=freeze)
                except (*DATA_ERRORS, ActualDominantResearchSegmentIdentityError) as exc:
                    tape = Tape(product, scope, (), tuple(dict(frequency=frequency, status='DATA_INSUFFICIENT',
                                diagnostic=getattr(exc, 'code', 'RANK1_IDENTITY_INVALID'))
                                for frequency in signals.FREQUENCIES))
                try:
                    prepared = load_product_minutes(market, archive, product, *scope, include_outgoing=True)
                except (*DATA_ERRORS, ActualDominantResearchSegmentIdentityError) as exc:
                    prepared = PreparedProduct(product, (), (), 'EXECUTION_DATA_INSUFFICIENT',
                                               (dict(diagnostic=getattr(exc, 'code', 'RANK1_IDENTITY_INVALID')),), {}, {})
                result = _product_run(output, product, tape, prepared, candidates)
                product_results.append(result)
                print(product, result['execution_status'], result['unique_executed_paths'],
                      f'{monotonic()-started:.1f}s', flush=True)
                market.release_decoded_read_caches()
    finally:
        db_engine.dispose()
    if (plan['evaluation_code'] != evaluation_identity() or plan['execution_code'] != execution_dependencies()
            or training['candidate_code'] != candidate_identity()):
        raise ResearchInputError('SINGLE_PRODUCT_EVALUATION_CODE_CHANGED')
    summary = dict(plan, products=[dict(product=item['product'], unique_executed_paths=item['unique_executed_paths'],
                                       execution_status=item['execution_status'], cases=len(item['cases']),
                                       pairs=len(item['pairs']), products_output_hash=payload_hash(item))
                                  for item in product_results])
    summary['result_hash'] = payload_hash(summary)
    _write_json(output/'single-product-summary.json', summary)
    print('SINGLE_PRODUCT_ATTRIBUTION_COMPLETE', summary['result_hash'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument('--training', type=Path)
    sources.add_argument('--freeze', type=Path)
    parser.add_argument('--archive', type=Path, default=ROOT/'output/newow-full-execution-inputs-20261202')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    try:
        closure = _read_json(args.freeze) if args.freeze else None
        run(args.output, args.archive, training=closure['training'] if closure else _read_json(args.training),
            freeze=closure, resume=args.resume)
    except Exception as exc:
        print('SINGLE_PRODUCT_ATTRIBUTION_FAILED', type(exc).__name__, getattr(exc, 'code', ''), flush=True)
        raise SystemExit(2) from None
