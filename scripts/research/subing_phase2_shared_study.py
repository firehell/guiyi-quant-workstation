"""Run registered A–G experiments on one shared SuBing research account."""

from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import argparse
import json

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.market_data.catalog import MarketCatalog
from app.market_data.coverage_source import DatabaseCoverageSource
from app.market_data.market_data_service import MarketDataService
from app.market_data.research_inputs import ResearchInputError, payload_hash
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import load_private_readonly_settings
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research.subing_phase2_coverage import ROOT
from scripts.research.subing_phase2_exits import ALL_RULES, BASELINE_RULES, RULES, choose_exit, exit_comparison_profiles, exit_frames
from scripts.research.subing_phase2_replay import (
    COST_TIERS, DAILY_BUDGET, INITIAL_CASH, MARGIN_FRACTION, ORDER_SIZE,
    REPLAY_VERSION, STOP_ATR_MULTIPLE, TRADE_BUDGET, Entry, replay,
)
from scripts.research.subing_phase2_replay_inputs import load_archive, load_product_minutes
from scripts.research.subing_phase2_signal_study import HISTORY, TRAIN, load_tape, threshold_cells, verify_history_freeze
from scripts.research.subing_phase2_signals import FREQUENCIES, classify_events
from scripts.research.subing_portfolio_inputs import dump


PRIMARY = ('A', 'B_ATR_Q25', 'C_ATR_Q25', 'D_ATR_Q25', 'E_ATR_Q25', 'F_ATR_Q25', 'G_ATR_Q25')
SENSITIVITY = ('B_RAW_Q25', 'B_FIXED_4', 'G_RAW_Q25', 'G_FIXED_4')


def policy():
    return dict(
        version=REPLAY_VERSION, products=list(TRADING_PRODUCTS), frequencies=list(FREQUENCIES),
        primary=list(PRIMARY), sensitivity=list(SENSITIVITY), risk_budget=str(TRADE_BUDGET),
        starting_cash=str(INITIAL_CASH), daily_budget=str(DAILY_BUDGET), margin_fraction=str(MARGIN_FRACTION),
        lots=ORDER_SIZE, hard_stop_atr_multiple=str(STOP_ATR_MULTIPLE), base_rules=sorted(BASELINE_RULES),
        g_rules=sorted(ALL_RULES), exit_comparisons={k: sorted(v) for k, v in exit_comparison_profiles().items()},
        cost_tiers=[dict(asdict(tier), fee_factor=str(tier.fee_factor)) for tier in COST_TIERS],
        execution='strict_next_physical_completed_1m_close', opening_lifetime='same_session_intraday_next_first_session_daily',
        allocation='exit_before_open_fixed_registered_product_order',
        rollover='explicit_old_contract_clear_only_with_prevalidated_switch_day_minute',
        order_unknown='reject_only_affected_entry_interrupt_unproven_open_obligation',
        evidence='retrospective_dated_archive_effective_knowledge_unproved',
        valuation='complete_trading_day_settlement_to_cash',
    )


def execution_dependencies():
    paths = (
        'scripts/research/subing_phase2_exits.py', 'scripts/research/subing_phase2_replay.py',
        'scripts/research/subing_phase2_replay_inputs.py', 'scripts/research/subing_phase2_shared_study.py',
        'scripts/research/subing_phase2_execution_inventory.py', 'scripts/research/subing_portfolio_inputs.py',
        'packages/quant-core/guiyi_quant/paper/__init__.py',
        'packages/quant-core/guiyi_quant/subing_one_lot/__init__.py',
        'packages/quant-core/guiyi_quant/subing_one_lot/portfolio.py',
    )
    return {path: sha256((ROOT / path).read_bytes()).hexdigest() for path in paths}


def require_freeze(freeze):
    verify_history_freeze(freeze)
    if freeze['comparison_policy'].get('shared_ablation') != policy() or any(
        freeze['execution_code'].get(path) != value for path, value in execution_dependencies().items()
    ):
        raise ResearchInputError('SHARED_STUDY_NOT_FROZEN')


def load_inputs(window, freeze, archive):
    settings, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    tapes, minutes, failures = {}, {}, {}
    try:
        with Session(engine, autoflush=False) as database, readonly_transaction(database, timeout_seconds=1200):
            market = MarketDataService(MarketCatalog(database, root), CanonicalMonthlyStore(root))
            market.replay_coverage = DatabaseCoverageSource(database, ROOT / 'data/universe/product_window_starts.csv',
                                                           reuse_session_windows=True)
            for product in TRADING_PRODUCTS:
                try:
                    tape = load_tape(market, product, history_freeze=freeze if window == HISTORY else None)
                    prepared = load_product_minutes(market, archive, product, *window, include_outgoing=True)
                except ResearchInputError as exc:
                    failures[product] = exc.code
                else:
                    tapes[product], minutes[product] = tape, prepared
                market.release_decoded_read_caches()
                print(product, 'inputs', minutes[product].status if product in minutes else failures[product], flush=True)
    finally:
        engine.dispose()
    return tapes, minutes, failures


def entry_tapes(tapes, thresholds, frequency):
    events = {}
    close = defaultdict(dict)
    broken = set()
    for product, tape in tapes.items():
        group = [proof for proof in tape.evidence if proof['frequency'] == frequency]
        if not group or any(proof['status'] != 'VERIFIED' for proof in group):
            broken.add(product)
            continue
        source_frames = [frame for frame in tape.frames if frame.frequency == frequency]
        for frame, exit_frame in zip(source_frames, exit_frames(source_frames), strict=True):
            if frame.owned:
                close[frame.confirmed_at][frame.contract] = exit_frame
        events[product] = tuple(event for event in classify_events(tape.frames, thresholds)
                                if event.frequency == frequency)
    return events, close, broken


def selected_entries(events, variant, thresholds, frequency):
    signal_variant = variant.replace('G_', 'B_', 1) if variant.startswith('G_') else variant
    row_status = {}
    aggregated = defaultdict(dict)
    for product, rows in events.items():
        decisions = Counter(row.decisions[signal_variant].status for row in rows)
        threshold = thresholds[product, frequency] if signal_variant != 'A' else None
        if signal_variant.endswith('ATR_Q25') and threshold.get('ATR_Q25', {}).get('interval') is None:
            decisions['THRESHOLD_UNAVAILABLE'] += 1
        elif signal_variant.endswith('RAW_Q25') and threshold.get('RAW_Q25', {}).get('interval') is None:
            decisions['THRESHOLD_UNAVAILABLE'] += 1
        row_status[product] = dict(decisions)
        for row in rows:
            if row.decisions[signal_variant].status != 'QUALIFIED':
                continue
            if product in aggregated[row.observed_at]:
                raise ResearchInputError('MULTIPLE_SIMULTANEOUS_ENTRY_IDENTITIES')
            aggregated[row.observed_at][product] = Entry(row.event_id, row.contract, row.side, row.observed_at,
                                                      row.factor_frame.atr14, row.confirmed_close, row.frequency)
    return aggregated, row_status


def reconcile(result):
    if result['max_margin'] != max(result['intraday_max_margin'], max(
            (row['margin'] for row in result['daily'].values()), default=Decimal(0))):
        raise ValueError('SHARED_MARGIN_PEAK_RECONCILIATION_FAILED')
    cash = INITIAL_CASH + sum((fill['cash_realized'] - fill['fee'] for fill in result['fills']), Decimal(0))
    cash += sum((mark['variation'] for mark in result['settlements']), Decimal(0))
    for mark in result['settlements']:
        sign = 1 if mark['side'] == 'LONG' else -1
        if mark['variation'] != sign * (mark['settlement'] - mark['basis']) * mark['qty'] * mark['multiplier']:
            raise ValueError('SETTLEMENT_VARIATION_RECONCILIATION_FAILED')
    if result['cash'] is not None and result['cash'] != cash:
        raise ValueError('SHARED_CASH_RECONCILIATION_FAILED')
    if result['equity'] is not None and result['equity'] != cash:
        raise ValueError('SHARED_END_SETTLEMENT_EQUITY_RECONCILIATION_FAILED')
    if any(fill['decision_at'] >= fill['fill_at'] for fill in result['fills']):
        raise ValueError('NONCAUSAL_FILL_FOUND')
    return dict(cash_reconstructed=cash, fills=len(result['fills']), settlements=len(result['settlements']),
                end_equity_matches_settled_cash=result['equity'] == cash if result['equity'] is not None else None)


def compare_fixed(entries_by_profile, results):
    def open_identity(fill):
        return (fill['decision_id'], fill['product'], fill['contract'], fill['side'], fill['quantity'],
                fill['price'], fill['fee'], fill['fill_at'])

    def opens(record):
        return {open_identity(f): f['decision_id'] for f in record['fills'] if f['action'] == 'OPEN'}

    def round_by_open(record):
        costs = defaultdict(Decimal)
        for fill in record['fills']:
            costs[fill['position_id']] += fill['fee']
        return {r['id']: dict(net=r['net'], fee=costs[r['id']],
                              duration_seconds=int((r['closed_at'] - r['opened_at']).total_seconds()))
                for r in record['closed_rounds']}

    rows = []
    pairs_by_rule = [('ALL_RULES', f'WITHOUT_{rule}') for rule in RULES]
    pairs_by_rule += [(f'ONLY_{rule}', 'HARD_ONLY') for rule in RULES]
    for candidate, baseline in pairs_by_rule:
        compared, control = results[candidate], results[baseline]
        baseline_open = opens(control)
        baseline_round = round_by_open(control)
        candidate_open = opens(compared)
        candidate_round = round_by_open(compared)
        shared = baseline_open.keys() & candidate_open.keys()
        pairs = [dict(id=baseline_open[key], base=baseline_round[baseline_open[key]],
                      compared=candidate_round[candidate_open[key]]) for key in sorted(shared)
                 if baseline_open[key] in baseline_round and candidate_open[key] in candidate_round]
        rows.append(dict(candidate=candidate, control=baseline, candidate_tape_entries=sum(map(len, entries_by_profile.values())),
                         shared_opening_fills=len(shared), base_only=len(baseline_open.keys() - candidate_open.keys()),
                         compared_only=len(candidate_open.keys() - baseline_open.keys()), paired_closed_rounds=len(pairs),
                         paired_net_delta=(sum((r['compared']['net'] - r['base']['net'] for r in pairs), Decimal(0)) / len(pairs) if pairs else None),
                         paired_fee_delta=(sum((r['compared']['fee'] - r['base']['fee'] for r in pairs), Decimal(0)) / len(pairs) if pairs else None),
                         paired_duration_delta=(sum(r['compared']['duration_seconds'] - r['base']['duration_seconds'] for r in pairs) / len(pairs) if pairs else None),
                         paired_rounds=pairs))
    return rows


def result_summary(name, frequency, cost, row, reconciliation, decisions):
    return dict(variant=name, frequency=frequency, cost=cost, status=row['status'], replay_version=row['replay_version'],
                evidence_status='CONSERVATIVE_ELIGIBILITY_REPLAY' if row['rejections'].get('ORDER_BOUNDS_UNPROVEN')
                or any(d.get('THRESHOLD_UNAVAILABLE') or d.get('SOURCE_UNAVAILABLE') for d in decisions.values())
                else 'RETROSPECTIVE_RESEARCH_REPLAY',
                net=row['net'], expectancy=row['net_expectancy'], fills=len(row['fills']),
                trades=len(row['closed_rounds']), fees=row['fees'], slippage=row['slippage'],
                max_drawdown=row['max_drawdown'], peak_margin=row['max_margin'],
                intraday_peak_margin=row['intraday_max_margin'], peak_positions=row['peak_positions'],
                exposure_end=len(row['remaining']), pending_end=len(row['pending']),
                competing_open_batches=row['competing_open_batches'], competing_open_orders=row['competing_open_orders'],
                rejected=row['rejections'], stopped=row['interruption'], last_trusted_at=row['last_trusted_at'],
                decisions=decisions, reconciliation=reconciliation)


def run(args, freeze):
    window = TRAIN if args.window == 'train' else HISTORY
    archive = load_archive(args.archive, TRADING_PRODUCTS, *window)
    tapes, minutes, failures = load_inputs(window, freeze, archive)
    args.output.mkdir(exist_ok=False)
    stored_inputs = {product: item.evidence for product, item in minutes.items()}
    metadata = dict(freeze=freeze['freeze_hash'], window=window, products=TRADING_PRODUCTS,
                    execution_source_hashes=archive.source_hashes, signal_evidence={p: t.evidence for p, t in tapes.items()},
                    minute_evidence=stored_inputs, created_at=datetime.now(UTC), failures=failures,
                    replay_code=execution_dependencies(), policy=policy())
    dump(args.output / 'inputs.json', metadata)
    if failures or any(item.status != 'VERIFIED' for item in minutes.values()):
        dump(args.output / 'summary.json', dict(status='SHARED_RANK1_INPUTS_INCOMPLETE', scope=TRADING_PRODUCTS))
        return
    summaries = []
    thresholds = threshold_cells(freeze['training'])
    streams = [seq for item in minutes.values() for seq in (item.rank1, item.outgoing) if seq]
    outgoing = {(m.bar.physical_contract, m.bar.trading_day) for item in minutes.values() for m in item.outgoing}
    schedules = {name: minute.schedule for name, minute in minutes.items()}
    for frequency in args.frequency:
        events, frames, broken = entry_tapes(tapes, thresholds, frequency)
        for variant in PRIMARY + SENSITIVITY:
            entries, decisions = selected_entries(events, variant, thresholds, frequency)
            for product in broken:
                decisions[product] = {'SOURCE_UNAVAILABLE': 1}
            rules = ALL_RULES if variant.startswith('G_') else BASELINE_RULES
            if frequency == '1d' and variant.startswith('E_'):
                summaries.append(dict(variant=variant, frequency=frequency, status='HIGHER_TIMEFRAME_UNREGISTERED', decisions=decisions))
                continue
            if decisions and not entries and all(d.get('THRESHOLD_UNAVAILABLE') or d.get('SOURCE_UNAVAILABLE') for d in decisions.values()):
                summaries.append(dict(variant=variant, frequency=frequency, status='SIGNAL_INPUTS_INSUFFICIENT', decisions=decisions))
                continue
            for cost in COST_TIERS:
                result = replay(streams, products=TRADING_PRODUCTS, entries=entries, frames=frames,
                                outgoing_covered=outgoing, tier=cost, choose_exit=choose_exit, enabled=rules, schedules=schedules)
                checked = reconcile(result)
                row = result_summary(variant, frequency, cost.name, result, checked, decisions)
                summaries.append(row)
                dump(args.output / f'{frequency}-{variant}-{cost.name}.json', result)
                print(frequency, variant, cost.name, row['status'], row['fills'], flush=True)
        entries, decisions = selected_entries(events, 'B_ATR_Q25', thresholds, frequency)
        if decisions and not entries and all(d.get('THRESHOLD_UNAVAILABLE') or d.get('SOURCE_UNAVAILABLE') for d in decisions.values()):
            dump(args.output / f'{frequency}-exit-paired.json', dict(status='FIXED_TAPE_UNAVAILABLE', decisions=decisions))
            continue
        profiles = {}
        for profile, rules in exit_comparison_profiles().items():
            result = replay(streams, products=TRADING_PRODUCTS, entries=entries, frames=frames,
                            outgoing_covered=outgoing, tier=COST_TIERS[0], choose_exit=choose_exit, enabled=rules, schedules=schedules)
            checked = reconcile(result)
            profiles[profile] = result
            row = result_summary(profile, frequency, COST_TIERS[0].name, result, checked, decisions)
            summaries.append(row)
            dump(args.output / f'{frequency}-exit-{profile}.json', result)
        dump(args.output / f'{frequency}-exit-paired.json', compare_fixed(entries, profiles))
    dump(args.output / 'summary.json', dict(status='RESEARCH_RESULTS_AVAILABLE', runs=summaries,
                                            freeze=freeze['freeze_hash'], inputs_sha256=payload_hash(metadata)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--freeze', type=Path, required=True)
    parser.add_argument('--window', choices=('train', 'historical'), required=True)
    parser.add_argument('--archive', type=Path, default=ROOT/'output/newow-full-execution-inputs-20261202')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--frequency', nargs='+', choices=FREQUENCIES, default=FREQUENCIES)
    args = parser.parse_args()
    if args.output.exists() or len(set(args.frequency)) != len(args.frequency):
        parser.error('output must be new and frequencies unique')
    freeze = json.loads(args.freeze.read_bytes())
    require_freeze(freeze)
    run(args, freeze)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'SHARED_STUDY_FAILED {type(exc).__name__} {getattr(exc, "code", "")}', flush=True)
        raise SystemExit(2) from None
