"""Offline H comparator over the existing SuBing v3 one-lot portfolio."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from app.market_data.research_inputs import _wire, payload_hash
from app.subing_model.factors import Factors
from guiyi_quant.subing_decision import direction_sign
from guiyi_quant.subing_inputs import ExecutionBar
from guiyi_quant.subing_one_lot.portfolio import INITIAL_CASH, Portfolio
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research.subing_phase2_replay import COST_TIERS, minute_batches, order_bounds, quotes, scale_terms
from scripts.research.subing_phase2_signal_study import HISTORY, TRAIN, verify_history_freeze


ROOT = Path(__file__).resolve().parents[2]
SHANGHAI = ZoneInfo('Asia/Shanghai')
H_VERSION = 'subing_phase2_h_native_v3_with_historical_facts_v1'
_FACTOR_ORDER = {'60m': 0, '30m': 1, '1d': 2}


class NativeFactors:
    """Increment only native factors, withholding D1 until strictly before 1m."""

    def __init__(self, frames, *, factory=Factors):
        groups = defaultdict(list)
        identities = set()
        for frame in frames:
            if frame.confirmed_at != frame.bar_end:
                raise ValueError('NATIVE_FACTOR_CONFIRMATION_UNPROVEN')
            identity = frame.contract, frame.frequency, frame.bar_end
            if identity in identities:
                raise ValueError('NATIVE_FACTOR_ENDPOINT_DUPLICATE')
            identities.add(identity)
            groups[frame.contract].append(frame)
        self.physical = {
            contract: (factory(contract), sorted(group, key=lambda f: (f.bar_end, _FACTOR_ORDER[f.frequency])))
            for contract, group in groups.items()
        }
        self.next_index = Counter()

    def observation(self, bar):
        contract = bar.physical_contract
        factors, frames = self.physical[contract]
        index = self.next_index[contract]
        while index < len(frames):
            frame = frames[index]
            if frame.bar_end > bar.bar_end or frame.bar_end == bar.bar_end and frame.frequency == '1d':
                break
            factors.step(frame.frequency, frame)
            index += 1
        self.next_index[contract] = index
        local = bar.bar_end.astimezone(SHANGHAI)
        technical = factors.observation(bar, local.date() == bar.trading_day and (local.hour, local.minute) >= (14, 50))
        structure = _wire(dict(factors.structure_point or {}, hourly=factors.hourly,
                               base_regime=factors.frame['regime'] if factors.frame else 'UNKNOWN'))
        return technical, structure


def protect_native_batch(portfolio, batch):
    """Stop before the first unprovable valuation or unsupported native rollover."""
    for row in batch:
        bar = row.bar
        contract = bar.physical_contract
        old = portfolio.active_contracts.get(bar.product)
        if old and old != contract:
            account = portfolio.accounts[old]
            if account.layers or account.model.pending or old in portfolio.exit_owed:
                return dict(code='ROLLOVER_INTERRUPTED', product=bar.product, contract=contract,
                            old_contract=old, open_quantity=len(account.layers), pending=account.model.pending)
        if row.terms is None:
            return dict(code='EXECUTION_FACTS_MISSING', product=bar.product, contract=contract)
        facts = row.terms.facts
        if any(price % facts.tick_size or not facts.limit_down <= price <= facts.limit_up
               for price in (bar.open, bar.high, bar.low, bar.close)):
            return dict(code='PRICE_FACT_CONFLICT', product=bar.product, contract=contract)
    return None


def _clear_nonbusiness_history(account):
    """Input order/uniqueness is enforced externally; retain native business state."""
    account.inputs.clear()
    account.seen_inputs.clear()
    account.observation_ids.clear()
    account.trace.clear()
    account.model.events.clear()
    account.model.results.clear()
    account.model.fingerprints.clear()
    account.model.chain.clear()
    account.model.observer.seen.clear()


def _daily_record(portfolio, terms, day):
    raw = dict(portfolio.daily[day.isoformat()])
    missing = []
    difference = Decimal(0)
    for contract, account in portfolio.accounts.items():
        if not account.layers:
            continue
        mark = portfolio.marks.get(contract)
        if mark is None or mark.bar.trading_day != day:
            missing.append(contract)
            continue
        difference += sum(
            direction_sign(layer['side']) * (terms[contract].settlement - mark.bar.close) * mark.facts.multiplier
            for layer in account.layers.values()
        )
    return dict(raw, mark_clock='NATIVE_COMPLETED_CLOSE', last_at=portfolio.last_at,
                settlement_equity=None if missing else raw['equity'] + difference,
                settlement_status='UNPROVEN' if missing else 'RETROSPECTIVE_DERIVED', settlement_missing=missing)


def run_native(prepared, tapes, tier, *, run_id, compact=True, keep=None):
    """Drive native v3 decisions and fills from the shared research inputs."""
    p = Portfolio([], run_id)
    p.slippage_ticks = tier.slippage_ticks
    source_status = {item.product: item.status for item in prepared}
    invalid = [product for product in TRADING_PRODUCTS if source_status.get(product) != 'VERIFIED']
    invalid.extend(tape.product for tape in tapes if any(entry['status'] != 'VERIFIED' for entry in tape.evidence))
    if invalid or {tape.product for tape in tapes} != set(TRADING_PRODUCTS):
        return dict(status='NATIVE_INPUT_COVERAGE_UNPROVEN', scope=TRADING_PRODUCTS, policy=p.policy,
                    blocked_products=sorted(set(invalid)), fills=[], closed_rounds=[])
    factor_inputs = {tape.product: NativeFactors(tape.frames) for tape in tapes}
    schedules = {item.product: item.schedule for item in prepared}
    terms, inputs = {}, {}
    rejections, boundary_blocks = Counter(), Counter()
    decisions, risk_days = [], {}
    trusted_at, interruption, partial_day = None, None, None
    day = None
    fill_count = 0
    minute_count = 0
    peak, drawdown, max_margin = INITIAL_CASH, Decimal(0), Decimal(0)

    def finance(account, mark, facts, side):
        admission, day_loss = p.finance(account, mark, facts, side)
        pending = account.model.pending
        if pending and pending['kind'] == 'OPEN' and account.pending_known_at is not None:
            reason = order_bounds(terms[account.contract], 1, opening=True)
            if reason:
                boundary_blocks[(account.product, reason)] += 1
                admission = False
        return admission, day_loss

    for at, minutes in minute_batches([item.rank1 for item in prepared]):
        batch_day = minutes[0].bar.trading_day
        if day is not None and batch_day != day:
            risk_days[str(day)] = _daily_record(p, terms, day)
        interrupted = protect_native_batch(p, minutes)
        if interrupted is None:
            for row in minutes:
                b = row.bar
                account = p.accounts.get(b.physical_contract)
                if account and account.layers and account.model.pending and account.model.pending['kind'] == 'CLOSE':
                    reason = order_bounds(row.terms, 1, opening=False)
                    if reason:
                        interrupted = dict(code=reason, product=b.product, contract=b.physical_contract,
                                           pending=account.model.pending, open_quantity=len(account.layers))
                        break
        if interrupted is not None:
            interruption = dict(interrupted, at=at, last_trusted_at=trusted_at)
            partial_day = str(batch_day)
            break
        day = batch_day
        fresh = {row.bar.physical_contract for row in minutes}
        for contract, account in p.accounts.items():
            if account.layers and contract not in fresh and p.marks[contract].bar.trading_day != day:
                p.unproven_marks.add(contract)
        rows = []
        for row in minutes:
            b = row.bar
            contract = b.physical_contract
            terms[contract] = scale_terms(row.terms, tier)
            facts = terms[contract].facts
            execution = ExecutionBar(b, facts)
            technical, structure = factor_inputs[b.product].observation(b)
            schedule = schedules[b.product][str(day)]
            if contract not in inputs:
                inputs[contract] = ({at: execution}, {at.isoformat(): structure}, {str(day): schedule})
                p.register(b.product, *inputs[contract])
                p.accounts[contract].portfolio_finance = finance
            else:
                bars, structures, calendar = inputs[contract]
                bars.clear()
                structures.clear()
                bars[at], structures[at.isoformat()], calendar[str(day)] = execution, structure, schedule
            p.unproven_marks.discard(contract)
            rows.append((execution, technical))
        p.step_batch(rows, observed_at=at)
        for row in minutes:
            b = row.bar
            account = p.accounts[b.physical_contract]
            if account.model.chain and account.model.chain[-1]['actions']:
                native = account.model.chain[-1]
                decisions.append(dict(product=b.product, contract=b.physical_contract,
                                      bar_end=at, actions=native['actions']))
            for fill in reversed(account.fills):
                if fill['fill_at'] != at:
                    break
                opening = fill['action'] == 'OPEN'
                price, reject = quotes(b, terms[b.physical_contract].facts, fill['side'], opening, tier.slippage_ticks)
                if (reject or price != fill['price'] or fill['quantity'] != 1 or fill['fill_at'] <= fill['decision_at']
                        or order_bounds(terms[b.physical_contract], 1, opening=opening)):
                    raise ValueError('NATIVE_FILL_INDEPENDENT_VERIFICATION_FAILED')
                fill_count += 1
            for event in reversed(account.execution_events):
                if event['at'] != at:
                    break
                rejections[event['reason']] += 1
            if compact:
                _clear_nonbusiness_history(account)
        trusted_at = at
        minute_count += len(minutes)
        equity = p.equity()
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
        max_margin = max(max_margin, p.reserved_finance()[0])
        if keep is not None:
            keep(p)
    if interruption is None and trusted_at is not None:
        risk_days[str(day)] = _daily_record(p, terms, day)
    snapshot = p.snapshot()
    fills, closed, remaining, unfilled = [], [], [], []
    for contract, record in snapshot.pop('accounts').items():
        product = p.accounts[contract].product
        fills.extend(dict(fill, product=product) for fill in record['fills'])
        closed.extend(dict(round_, product=product, contract=contract) for round_ in record['closed_rounds'])
        if record['open_layers']:
            remaining.append(dict(product=product, contract=contract, layers=record['open_layers'],
                                  valuation_at=record['valuation_at'], valuation_price=record['valuation_price']))
        if record['pending']:
            unfilled.append(dict(product=product, contract=contract, pending=record['pending']))
    if fill_count != len(fills):
        raise ValueError('NATIVE_FILL_COUNT_CONFLICT')
    snapshot.pop('daily')
    status = 'NATIVE_VALUATION_OR_EXIT_UNVERIFIED' if interruption else 'COMPLETE'
    return dict(snapshot, status=status, native_run=run_id, tier=tier.name, minutes=minute_count,
                last_trusted_at=trusted_at, interruption=interruption, partial_day=partial_day, daily=risk_days,
                last_trusted_close_mark=snapshot['equity'], complete_window_equity=snapshot['equity'] if not interruption else None,
                fills=sorted(fills, key=lambda row: row['fill_at']), closed_rounds=closed, open_positions=remaining,
                pending=unfilled, equity_drawdown_amount=drawdown, peak_margin=max_margin,
                native_action_decisions=decisions, native_execution_rejections=dict(rejections),
                order_boundary_blocks=[dict(product=product, reason=reason, count=n)
                                       for (product, reason), n in sorted(boundary_blocks.items())])


def code_identity():
    from app.subing_portfolio_journal import source_hashes

    files = ['scripts/research/subing_phase2_native_h.py', 'scripts/research/subing_phase2_replay.py',
             'scripts/research/subing_phase2_replay_inputs.py', 'scripts/research/subing_phase2_signal_study.py',
             'scripts/research/subing_phase2_signals.py', 'data/universe/product_window_starts.csv']
    return {**source_hashes(), **{path: sha256((ROOT/path).read_bytes()).hexdigest() for path in files}}


def main():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import MarketCatalog
    from app.market_data.coverage_source import DatabaseCoverageSource
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings
    from scripts.research.subing_phase2_replay_inputs import load_archive, load_product_minutes
    from scripts.research.subing_phase2_signal_study import load_tape

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history-freeze', type=Path)
    parser.add_argument('--tier', choices=[tier.name for tier in COST_TIERS])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Select a new H output')
    code = code_identity()
    freeze = json.loads(args.history_freeze.read_text()) if args.history_freeze else None
    if freeze is not None:
        verify_history_freeze(freeze)
        p = 'scripts/research/subing_phase2_native_h.py'
        if freeze['execution_code'].get(p) != code[p]:
            raise ValueError('NATIVE_H_COMPARATOR_NOT_FROZEN')
    window = HISTORY if freeze is not None else TRAIN
    archive = load_archive(ROOT/'output/newow-full-execution-inputs-20261202', TRADING_PRODUCTS, *window)
    settings, _ = load_private_readonly_settings(Path.home()/'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    prepared, tapes = [], []
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=900):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            market.replay_coverage = DatabaseCoverageSource(db, ROOT/'data/universe/product_window_starts.csv',
                                                          reuse_session_windows=True)
            for product in TRADING_PRODUCTS:
                prepared.append(load_product_minutes(market, archive, product, *window))
                tapes.append(load_tape(market, product, history_freeze=freeze))
                print(product, len(prepared[-1].rank1), 'prepared', flush=True)
                market.release_decoded_read_caches()
    finally:
        engine.dispose()
    results, blocks = [], {p.product: p.evidence for p in prepared}
    for tier in COST_TIERS:
        if args.tier is None or args.tier == tier.name:
            results.append(run_native(prepared, tapes, tier, run_id=f'H:{window[0]}:{window[1]}:{tier.name}'))
            print(tier.name, results[-1]['status'], len(results[-1]['fills']), flush=True)
    if code != code_identity():
        raise ValueError('NATIVE_H_CODE_CHANGED')
    evidence = dict(identity=H_VERSION, window=window, freeze_hash=freeze.get('freeze_hash') if freeze else None,
                    code=code, archive=archive.source_hashes, physical=blocks, factors={t.product:t.evidence for t in tapes},
                    observed_clock='RETROSPECTIVE_COMPLETED_ENDPOINT',
                    effective_archive_first_knowledge='NOT_VERIFIED', results=results)
    evidence['result_hash'] = payload_hash(evidence)
    with args.output.open('x') as stream:
        json.dump(_wire(evidence), stream, ensure_ascii=False, indent=2)
        stream.write('\n')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        code = getattr(exc, 'code', None)
        if isinstance(exc, ValueError) and len(exc.args) == 1:
            code = exc.args[0]
        safe = code if isinstance(code, str) and code.replace('_', '').isalnum() and code.isupper() else type(exc).__name__
        print('NATIVE_H_FAILED', safe, flush=True)
        raise SystemExit(2) from None
