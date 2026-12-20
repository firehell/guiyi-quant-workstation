from datetime import datetime
from decimal import Decimal
import json

import pytest

from scripts.research import subing_original_review02_entry as review


@pytest.fixture(scope='module')
def audited_archive():
    if not review.archive.ARCHIVE.is_dir():
        pytest.skip('local opened calibration archive is unavailable')
    return review.archive.load_source()


@pytest.fixture(scope='module')
def calibration():
    if not review.archive.ARCHIVE.is_dir():
        pytest.skip('local opened calibration archive is unavailable')
    return review.build()


def test_research_charts_are_five_items_with_cutoff_only_physical_bars(calibration):
    items = calibration['items']
    assert [entry['id'] for entry in items] == ['A7', 'A8', 'A9', 'A10', 'A11']
    assert sum(len(entry['images']) for entry in items) == len(calibration['facts']) == 7
    assert calibration['original_blind_scoring'] is False
    assert calibration['positive_scope']['positive_crosses'] == 11
    assert calibration['positive_scope']['higher_positive_beyond_reviewed_anchor'] == 0
    for key, chart in calibration['facts'].items():
        assert any(review._image(key) in entry['images'] for entry in items)
        assert len(chart['context']) == 28 and len(chart['daily_context']) == 3
        assert chart['trading_day'] <= review.LAST_CALIBRATION_DAY
        at = datetime.fromisoformat(chart['cutoff'])
        assert datetime.fromisoformat(chart['context'][-1]['bar_end']) == at
        assert all(datetime.fromisoformat(row['bar_end']) < at for row in chart['daily_context'])
        strict = chart['forecast']['strict_market_only']['ACTUAL']['decision']
        assert strict['intent'] is None and strict['evidence']['near_zero'] == 'UNCONFIRMED'


def test_future_rows_never_affect_cutoff_evidence(audited_archive):
    rows, rank1, source = audited_archive
    original = review.window_fact('A10b', review.POINTS['A10b'], rows, rank1, source)
    cutoff = datetime.fromisoformat(original['cutoff'])
    cropped = {**rows, '15m': [bar for bar in rows['15m'] if datetime.fromisoformat(bar['bar_end']) <= cutoff],
               '1d': [bar for bar in rows['1d'] if datetime.fromisoformat(bar['bar_end']) < cutoff]}
    assert review.window_fact('A10b', review.POINTS['A10b'], cropped, rank1, source) == original


def test_all_counterfactual_volumes_retain_market_quantity_and_no_intent(calibration):
    cases = calibration['facts']['A9']['forecast']
    for mode, scenarios in cases.items():
        assert scenarios['ACTUAL']['counterfactual'] is False
        volumes = {name: row['decision']['evidence']['evaluated_volume'] for name, row in scenarios.items()}
        assert volumes == {'ACTUAL': Decimal(89471), 'EQUAL_PREVIOUS': Decimal(88556),
                           'NINETY_PERCENT_PREVIOUS': Decimal(79700), 'NINETY_FIVE_PERCENT_PREVIOUS': Decimal(84128),
                           'NINETY_NINE_PERCENT_PREVIOUS': Decimal(87670)}
        for scenario in scenarios.values():
            decision = scenario['decision']
            assert decision['evidence']['actual_volume'] == Decimal(89471)
            if scenario['counterfactual']:
                assert decision['intent'] is None
                if mode == 'opt_in_research_assumptions' and 'NINETY' in scenario['scenario']:
                    assert decision['conditional_action'] == 'OBSERVE'


def test_same_weak_daily_background_distinguishes_local_shapes(calibration):
    for key, shape, status, conditional in (
        ('A10a', 'JUST_RECLAIMED', 'WAIT_CONFIRMATION', 'OBSERVE'),
        ('A10b', 'STANDING_ABOVE_RISING', 'OPEN', None),
        ('A11', None, 'WAIT_CONFIRMATION', None),
    ):
        decision = calibration['facts'][key]['forecast']['opt_in_research_assumptions']['ACTUAL']['decision']
        assert decision['evidence']['daily_background'] == 'WEAK'
        assert decision['evidence']['ema_shape'] == shape
        assert decision['status'] == status and decision['conditional_action'] == conditional


def test_capture_seals_inputs_before_render_and_keeps_public_items_separate(monkeypatch, tmp_path, calibration):
    artifacts = tmp_path / 'a'
    monkeypatch.setattr(review, 'build', lambda: calibration)

    def handoff(fact, target):
        lock = json.loads((target.parent / 'question-lock.json').read_bytes())
        assert fact == lock['facts'][fact['id']]
        target.write_bytes(f'demo image for {fact["id"]}'.encode())

    monkeypatch.setattr(review, 'render_question', handoff)
    review.capture(artifacts)
    manifest = json.loads((artifacts / 'integrity.json').read_bytes())
    assert manifest['question_lock_sha256'] == review.archive.digest(artifacts / 'question-lock.json')
    assert manifest['items_sha256'] == review.archive.digest(artifacts / 'items.json')
    assert set(manifest['image_sha256']) == {name for item in calibration['items'] for name in item['images']}
    assert all(review.archive.digest(artifacts / name) == digest for name, digest in manifest['image_sha256'].items())
    public = json.loads((artifacts / 'items.json').read_bytes())
    assert public == calibration['items']
    assert all('forecast' not in item for item in public)
    with pytest.raises(FileExistsError):
        review.capture(artifacts)
