"""Read scoped Backtest Center facts. Strategy decisions and positions never come from the comparison Run."""
from datetime import date, datetime
from decimal import Decimal as D
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'output/subing-original-evidence-33'
REFERENCE = 'd7f02e7774e6420cb7b5e34cd91c7ae3'
RESULT = 'a4a2005d53b9c868a034687edcd86752fc4608323bacf34fc9eca468d5c51eb5'
CONTRACT = 'JM2605'
START, END = date(2025, 12, 5), date(2026, 2, 5)


def store(document):
    data = json.dumps(document, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
    digest = sha256(data).hexdigest()
    path = OUTPUT / (digest + '.json')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as f:
            f.write(data)
    if path.read_bytes() != data:
        raise ValueError('CENTER33_PUBLICATION_DRIFT')
    return digest


def read(digest):
    body = (OUTPUT / (digest + '.json')).read_bytes()
    if sha256(body).hexdigest() != digest:
        raise ValueError('CENTER33_EVIDENCE_DRIFT')
    return json.loads(body)


def _day(raw, day):
    settle = raw['settlement']
    if ((raw['run_id'], raw['result_digest'], raw['trading_day'], settle['trading_day'])
            != (REFERENCE, RESULT, day, day)):
        raise ValueError('CENTER33_RUN_OR_DAY')
    bars = raw['bars_by_contract'].get(CONTRACT, [])
    if any((bar['contract'], bar['trading_day']) != (CONTRACT, day) for bar in bars):
        raise ValueError('CENTER33_BAR_SCOPE')
    return dict(contract=settle['contract'], settlement=settle['settlement_price'],
                margin=settle['settlement_long_margin'], revision=raw['data_revision'],
                bars=[{k: bar[k] for k in ('at', 'open', 'high', 'low', 'close')} for bar in bars])


def capture_reference():
    from scripts.research import subing_original_holding17 as source

    _, clocks, _, _, hashes = source._archive()
    if (min(clocks), max(clocks), len(clocks)) != (START, END, 43):
        raise ValueError('CENTER33_TRAINING_SCOPE')
    days = {}
    connection = http.client.HTTPConnection('127.0.0.1', 8000, timeout=45)
    try:
        for day in sorted(map(str, clocks)):
            connection.request('GET', f'/api/v1/backtests/runs/{REFERENCE}/settlements/{day}')
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError('CENTER33_DAY_NOT_AVAILABLE:' + day)
            days[day] = _day(json.loads(response.read()), day)
    finally:
        connection.close()
    return store(dict(reference_run=REFERENCE, result_digest=RESULT, source=hashes, days=days))


def _native(*, previous=date(2025, 12, 4), since=START, through=END):
    from app.backtest_center.plus_inputs import NativeConfig, preflight
    from app.backtest_center.plus_bundle_access import bundle_access
    from app.backtest_center.plus_costs import DatedCosts, reviewed_cost_path
    from app.backtest_center.native_products import registered_product
    from app.backtest_center.plus_reconcile import candidate_quote, trade_amounts

    # Only read the input slice and settlement terms. No strategy is submitted to the native engine.
    config = NativeConfig(CONTRACT, previous, since, through, D(1000000), D(1), 1, 'research',
                          signal_frequency='15m', strategy_id='subing_original_input_check_only')
    bundle = Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE'])
    with bundle_access(bundle):
        packet = preflight(config, bundle)
        dates = sorted(d for d in packet.days if since <= d <= through)
        costs = DatedCosts.load(reviewed_cost_path(CONTRACT), CONTRACT, dates, signal_frequency='15m',
                                verified_sessions=packet.sessions)
        spec = registered_product('jm')
        days, prices = {}, []
        for day in dates:
            daily, row = packet.days[day], costs.rows[day]
            if row['commission_type'] != 'by_money' or row['contract'] != CONTRACT:
                raise ValueError('CENTER33_FEE_SCOPE')
            rates = dict(scheme='BY_MONEY', OPEN=D(row['open_commission']), CLOSE=D(row['close_commission']),
                         CLOSE_TODAY=D(row['close_commission_today']))
            days[str(day)] = dict(settle=str(daily.settlement), prev=str(daily.previous_settlement),
                                  upper=str(daily.limit_up), lower=str(daily.limit_down),
                                  margin=str(costs.settlement_long_margin(day)), terms=row,
                                  quantity=costs.quantity_limits[day])
            for at, m in packet.minutes.items():
                if m.session.day != day:
                    continue
                quotes = {}
                for effect in ('OPEN', 'CLOSE', 'CLOSE_TODAY'):
                    _, blocked = candidate_quote(m, daily, spec.tick, 1, buying=effect == 'OPEN')
                    if not blocked:
                        quotes[effect] = list(map(str, trade_amounts(rates, effect, m, daily, spec.tick, spec.multiplier,
                                                                   slippage=1, commission_multiplier=D(1))))
                prices.append([at.isoformat(), str(day), str(m.open), str(m.high), str(m.low), str(m.close), m.volume, quotes])
        costs.verify_unchanged()
        packet.verify_unchanged()
        return dict(snapshot=packet.snapshot(), timeline=costs.artifact_sha256, contract=CONTRACT,
                    tick=str(spec.tick), multiplier=spec.multiplier, days=days, prices=prices)


def capture_native():
    return store(_read_native())


def _read_native(*, development37=False):
    from app.api.workstation_settings import PROFILE, profile
    from app.runtime_handover import runtime_directory

    values, _ = profile(runtime_directory() / PROFILE)
    paths = [ROOT, ROOT / 'services/quant-api', ROOT / 'packages/quant-core']
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, paths)), PYTHONDONTWRITEBYTECODE='1',
               GUIYI_BACKTEST_PLUS_BUNDLE=values['GUIYI_BACKTEST_PLUS_BUNDLE'])
    args = [values['GUIYI_BACKTEST_PLUS_PYTHON'], '-B', str(Path(__file__).resolve())]
    if development37:
        args.append('--development37')
    proc = subprocess.run(args,
                          cwd=ROOT, env=env, capture_output=True, check=False, timeout=180)
    if proc.returncode:
        raise ValueError('CENTER33_PLUS_READER:' + proc.stdout.decode().strip()[:100])
    return json.loads(proc.stdout)


REFERENCE_SHA = '456ca93045a894b1a2e91e8d85339636aa516e769724fa5847d95fb038313ef8'
NATIVE_SHA = '05f5eb4bee16c69eb51898e840fc8e7186609d10fdedfdd2cce40533e16f9861'


def checked_market():
    """Require exact physical endpoints, prices, dated terms and settlement across the two input sources."""
    from scripts.research import subing_original_holding17 as source

    ref, native = read(REFERENCE_SHA), read(NATIVE_SHA)
    tape, clocks, _, frames, sources = source._archive()
    dates = set(map(str, clocks))
    if (ref['source'] != sources or ref['reference_run'] != REFERENCE or ref['result_digest'] != RESULT
            or dates != set(ref['days']) or dates != set(native['days']) or len(dates) != 43
            or len(tape) != 14715 or native['contract'] != CONTRACT):
        raise ValueError('CENTER33_SCOPE')
    seen = set()
    for day, point in ref['days'].items():
        terms = native['days'][day]
        if (point['contract'] != CONTRACT or point['revision'] != native['snapshot']['data_revision']
                or D(point['settlement']) != D(terms['settle']) or D(point['margin']) != D(terms['margin'])):
            raise ValueError('CENTER33_SETTLEMENT')
        for bar in point['bars']:
            at = datetime.fromisoformat(bar['at'])
            local = frames['15m'].get(at)
            if (at in seen or not local or local['trading_day'] != day
                    or any(D(local[k]) != D(bar[k]) for k in ('open', 'high', 'low', 'close'))):
                raise ValueError('CENTER33_15M')
            seen.add(at)
    if seen != set(frames['15m']) or len(seen) != 981:
        raise ValueError('CENTER33_MISSING_INTERVAL')
    return _verify_minutes(native, tape, sources)


def _verify_minutes(native, tape, sources):
    minutes = {}
    for minute, row in zip(tape, native['prices'], strict=True):
        at, day = datetime.fromisoformat(row[0]), row[1]
        bar, facts = minute.execution.bar, minute.execution.facts
        terms = native['days'][day]
        rates = terms['terms']
        if (at in minutes or (at, day, CONTRACT) != (bar.bar_end, str(bar.trading_day), bar.physical_contract)
                or tuple(map(D, row[2:7])) != (bar.open, bar.high, bar.low, bar.close, bar.volume)
                or (D(native['tick']), native['multiplier']) != (facts.tick_size, facts.multiplier)
                or (D(terms['upper']), D(terms['lower']), D(terms['prev'])) != (
                    facts.limit_up, facts.limit_down, facts.prev_settlement)
                or D(rates['long_margin_ratio']) != facts.long_margin_ratio
                or any(D(rates[k]) != v for k, v in (('open_commission', facts.fees.open_rate),
                      ('close_commission', facts.fees.close_rate), ('close_commission_today', facts.fees.close_today_rate)))):
            raise ValueError('CENTER33_MINUTE_TERMS')
        minutes[at] = row
    native['source'] = sources
    native['minutes'] = minutes
    return native


def reconcile(run, market):
    """Rebuild Original long-only close-based economics with independent Plus prices, fees and daily marks."""
    from app.market_data.research_inputs import _wire

    tick, multiplier = D(market['tick']), D(market['multiplier'])
    fills = run['fills']
    summary = run['summary']
    account = run['account']['account']
    valuations = account['valuation_days']
    pending = {o['decision_id']: datetime.fromisoformat(o['at']) for o in account['order_events']
               if o['status'] == 'PENDING' and o['contract'] == CONTRACT}
    if (run['market_sha256'] != market['source'] or set(valuations) != set(market['days'])
            or not run['study_only'] or summary['terminal_quantity'] or summary['terminal_pending_open']
            or summary['terminal_pending_exit'] or len(fills) != summary['fills']):
        raise ValueError('CENTER33_FLAT_REPLAY_REQUIRED')
    starting = D(summary['initial_equity'])
    cash = starting
    costs = slippage = D(0)
    lots = 0
    entry_price, entry_day = None, None
    result, legs = [], []
    previous_at = previous_settlement = None
    ids = set()
    for day, terms in sorted(market['days'].items()):
        if lots and D(terms['prev']) != previous_settlement:
            raise ValueError('CENTER33_CARRY_GAP')
        opened = 0
        for fill in (f for f in fills if f['trading_day'] == day):
            at = datetime.fromisoformat(fill['bar_end'])
            row = market['minutes'][at]
            size = fill['quantity']
            opening = fill['action'] == 'OPEN'
            if (fill['decision_id'] not in pending or pending[fill['decision_id']] >= at
                    or fill['contract'] != CONTRACT or fill['side'] != 'LONG' or row[1] != day
                    or fill['action'] not in ('OPEN', 'REDUCE', 'CLEAR') or fill['fill_id'] in ids
                    or datetime.fromisoformat(fill['fill_at']) != at or previous_at is not None and at < previous_at
                    or type(size) is not int or size < 1 or opening and lots or not opening and size > lots):
                raise ValueError('CENTER33_FILL_SCOPE')
            previous_at = at
            ids.add(fill['fill_id'])
            effect = 'OPEN' if opening else 'CLOSE_TODAY' if entry_day == day else 'CLOSE'
            minimum, maximum, cap = terms['quantity']
            if opening:
                opened += size
            if not minimum <= size <= maximum or opened > cap or effect != fill['fee_kind'].upper():
                raise ValueError('CENTER33_ORDER_OR_OFFSET')
            rate_key = {'OPEN': 'open_commission', 'CLOSE': 'close_commission',
                        'CLOSE_TODAY': 'close_commission_today'}[effect]
            price = D(row[5]) + (tick if opening else -tick)
            fee = price * multiplier * size * D(terms['terms'][rate_key])
            gross = D(0) if opening else (price - entry_price) * multiplier * size
            if (not D(row[4]) <= price <= D(row[3]) or not D(terms['lower']) <= price <= D(terms['upper'])
                    or (opening and D(row[4]) == D(terms['upper']))
                    or (not opening and D(row[3]) == D(terms['lower']))
                    or row[6] <= 0 or (price, fee, gross) != tuple(D(fill[k]) for k in ('price', 'fee', 'gross'))):
                raise ValueError('CENTER33_PRICE_FEE_OR_GROSS')
            # The Plus opening quote is a diagnostic only. The signal may not yet be known at that open.
            quote = row[7].get(effect)
            legs.append(dict(at=at, size=size, effect=effect, price=price, gross=gross, fee=fee,
                             plus_open_quote=None if quote is None else quote[0], intent=None))
            if opening:
                entry_price, entry_day = price, day
            lots += size if opening else -size
            cash += gross - fee
            costs += fee
            slippage += size * tick * multiplier
        previous_settlement = D(terms['settle'])
        equity = cash + ((previous_settlement - entry_price) * multiplier * lots if lots else D(0))
        # Account marks at the last completed minute. Settlement is an independent second valuation.
        valuation = valuations[day]
        mark = market['minutes'][datetime.fromisoformat(valuation['at'])]
        close = D(mark[5])
        closing_equity = cash + ((close - entry_price) * multiplier * lots if lots else D(0))
        closing_margin = close * multiplier * lots * D(terms['terms']['long_margin_ratio'])
        if (mark[1] != day or valuation['valuation_unproven'] or
                (cash, closing_equity, closing_margin) != tuple(D(valuation[k]) for k in ('cash', 'equity', 'margin'))):
            raise ValueError('CENTER33_DAILY_CLOSING_MARK')
        result.append(dict(day=day, quantity=lots, settlement=previous_settlement, equity=equity,
                           margin=previous_settlement * multiplier * lots * D(terms['margin'])))
    if ([r['at'] for r in legs] != [datetime.fromisoformat(f['bar_end']) for f in fills] or lots
            or costs != D(summary['fees']) or cash != D(summary['final_cash']) or cash != D(summary['final_equity'])
            or cash - starting != D(summary['closed_round_net'])):
        raise ValueError('CENTER33_FINAL_EQUITY')
    return _wire(dict(days=result, legs=legs, fees=costs, embedded_slippage=slippage, net=cash-starting,
                      gross_at_unslipped_marks=cash-starting+costs+slippage, reconciled=True))


if __name__ == '__main__':
    from app.backtest_center.errors import BacktestError
    try:
        if sys.argv[1:] == ['--development37']:
            snapshot = _native(previous=END, since=date(2026, 2, 6), through=date(2026, 3, 16))
        elif not sys.argv[1:]:
            snapshot = _native()
        else:
            raise ValueError('CENTER33_UNKNOWN_SCOPE')
        print(json.dumps(snapshot, allow_nan=False))
    except Exception as exc:
        print(exc.code if isinstance(exc, BacktestError) else type(exc).__name__)
        raise SystemExit(1) from None
