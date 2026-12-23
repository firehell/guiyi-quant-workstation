"""Controlled receipts only. No source archives, prior results, or matching engine."""
from copy import deepcopy

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_four_split_report as reader
from tests.unit.subing_original.test_entrylab_holding import bars_for, receipt
from tests.unit.subing_original.test_evolve_management import KEY, held, stamp


def event(path='TREND'):
    return dict(contract=KEY, frequency='15m', source='bar', side='LONG', at=stamp(0).isoformat(),
                action='OPEN', kind='CROSS', light=path == 'FAR', path=path, trading_day='2026-02-04')


def test_duplicate_cost_account_fails_before_reading_receipts(monkeypatch, tmp_path):
    monkeypatch.setattr(reader.split, 'ROOT', tmp_path.resolve())
    monkeypatch.setattr(reader.split, 'identity', lambda: dict(parent='test'))
    monkeypatch.setattr(reader.audit, 'unique_proof',
                        lambda folder, **pins: (None, dict(pins, runs=[dict(run_id='same')] * 4)))
    with pytest.raises(ValueError, match='SPLIT_GROUP'):
        list(reader._group(reader.split, 'forward', 'c'))


@pytest.mark.parametrize('arm', reader.split.ARMS)
def test_parent_cost_independent_selection_and_prefix_must_agree(monkeypatch, arm):
    monkeypatch.setattr(reader.split, 'identity', lambda: dict(study_protocol='test', pins={}))
    rows = [event(), dict(event('FAR'), frequency='30m')]
    cuts = [dict(contract=KEY, through='2026-02-04', events=2, sha256=digest(rows))]
    anchor = dict(input_sha256='anchor', modules={}, entry=['15m', '30m', '60m'], prefixes=cuts, selected='selected')
    events = rows if arm == 'split' else reader.split.restrict(rows)
    prefix = cuts if arm == 'split' else reader.split.prefix(rows, cuts)
    snap = dict(reader.split.freeze(reader._frozen(anchor), events, prefix, arm), selected='selected')
    reader._decision_tape(arm, snap, events, anchor, rows)
    with pytest.raises(ValueError, match='SPLIT_PARENT'):
        reader._decision_tape(arm, dict(snap, parent_input='other'), events, anchor, rows)
    with pytest.raises(ValueError, match='SPLIT_LINEAGE'):
        reader._decision_tape(arm, dict(snap, unrelated=True), events, anchor, rows)
    with pytest.raises(ValueError, match='CONTROL_CUT_FILTERS'):
        reader._decision_tape(arm, dict(snap, prefixes=[dict(prefix[0], sha256='bad')]), events, anchor, rows)
    with pytest.raises(ValueError, match='SPLIT_ENTRY|FAR_ONLY'):
        reader._decision_tape(arm, snap, rows if arm == 'only' else reader.split.restrict(rows), anchor, rows)


def sample(path):
    p = held(reader.holding.lab.Trail)
    p.step(15, close='105')
    body = receipt(p)
    body['filters'] = [event(path)]
    body['applications'][0].update(light=path == 'FAR', side='LONG')
    if path == 'FAR':
        body['native_fills'][0]['quantity'] = body['management'][0]['quantity'] = 1
    return body, bars_for(p)


def test_old_trail_can_lock_far_but_new_arms_cannot():
    body, bars = sample('FAR')
    assert reader.locks(body, bars, 'trail', 1)['FAR'] == 1
    for arm in reader.split.ARMS:
        with pytest.raises(ValueError, match='SPLIT_LOCK_ROUTE'):
            reader.locks(body, bars, arm, 1)
        plain = deepcopy(body)
        del plain['management'][0]['locked_profit']
        plain['management'][0]['trail_next'] = None
        assert reader.locks(plain, bars, arm, 0)['FAR'] == 0
        plain['native_fills'][0]['quantity'] = 2
        with pytest.raises(ValueError, match='FAR_SIZE'):
            reader.locks(plain, bars, arm, 0)


def test_mixed_keeps_non_far_protection_and_follows_remaining_lots():
    body, bars = sample('TREND')
    assert reader.locks(body, bars, 'split', 1)['TREND'] == 1
    with pytest.raises(ValueError, match='FAR_FILL'):
        reader.locks(body, bars, 'only', 1)
    body['management'][0].pop('locked_profit')
    body['management'][0]['trail_next'] = '102'
    with pytest.raises(ValueError, match='SPLIT_FLOOR'):
        reader.locks(body, bars, 'split', 0)
    # The added lot is the only one left. Its threshold is not yet reached.
    first = body['native_fills'][0]
    body['native_fills'].extend([dict(first, price='103', native_fill_at=stamp(2).isoformat()),
                                 dict(first, position_effect='CLOSE', native_fill_at=stamp(3).isoformat())])
    assert reader.locks(body, bars, 'split', 0)['TREND'] == 0
    body['native_fills'][1]['price'] = '100'
    with pytest.raises(ValueError, match='SPLIT_FLOOR'):
        reader.locks(body, bars, 'split', 0)


def account(net, shift=0):
    trade = dict(contract=KEY, frequency='15m', side='LONG', signal_at=stamp(0).isoformat(),
                 entry_at=stamp(2 + shift).isoformat(), net=net, closed=True)
    return dict(rounds=[trade], net=net, closed=1, wins=int(int(net) > 0), drawdown_pct='1', fees='1', fills=2,
                thirds=['0', '0', net], additions=0, guards={}, exits={})


def test_shared_entries_require_same_fill_clock_and_transfer_never_expands_scope():
    records, details = {}, {}
    for arm in reader.ARMS:
        pair = arm, 1
        records[pair] = dict(a=account('9', int(arm == 'split')), b=account('-2'))
        details[pair] = {k: dict(flow={}, locks=dict.fromkeys(reader.report.PATHS, 0),
                                 paths=reader.report.paths(dict(filters=[event('FAR')]), s))
                         for k, s in records[pair].items()}
    table = reader.cell(records, details, 1, ['a', 'b', 'missing'])
    row = table['split']
    assert row['total']['missing'] == ['missing'] and row['closed_positive'] == row['positive'] == ['a']
    assert row['paths']['FAR']['without_best'] == row['total']['closed_without_best'] == '-2'
    comparison = row['compare']['probe']
    assert not comparison['complete'] and comparison['rounds']['common'] == 1
    assert comparison['rounds']['added']['net'] == comparison['rounds']['removed']['net'] == '9'
    stressed = deepcopy(table)
    stressed['split']['closed_positive'] = []
    stable = reader.stability({'transfer': {'1': table, '2': stressed}}, ['transfer'])
    assert stable['split']['marked_all'] == ['a'] and not stable['split']['closed_all']
    details['split', 1]['a']['paths']['FAR']['net'] = '900'
    with pytest.raises(ValueError, match='SPLIT_PATHS'):
        reader.cell(records, details, 1, ['a', 'b'])


@pytest.mark.parametrize('extension,tactical', [(True, False), (False, False), (False, True)])
def test_protection_dispatch_uses_entry_clock_not_the_latest_event(extension, tactical):
    from tests.unit.subing_original.test_four_holding import START, trial
    p = trial(reader.split.Split, tactical=tactical)
    p.m.extensions = frozenset({START}) if extension else frozenset({stamp(15)})
    p.step(15, close='105')
    assert ('locked_profit' in p.managed[-1]) is (not extension)


def test_only_does_not_reopen_blocked_cross_or_accept_full_size():
    blocked = dict(event('FAR'), action='SKIP', path='BLOCK', reason='ALREADY_USED')
    rows = [event('FAR'), blocked, event('TACTICAL')]
    restricted = reader.split.restrict(rows)
    assert restricted[:2] == rows[:2] and rows[-1]['action'] == 'OPEN'
    assert restricted[-1]['action'] == 'SKIP' and restricted[-1]['reason'] == 'EXTENSION_ONLY'
    with pytest.raises(ValueError, match='EXTENSION_SIZE'):
        reader.split.restrict([dict(event('FAR'), light=False)])
