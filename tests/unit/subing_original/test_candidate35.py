from dataclasses import replace
from datetime import datetime
from decimal import Decimal

import pytest

from scripts.research import subing_candidate35 as study

WARM = '0d240799b8ac933d0afecf34e62a06a46ea05455db55554fbd55fca04afe4460'


def _read(key):
    return study.warm.prior.study._checked(study.warm.OUTPUT / (key + '.json'), key)


def test_checked_prefix_extends_the_warmup_without_modifying_later_signals():
    tape = _read(study.warm.ARCHIVE)
    assert tape['raw_bars'] == 4579
    assert datetime.fromisoformat(tape['bars'][-1]['bar_end']) == study.warm.END
    report = _read(WARM)
    assert report['chart_scores'] == study.chart_scores()
    assert report['chart_scores']['candidate:LONG:MATCH'] == 13
    assert report['independent_score'] is None
    current = study.signals()
    assert len(current) == 71 and study._wire(current) == report['decisions']
    assert all(row['last_reference'] < row['at'] for row in current)
    assert current[20:] == study.candidate.signals()[20:]
    assert len(_read(study.CHECK)['cases']) == 28


def test_earlier_crosses_cannot_hide_a_disagreement_at_the_current_endpoint():
    points = tuple(study.warm.entry._crosses(_read(study.warm.ARCHIVE)['bars'], 'JM2605', study.warm.ARCHIVE))
    ends = [p.market.bar_end for p in points]
    work = study.candidate.original.risk.OpeningDisciplineReplay()
    facts, _ = next(study.candidate.original.prior._inputs(work.work))
    index = ends.index(facts.market.bar_end)
    truncated = study.warm.prefix_for(facts, points[:index+1], ends[:index+1])
    assert truncated == study.warm.prefix_for(facts, points, ends)
    assert len(truncated.crosses) == 20
    changed = replace(facts, market=replace(facts.market, close=facts.market.close + Decimal('0.5')))
    with pytest.raises(ValueError, match='WRONG_CROSS'):
        study.warm.prefix_for(changed, points, ends)


def test_warmup_changes_account_history_but_not_the_recovery_rule():
    report = _read(WARM)
    for version, expected in [('base', ('-8195.346', '-8262.210')), ('candidate', ('-13914.903', '-8515.539'))]:
        for side, value in zip(('LONG', 'SHORT'), expected, strict=True):
            run = report['accounts'][version][side]
            assert Decimal(run['summary']['final_equity_change']) == Decimal(value)
            assert run['restart_reconciled'] and run['reconciliation']['reconciled']
            assert len(run['reconciliation']['days']) == 43
            assert not any(run['summary'][f'terminal_{k}'] for k in ('quantity', 'pending_open', 'pending_exit'))
    short = report['accounts']['base']['SHORT']
    assert any(row['result'] == 'P7_RECOVERY_SESSION_END_UNPROVEN' for row in short['candidates'])
    other = report['accounts']['candidate']['SHORT']
    assert len(other['rounds']) == 6 and not other['account']['halted_products']


def test_revised_execution_has_distinct_run_and_tape_identity():
    warmed = _read(WARM)
    cold = study.warm.prior.study._checked(study.candidate.OUTPUT / (study.COLD + '.json'), study.COLD)
    assert warmed['cold'] == study.COLD
    books = [run for study_run in (cold, warmed) for group in study_run['accounts'].values() for run in group.values()]
    assert len({run['run_id'] for run in books}) == 8
    for item in books:
        assert item['policy'] in item['run_id']
        if 'SHORT' in {leg['side'] for leg in item['fills']}:
            assert item['policy'] == study.candidate.shorts.POLICY
            assert item['policy'].endswith('_p17_confirmed_recovery_v2')
