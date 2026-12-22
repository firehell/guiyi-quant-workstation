"""Signing, pairing and readback contracts. These tests never dispatch an account."""
from decimal import getcontext, localcontext

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_breadth_portfolio as portfolio
from scripts.research import subing_breadth_replay as breadth
from scripts.research import subing_dynamic_replay as replay
from scripts.research.subing_course_replay import seal


def _sleeve(arm, variant, ticks):
    events = [dict(reason='PASS', at='2025-01-03T10:15:00+08:00', contract='JM2505',
                   frequency='15m', side='LONG', source='bar', kind='CROSS', cross_at='bar',
                   scale=1, impulse=True, structure=dict(trend='LONG'))]
    frozen = {k: 'input-' + k for k in breadth.FIELDS}
    frozen.update(product='jm', window='forward', study=replay.STUDY, protocol=replay.protocol(),
                  modules=breadth.pins(), arm=arm, breadth=breadth.VERSION, study_protocol=breadth.protocol(),
                  holding=replay.VERSION + '_' + arm, filters=digest(events), parent_input='parent-' + variant)
    frozen['input_sha256'] = digest(frozen)
    snap, chosen = breadth.snapshot(frozen, events, arm, ticks, variant)
    return snap, dict(filters=events, applications=[dict(row, status='QUEUED') for row in chosen.values()])


def test_only_full_size_controls_are_dispatched_and_unique():
    assert portfolio.ARMS == ('cash', 'width', 'adaptive')
    with pytest.raises(ValueError, match='PORTFOLIO_ARM'):
        portfolio.identity('stand')
    old = portfolio.identity('baseline')
    assert old['modules'] == portfolio.original.source_pins()
    assert 'arm' not in old and 'study_protocol' not in old
    keys = {digest(old)}
    for arm in portfolio.ARMS:
        tag = portfolio.identity(arm)
        assert tag['protocol'] == old['protocol'] and tag['version'] == old['version']
        assert tag['study_protocol'] == breadth.protocol() and tag['arm'] == arm
        assert 'subing_breadth_portfolio.py' in tag['modules']
        keys.add(digest(tag))
    assert len(keys) == 4


def test_selection_and_full_size_are_bound_to_the_real_arm():
    s, body = _sleeve('cash', 'portfolio', 1)
    args = 'jm', 1, 'cash', 'portfolio'
    portfolio._summary(s, body['applications'], *args)
    with pytest.raises(ValueError, match='PORTFOLIO_APPLICATIONS'):
        portfolio._summary(s, [], *args)
    for patch in (dict(arm='width'), dict(filters='other'), dict(position_policy='same_day_probe_v1')):
        with pytest.raises(ValueError, match='PORTFOLIO_RULE'):
            portfolio._summary(dict(s, **patch), body['applications'], *args)
    with pytest.raises(ValueError, match='PORTFOLIO_SLEEVE'):
        portfolio._summary(s, body['applications'], 'jm', 2, 'cash', 'portfolio')


def test_archived_singles_and_shared_signals_match_despite_different_sizing(tmp_path, monkeypatch):
    monkeypatch.setattr(breadth, 'ROOT', tmp_path.resolve())
    folder = breadth.ROOT / 'forward' / 'jm'
    folder.mkdir(parents=True)
    runs, rows = [], {}
    for arm in breadth.ARMS:
        for ticks in (1, 2):
            single, data = _sleeve(arm, 'focus', ticks)
            result = dict(report=data)
            uid = digest(single)
            item = dict(run_id=uid, result_sha256=digest(result))
            audit = dict(item, audit_pins=replay.audit_pins())
            seal(folder / (uid + '.json'), dict(item, snapshot=single, result=result))
            seal(folder / (uid + '-' + digest(audit) + '.audit'), audit)
            runs.append(dict(item, audit_sha256=digest(audit)))
            if arm in portfolio.ARMS:
                s, body = _sleeve(arm, 'portfolio', ticks)
                assert single['parent_input'] != s['parent_input'] and single['position_policy'] != s['position_policy']
                tape = portfolio._summary(s, body['applications'], 'jm', ticks, arm, 'portfolio')
                rows[arm, ticks] = dict(sleeves={'jm': tape})
    group = dict(product='jm', window='forward', runs=runs, pins=breadth.pins(),
                 study_protocol=breadth.protocol(), audit=replay.audit_pins())
    seal(folder / ('verified-' + digest(group) + '.json'), group)
    portfolio._singles('jm', rows)
    for field in ('filters', 'selected', 'files', 'rank', 'factors', 'preopen', 'minutes', 'risk_minutes'):
        bad = dict(rows)
        tape = rows['cash', 1]['sleeves']['jm']
        bad['cash', 1] = dict(sleeves={'jm': dict(tape, **{field: 'drift'})})
        with pytest.raises(ValueError, match='PORTFOLIO_SINGLE_TAPE'):
            portfolio._singles('jm', bad)


def test_read_preserves_ledger_precision_and_requires_exit_only_pairs(monkeypatch):
    sample = {k: 'input-' + k for k in portfolio.TAPE}
    source = {a: dict(sample, selected='old' if a in ('baseline', 'cash') else 'new')
              for a in ('baseline', *portfolio.ARMS)}

    def pair(arm):
        assert getcontext().prec == 28
        return [dict(arm=arm, ticks=t, sleeves={'jm': source[arm]}) for t in (1, 2)]

    monkeypatch.setattr(portfolio, 'PRODUCTS', ('jm',))
    monkeypatch.setattr(portfolio, '_pair', pair)
    monkeypatch.setattr(portfolio, '_singles', lambda product, rows: None)
    with localcontext() as ctx:
        ctx.prec = 9
        assert len(portfolio.read()) == 8
        assert getcontext().prec == 9
    source['adaptive']['selected'] = 'different'
    with pytest.raises(ValueError, match='PORTFOLIO_EXIT_ONLY'):
        portfolio.read()
    source['cash']['files'] = 'different'
    with pytest.raises(ValueError, match='PORTFOLIO_MARKET_DRIFT'):
        portfolio.read()
