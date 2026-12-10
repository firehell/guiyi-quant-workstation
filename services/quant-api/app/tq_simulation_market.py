"""Private stdio authority bridge: RQData/MDS only, no broker or mutations."""

from contextlib import contextmanager
from datetime import datetime, UTC, timedelta
from dataclasses import asdict
import json
import re
import sys
from sqlalchemy import select
from app.db.session import SessionLocal
from app.db.readonly import readonly_transaction
from app.models import Contract
from app.market_data.market_phase import MarketPhaseResolver, MarketPhase
from app.market_data.operational_universe import load_operational_products
from app.market_data.product_retirement import (
    ProductRetiredError, assert_products_not_retired, assert_not_retired, load_retired_products,
)
from app.simnow_portfolio_market import PortfolioMarket
from guiyi_quant.htdy_account_execution import codec
from guiyi_quant.tq_simulation.market import load_market_state
from guiyi_quant.trading_universe import TRADING_PRODUCTS

MAX_REQUEST = 16 * 1024 * 1024
BATCH_PRODUCTS = 4


def recovery_batch(state, cursor, allowed_products=None):
    """Partial proofs never grant permission to products without authority."""
    eligible = [
        p.product
        for p in state.products
        if p.owner is not None
        and (allowed_products is None or p.product in allowed_products)
        and (state.phase != "READY" or p.product in state.blocked_products)
    ]
    held = {p.product for p in state.positions}
    urgent = [p for p in eligible if p in held]
    rest = [p for p in eligible if p not in held]
    ordered = urgent + rest
    if not ordered:
        return (), 0
    # Full account recovery sees held products first. Subsequent READY batches
    # rotate even when a held product's proof remains unavailable.
    start = 0 if state.phase != "READY" else cursor % len(ordered)
    chosen = (ordered[start:] + ordered[:start])[:BATCH_PRODUCTS]
    return tuple(chosen), (start + len(chosen)) % len(ordered)


def authority(market, product, now, contract=None, trading_day=None):
    with SessionLocal() as db, readonly_transaction(db, timeout_seconds=10):
        resolver = MarketPhaseResolver(db)
        phase = resolver.resolve(product.lower(), now)
        if phase.phase is MarketPhase.UNKNOWN:
            raise ValueError("TQ_MARKET_PHASE_UNKNOWN")
        day = trading_day or phase.trading_day
        if day is None:
            if phase.next_session_start is None:
                raise ValueError("TQ_SESSION_UNAVAILABLE")
            future = resolver.resolve(
                product.lower(), phase.next_session_start + timedelta(microseconds=1)
            )
            day = future.trading_day
        if day is None:
            raise ValueError("TQ_TRADING_DAY_UNPROVEN")
        fact = (market.authority(product, day, now, contract) if product in market.products
                else market.contract_authority(product, day, now, contract))
        row = db.scalar(
            select(Contract).where(
                Contract.contract_code == fact.contract,
                Contract.instrument_symbol == product.lower(),
                Contract.provider == "rqdata",
            )
        )
        if row is None or not row.contract_multiplier or row.contract_multiplier <= 0:
            raise ValueError("TQ_CONTRACT_METADATA_UNAVAILABLE")
        return {
            **asdict(fact),
            "session": codec.encode(fact.session),
            "trading_day": day.isoformat(),
            "multiplier": str(row.contract_multiplier),
            "trading_code": row.trading_code,
            "maturity_date": None
            if row.maturity_date is None
            else row.maturity_date.isoformat(),
        }


@contextmanager
def compose_market(products, *, session_factory=None, receipt_clock=None):
    from app.market_data.market_foundation_scope import (
        FormalMarketReadRedis, formal_minute_requested, require_bar_writer_namespace, require_formal_minute_binding,
    )
    from app.redis_connections import get_redis_connection

    if not formal_minute_requested():
        with get_redis_connection() as redis:
            require_bar_writer_namespace(redis)
            market = PortfolioMarket(products, redis=redis, record_closed_tails=True, require_completed_journal=True)
            try:
                yield market
            finally:
                market.close()
        return

    from app.compute_runtime.artifact import require_locked_core
    from app.compute_runtime.htdy_live import HTDYLiveCompute
    from app.market_data.composition import canonical_root

    require_locked_core()
    root = canonical_root()

    session_factory = session_factory or SessionLocal
    with session_factory() as db:
        url = db.get_bind().url
    # Pub/Sub is a wake-up. All originals, windows and signals are still
    # checked by the native H1 inlet against the bound Market store.
    with get_redis_connection() as redis:
        require_formal_minute_binding(redis, url, root)
        compute = HTDYLiveCompute(products)
        bound = FormalMarketReadRedis(redis, url, root)
        market = PortfolioMarket(
            products, redis=redis, record_closed_tails=True, completed_journal_redis=bound,
            require_completed_journal=True, formal_live_compute=compute,
            session_factory=session_factory, receipt_clock=receipt_clock,
        )
        try:
            yield market
        finally:
            try:
                market.close()
            finally:
                compute.close()


def main():
    products = tuple(p.upper() for p in TRADING_PRODUCTS)
    retired = load_retired_products()
    assert_products_not_retired(TRADING_PRODUCTS, retired=retired)
    if set(TRADING_PRODUCTS) - set(load_operational_products()):
        raise ValueError("TQ_TRADING_SCOPE_NOT_OPERATIONAL")
    recovery_cursor = 0
    with compose_market(products) as market:
        market.activate(datetime.now(UTC))
        while True:
            line = sys.stdin.buffer.readline(MAX_REQUEST + 1)
            if not line:
                return 0
            request_id = None
            try:
                if len(line) > MAX_REQUEST:
                    raise ValueError("TQ_MARKET_REQUEST_TOO_LARGE")
                request = json.loads(line)
                if set(request) - {"mode", "state", "contracts", "request_id"}:
                    raise ValueError("TQ_MARKET_REQUEST_INVALID")
                request_id = request.get("request_id")
                if (
                    type(request_id) is not str
                    or re.fullmatch(r"[0-9a-f]{32}", request_id) is None
                ):
                    raise ValueError("TQ_MARKET_REQUEST_INVALID")
                mode = request.get("mode")
                now = datetime.now(UTC)
                if mode not in {"hello", "poll", "inspect"}:
                    raise ValueError("TQ_MARKET_MODE_INVALID")
                state = (
                    load_market_state(request["state"])
                    if request.get("state") is not None
                    else None
                )
                if state is not None and tuple(p.product for p in state.products) != products:
                    raise ValueError("TQ_SCOPE_HANDOFF_PENDING")
                after = (
                    {
                        p.product: p.last_bar or state.activated_at
                        for p in state.products
                    }
                    if state
                    else market.started
                )
                selected = {}
                for item in request.get("contracts", []):
                    if set(item) != {"product", "contract"}:
                        raise ValueError("TQ_MARKET_CONTRACT_INVALID")
                    assert_not_retired(item["product"], retired=retired)
                    if item["product"] not in products or not re.fullmatch(
                        item["product"] + r"\d{3,4}", item["contract"]
                    ):
                        raise ValueError("TQ_MARKET_CONTRACT_INVALID")
                    selected[(item["product"], item["contract"])] = None
                signals = (
                    market.poll(now, after, max_products=BATCH_PRODUCTS)
                    if mode == "poll"
                    else ()
                )
                for signal in signals:
                    selected[(signal.product, signal.contract)] = (market.closed_tails[signal.source_id][1]
                        if signal.source_id in market.closed_tails else None)
                if mode == "inspect":
                    for product in products:
                        selected[(product, None)] = None
                facts = []
                issues = {}
                for product, contract in sorted(
                    selected, key=lambda p: (p[0], p[1] or "")
                ):
                    try:
                        facts.append(authority(market, product, now, contract, selected[(product, contract)]))
                    except Exception:
                        issues[product] = "TQ_MARKET_AUTHORITY_UNAVAILABLE"
                recovery = ()
                if state is not None and (
                    state.phase != "READY" or state.blocked_products
                ):
                    batch, recovery_cursor = recovery_batch(state, recovery_cursor, products)
                    recovery = market.recovery(state, datetime.now(UTC), products=batch)
                result = {
                    "status": "ok",
                    "request_id": request_id,
                    "at": now.isoformat(),
                    "products": products,
                    "signals": [codec.encode(s) for s in signals],
                    "closed_tails": {s.source_id: market.closed_tails[s.source_id][0].isoformat()
                                     for s in signals if s.source_id in market.closed_tails},
                    "facts": facts,
                    "recovery": [codec.encode(p) for p in recovery],
                    "issues": {**market.issues, **issues},
                }
                print(
                    json.dumps(
                        result,
                        default=lambda v: (
                            v.isoformat() if hasattr(v, "isoformat") else str(v)
                        ),
                        allow_nan=False,
                    ),
                    flush=True,
                )
            except Exception as exc:
                code = "TQ_MARKET_AUTHORITY_UNAVAILABLE"
                if isinstance(exc, ProductRetiredError):
                    code = "TQ_PRODUCT_RETIRED"
                elif str(exc) == "TQ_SCOPE_HANDOFF_PENDING":
                    code = "TQ_SCOPE_HANDOFF_PENDING"
                print(
                    json.dumps(
                        {
                            "status": "blocked",
                            "request_id": request_id,
                            "code": code,
                        }
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    raise SystemExit(main())
