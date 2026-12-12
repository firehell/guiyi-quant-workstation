"""Verify and supplement D1 context for two already disclosed Original entry questions."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.domain import BarFrequency
from app.market_data.research_inputs import ResearchInputError, _wire, payload_hash
from guiyi_quant import subing_original_entry_v6 as entry
from scripts.research import subing_original_blind as blind
from scripts.research import subing_original_jm_entry_v5 as adapter
from scripts.research.subing_original_review02_entry_replay import RESEARCH, SCENARIOS


CASES = {
    'FEB10_FIFTH_01': (
        'output/subing-original-blind-v1/case-01.json', '2026-02-10',
        '9d0b01265c1080be626a25c7e0a865d26ed26721325f0339656e0d60a81ecfe7',
    ),
    'FEB12_SIXTH_01': (
        'output/subing-original-batch6/blind/case-01.json', '2026-02-12',
        '2e67df024384dde59456f2ad1d8e5fa2e9a33583f1c4deb7ab037a606260a67e',
    ),
}


def read_case(path, day, expected_sha):
    content = (blind.ROOT / path).read_bytes()
    if sha256(content).hexdigest() != expected_sha:
        raise ValueError('REVIEW02_DAILY_ORIGINAL_QUESTION_HASH_MISMATCH')
    case = json.loads(content)
    if (
        (case['contract'], case['frequency'], case['status'], case['trading_day'])
        != (blind.CONTRACT, '15m', 'FIRST_COMPLETED_GOLDEN_CROSS', day)
        or case['context'][-1]['bar_end'] != case['cutoff']
        or case.get('daily_context', [case['prior_daily']]) != [case['prior_daily']]
    ):
        raise ValueError('REVIEW02_DAILY_ORIGINAL_QUESTION_SCOPE_MISMATCH')
    return case


def verified_daily(market, case):
    provenance = case['provenance']
    day = date.fromisoformat(case['trading_day'])
    listed = date.fromisoformat(provenance['warmup_start_trading_day'])
    prior = date.fromisoformat(provenance['warmup_through_trading_day'])
    cutoff = datetime.fromisoformat(case['cutoff'])
    prior_close = datetime.fromisoformat(case['prior_daily']['bar_end'])
    contract = market.catalog.contract_fact(blind.PRODUCT, blind.CONTRACT)
    sessions = market.session_windows(symbol=blind.PRODUCT, trading_day=prior)
    if (contract.exchange != case['exchange'] or contract.listed_date != listed or not listed <= prior < day
            or day >= contract.expired_date or market.previous_trading_day(blind.PRODUCT, day) != prior
            or not sessions or sessions[-1].end != prior_close or not prior_close < cutoff):
        raise ResearchInputError('REVIEW02_DAILY_BOUNDARY_UNPROVEN')

    daily = blind.history(market, BarFrequency.D1, listed, prior, prior_close)
    actual_hash = payload_hash([bar.as_record() for bar in daily])
    if len(daily) != provenance['daily_count']:
        raise ResearchInputError('REVIEW02_DAILY_COUNT_MISMATCH')
    if actual_hash != provenance['daily_prefix_source_sha256']:
        raise ResearchInputError('REVIEW02_DAILY_PREFIX_HASH_MISMATCH')
    if len(daily) < 3 or any(bar.trading_day > prior or bar.bar_end > prior_close for bar in daily):
        raise ResearchInputError('REVIEW02_DAILY_PREFIX_SCOPE')
    computed = list(blind.run_factors(BarFrequency.D1, daily))[-3:]
    if any(not factor.ready or not factor.valid or factor.formula_version != provenance['daily_formula']
           for _, factor in computed):
        raise ResearchInputError('REVIEW02_DAILY_FORMULA_MISMATCH')
    rows = _wire([blind.factors_row(bar, factor) for bar, factor in computed])
    if rows[-1] != case['prior_daily']:
        raise ResearchInputError('REVIEW02_DAILY_LAST_FACT_MISMATCH')
    return {
        'trading_days': [listed, prior], 'count': len(daily), 'prefix_sha256': actual_hash,
        'formula': provenance['daily_formula'], 'last_matches_original_question': True,
        'supplemented_context': rows,
    }


def forecast(case, daily_rows, *, case_sha, daily_sha):
    options = adapter.entry_options(case['context'], daily_rows, {'15m.json': case_sha, '1d.json': daily_sha})
    return {
        mode: {
            scenario: asdict(entry.evaluate_jm_15m_long_v6(**options, **flags, volume_scenario=scenario))
            for scenario in SCENARIOS
        }
        for mode, flags in (('strict_market_only', {}), ('opt_in_market_research', RESEARCH))
    }


def _one(engine, canonical, case, case_sha):
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.market_data.catalog import CatalogError, MarketCatalog
    from app.market_data.errors import InfrastructureError
    from app.market_data.market_data_service import MarketDataError, MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore

    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=120):
            market = MarketDataService(MarketCatalog(db, canonical), CanonicalMonthlyStore(canonical))
            proof = verified_daily(market, case)
    except OperationalError:
        return {'status': 'WAIT_EVIDENCE', 'reason': 'REVIEW02_DAILY_CATALOG_UNAVAILABLE'}
    except (ResearchInputError, MarketDataError, InfrastructureError, CatalogError) as exc:
        return {'status': 'WAIT_EVIDENCE', 'reason': exc.code}

    return {
        'status': 'VERIFIED_POST_ANSWER_DAILY_CONTEXT',
        'source': proof,
        'forecasts': forecast(case, proof['supplemented_context'], case_sha=case_sha, daily_sha=proof['prefix_sha256']),
    }


def run():
    from sqlalchemy import create_engine

    from app.db.url import normalize_database_url
    from app.private_settings import load_private_readonly_settings

    settings, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    canonical = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    reports = {}
    try:
        for key, (path, day, case_sha) in CASES.items():
            case = read_case(path, day, case_sha)
            reports[key] = {
                'source_question': path, 'source_question_sha256': case_sha, 'cutoff': case['cutoff'],
                'original_expected_daily': {
                    name: case['provenance'][name] for name in
                    ('warmup_start_trading_day', 'warmup_through_trading_day', 'daily_count',
                     'daily_prefix_source_sha256', 'daily_formula')
                },
                'original_context_one_daily_bar_regression': forecast(
                    case, [case['prior_daily']], case_sha=case_sha, daily_sha=case_sha,
                ),
                'supplement': _one(engine, canonical, case, case_sha),
            }
    finally:
        engine.dispose()
    result = {
        'mode': 'POST_ANSWER_SUPPLEMENTAL_DAILY_CONTEXT',
        'original_blind_scoring': False, 'owner_labels_or_actions_consumed': False, 'policy': entry.POLICY,
        'code_sha256': {Path(module.__file__).name: sha256(Path(module.__file__).read_bytes()).hexdigest()
                        for module in (blind, adapter, entry)},
        'cases': reports,
    }
    return {**result, 'report_hash': payload_hash(result)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = run()
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(_wire(result), stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
    print('REVIEW02_DAILY_CHECK', result['report_hash'],
          {key: row['supplement']['status'] for key, row in result['cases'].items()}, flush=True)


if __name__ == '__main__':
    main()
