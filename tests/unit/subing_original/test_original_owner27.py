import pytest

from scripts.research import subing_original_follow as follow
from scripts.research import subing_original_owner27 as owner


def test_owner_calibration_keeps_legacy_k_questions_unreviewed_and_notes_unmodified():
    result = owner.report()
    answers = result['answers']
    assert len(answers) == 17 and not any(key.startswith('K') for key in answers)
    assert all(answers['L' + str(n)] == '近零｜开空｜' for n in range(1, 4))
    assert '均线斜率大于0' in answers['U06']
    assert answers['A20'].splitlines()[-1] == '最后1手可以等跌破均线再清仓'
    assert answers['P10'].endswith('直接重算')
    assert answers['P9'] == '等当前管理周期收盘确认'
    assert result['calibration_only'] == ['09', '11']
    metrics = result['independent']['metrics']
    assert metrics['strict']['actual'] == dict(eligible=6, agree=0, disagree=0, abstain=6)
    assert metrics['research']['actual'] == dict(eligible=6, agree=1, disagree=1, abstain=4)
    assert [key for key, item in result['independent']['items'].items()
            if item['actual']['human'] == 'OPEN_SHORT'] == ['U01', 'U02', 'U04']


def test_answer_source_cannot_be_exchanged(monkeypatch):
    key, batch, page, _, codes = owner.SHEETS['11']
    monkeypatch.setitem(owner.SHEETS, '11', (key, batch, page, owner.SHEETS['09'][3], codes))
    with pytest.raises(ValueError, match='ORIGINAL27_SHEET'):
        owner._calibration('11')


def test_first_given_long_is_closed_but_not_an_autonomous_trade():
    row = follow.report()['completed'][0]
    assert row['complete_chain'] and not row['independent_chain']
    assert row['conditional'] == {'MATCH': 4, 'DIFFERENCE': 1}
    assert row['independent'] == {'NO_MODEL_POSITION': 5}
    assert row['reviewed'][4]['owner']['confirmed_previous_low_count'] == 2
    assert row['reviewed'][4]['action'] == 'CLEAR'
    owner_account = row['final']['2026-04-14-holding-owner']
    assert [(f['action'], f['quantity'], f['fill_at'][11:16]) for f in owner_account['fills']] == [
        ('OPEN', 4, '01:16'), ('REDUCE', 1, '01:46'), ('REDUCE', 1, '02:31'), ('CLEAR', 2, '02:46')]
    assert not owner_account['position']['quantity']
    assert not row['final']['2026-04-14-holding-independent']['fills']
