"""Isolated V5 input revision. Production access is restricted to the read-only MDS session."""
import argparse
from contextlib import contextmanager
from datetime import date
from hashlib import sha256
from pathlib import Path
import json
import shutil

from scripts.research.subing_v5_universe import OUT, ROOT, scope, source, seal, check, digest, encode

BASE = OUT / 'prices'
REV = BASE / 'revision-02'
CAT = REV / 'catalog.sqlite'
STORE = REV / 'canonical'
PRODUCTS = ('j', 'm', 'i', 'pp')
MONTHS = (('J2401', 2023, 10), ('M2309', 2023, 7), ('M2405', 2024, 1),
          ('I2401', 2023, 9), ('I2405', 2023, 12), ('PP2405', 2024, 2))
FREQ = ('1m', '5m', '15m', '30m', '60m')
END = date(2024, 3, 29)


BUNDLE = BASE / 'fresh/bundle'
VERIFIED = '843ab221b61d2ca3fccc413e0c159f220583c649550fef473a83755de1609bfe'


def verified_native(product, selected, bundle):
    check(product in PRODUCTS and selected == dict(scope()[product], revision=VERIFIED), 'REVISION_SCOPE')
    check(bundle == BUNDLE == BUNDLE.resolve(), 'REVISION_BUNDLE')
    revision = json.loads((REV/'verified.json').read_bytes())
    check(digest(revision) == VERIFIED and
          sha256((REV/'published.json').read_bytes()).hexdigest() == revision['market'] and
          sha256((REV/'inputs'/(product+'.json')).read_bytes()).hexdigest() == revision['factors'][product],
          'REVISION_CHANGED')
    import hdf5plugin  # noqa: F401  # Register the official SDK's Blosc reader before Plus preflight.
    return revision['native']


def contracts():
    names = set()
    for p in PRODUCTS:
        item = scope()[p]
        rank, *_ = source(p, item)
        check(item['start'] == '2023-01-03' and item['end'] == str(END) and
              item['rank'] == digest(rank) and len(rank) == 300, 'SOURCE_SCOPE')
        names.update(x['contract'] for x in rank)
    check(len(names) == 17 and {k for k, _, _ in MONTHS} <= names, 'PHYSICAL_SCOPE')
    return names


@contextmanager
def session(*, create=False):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    check(REV.resolve() == REV and STORE.resolve() == STORE and CAT.resolve() == CAT, 'LOCAL_PATH')
    check(not CAT.exists() if create else CAT.is_file(), 'RESEARCH_DATABASE')
    engine = create_engine('sqlite:///' + str(CAT))
    try:
        with Session(engine, autoflush=False) as db:
            yield db
    finally:
        engine.dispose()


def snapshot():
    from sqlalchemy import select
    from app.models.market_tables import (Exchange, Instrument, Contract, MainContractMap, MarketDataset,
                                         MarketPartition, TradingCalendar, TradingSession)
    from scripts.research.subing_adaptive_universe47 import local_market

    names = contracts()
    REV.mkdir(mode=0o700)
    STORE.mkdir()
    within = MarketDataset.series_or_contract.in_(names) & MarketDataset.frequency.in_((*FREQ, '1d'))
    targets = (
        (Exchange, Exchange.code == 'DCE'),
        (Instrument, Instrument.symbol.in_(PRODUCTS)),
        (Contract, Contract.contract_code.in_(names)),
        (TradingCalendar, TradingCalendar.exchange_code == 'DCE'),
        (TradingSession, TradingSession.instrument_symbol.in_(PRODUCTS)),
        (MainContractMap, MainContractMap.symbol.in_(PRODUCTS) & MainContractMap.trade_date.between(
            date(2023, 1, 3), END)),
        (MarketDataset, within),
        (MarketPartition, MarketPartition.dataset_id.in_(select(MarketDataset.id).where(within)) &
         MarketPartition.year.between(2022, 2024)),
    )
    with local_market() as original, session(create=True) as db:
        for model, condition in targets:
            table = model.__table__
            table.create(db.connection())
            rows = [dict(r) for r in original.catalog.session.execute(select(table).where(condition)).mappings()]
            check(rows, 'MISSING_' + model.__name__)
            if model is MarketPartition:
                for row in rows:
                    uri = row['file_uri']
                    src = original.catalog._resolve_uri(uri)
                    check(src == src.resolve() and src.is_file(), 'SOURCE_FILE')
                    dst = STORE / uri
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with src.open('rb') as reader, dst.open('xb') as writer:
                        shutil.copyfileobj(reader, writer)
                    check(sha256(src.read_bytes()).digest() == sha256(dst.read_bytes()).digest(), 'COPY')
            db.execute(table.insert(), rows)
            print(model.__name__, len(rows), flush=True)
        db.commit()
    with session() as test:
        check(test.scalar(select(MarketPartition.id).limit(1)) is not None, 'COPY_INCOMPLETE')


def targets(catalog, coverage):
    from app.market_data.domain import BarFrequency, DatasetKey, DatasetKind

    for contract, y, m in MONTHS:
        p = contract[:-4].lower()
        days = tuple(v.trade_date for v in catalog.main_map(p, date(y, m, 1), END)
                     if v.contract == contract and v.trade_date.month == m and v.trade_date.year == y)
        check(days, 'MISSING_OWNER')
        for f in FREQ:
            key = DatasetKey(DatasetKind.CONTRACT, p, contract, BarFrequency(f))
            ends = coverage.expected_bar_ends_for_trading_days(key, days)
            yield key, y, m, ends, days


def refresh(plan=None):
    from app.market_data.composition import build_historical_data_manager
    from app.private_settings import load_private_execution_settings

    settings = None
    if plan:
        settings, _ = load_private_execution_settings(Path.home()/'Library/Application Support/GuiyiQuant/project.env')
    with session() as db:
        manager = build_historical_data_manager(db, data_root=STORE, config_root=ROOT, provider_settings=settings)
        selected = tuple(manager._iter_targets(PRODUCTS, None, END, force=True, desired_months=targets(manager.catalog, manager.coverage)))
        check(len(selected) == len(MONTHS)*len(FREQ), 'INCOMPLETE_MONTH')
        audit = manager._execute('refresh', selected, END, apply=False)
        before = [(t.key.series_or_contract, t.year, t.month, t.key.frequency.value,
                   manager.catalog.month_partition(t.key, t.year, t.month).file_path.name,
                   len(t.expected), digest([str(v) for v in t.missing])) for t in selected]
        identity = digest(before)
        print(audit.status, identity, [r[:4]+(r[5],) for r in before if r[3]=='1m'], flush=True)
        if not plan:
            seal(REV/'plan.json', encode(before).encode())
            return
        check(plan == identity and (REV/'plan.json').read_bytes() == encode(before).encode(), 'PLAN_DRIFT')
        with (REV/'attempt').open('x') as f:
            f.write(identity)
        result = manager._execute('refresh', selected, END, apply=True)
        print(result.status, result.applied, result.failed, result.blocked, result.provider_requests,
              [x.get('code') for x in result.failures], flush=True)
        check(result.applied == len(selected) and not result.failed and not result.blocked, 'PARTIAL_REFRESH')
        after = [manager.catalog.month_partition(t.key, t.year, t.month).file_path.name for t in selected]
        seal(REV/'published.json', encode(dict(plan=identity, after=after)).encode())



@contextmanager
def research_market():
    from scripts.research.subing_adaptive_universe47 import phase2
    from sqlalchemy import text

    with session() as db:
        db.execute(text('PRAGMA query_only=ON'))
        market = phase2.MarketDataService(phase2.MarketCatalog(db, STORE), phase2.CanonicalMonthlyStore(STORE))
        market.replay_coverage = phase2.DatabaseCoverageSource(
            db, ROOT / 'data/universe/product_window_starts.csv', reuse_session_windows=True)
        before = json.loads((REV/'plan.json').read_bytes())
        receipt = json.loads((REV/'published.json').read_bytes())
        check(digest(before) == receipt['plan'] and len(before) == 30, 'REVISION_ID')
        for (key, y, m, _, _), name in zip(targets(market.catalog, market.replay_coverage), receipt['after'], strict=True):
            check(market.catalog.month_partition(key, y, m).file_path.name == name, 'REFRESHED_PARTITION')
        yield market


def prepare():
    from scripts.research.subing_v5_universe import factors
    for p in PRODUCTS:
        factors(p, scope()[p], market_context=research_market, destination=REV)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('snapshot','plan','apply','prepare'))
    parser.add_argument('--plan')
    args = parser.parse_args()
    if args.action == 'snapshot':
        snapshot()
    elif args.action == "prepare":
        prepare()
    else:
        check(bool(args.plan) == (args.action == 'apply'), 'PLAN_REQUIRED')
        refresh(args.plan)
