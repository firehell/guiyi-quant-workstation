"""Owner answers and public question are immutable. Historical reruns never rewrite those decisions."""
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json

import pytest

from scripts.research import subing_original_duration22 as clock
from scripts.research import subing_original_follow as follow
from scripts.research import subing_original_short22 as study
from scripts.research import subing_original_transfer22 as transfer


def test_day_exclusion_and_slope_screen_do_not_erase_the_volume_counterexample():
    result = transfer.replay()
    assert result['independent_score'] is result['intent'] is None
    full, after = result['historical'], result['without_vetoed_volume']
    assert full['geometry'] == after['geometry'] == {'AGREE': 18, 'ABSTAIN': 3}
    assert full['volume'] == {'AGREE': 12, 'ABSTAIN': 26}
    assert after['volume'] == {'AGREE': 18, 'ABSTAIN': 11, 'DISAGREE': 2}
    for run in (full, after):
        rows = run['details']
        for key, row in rows.items():
            assert key not in row['donors']
            assert all(rows[name]['day'] != row['day'] for name in row['donors'])
        assert 'ZERO-A' not in rows['A10a']['donors']
        assert rows['J2']['volume'] == []
    rows = after['details']
    assert rows['A4']['volume'][-1] == dict(ratio='47713/53014', inferred='OPEN', owner='OBSERVE')
    assert rows['J3']['volume'][0] == dict(ratio='21038/23589', inferred='OBSERVE', owner='OPEN')


def test_written_owner_feedback_binds_the_two_original_seals():
    evidence = study.inbox.report()
    assert len(evidence['answer_sources']) == 39 and set(evidence['answer_sources'].values()) == {study.OWNER}
    assert not evidence['notes_for_review'] and not evidence['new_orders']
    assert evidence['calibration_only']['blind_score'] is None
    assert evidence['calibration_only']['answered'] == 18
    assert evidence['first']['items']['N2']['actual'] == dict(
        status='SCORED', human='OPEN_LONG', columns={'primary': dict(prediction='OBSERVE', outcome='DISAGREE')})
    assert evidence['first']['metrics']['primary']['near']['agree'] == 1
    actual = evidence['short']['metrics']
    assert actual['confirmed']['actual'] == dict(eligible=8, agree=0, disagree=0, abstain=8)
    assert actual['mirror']['actual'] == dict(eligible=8, agree=5, disagree=2, abstain=1)
    assert actual['research']['actual'] == dict(eligible=8, agree=2, disagree=0, abstain=6)
    assert evidence['short']['items']['K02']['actual']['human'] == 'OPEN_SHORT'
    assert evidence['next_step'] == 'PREPARE_FOUR_LOT_REPLAY'


def test_first_management_is_readback_only_and_depends_on_actual_choice(monkeypatch):
    monkeypatch.setattr(follow.h, 'readonly_source', lambda *_: pytest.fail('no new market access'))
    from scripts.research import subing_original_entry_path as path
    opening = path.opening_for(path._first())
    directory = follow.OUTPUT / opening[2]['entry_owner_sha256']
    policy = follow._version()
    first, parent, earliest = follow._first(directory, opening, lambda: pytest.fail('unsealed'), policy, write=False)
    event, seal, locked = follow._sealed(directory / 'step-0001.json', dict(number=1, parent=parent, policy=policy),
                                         earliest, first['first_management'], write=False)
    assert seal == 'f81096aebf36856b88380a9dad861ad58701a3c87ac6c46a249d9fe350d9ec3d'
    assert event['status'] == 'AWAITING_ANSWER'
    packet = first['opening']
    fill, = packet['projection']['2026-04-14-holding-owner']['fills']
    assert (fill['action'], fill['quantity'], D(fill['price'])) == ('OPEN', 4, D('1069'))
    assert fill['fill_at'] == '2026-04-14T01:16:00+00:00'
    assert not packet['projection']['2026-04-14-holding-independent']['fills']
    page = directory / 'public/0001.html'
    receipt = json.loads(page.with_suffix('.receipt.json').read_bytes())
    assert sha256(page.read_bytes()).hexdigest() == receipt['page'] == 'ef29762f2f728f605ba436e96c8bacaed438cd493395e084bdb3df8876a2d10d'
    assert receipt['seal'] == seal
    assert datetime.fromisoformat(receipt['rendered_at']) > locked
    assert '2026-04-14 09:30' in page.read_text()


def test_batch22_never_reads_next_forecast_even_after_more_answers(monkeypatch):
    sealed = follow._sealed
    checked = []

    def answered_only(file, *args, **kwargs):
        checked.append(file.name)
        assert file.name <= 'step-0004.json' or file.name == 'opening.json'
        return sealed(file, *args, **kwargs)

    monkeypatch.setattr(follow, '_sealed', answered_only)
    review = follow.first_reviewed_prefix(4)
    assert checked[-1] == 'step-0004.json'
    assert review['status'] == 'REVIEWED_PREFIX'
    assert review['conditional'] == {'MATCH': 3, 'DIFFERENCE': 1}
    assert review['independent'] == {'NO_MODEL_POSITION': 4}
    with pytest.raises(ValueError, match='FOLLOW_INVALID_REVIEW_PREFIX'):
        follow.first_reviewed_prefix(0)


def test_confirmed_break_count_has_its_own_receipt_without_changing_model_input():
    directory = follow.OUTPUT / '73a73203712beac155f0be966a84c187f8e4699bf1ddab894360fb5e25cdf7c0'
    raw = (directory / 'step-0005.json').read_bytes()
    seal = sha256(raw).hexdigest()
    assert seal == '37185aa4a5bd8ec852d2d69dd131153d1cbf3dee1ec1ff6a7d9b885f894265e3'
    data = json.loads(raw)
    forecast = data['packet']['forecast']
    assert forecast['owner_position']['confirmed_previous_low_count'] == 1
    assert forecast['owner_confirmed_previous_low_count'] == 2
    page, receipt, _ = follow._publish(directory, 5, seal, datetime.fromisoformat(data['locked_at']),
                                       data['packet'], write=False)
    assert receipt == 'c35dd0a08ea33472a4d67356713dfa681b017f5187fb1a748f50dd728184230e'
    assert '已确认收破前低次数 2' in page.read_text()
    assert '已确认收破前低次数 1' in page.with_name('0005.html').read_text()


def test_all_contracts_reconciled_before_assessing_extra_short_entries():
    result = study.replay()
    assert study.mds.encode(result) == study.read(study.REPORT, clock.SHA)
    assert result['prior_hourly_matches'] == 58
    assert result['counts'] == dict(OBSERVE=8, OUT_OF_SCOPE=106, WAIT_EVIDENCE=60, EXCLUDED=7, OPEN_SHORT=3)
    assert not result['orders'] and result['independent_score'] is None
    for row in result['records']:
        assert (row['verdict'] == 'EXCLUDED') == (row['day'] in result['excluded_days'])
        if row['verdict'] != 'EXCLUDED':
            assert (row['verdict'] == 'OUT_OF_SCOPE') == (row['cross'] >= 0)
        if row['verdict'] == 'OPEN_SHORT':
            assert row['cross'] < 0 and row['supports'] == ['C4', 'K01', 'K02']
            assert row['daily_at'] < row['end'] and row['prior_end'] < row['end']
    check = clock.replay()
    assert check['endpoints'] == 5051 and check['order_effect'] is None
    entries = check['groups']['OPEN_SHORT']
    assert all(item['new_session'] for item in entries.values())
    first = entries['2024-01-16T03:30:00+00:00']
    assert (first['previous_minutes'], first['minutes']) == (15, 60)
    assert first['per_minute_ratio'] < 1 < first['raw_ratio']
