"""The fixture texts below exercise the parser only. None is an owner decision or an input to a sealed prediction."""
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json

import pytest

from scripts.research import subing_original_owner18 as inbox

H4, H5, H6, H7 = inbox.HEADERS
AT = datetime(2024, 1, 1, tzinfo=UTC)


def receipt(raw, offset=0, **flags):
    return (inbox.Receipt(sha256(raw).hexdigest(), AT + timedelta(seconds=offset), **flags), raw)


def sample(**choices):
    rows = [H4]
    for key in inbox.TITLES:
        if key in choices:
            rows.append(f'[{key}] {inbox.TITLES[key]}　{choices[key]}')
    missing = '、'.join(k for k in inbox.TITLES if k not in choices)
    if missing:
        rows.append('未审 ' + missing)
    return '\n'.join(rows).encode()


def test_combined_export_keeps_rules_and_non_answers_apart():
    raw = sample(N1='不确定', N3='开多', S1='样例意见\n第二行') + (
        f'\n\n{H5}\n[K01] 未审\n[K02] 近零 / 开空 / 不确定 · 已见 ｜测试\n\n'
        f'{H6}\n[A16] 样例\n[B14] 第二项\n').encode()
    answers = inbox._merge([receipt(raw)])
    assert answers['A16'][0] == '样例' and answers['S1'][0] == '样例意见\n第二行'
    longs, shorts, review = inbox._choices(answers)
    assert [r['id'] for r in longs] == ['N1', 'N3']
    assert not review and shorts[0]['skipped'] and shorts[1]['seen']
    assert inbox._route(None, {}) == 'WAIT_FOR_INDEPENDENT_N2'


@pytest.mark.parametrize('raw', [
    b'', H4.encode(), H5.encode(), H7.encode(),
    sample(N2='开多').replace(b'N2', b'N1'),
    sample(N2='开多').replace(inbox.LONG[:12].encode(), b'0' * 12),
    sample(N2='开多').replace(b'P7', b''),
    sample(N2='开多') + b'\n[N2] duplicate',
    (H5 + '\n[K02] 未审').encode(),
    (H5 + '\n[K01] 近零 / 开多 / 观察').encode(),
    (H6 + '\n[N2] 开多').encode(),
    (H6 + '\n[A16] 测试\n' + H5 + '\n[K01] 未审').encode(),
    (H6 + '\n[A16] 测试\n' + H6 + '\n[A17] 其他').encode(),
])
def test_invalid_input_or_incomplete_group(raw):
    with pytest.raises(ValueError):
        inbox.parse(raw)


def test_first_submission_stays_frozen_across_partial_exports():
    one = receipt(sample(N2='先观察'))
    two = receipt(sample(N2='先观察', N3='开多'), 1)
    answers = inbox._merge([one, two])
    assert answers['N2'][1] == one[0] and answers['N3'][1] == two[0]
    for wrong in (receipt(sample(N2='开多'), 1), receipt(one[1], 1, seen=('N2',)),
                  receipt(two[1], 0), (two[0], one[1]), receipt(two[1], 1, seen=('K01',))):
        with pytest.raises(ValueError):
            inbox._merge([one, wrong])


def test_free_text_never_silently_turned_into_entry():
    raw = sample(N2='开多，但是这里只说等量，不是实量')
    assert inbox._choices(inbox._merge([receipt(raw)])) == ([], [], ['N2'])
    assert inbox._choices(inbox._merge([receipt(sample(N2='我觉得可以'))])) == ([], [], ['N2'])
    raw = (H5 + '\n[K01] 偏远 / 观察 / 放弃 ｜单独说明\n[K02] 未审').encode()
    assert inbox._choices(inbox._merge([receipt(raw)])) == ([], [], ['K01'])


def test_route_requires_actual_qualified_independent_open():
    status = {'status': 'SCORED'}
    row = dict(id='N2', choice='开多', seen=False)
    assert inbox._route(row, status) == 'PREPARE_FOUR_LOT_REPLAY'
    assert inbox._route(dict(row, id='N3'), status) == 'WAIT_FOR_INDEPENDENT_N2'
    for blocked in [dict(row, seen=True), dict(row, choice='不确定'), None]:
        assert inbox._route(blocked, status) == 'WAIT_FOR_INDEPENDENT_N2'
    assert inbox._route(dict(row, choice='先观察'), status) == 'NO_POSITION'
    assert inbox._route(row, {'status': 'MISSING_EVIDENCE'}) == 'CHECK_N2_EVIDENCE'


def test_seen_chart_exclusion_survives_unreviewed_note_and_later_partial_reply():
    originals = receipt(sample(N1='算近零，待核说明'), seen=('N1',))
    followup = receipt(sample(N2='开多'), 1)
    rows, _, pending = inbox._choices(inbox._merge([originals, followup]))
    assert pending == ['N1'] and len(rows) == 2 and all(row['seen'] for row in rows)
    assert inbox._route(rows[1], {'status': 'SCORED'}) == 'WAIT_FOR_INDEPENDENT_N2'


def test_calibration_binds_volume_to_chart_and_time():
    from scripts.research import subing_original_calibration18 as calibration
    choices = calibration.questions()
    key = next(k for k in choices if k.startswith('J1-97%'))
    row = f"[{key} {choices[key]['stamp']}] 观察"
    assert inbox.parse((H7 + '\n' + row).encode()) == {key: '观察'}
    for fake in (row.replace('97%', '95%'), row.replace(choices[key]['stamp'], '2020-01-01 00:00'),
                 row.replace('观察', '开空')):
        with pytest.raises(ValueError):
            inbox.parse((H7 + '\n' + fake).encode())


def test_empty_verified_batch_does_not_disclose_or_fetch(monkeypatch):
    monkeypatch.setattr(inbox, 'RECEIPTS', ())
    report = inbox.report()
    assert not report['new_orders'] and not report['rule_updates'] and not report['further_market_read']
    assert report['next_step'] == 'WAIT_FOR_INDEPENDENT_N2'
    for part in (report['first'], report['short']):
        assert part['state'] == 'PENDING'
        assert '"prediction"' not in json.dumps(part)
    with pytest.raises(ValueError, match='STILL_SEALED'):
        inbox.prepare_holding(lambda: pytest.fail('read through unanswered entry'))
