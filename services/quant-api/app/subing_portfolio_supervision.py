"""Calendar selection and bounded facts refresh for the sole shared Paper worker."""
import json
import subprocess
import sys
from datetime import timedelta
from hashlib import sha256
from pathlib import Path

from sqlalchemy.orm import Session
from app.db.readonly import readonly_transaction
from app.market_data.catalog import MarketCatalog
from app.market_data.market_data_service import MarketDataService
from app.market_data.product_retirement import assert_not_retired
from app.market_data.storage import CanonicalMonthlyStore
from app.subing_model.worker import atomic, facts_for
from app.subing_model_service import capture_slot, fsync_directory
from guiyi_quant.trading_universe import TRADING_PRODUCTS


def trading_day(settings, sql, now):
    """Choose the first authoritative session envelope not yet closed (incl night)."""
    local_day = now.astimezone(__import__('zoneinfo').ZoneInfo('Asia/Shanghai')).date()
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    with Session(sql, autoflush=False) as db, readonly_transaction(db, timeout_seconds=30):
        catalog = MarketCatalog(db, root)
        market = MarketDataService(catalog, CanonicalMonthlyStore(root))
        days = catalog.calendar_days('jm', local_day - timedelta(days=4), local_day + timedelta(days=14))
        for day, opened in days:
            if opened:
                windows = market.session_windows(symbol='jm', trading_day=day)
                if windows and now < max(w.end for w in windows):
                    return day, min(w.start for w in windows)
    raise ValueError('PORTFOLIO_CALENDAR_INCOMPLETE')


def _known_failure(target):
    """Exit code 2 alone cannot distinguish a rejected snapshot from a lost reply."""
    result = target / 'result.json'
    journal = target / 'capture' / 'journal.jsonl'
    if not result.is_file() or not journal.is_file():
        return False
    if json.loads(result.read_bytes()).get('returncode') != 2:
        return False
    calls = [json.loads(line) for line in journal.read_bytes().splitlines()]
    methods = ('init', 'quota', 'instruments', 'current_parameters', 'current_snapshot',
               'previous_trading_day_fees')
    if not calls or len(calls) % 2 or len(calls) > 2 * len(methods):
        return False
    return all((call.get('sequence'), call.get('method'), call.get('status')) ==
               (i // 2 + 1, methods[i // 2], ('STARTED', 'COMPLETED')[i % 2])
               for i, call in enumerate(calls))


def _startup_slot(attempts, day, product, context, now):
    """Count actual attempts, even if readiness or a restart missed a window."""
    from app.subing_portfolio_journal import stamp

    if not any(stamp(start) <= now < stamp(end) for start, end in context['sessions']):
        return None
    # Persist the same 09:01 -> 09:05 -> 09:20 spacing for a timely start.
    # A delayed first capture or restart must not forfeit an unused attempt.
    for slot in (2, 1, 0):
        target = attempts / f'{day}-{product}-{slot}'
        if not target.exists():
            continue
        if (target / 'capture' / f'{product}.json').is_file():
            return slot  # Recover a completed capture before considering another one.
        intent = target / 'intent.json'
        if slot == 2 or not intent.is_file() or not _known_failure(target):
            return None
        info = json.loads(intent.read_bytes())
        if (info.get('contract') != context['contract'] or info.get('slot') != slot
                or info.get('product') != product or info.get('day') != str(day)
                or info.get('max_calls') != 6 or not info.get('attempted_at')):
            return None  # Only a known collector failure can advance to a new slot.
        delay = timedelta(minutes=(4, 15)[slot])
        return slot + 1 if now >= stamp(info['attempted_at']) + delay else None
    return 0


def refresh_facts(registry, day, contexts, now, *, startup_clock=None):
    """New portfolios share a readiness gate. Active runs follow per-product sessions."""
    from app.subing_portfolio_journal import stamp
    assert_not_retired(*contexts)
    registry.mkdir(mode=0o700, parents=True, exist_ok=True)
    for product in TRADING_PRODUCTS:
        index = registry / f'{product}.json'
        if product not in contexts:
            continue
        if facts_for(index, day):
            continue
        context = contexts[product]
        attempts = registry / 'attempts'
        attempt_at = startup_clock() if startup_clock is not None else now
        if startup_clock is not None:
            slot = _startup_slot(attempts, day, product, context, attempt_at)
        else:
            slot = capture_slot(now, stamp(context['first_open']), stamp(context['day_end']))
        if slot is None:
            continue
        attempts.mkdir(mode=0o700, exist_ok=True)
        target = attempts / f'{day}-{product}-{slot}'
        asset = target / 'capture' / f'{product}.json'
        if not target.exists():
            target.mkdir(mode=0o700)
            fsync_directory(attempts)
            atomic(target / 'intent.json', dict(day=str(day), product=product,
                contract=context['contract'], slot=slot, max_calls=6, attempted_at=attempt_at.isoformat()))
            try:
                result = subprocess.run([sys.executable, '-m', 'scripts.research.subing_model_facts',
                    '--contract', context['contract'], '--day', str(day), '--out', str(target / 'capture')],
                    capture_output=True, timeout=180, check=False)
            except subprocess.TimeoutExpired:
                if startup_clock is None:
                    raise
                # Keep the unresolved intent. Other products may still capture.
                continue
            atomic(target / 'result.json', dict(returncode=result.returncode,
                stdout_sha256=sha256(result.stdout).hexdigest()))
        if not asset.is_file() or asset.is_symlink():
            continue
        raw = asset.read_bytes()
        body = json.loads(raw)
        if body['contracts'][context['contract']]['start'] != str(day):
            raise ValueError('PORTFOLIO_FACTS_DAY_INVALID')
        registrations = json.loads(index.read_text()) if index.exists() else {}
        registrations[str(day)] = dict(path=str(asset), sha256=sha256(raw).hexdigest())
        atomic(index, registrations)
