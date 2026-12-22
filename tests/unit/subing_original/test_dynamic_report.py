from collections import Counter
from datetime import datetime, timedelta

import pytest

from scripts.research import subing_dynamic_cards as deck, subing_dynamic_report as report
from scripts.research.subing_dynamic_audit import audit
from tests.unit.subing_original.test_dynamic_audit import added


def test_course_deck_does_not_expand_or_promote_the_examples(monkeypatch):
    from scripts.research import subing_course_cards as source

    rows = [dict(id=k, title=k, status=s, detail=d) for k, (s, d) in source._REVIEW.items()]
    monkeypatch.setattr(deck, 'reviewed', lambda: rows)
    updated = deck.cards()
    assert len(updated) == len(rows) == 132
    assert Counter(r['previous'] for r in updated) == Counter(r['status'] for r in rows)
    assert {r['id'] for r in updated if r['changed']} == deck.CHANGES.keys()
    assert all(r['status'] == r['previous'] for r in updated if not r['changed'])
    assert next(r for r in updated if r['id'] == 'c009_r04')['status'] == deck.MISSING
    assert next(r for r in updated if r['id'] == 'c008_r04')['status'] == deck.PROXY
    assert all(r['previous'] != source.OTHER for r in updated if r['changed'])


@pytest.mark.parametrize('sign', [1, -1])
@pytest.mark.parametrize('mode', ['first_closed', 'partial_add', 'reduce', 'split'])
def test_group_native_legs_by_position_not_by_trade(sign, mode):
    args = added(sign, mode=mode)
    stats = audit(*args, 1)
    r = args[0]['report']
    t = datetime.fromisoformat(r['native_fills'][1]['native_fill_at']) + timedelta(minutes=1)
    qty = abs(next(iter(r['native_fills'][1]['positions_after'].values())))
    move = dict(active_frequency='30m', upper_end=(t - timedelta(minutes=15)).isoformat(),
                active_since=(t + timedelta(microseconds=1)).isoformat())
    m = dict(status='HANDOVER', safe=6, gross='4.0', side=stats['rounds'][0]['side'], at=t.isoformat(),
             frequency='15m', quantity=qty, handover=move, contract='JM2305')
    r['management'] = [m]
    row, = report.chains(r, stats['rounds'])
    assert [s['action'] for s in row['steps'][:3]] == ['OPEN', 'ADD', 'HANDOVER']
    assert row['steps'][-1]['freq'] == '30m'
    assert row['steps'][-1]['left'] == (2 if mode == 'first_closed' else 0)
    m['quantity'] += 1
    with pytest.raises(ValueError, match='MANAGEMENT_BALANCE'):
        report.chains(r, stats['rounds'])
    m['quantity'] -= 1
    move['upper_end'] = t.isoformat()
    with pytest.raises(ValueError, match='HANDOVER'):
        report.chains(r, stats['rounds'])


def test_unique_proof_separates_revisions_and_rejects_two_current(tmp_path):
    root = tmp_path.resolve()
    for rev in ['old', 'new', 'extra']:
        obj = dict(policy='old' if rev == 'old' else 'new', result=rev)
        (root / ('verified-' + report.digest(obj) + '.json')).write_text(report.encode(obj))
    assert report.unique_proof(root, policy='old')[1]['result'] == 'old'
    with pytest.raises(ValueError, match='AMBIGUOUS'):
        report.unique_proof(root, policy='new')


def test_readback_rejects_changed_ledger(tmp_path):
    record = dict(snapshot={'window': 'development'}, result={'fills': 1})
    uid = record['run_id'] = report.digest(record['snapshot'])
    result_pin = record['result_sha256'] = report.digest(record['result'])
    audit_row = dict(run_id=uid, result_sha256=result_pin, wins=0)
    proof = dict(run_id=uid, result_sha256=result_pin, audit_sha256=report.digest(audit_row))
    root = tmp_path.resolve()
    path = root / (uid + '.json')
    path.write_text(report.encode(record))
    (root / (uid + '-' + proof['audit_sha256'] + '.audit')).write_text(report.encode(audit_row))
    assert report.read(root, proof) == (record, audit_row)
    record['result']['fills'] = 2
    path.write_text(report.encode(record))
    with pytest.raises(ValueError, match='DRIFT'):
        report.read(root, proof)
    with pytest.raises(ValueError, match='EVIDENCE_ID'):
        report.read(root, dict(proof, run_id='../' + uid))


def test_summary_requires_whole_matrix_and_retains_zero_trade_cells():
    rows = []
    for window in report.previous.WINDOWS:
        for variant in report.replay.variants(window):
            for t in (1, 2):
                for p in (report.previous.PRODUCTS if window in report.previous.WINDOWS[2:] else ['jm']):
                    active = p == 'jm' and (t == 1 or variant == 'focus')
                    rows.append(dict(variant=variant, ticks=t, window=window, product=p, prior=dict(net='0'),
                                     net='1' if active else '0', closed=int(active), wins=int(active), by_frequency={}))
    out = report.summarize(rows)
    assert out[0]['net_median'] == '0' and out[0]['wins'] == 1
    complete = [r['positive_in_each_cell'] for r in out if 'period' in r and not r['period']]
    assert not complete[0] and list(complete[1]) == ['jm']
    with pytest.raises(ValueError, match='MATRIX'):
        report.summarize(rows[:-1] + rows[:1])


def test_template_escapes_embedded_json():
    assert '</script><script>alert' not in report.render(dict(title='</script><script>alert'))


@pytest.mark.parametrize('staged', [True, False])
def test_shared_book_uses_same_inputs_as_each_forward_account(staged):
    snap = dict(variant='portfolio_staged' if staged else 'portfolio', slip=2,
                entry_budget='0.005' if staged else None, sleeves={})
    accounts = []
    for p in report.previous.PRODUCTS:
        row = dict(window='forward', product=p, ticks=2, variant='focus', files=['same'], decision_policy='focus',
                   input_sha256='old', receipt_policy='staged', position_policy='probe')
        accounts.append(dict(row, common_input=report.common_input(row), run_id=report.digest(row)))
        snap['sleeves'][p] = dict(row) if staged else dict(row, variant='portfolio', input_sha256='new',
                                                          decision_policy='other', position_policy='fixed',
                                                          receipt_policy='single')
    report.shared_matches(snap, accounts)
    snap['sleeves']['jm']['files'] = ['other']
    with pytest.raises(ValueError, match='SHARED_TAPE'):
        report.shared_matches(snap, accounts)
    snap['sleeves']['jm']['files'] = ['same']
    snap['entry_budget'] = '0.05'
    with pytest.raises(ValueError, match='SHARED_BUDGET'):
        report.shared_matches(snap, accounts)


def test_a16_only_supersedes_same_cross_and_cannot_revive_skipped_event():
    from tests.unit.subing_original.test_course_signals import bar, signal

    slopes = [dict(frequency=f, slope='-1', known=bar(-1)['bar_end'], source=f) for f in ('30m', '60m')]
    point = dict(ready=True, source='a', false_break=False, break_status='NONE', stage='EARLY', trend='MIXED')
    first = dict(signal('15m'), action='OBSERVE', reason='UPPER_EMA', near='NEAR', prior=slopes,
                 aligned=True, opening='P17_RANGE_EXIT_CONFIRMED', impulse=False, turns=1, structure=point)
    updated = dict(first, action='OPEN', reason='PASS', a16_same_slope=True)
    later = dict(first, kind='BREAK', at=bar(1)['bar_end'])
    other = dict(later, frequency='30m')
    assert report.validate_a16([first, later, other], [updated, other]) == 1
    with pytest.raises(ValueError, match='A16'):
        report.validate_a16([dict(first, action='SKIP')], [updated])
    with pytest.raises(ValueError, match='A16'):
        report.validate_a16([first, later, other], [updated])
    with pytest.raises(ValueError, match='A16'):
        report.validate_a16([first], [updated, later])
