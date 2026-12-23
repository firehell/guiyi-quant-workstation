import json

import pytest

from scripts.research import subing_quality_report as report, subing_quality_view as view
from tests.unit.subing_original.test_quality_signals import opening


def test_buckets_keep_open_and_rejected_records_out_of_settled_denominator():
    a = opening('TACTICAL', quick=True, evidence=dict(space='CLEAR', distance=None), turns=3)
    b = opening(contract='V2605', evidence=dict(space='FULL', distance='30'), band=dict(mean_tr='4.9'))
    c = opening(contract='C2609')
    events = [a, b, c, dict(c, action='SKIP', reason='LIMITED_SPACE')]
    rounds = [dict(contract=e['contract'], signal_at=e['at'], side='LONG', frequency='60m', quantity=1,
                   closed=e is not c, net=net) for e, net in zip(events, ['1.5', '0', '900'])]
    metrics, parts = report.buckets('quick', events, dict(rounds=rounds))
    assert metrics == dict(approved=3, veto=1, light_selected=1, quick_selected=1)
    assert parts['range_blocked'] == parts['clear'] == dict(count=1, wins=1, net='1.5')
    assert parts['extended_trend'] == parts['limited'] == parts['range_pass'] == dict(count=1, wins=0, net='0')
    assert a['quick'] and 'known_room' not in parts
    rounds[0]['quantity'] = 2
    with pytest.raises(ValueError, match='QUALITY_OPEN'):
        report.buckets('quick', events, dict(rounds=rounds))
    with pytest.raises(ValueError, match='OPEN_DUPLICATE'):
        report.buckets('quick', [a, a], dict(rounds=[]))


def charts():
    cards = [dict(case=code, arm=arm, tick=t, frequency='60m')
             for t in (1, 2) for arm in report.ARMS for code in ('D05', 'D06', 'D11', 'D12')]
    groups = dict(holding=[dict(card=dict(case=k), owner=dict(action='HOLD')) for k in ('H01', 'H02')])
    return cards, groups


def test_missing_position_is_not_a_success_and_only_one_period_counts():
    rows, groups = charts()
    rows.append(dict(case='H01', arm=report.CONTROL, tick=1, prediction='HOLD'))
    cases = report.calibration(rows, groups)
    assert len(cases) == len(report.ARMS) * 12
    sheet = view.sheet(dict(review=cases), report.CONTROL, '1')
    assert [r['case'] for r in sheet] == ['D05', 'D06', 'D11', 'D12', 'H01', 'H02']
    assert sheet[-2]['applicable'] and not sheet[-1]['applicable'] and sheet[-1]['prediction'] is None
    rows, groups = charts()
    rows[0]['frequency'] = '15m'
    with pytest.raises(ValueError, match='OTHER_PERIOD'):
        report.calibration(rows, groups)
    rows, groups = charts()
    with pytest.raises(ValueError, match='QUALITY_CARDS'):
        report.calibration(rows[1:], groups)


def test_only_four_development_cells_and_withdrawal_sensitivity():
    def cell(k):
        products = ['c', 'j'] if k != 2 else ['c']
        return dict(positive=products, paths={p: dict(positive=products) for p in report.causes.PATHS},
                    total=dict(closed_net='1', closed_without_best='0'),
                    compare=dict(combined=k == 1), without_trade='1' if k == 2 else None)

    tables = {w: {str(t): {a: cell(t) for a in report.ARMS} for t in (1, 2)} for w in ('universe', 'forward')}
    tables['transfer'] = {}
    stable = report.stability(tables)
    assert stable['room']['positive'] == ['c'] and stable['room']['path_positive']['FAR'] == ['c']
    assert stable['room']['combined'] == 2 and stable['room']['profitable'] == 4
    assert stable['room']['without_trade'] == 2 and stable['room']['without_best'] == 0
    assert stable[report.CONTROL]['combined'] is None


def test_control_floating_cohort_does_not_round_or_ignore_inconsistent_fields():
    rows = [dict(count=1, net='0.0299', harvest_net='0'), dict(count=4, net='-0.03', harvest_net='1.000')]
    assert report.pool(rows) == dict(count=5, net='-0.0001', harvest_net='1.000')
    with pytest.raises(ValueError, match='QUALITY_FIXED_KEYS'):
        report.pool([*rows, dict(count=0, net='0')])


def test_reject_tampered_report_and_wrong_name(monkeypatch, tmp_path):
    monkeypatch.setattr(report.run, 'ROOT', tmp_path)
    with pytest.raises(ValueError, match='VIEW_PIN'):
        view.read('../a')
    pin = 'f' * 64
    (tmp_path / f'report-{pin}.json').write_text(json.dumps({'identity': None}))
    with pytest.raises(ValueError, match='VIEW_ID'):
        view.read(pin)


def test_rendered_artifact_is_immutable(monkeypatch, tmp_path):
    pin = 'a' * 64
    monkeypatch.setattr(report.run, 'ROOT', tmp_path)
    monkeypatch.setattr(view, 'read', lambda pin: {})
    monkeypatch.setattr(view, 'render', lambda data, pin: 'example')
    view.main(pin)
    view.main(pin)
    monkeypatch.setattr(view, 'render', lambda data, pin: 'other')
    with pytest.raises(ValueError, match='VIEW_DRIFT'):
        view.main(pin)
    assert (tmp_path / f'view-{pin}.html').read_text() == 'example'
